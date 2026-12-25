"""Lazy per-track GAME extraction updates only the selected track and reuses caches."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from vocalpitchlab.analysis import analysis_cache, beat_grid, game_notes, track_notes


class TrackNotesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(analysis_cache, 'DATA_ROOT', self.root))
        self.enterContext(patch.object(beat_grid, 'detect', lambda path, duration: None))
        self.original = self.root / 'original.wav'
        self.melody = self.root / 'melody.wav'
        self.harmony = self.root / 'harmony.wav'
        for path in (self.original, self.melody, self.harmony):
            sf.write(path, np.full((22050, 2), .2, dtype='float32'), 44100)
        self.curve = self.root / 'curve.csv'
        rows = ['time_seconds,midi_float,rmvpe_max_salience']
        for index in range(50):
            rows.append(f'{index*.01:.2f},60,1')
        self.curve.write_text('\n'.join(rows) + '\n', encoding='utf-8')
        curves = dict(crepe_full=str(self.curve), rmvpe_vocals=str(self.curve), rmvpe_tracked=str(self.curve))
        self.song = dict(
            song_id='song', name='take', duration=.5, source=str(self.original),
            stage_cache=dict(decode=dict(content=dict(audio='original-digest'))),
            audio=dict(original=str(self.original), vocals=str(self.melody)),
            tracks=dict(
                melody=dict(id='melody', audio=str(self.melody), audio_sha256='melody-digest', curves=curves,
                            stage_cache={}, notes=None, presentation=None, status='curves', error=None),
                harmony=dict(id='harmony', audio=str(self.harmony), audio_sha256='harmony-digest', curves=curves,
                             stage_cache={}, notes=None, presentation=None, status='curves', error=None),
                instrumental=dict(id='instrumental', audio=str(self.original), audio_sha256='instrumental-digest',
                                  curves=curves, stage_cache={}, notes=None, presentation=None,
                                  status='curves', error=None),
            ),
        )
        self.transcriptions = []

        class FakeGame:
            def transcribe(self, audio, sr, **kwargs):
                self.__class__.calls += 1
                note = dict(start=0., end=.4, duration=.4, midi=60, note='C4', center_hz=261.626,
                            cents=0., status='GAME', note_id=1)
                return [dict(note)]

        FakeGame.calls = 0
        self.fake_game = FakeGame
        self.enterContext(patch.object(game_notes, 'GameNotes', FakeGame))

    def test_extracts_only_target_track_and_reuses_cache(self):
        patch_value = track_notes.extract_notes(self.song, 'harmony')
        self.assertEqual(patch_value['track_id'], 'harmony')
        self.assertEqual(patch_value['status'], 'notes')
        self.assertEqual(patch_value['audio_sha256'], 'harmony-digest')
        self.assertTrue(Path(patch_value['notes']).is_file())
        self.assertTrue(Path(patch_value['presentation']['beats']['beats']).is_file())
        self.assertEqual(self.fake_game.calls, 1)
        from vocalpitchlab.analysis.presentation_results import load
        notes, evidence, loudness = load(patch_value['presentation'])
        self.assertEqual(len(notes), 1)
        self.assertTrue(len(evidence[0]) >= 0 and len(loudness[0]) >= 0)
        self.assertIsNone(self.song['tracks']['harmony']['notes'])
        self.assertIsNone(self.song['tracks']['melody']['notes'])

        second = track_notes.extract_notes(self.song, 'harmony')
        self.assertTrue(second['game']['hit'])
        self.assertEqual(self.fake_game.calls, 1)

    def test_unknown_track_or_missing_curves_fails(self):
        with self.assertRaises(ValueError):
            track_notes.extract_notes(self.song, 'missing')
        self.song['tracks']['harmony']['curves'] = {}
        with self.assertRaises(ValueError):
            track_notes.extract_notes(self.song, 'harmony')

    def test_cli_writes_failure_payload(self):
        input_file = self.root / 'input.json'
        result_file = self.root / 'result.json'
        input_file.write_text(json.dumps(self.song), encoding='utf-8')
        code = track_notes.main(['--song-file', str(input_file), '--track', 'missing', '--result-file', str(result_file)])
        self.assertEqual(code, 1)
        payload = json.loads(result_file.read_text(encoding='utf-8'))
        self.assertTrue(payload['failed'])
        self.assertEqual(payload['track_id'], 'missing')


if __name__ == '__main__':
    unittest.main()
