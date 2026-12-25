"""Multi-track separation/pitch pipeline defaults to curves only and reuses stages."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from vocalpitchlab.analysis import analysis_cache, beat_grid, pitch_models, production_pipeline
from vocalpitchlab.audio import audio_io, rmvpe_adapter
from vocalpitchlab.runtime import resource_policy


class MultiTrackPipelineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'mix.wav'
        sf.write(self.source, np.zeros((22050, 2), dtype='float32'), 44100)
        self.enterContext(patch.object(analysis_cache, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(resource_policy, 'hardware', lambda **kwargs: None))
        self.enterContext(patch.object(resource_policy, 'device', lambda: 'cpu'))
        self.enterContext(patch.object(resource_policy, 'limit_analysis_threads', lambda: None))
        self.enterContext(patch.object(resource_policy, 'clear', lambda: None))
        self.enterContext(patch.object(production_pipeline, 'prepare_stems', self.prepare))
        self.enterContext(patch.object(audio_io, 'pitch_samples', lambda audio, sr: np.zeros(10)))
        self.enterContext(patch.object(audio_io, 'track', self.fake_track))
        self.enterContext(patch.object(audio_io, 'write_track', self.fake_write))
        self.enterContext(patch.object(pitch_models, 'continuous_pitch', lambda salience, rms, raw: (np.zeros(10), np.ones(10))))
        self.enterContext(patch.object(pitch_models, 'extend_pitch_range', lambda *args, **kwargs: None))
        self.enterContext(patch.object(rmvpe_adapter, 'PitchEstimator', self.FakeEstimator))
        self.enterContext(patch.object(beat_grid, 'detect', lambda path, duration: None))

    class FakeEstimator:
        def __init__(self, device):
            pass

        def track(self, *args, **kwargs):
            return ([np.zeros(10), np.zeros(10), np.zeros(10), np.zeros(10), np.zeros(10)],
                    np.zeros((10, 360)), np.ones(10))

    @staticmethod
    def fake_track(audio, sr, method, device, progress=None, edge_file=None):
        if edge_file is not None:
            np.savez(edge_file, hz=np.zeros(2), strength=np.zeros(2))
        return np.zeros(10)

    @staticmethod
    def fake_write(path, data):
        Path(path).write_text('curve', encoding='utf-8')

    def prepare(self, source, separation, progress, recording, device, resource, cached, metrics, timeline, **kwargs):
        original = self.root / 'original.wav'
        full = self.root / 'full.wav'
        lead = self.root / 'lead.wav'
        sf.write(original, np.full((22050, 2), .5, dtype='float32'), 44100)
        sf.write(full, np.full((22050, 2), .3, dtype='float32'), 44100)
        sf.write(lead, np.full((22050, 2), .1, dtype='float32'), 44100)
        metrics['decode'] = {'content': {'audio': 'orig-key'}}
        metrics['vocals'] = {'content': {'audio': 'full-key'}}
        metrics['lead'] = {'content': {'audio': 'lead-key'}}
        song = dict(name='take', duration=sf.info(original).duration, source=str(source), source_sha256='src',
                    source_signature=[1, 1], audio=dict(original=str(original), vocals=str(lead)),
                    stage_cache=metrics, algorithm=dict(pipeline='lead-default-v2', separation=separation,
                                                       harmony_separation=separation in ('mel_bs', 'bs_only')))
        if separation == 'mel_bs':
            song['full_vocals'] = str(full)
        return song, 'lead-key'

    def test_mel_bs_creates_three_tracks_and_skips_note_extraction(self):
        song = production_pipeline.analyze(self.source, 'mel_bs')
        self.assertEqual(song['result_format'], 3)
        self.assertEqual(set(song['tracks']), {'melody', 'harmony', 'instrumental'})
        self.assertNotIn('game', song['stage_cache'])
        self.assertNotIn('presentation', song)
        self.assertNotIn('main_notes', song)
        self.assertEqual(song['curves'], song['tracks']['melody']['curves'])
        self.assertIn('beats', song)
        self.assertTrue(Path(song['beats']['beats']).is_file())
        for track in song['tracks'].values():
            self.assertEqual(set(track['stage_cache']), {'crepe-full', 'rmvpe'})
            for path in track['curves'].values():
                self.assertTrue(Path(path).is_file())
        harmony = sf.read(song['tracks']['harmony']['audio'], dtype='float32')[0]
        instrumental = sf.read(song['tracks']['instrumental']['audio'], dtype='float32')[0]
        self.assertTrue(np.allclose(harmony, .2, atol=1e-3))
        self.assertTrue(np.allclose(instrumental, .2, atol=1e-3))

        second = production_pipeline.analyze(self.source, 'mel_bs')
        self.assertTrue(second['stage_cache']['harmony']['hit'])
        self.assertTrue(second['stage_cache']['instrumental']['hit'])
        self.assertTrue(second['stage_cache']['beats']['hit'])
        for track in second['tracks'].values():
            self.assertTrue(track['stage_cache']['crepe-full']['hit'])
            self.assertTrue(track['stage_cache']['rmvpe']['hit'])

    def test_other_modes_map_available_tracks(self):
        for mode, expected in [('mel_roformer', {'melody', 'instrumental'}),
                               ('bs_only', {'melody', 'instrumental'}),
                               ('original', {'melody'})]:
            with self.subTest(mode=mode):
                song = production_pipeline.analyze(self.source, mode)
                self.assertEqual(set(song['tracks']), expected)
                self.assertNotIn('game', song['stage_cache'])

    def test_stems_only_skips_track_analysis(self):
        song = production_pipeline.analyze(self.source, 'mel_bs', stems_only=True)
        self.assertNotIn('tracks', song)
        self.assertNotIn('harmony', song['stage_cache'])


if __name__ == '__main__':
    unittest.main()
