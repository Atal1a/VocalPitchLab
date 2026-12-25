"""Curves are published without GAME note extraction; workers keep preview events."""
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf

from vocalpitchlab.analysis import analysis_cache, analyze_song, beat_grid, production_pipeline
from vocalpitchlab.runtime import paths, resource_policy


class CurvePreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / '录音.wav'
        sf.write(self.source, np.zeros((4410, 2)), 44100)
        self.enterContext(patch.object(paths, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(analysis_cache, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(analyze_song, 'DATA_ROOT', self.root))
        self.enterContext(patch.dict(sys.modules, torch=SimpleNamespace(__version__='test', get_num_threads=lambda: 4)))
        self.enterContext(patch.multiple(resource_policy, hardware=lambda **kwargs: None, device=lambda: 'cpu',
                                         clear=lambda: None, limit_analysis_threads=lambda: None))
        self.enterContext(patch.object(beat_grid, 'detect', lambda path, duration: None))
        self.enterContext(patch.object(production_pipeline, 'stage', self.cached))

    def cached(self, name, signature, build, **kwargs):
        if name == 'crepe-full':
            curve = self.root / 'full.csv'
            edges = self.root / 'edges.npz'
            curve.write_text('time_seconds,midi_float,rmvpe_max_salience\n0,60,1\n', encoding='utf-8')
            np.savez(edges, hz=np.zeros(2), strength=np.zeros(2))
            return {'curve': curve, 'edges': edges}, {'hit': True, 'content': {'edges': 'edge-peaks'}}
        if name == 'rmvpe':
            raw = self.root / 'raw.csv'
            tracked = self.root / 'tracked.csv'
            raw.write_text('time_seconds,midi_float\n0,60\n', encoding='utf-8')
            tracked.write_text('time_seconds,midi_float\n0,60\n', encoding='utf-8')
            return {'raw': raw, 'tracked': tracked}, {'hit': True}
        if name in ('vocals', 'lead', 'harmony', 'instrumental'):
            output = self.root / (name + '.wav')
            output.write_bytes(self.source.read_bytes())
            return {'audio': output}, {'content': {'audio': name}, 'hit': True}
        return {'audio': self.source}, {'content': {'audio': name}, 'hit': True}

    def test_cached_batch_builds_tracks_without_game_or_sf_read(self):
        with patch.object(resource_policy, 'clear') as clear, patch.object(sf, 'read') as read, \
                patch('vocalpitchlab.analysis.presentation_results.prepare') as prepare:
            result = production_pipeline.analyze(self.source, 'mel_bs')
        clear.assert_not_called()
        read.assert_not_called()
        prepare.assert_not_called()
        self.assertEqual(result['result_format'], 3)
        self.assertEqual(set(result['tracks']), {'melody', 'harmony', 'instrumental'})
        self.assertNotIn('game', result['stage_cache'])
        self.assertNotIn('presentation', result)
        self.assertNotIn('main_notes', result)
        self.assertEqual(result['curves'], result['tracks']['melody']['curves'])

    def test_curve_callback_has_no_note_payload(self):
        previews = []
        result = production_pipeline.analyze(self.source, 'mel_bs', curve_ready=previews.append)
        preview, = previews
        self.assertTrue(Path(preview['curves']['rmvpe_tracked']).is_file())
        self.assertEqual(preview['curves'], result['curves'])
        self.assertEqual(set(preview), {'name', 'source', 'duration', 'audio', 'algorithm', 'curves'})
        self.assertNotIn('note_events', result['algorithm'])
        self.assertNotIn('note_events', preview['algorithm'])
        self.assertNotIn('game_error', result['stage_cache'])

    def test_worker_events_for_original_separated_and_export_only_jobs(self):
        for mode, stems_only, expected in [
            ('original', False, ['VPL_CURVE_READY']),
            ('mel_roformer', False, ['VPL_STEMS_READY', 'VPL_CURVE_READY']),
            ('bs_only', True, ['VPL_STEMS_READY']),
            ('mel_bs', False, ['VPL_VOCALS_READY', 'VPL_STEMS_READY', 'VPL_CURVE_READY']),
            ('mel_bs', True, ['VPL_VOCALS_READY', 'VPL_STEMS_READY']),
        ]:
            output = StringIO()
            with self.subTest(mode=mode, stems_only=stems_only), redirect_stdout(output):
                analyze_song.execute(self.source, separation=mode, stems_only=stems_only, job_id='preview-job')
                events = [line.split(' ', 1) for line in output.getvalue().splitlines()
                          if line.startswith(('VPL_VOCALS_READY ', 'VPL_STEMS_READY ', 'VPL_CURVE_READY '))]
                self.assertEqual([key for key, _ in events], expected)
                if mode == 'mel_bs':
                    log = output.getvalue()
                    self.assertLess(log.index('VPL_VOCALS_READY '), log.index('分离和声'))
                    self.assertLess(log.index('分离和声'), log.index('VPL_STEMS_READY '))
                for key, data in events:
                    payload = json.loads(data)
                    self.assertEqual(payload['id'], 'preview-job')
                    if key == 'VPL_VOCALS_READY':
                        self.assertEqual(payload['stems'], dict(
                            name=self.source.stem, source=str(self.source), duration=0.1,
                            audio=dict(original=str(self.source), vocals=str(self.root / 'vocals.wav')),
                            algorithm=dict(separation='mel_roformer')))
                    if key == 'VPL_STEMS_READY' and mode == 'mel_bs':
                        self.assertEqual(payload['stems']['audio']['vocals'], str(self.root / 'lead.wav'))
                        self.assertEqual(payload['stems']['full_vocals'], str(self.root / 'vocals.wav'))
                    if key == 'VPL_CURVE_READY':
                        song = payload['song']
                        self.assertEqual(song['algorithm']['separation'], mode)
                        self.assertEqual(song['algorithm']['display_pitch'], 'rmvpe_tracked')
                        self.assertNotIn('stage_cache', song)


if __name__ == '__main__':
    unittest.main()
