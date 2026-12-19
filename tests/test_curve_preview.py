"""Published pitch curves are available while note transcription is still busy."""
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf

from vocalpitchlab.analysis import analyze_song, production_pipeline
from vocalpitchlab.runtime import paths, resource_policy


class CurvePreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / '录音.wav'
        sf.write(self.source, np.zeros((4410, 2)), 44100)
        self.enterContext(patch.object(paths, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(analyze_song, 'DATA_ROOT', self.root))
        self.enterContext(patch.dict(sys.modules, torch=SimpleNamespace(__version__='test', get_num_threads=lambda: 4)))
        self.enterContext(patch.multiple(resource_policy, hardware=lambda **kwargs: None, device=lambda: 'cpu',
                                         clear=lambda: None, overlap_game=lambda device, duration: self.parallel))
        self.enterContext(patch('vocalpitchlab.analysis.presentation_results.prepare', return_value={'notes': 'notes.json'}))
        self.enterContext(patch.object(production_pipeline, 'stage', self.cached))
        self.parallel = False
        self.preview = Event()

    def cached(self, name, signature, build, **kwargs):
        if name == 'game':
            if self.parallel and not self.preview.wait(2):
                raise TimeoutError('The preview was blocked on GAME')
            return {'notes': self.root / 'game.json'}, {'hit': True}
        if name in ('crepe-full', 'rmvpe'):
            keys = ['curve'] if name == 'crepe-full' else ['raw', 'tracked']
            curves = {key: self.root / (key + '.csv') for key in keys}
            for path in curves.values():
                path.write_text('time_seconds,midi_float,periodicity_or_probability\n0,60,1\n')
            return curves, {'content': {'edges': 'edge-peaks'}, 'hit': True}
        if name in ('vocals', 'lead'):
            output = self.root / (name + '.wav')
            output.write_bytes(self.source.read_bytes())
            return {'audio': output}, {'content': {'audio': name}, 'hit': True}
        return {'audio': self.source}, {'content': {'audio': name}, 'hit': True}

    def test_cached_batch_uses_verified_audio_without_loading_or_collecting_models(self):
        with patch.object(resource_policy, 'clear') as clear, patch.object(sf, 'read') as read, \
                patch('vocalpitchlab.analysis.presentation_results.prepare', return_value={'notes': 'notes.json'}) as prepare:
            production_pipeline.analyze(self.source, 'mel_bs')
        clear.assert_not_called()
        read.assert_not_called()
        self.assertEqual(prepare.call_args.kwargs['audio_digests'], ('lead', 'decode'))

    def test_parallel_notes_and_pitch_share_one_downmix(self):
        from importlib import import_module
        audio_io = import_module('vocalpitchlab.audio.audio_io')
        self.parallel = True
        stereo = np.arange(8820, dtype=np.float32).reshape(4410, 2) / 10000
        sf.write(self.source, stereo, 44100, subtype='FLOAT')
        signals = []

        def stages(name, signature, build, **kwargs):
            if name in ('game', 'crepe-full'):
                return build(self.root), {'hit': False, 'content': {'edges': 'edge-peaks'}}
            return self.cached(name, signature, build, **kwargs)

        def signal(audio, sr, **kwargs):
            self.assertEqual(sr, 44100)
            signals.append(audio)
            return []

        with patch.object(production_pipeline, 'stage', stages), patch.object(sf, 'read', wraps=sf.read) as read, \
                patch.object(audio_io, 'pitch_samples', side_effect=signal), patch.object(audio_io, 'track'), \
                patch.object(audio_io, 'write_track'), patch('vocalpitchlab.analysis.game_notes.GameNotes') as model:
            model.return_value.transcribe.side_effect = signal
            result = production_pipeline.analyze(self.source, 'original')
        self.assertNotIn('game_error', result['stage_cache'])
        read.assert_called_once()
        self.assertEqual(len(signals), 2)
        self.assertIs(signals[0], signals[1])
        np.testing.assert_array_equal(signals[0], stereo.mean(axis=1))

    def test_failed_note_model_is_released_before_the_next_job(self):
        import gc
        import weakref
        self.parallel = True
        refs = []

        def stages(name, signature, build, **kwargs):
            if name == 'game':
                samples = np.ones(10)
                refs.append(weakref.ref(samples))
                raise RuntimeError('note inference failed')
            return self.cached(name, signature, build, **kwargs)

        with patch.object(production_pipeline, 'stage', stages), patch.object(resource_policy, 'clear', gc.collect):
            result = production_pipeline.analyze(self.source)
        self.assertIn('note inference failed', result['stage_cache']['game_error'])
        self.assertIsNone(refs[0]())

    def test_parallel_game_can_finish_after_the_curve_callback(self):
        self.parallel = True
        previews = []

        def ready(song):
            self.assertTrue(Path(song['curves']['rmvpe_tracked']).is_file())
            previews.append(song)
            self.preview.set()

        result = production_pipeline.analyze(self.source, curve_ready=ready)
        self.assertNotIn('game_error', result['stage_cache'])
        self.assertIn('note_events', result['algorithm'])
        preview, = previews
        self.assertNotIn('note_events', preview['algorithm'])
        self.assertEqual(preview['curves'], result['curves'])
        self.assertEqual(set(preview), {'name', 'source', 'duration', 'audio', 'algorithm', 'curves'})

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
