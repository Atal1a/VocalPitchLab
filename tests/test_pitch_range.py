"""The pitch view and the edge candidates use independent ranges."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import soundfile as sf
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from vocalpitchlab.analysis import analysis_cache, presentation_results
from vocalpitchlab.analysis.pitch_models import extend_pitch_range
from vocalpitchlab.ui.app import Controller, create_engine


class PitchRangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        c = self.c = Controller(folder, bootstrap=False)
        c.song = dict(name='Song', duration=12., song_id='song')
        c.primary = 'rmvpe_tracked'
        c.series = {c.primary: (np.arange(1200) / 100, np.full(1200, 60.))}
        self.addCleanup(self.close)

    def close(self):
        self.c.shutdown()
        self.c.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_pitch_menu_fits_whole_recording_without_moving_the_playhead(self):
        c = self.c
        c.series[c.primary][1][[0, 1, -1]] = [32.7, np.nan, 82.4]
        c.notes = [dict(start=1., end=2., midi=89, note='F6')]
        c.t, c.span = 8., 5.
        engine = create_engine(c)
        window = engine.rootObjects()[0]
        window.resize(1060, 720)
        QTest.qWait(50)

        def click(name):
            item = window.findChild(QObject, name)
            self.assertTrue(item.isEnabled() and item.isVisible(), name)
            point = item.mapToScene(item.boundingRect().center()).toPoint()
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point)
            QTest.qWait(35)

        try:
            click('pitchFitButton')
            click('adaptPitchButton')
            self.assertEqual((c.low, c.high), (54, 66))
            click('pitchFitButton')
            click('fullPitchButton')
            self.assertFalse(window.findChild(QObject, 'pitchFitMenu').property('visible'))
            self.assertEqual((c.low, c.high), (30, 91))
            self.assertEqual((c.t, c.span), (8., 5.))
        finally:
            window.close()
            engine.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_seven_octaves_fit_at_both_ends_of_the_midi_scale(self):
        c = self.c
        c.setPitchCenter(24)
        c.setPitchWidth(96)
        self.assertEqual((c.low, c.high), (0, 84))
        c.pitchMove(100)
        self.assertEqual((c.low, c.high), (43, 127))
        c.remember_view()
        self.assertEqual(c.song_view(c.song)['low'], 43)
        c.pitchZoom(.5)
        self.assertEqual(c.high - c.low, 42)

    def test_no_pitch_keeps_the_view_and_notes_can_define_the_range(self):
        c = self.c
        c.series[c.primary][1][:] = np.nan
        c.fitFullPitchRange()
        self.assertEqual((c.low, c.high), (48, 72))
        c.notes = [dict(midi=24), dict(midi=95)]
        c.fitFullPitchRange()
        self.assertEqual((c.low, c.high), (22, 97))


class EdgeTrackingTests(unittest.TestCase):
    def test_wide_notes_keep_their_display_evidence(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        audio, curve, notes = folder/'voice.wav', folder/'tracked.csv', folder/'game.json'
        sf.write(audio, np.zeros((44100, 2), dtype='float32'), 44100)
        notes.write_text('{"notes": []}', encoding='utf-8')
        curve.write_text('time_seconds,midi_float,periodicity_or_probability\n' +
                         ''.join(f'{i/100},{m},0.8\n' for i, m in enumerate(np.repeat([24, 60, 95], 30))),
                         encoding='utf-8')
        song = dict(duration=1., audio=dict(vocals=str(audio), original=str(audio)),
                    game_notes=str(notes), curves=dict(rmvpe_tracked=str(curve)))
        with patch.object(analysis_cache, 'DATA_ROOT', folder):
            result = presentation_results.prepare(song)
        with np.load(result['evidence']) as evidence:
            np.testing.assert_array_equal(evidence['evidence'][[15, 45, 75]], [1., 0., 1.])
            self.assertGreater(evidence['weight'][15], .9)
            self.assertGreater(evidence['weight'][75], .9)

    def test_sustained_extremes_can_fill_missing_pitch_and_correct_subharmonics(self):
        pitch = np.repeat([np.nan, 660., 520., 235.], 20)
        score = np.repeat([0., .8, .7, .9], 20)
        hz = np.repeat([32.8, 1320., 1560., 46.4], 20)
        extend_pitch_range(pitch, score, np.ones(80), hz, np.r_[hz, 46.4], np.full(81, .75))
        np.testing.assert_allclose(pitch, np.repeat([32.8, 1320., 1560., 235.], 20))
        np.testing.assert_allclose(score[-20:], .9)

    def test_short_bass_in_a_gap_requires_an_independent_pitch_match(self):
        pitch = np.full(40, np.nan)
        raw = np.repeat([235., 55.], 20)
        hz = np.repeat([46., 55.], 20)
        extend_pitch_range(pitch, np.zeros(40), np.ones(40), raw, hz, np.ones(40))
        self.assertTrue(np.isnan(pitch[:20]).all())
        np.testing.assert_allclose(pitch[20:], 55.)

    def test_silence_weak_peaks_and_short_jumps_do_not_create_pitches(self):
        pitch = np.full(64, np.nan)
        score = np.zeros(64)
        rms = np.ones(64)
        rms[:16] = 0
        strength = np.full(64, .8)
        strength[16:32] = .2
        hz = np.repeat([40., 40., 40., 40., 56., 40., 56., 40.], 8)
        extend_pitch_range(pitch, score, rms, hz, hz, strength)
        self.assertTrue(np.isnan(pitch).all())
