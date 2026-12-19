"""Regression tests for library recovery, queue delivery and cache ownership."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
from PySide6.QtCore import QObject, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
import soundfile as sf

from vocalpitchlab.analysis import analysis_cache
from vocalpitchlab.analysis.cache_storage import clean_cache, scan_cache
from vocalpitchlab.analysis.production_pipeline import prepare_stems
from vocalpitchlab.analysis.recording import QueuedFileChanged, source_signature
from vocalpitchlab.ui.app import Controller, create_engine, playable_audio


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.library = self.root / 'library'
        self.library.mkdir()

    def controller(self):
        controller = Controller(self.library, bootstrap=False)
        self.addCleanup(controller.shutdown)
        return controller

    def test_restore_backup_preserves_corrupt_index_and_ignores_invalid_view(self):
        index = self.library / 'index.json'
        index.write_bytes(b'{"songs":')
        backup = self.library / 'index.backup.json'
        backup.write_text(json.dumps(dict(songs=[], settings=dict(volume=.23))), encoding='utf-8-sig')
        c = self.controller()
        self.assertEqual(c.settings['volume'], .23)
        self.assertEqual(next(self.library.glob('index.damaged-*.json')).read_bytes(), b'{"songs":')
        self.assertEqual(json.loads(index.read_text(encoding='utf-8'))['settings']['volume'], .23)
        for key, value in enumerate(['{', 'null', '{"span":"oops","position":1.5}', '{"low":NaN}']):
            song = dict(song_id=str(key))
            c.view_path(str(key)).write_text(value, encoding='utf-8')
            self.assertEqual(c.song_view(song), {'position': 1.5} if key == 2 else {})

    def test_no_backup_preserves_original_before_creating_new_index(self):
        (self.library / 'index.json').write_bytes(b'broken')
        c = self.controller()
        self.assertFalse(c.data['songs'])
        self.assertEqual(next(self.library.glob('index.damaged-*.json')).read_bytes(), b'broken')

    def test_save_failure_pauses_dispatch_and_manual_retry_restores_queue(self):
        c = self.controller()
        engine = create_engine(c)
        window = engine.rootObjects()[0]
        window.resize(1060, 720)
        try:
            warning = window.findChild(QObject, 'saveWarning')
            c.data['jobs'] = [dict(id='pending', state='queued', source='a.wav', separation='original')]
            with patch('vocalpitchlab.ui.app.write_json', side_effect=PermissionError()):
                c.save()
                c.start_next()
                self.assertIsNone(c.active)
                self.assertTrue(c.save_retry.isActive())
                self.assertTrue(warning.isVisible())
            with patch.object(c, 'start_next') as start:
                window.findChild(QObject, 'retrySaveButton').click()
                self.app.processEvents()
                start.assert_called_once()
            self.assertFalse(warning.isVisible())
            self.assertFalse(c.save_retry.isActive())
            self.assertEqual(json.loads(c.path.read_text(encoding='utf-8'))['jobs'][0]['id'], 'pending')
        finally:
            window.close()

    def test_failed_log_append_does_not_consume_completion(self):
        c = self.controller()
        c.process = Mock()
        c.process.readAllStandardOutput.return_value = b'VPL_JOB_DONE {"id":"ok","code":0}\n'
        c.log_file = self.root / 'job.log'
        c.active = dict(id='ok')
        try:
            with patch.object(c, 'finished') as finished, patch.object(Path, 'open', side_effect=OSError(28, 'full')):
                c.read_progress()
                finished.assert_called_once_with(0, job_done=True, error_message=None, reusable=False)
        finally:
            c.process = c.active = None

    def test_export_rejects_retryable_sources(self):
        c = self.controller()
        original, destination = self.root / 'mix.wav', self.root / 'input.wav'
        sf.write(original, np.zeros(2048), 44100)
        destination.write_bytes(b'original')
        for state in ('cancelled', 'interrupted', 'failed'):
            c.data['jobs'] = [dict(id='retry', state=state, source=str(destination))]
            c.stem_export_request = ({}, (original,), {})
            c.exportStem(QUrl.fromLocalFile(str(destination)))
            self.assertTrue(c.stem_export.wait(3000))
            self.app.processEvents()
            self.assertEqual(destination.read_bytes(), b'original')
            self.assertIn('保留原音频', c.message)

    def test_analysis_started_after_preview_blocks_deletion_until_publication(self):
        self.controller()
        (self.root / 'work').mkdir()

        def decode(folder):
            wav = folder / 'original.wav'
            wav.write_bytes(b'audio')
            return dict(audio=wav)

        with patch.object(analysis_cache, 'DATA_ROOT', self.root):
            files, _ = analysis_cache.stage('decode', dict(source='test', version='v1'), decode)
        plan = scan_cache(self.root, [])
        self.assertGreater(plan.available, 0)
        with analysis_cache.using_cache(self.root):
            with analysis_cache.using_cache(self.root):
                self.assertEqual(clean_cache(self.root, [], plan), 0)
            self.assertEqual(clean_cache(self.root, [], plan), 0)
            self.assertTrue(files['audio'].exists())
        self.assertEqual(clean_cache(self.root, [], plan), plan.available)

    def test_reimport_checks_cache_contents_even_with_matching_wav_headers(self):
        c = self.controller()
        source, audio = self.root / 'take.wav', self.root / 'decoded.wav'
        source.write_bytes(b'take')
        sf.write(audio, np.zeros(44100), 44100)
        song = dict(song_id='take', name='take', duration=1., source=str(source),
                    source_sha256=analysis_cache.digest_file(source), algorithm=dict(separation='original'),
                    stage_cache=dict(decode=dict(content=dict(audio=analysis_cache.digest_file(audio)))),
                    audio=dict(original=str(audio), vocals=str(audio)))
        c.data['songs'].append(song)
        sf.write(audio, np.ones(44100), 44100)
        self.assertTrue(playable_audio(song))
        with patch.object(c, 'start_next'), patch('vocalpitchlab.ui.app.load_song_result') as load:
            c.enqueueBatch([str(source)])
            self.assertTrue(c.import_hashes.wait(3000))
            self.app.processEvents()
            load.assert_not_called()
            self.assertEqual(c.queued_job()['target_id'], 'take')
        sf.write(audio, np.zeros(4410), 44100)
        self.assertFalse(playable_audio(song))
        audio.write_bytes(b'RIFF')
        self.assertFalse(playable_audio(song))

    def test_changed_queue_input_rejected_before_decoding(self):
        source = self.root / 'take.wav'
        source.write_bytes(b'take')
        signature = source_signature(source)
        source.write_bytes(b'another take')
        timeline = Mock()
        timeline.span.return_value = nullcontext()
        with self.assertRaises(QueuedFileChanged):
            prepare_stems(source, 'original', Mock(), None, 'cpu', {}, Mock(), {}, timeline,
                          expected_signature=signature)

    def test_stems_can_follow_quick_import_without_duplicate_jobs(self):
        c = self.controller()
        source = self.root / 'take.wav'
        source.touch()
        with patch.object(c, 'start_next'):
            c.setAnalysisMode('original')
            c.enqueueBatch([str(source)])
            c.setAnalysisMode('mel_bs')
            c.enqueueBatch([str(source)], True)
            c.enqueueBatch([str(source)], True)
        self.assertEqual([(j['separation'], j.get('stems_only', False)) for j in c.data['jobs']],
                         [('original', False), ('mel_bs', True)])
