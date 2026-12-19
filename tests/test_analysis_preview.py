"""Mode changes and in-memory previews must not change the active library entry."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import soundfile as sf
from PySide6.QtCore import QObject, QEvent, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest

from vocalpitchlab.ui.app import Controller, create_engine


class AnalysisPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.c = Controller(self.root, bootstrap=False)
        self.c.toggleMute()
        self.engine = create_engine(self.c)
        self.window = self.engine.rootObjects()[0]
        self.window.resize(1060, 720)
        QTest.qWait(20)
        self.addCleanup(self.close)

    def close(self):
        self.c.active = self.c.process = None
        self.c.shutdown()
        self.window.close()
        self.engine.deleteLater()
        self.c.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def click(self, name):
        item = self.window.findChild(QObject, name)
        self.assertTrue(item.isVisible() and item.isEnabled(), name)
        center = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(self.window, Qt.MouseButton.LeftButton, pos=center)
        QTest.qWait(30)

    def test_menu_and_settings_control_new_jobs_only(self):
        c = self.c
        self.assertEqual(c.default_separation, 'mel_bs')
        with patch.object(c, 'start_next'):
            for mode in ['original', 'mel_roformer', 'mel_bs']:
                self.click('modeButton')
                self.click('mode-' + mode)
                self.assertEqual(c.default_separation, mode)
                self.assertEqual(c.state['canImportStems'], mode != 'original')
                source = self.root / (mode + '.mp3')
                source.touch()
                c.enqueue(str(source))
            c.setting('vocalSeparation', False)
            self.assertEqual(c.state['defaultSeparation'], 'bs_only')
            self.click('modeButton')
            self.assertTrue(self.window.findChild(QObject, 'mode-custom').property('highlighted'))
            self.click('mode-original')
        saved = json.loads(c.path.read_text(encoding='utf-8'))
        self.assertEqual([j['separation'] for j in saved['jobs']], ['original', 'mel_roformer', 'mel_bs'])
        self.assertFalse(saved['settings']['vocalSeparation'])
        self.assertEqual(saved['settings']['separationModel'], 'mel_roformer')

    def fixtures(self):
        original, full, lead = [self.root / (n+'.wav') for n in ('original', 'full', 'lead')]
        for path in (original, full, lead):
            sf.write(path, np.zeros((44100, 2), dtype='float32'), 44100)
        curve = self.root / 'curve.csv'
        curve.write_text('time_seconds,midi_float,periodicity_or_probability\n0,60,1\n0.01,61,1\n')
        common = dict(name='clip', duration=1., source=str(original))
        early = dict(common, audio=dict(original=str(original), vocals=str(full)), algorithm=dict(separation='mel_roformer'))
        stems = dict(common, audio=dict(original=str(original), vocals=str(lead)), full_vocals=str(full),
                     algorithm=dict(separation='mel_bs'))
        preview = dict(common, audio=stems['audio'], algorithm=stems['algorithm'], curves=dict(rmvpe_tracked=str(curve)))
        job = dict(id='job', state='running', source=str(original), separation='mel_bs', progress=35, message='分离和声')
        self.c.data['jobs'] = [job]
        self.c.active = self.c.display_job = job
        self.c.process = Mock()
        self.c.log_file = self.root / 'worker.log'
        return early, stems, preview

    def deliver(self, kind, song, key='job'):
        event = dict(id=key)
        event['song' if kind == 'CURVE' else 'stems'] = song
        self.c.process.readAllStandardOutput.return_value = ('VPL_' + kind + '_READY ' + json.dumps(event) + '\n').encode()
        self.c.read_progress()
        QTest.qWait(30)

    def test_preview_keeps_full_vocals_and_publishes_only_finished_song(self):
        early, stems, curve = self.fixtures()
        c = self.c
        self.deliver('VOCALS', early, 'stale')
        self.assertFalse(c.state['canPreview'])
        self.deliver('VOCALS', early)
        self.assertEqual(c.jobStemExportOptions('job'), ['vocals', 'instrumental'])
        self.click('previewButton')
        view = c.preview
        self.assertIsNotNone(view)
        self.assertFalse(view.state['hasCurve'])
        self.deliver('STEMS', stems)
        self.assertEqual(view.source, 'full')
        self.assertTrue(c.prepareJobStemExport('job', 'vocals').isLocalFile())
        c.discardStemExport()
        self.assertEqual(c.jobStemExportOptions('job'), ['lead-vocals', 'instrumental', 'backing-vocals'])
        self.click('preview-vocals')
        self.assertEqual(view.vocal_player.source(), QUrl.fromLocalFile(stems['audio']['vocals']))
        self.click('preview-original')
        self.assertEqual(view.source, 'original')
        self.deliver('CURVE', curve, 'stale')
        self.assertFalse(view.state['hasCurve'])
        self.deliver('CURVE', curve)
        self.assertTrue(view.state['hasCurve'])
        self.assertEqual(view.source, 'original')
        self.assertEqual(view.notes, [])
        self.assertEqual(c.data['songs'], [])
        self.assertEqual(json.loads(c.path.read_text(encoding='utf-8'))['songs'], [])
        self.assertNotIn('curves', c.active)
        self.assertTrue(self.window.findChild(QObject, 'previewCurve').isVisible())
        notes = self.root / 'notes.json'
        notes.write_text('{"notes":[{"start":0,"end":0.5,"duration":0.5,"midi":60,"note":"C4"}]}')
        self.c.result_file = self.root / 'result.json'
        self.c.result_file.write_text(json.dumps(dict(song=dict(stems, curves=curve['curves'], main_notes=str(notes)))))
        with patch.object(c, 'queue_presentation'), patch.object(c, 'load_audio'):
            c.finished(0, job_done=True)
        self.assertEqual(len(c.data['songs']), 1)
        self.assertEqual(view.notes, c.notes)
        self.assertEqual(len(view.notes), 1)
        self.click('previewClose')
        self.assertIsNone(c.preview)
        self.assertIsNone(c.ready_curve)
        self.assertFalse(c.state['canPreview'])

    def test_preview_timer_follows_window_and_callbacks_stop_on_close(self):
        early, _, _ = self.fixtures()
        self.deliver('VOCALS', early)
        c = self.c
        self.assertTrue(c.openPreview('job'))
        view = c.preview
        with patch.object(view, 'state_playing', return_value=True):
            c.setPresentationVisible(False)
            self.assertFalse(view.timer.isActive())
            c.setPresentationVisible(True)
            self.assertTrue(view.timer.isActive())
        with patch('sys.excepthook') as error:
            view.buffer_seek = 0
            view.media(QMediaPlayer.MediaStatus.BufferedMedia)
            view.piano_highlight(60)
            c.closePreview()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QTest.qWait(950)
            error.assert_not_called()

    def test_cancel_clears_preview_and_does_not_publish_song(self):
        early, _, _ = self.fixtures()
        self.deliver('VOCALS', early)
        self.click('previewButton')
        c = self.c
        c.active['state'] = 'cancelled'
        c.finished(1, job_done=True)
        self.assertIsNone(c.preview)
        self.assertFalse(self.window.findChild(QObject, 'previewPopup').property('visible'))
        self.assertIsNone(c.early_vocals)
        self.assertEqual(c.data['songs'], [])
        self.assertFalse(c.state['canPreview'])
