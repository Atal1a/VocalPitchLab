"""Exercise multi-file import and the progress card's queue handoff."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication
from PySide6.QtTest import QTest
import numpy as np
import soundfile as sf

from vocalpitchlab.ui.app import Controller, create_engine


class AnalysisQueueUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_reorder_and_batch_cancel_only_still_waiting_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(folder, bootstrap=False)
            jobs = [dict(id=key, source=key + '.wav', state=state, separation='original')
                    for key, state in [('now','running'), ('a','queued'), ('old','failed'),
                                       ('b','queued'), ('export','stems_ready'), ('c','queued')]]
            c.data['jobs'] = jobs
            c.active = c.display_job = jobs[0]
            try:
                with patch.object(c, 'stop_worker') as stop, patch.object(c, 'save', wraps=c.save) as save:
                    c.moveQueued('now', 1)
                    c.moveQueued('a', -1)
                    c.moveQueued('c', 1)
                    save.assert_not_called()
                    c.moveQueued('b', -1)
                    self.assertEqual([j['id'] for j in jobs], ['now', 'b', 'old', 'a', 'export', 'c'])
                    self.assertIs(c.queued_job(), jobs[1])
                    self.assertIs(c.presented_job(), jobs[0])
                    # The first selected item has started since selection.
                    jobs[0]['state'] = 'complete'
                    c.active = c.display_job = jobs[1]
                    c.active['state'] = 'running'
                    save.reset_mock()
                    c.cancelQueuedJobs(['old', 'a', 'b', 'c', 'a', 'export'])
                    save.assert_called_once()
                    stop.assert_not_called()
                saved = json.loads(c.path.read_text(encoding='utf8'))['jobs']
                self.assertEqual([j['state'] for j in saved],
                                 ['complete', 'running', 'failed', 'cancelled', 'stems_ready', 'cancelled'])
                self.assertIs(c.active, jobs[1])
                self.assertIsNone(c.queued_job())
            finally:
                c.shutdown()

    def test_retry_by_id_preserves_job_inputs_and_drops_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(folder, bootstrap=False)
            source = Path(folder) / 'sample.m4v'
            source.touch()
            running = dict(id='active', source='playing.mp3', state='running')
            repair = dict(id='repair', source='offline.wav', target_id='song', recording={'original':'decoded.wav'},
                          separation='mel_roformer', state='interrupted')
            export = dict(id='export', source=str(source), state='failed', stems_only=True, separation='mel_bs',
                          progress=91, stems={'stale':True}, hardware={'device':'cpu'}, computeStatus='CPU')
            c.data['songs'] = [dict(song_id='song', name='original', duration=8)]
            c.data['jobs'] = [running, repair, export]
            c.active = c.display_job = running
            try:
                c.retryJobs(['export', 'repair', 'active', 'export'])
                c.retryJobs(['export'])
                self.assertIs(c.presented_job(), running)
                self.assertEqual([j['state'] for j in c.jobs], ['running', 'queued', 'queued'])
                restored, retry = c.data['jobs'][-2:]
                self.assertEqual(restored['target_id'], 'song')
                self.assertEqual(restored['recording'], repair['recording'])
                self.assertEqual(restored['separation'], 'mel_roformer')
                self.assertNotEqual(retry['id'], 'export')
                self.assertTrue(retry['stems_only'])
                self.assertEqual(retry['separation'], 'mel_bs')
                self.assertEqual(retry['progress'], 0)
                self.assertTrue({'stems', 'hardware', 'computeStatus'}.isdisjoint(retry))
                running['state'] = 'cancelled'
                self.assertFalse(c.state['canRetry'])
                c.retry()
                self.assertEqual(len(c.data['jobs']), 5)
            finally:
                c.shutdown()

    def test_retry_skips_missing_sources_and_duplicate_pending_work(self):
        from vocalpitchlab.analysis.recording import source_signature
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'take.wav'
            source.write_bytes(b'replacement')
            c = Controller(folder, bootstrap=False)
            pending = dict(id='next', source=str(source), state='queued', signature=source_signature(source))
            failed = dict(id='old', source=str(source), state='failed', signature=[1, 2])
            missing = dict(id='gone', source=str(Path(folder)/'gone.wav'), state='cancelled')
            c.data['jobs'] = [pending, failed, missing]
            try:
                with patch.object(c, 'start_next') as start:
                    c.retryJobs(['old','gone'])
                    start.assert_not_called()
                    self.assertEqual(failed['state'], 'failed')
                    self.assertEqual(missing['state'], 'cancelled')
                    c.cancelQueued('next')
                    c.viewJob('old')
                    c.retry()
                    start.assert_called_once()
                self.assertEqual(c.queued_job()['signature'], source_signature(source))
                self.assertEqual(failed['state'], 'retried')
            finally:
                c.shutdown()

    def test_retry_tracks_while_quick_analysis_is_queued(self):
        from vocalpitchlab.analysis.recording import source_signature
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'take.wav'
            source.touch()
            c = Controller(folder, bootstrap=False)
            quick = dict(id='quick', source=str(source), separation='original',
                         state='queued', signature=source_signature(source))
            export = dict(quick, id='export', state='failed', separation='mel_bs', stems_only=True)
            duplicate = dict(export, id='duplicate')
            c.data['jobs'] = [quick, export, duplicate]
            try:
                with patch.object(c, 'start_next'):
                    c.retryJobs(['export', 'duplicate'])
                self.assertEqual([row['state'] for row in c.data['jobs']], ['queued', 'retried', 'failed', 'queued'])
                self.assertTrue(c.data['jobs'][-1]['stems_only'])
                self.assertEqual(c.data['jobs'][-1]['separation'], 'mel_bs')
            finally:
                c.shutdown()

    def test_queue_panel_keeps_selection_by_id_and_retries_only_failures(self):
        with tempfile.TemporaryDirectory() as folder:
            c = Controller(folder, bootstrap=False)
            jobs = c.data['jobs']
            for key, state in [('now', 'running'), ('a', 'queued'), ('b', 'queued'), ('c', 'queued'),
                               ('d', 'failed'), ('e', 'failed')]:
                path = Path(folder) / (key + '.wav')
                path.touch()
                jobs.append(dict(id=key, source=str(path), state=state, separation='mel_bs'))
            c.active = c.display_job = jobs[0]
            engine = create_engine(c)
            window = engine.rootObjects()[0]
            window.resize(1060, 720)

            def click(name):
                items = [window.contentItem()]
                while items:
                    item = items.pop()
                    if item.objectName() == name and item.isVisible():
                        self.assertTrue(item.isEnabled(), name)
                        point = item.mapToScene(item.boundingRect().center()).toPoint()
                        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=point)
                        QTest.qWait(30)
                        return
                    items.extend(item.childItems())
                self.fail(name)

            try:
                QTest.qWait(50)
                click('queueManagerButton')
                click('selectAllQueued')
                click('selectJob_b')
                click('moveUp_c')
                self.assertEqual([j['id'] for j in jobs[:4]], ['now', 'a', 'c', 'b'])
                jobs[0]['state'] = 'complete'
                c.active = c.display_job = jobs[1]
                c.active.update(state='running')
                c.localizedContentChanged.emit()
                c.changed.emit()
                QTest.qWait(40)
                self.assertEqual(window.findChild(QObject, 'cancelSelectedJobs').property('text'), '取消排队 (1)')
                click('cancelSelectedJobs')
                self.assertEqual([j['state'] for j in jobs[1:4]], ['running', 'cancelled', 'queued'])
                click('retryFailedJobs')
                self.assertEqual([Path(j['source']).stem for j in jobs if j['state'] == 'queued'], ['b', 'd', 'e'])
                self.assertEqual(jobs[2]['state'], 'cancelled')
                self.assertIs(c.active, jobs[1])
                click('retryJob_c')
                self.assertEqual(Path(jobs[-1]['source']).stem, 'c')
                self.assertEqual(jobs[-1]['state'], 'queued')
                click('closeQueue')
                self.assertFalse(window.findChild(QObject, 'queuePanel').property('visible'))
            finally:
                c.shutdown()
                window.close()
                engine.deleteLater()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_repeated_unsupported_file_drop_shows_the_toast_again(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'unsupported.txt'
            source.touch()
            controller = Controller(folder, bootstrap=False)
            engine = create_engine(controller)
            window = engine.rootObjects()[0]
            timer = window.findChild(QObject, 'toastTimer')
            timer.setProperty('interval', 100)
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(source))])
            flags = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

            def drop_file():
                self.app.sendEvent(window, QDragEnterEvent(QPoint(500, 300), *flags))
                self.app.sendEvent(window, QDropEvent(QPointF(500, 300), *flags))

            try:
                for _ in range(2):
                    drop_file()
                    self.assertEqual(controller.state['message'], '请选择支持的音频或视频文件。')
                    self.assertTrue(timer.property('running'))
                    self.assertEqual(controller.data['jobs'], [])
                    QTest.qWait(200)
                    self.assertFalse(timer.property('running'))
                    controller.changed.emit()
                    self.assertFalse(timer.property('running'))
            finally:
                controller.shutdown()
                window.close()
                engine.deleteLater()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_batch_card_keeps_showing_the_next_song(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            sources = [root / name for name in ('第一首.wav', '第二首.wav', '第三首.wav')]
            for source in sources:
                source.touch()
            controller = Controller(root, bootstrap=False)
            engine = create_engine(controller)
            window = engine.rootObjects()[0]
            card = window.findChild(QObject, 'analysisCard')
            title = window.findChild(QObject, 'analysisJobName')
            status = window.findChild(QObject, 'analysisJobStatus')
            progress = window.findChild(QObject, 'analysisProgressFill')
            try:
                with patch.object(controller, 'start_next'), patch.object(controller, 'selectSong'):
                    mime = QMimeData()
                    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in sources])
                    flags = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
                    self.app.sendEvent(window, QDragEnterEvent(QPoint(500, 300), *flags))
                    drop = QDropEvent(QPointF(500, 300), *flags)
                    self.app.sendEvent(window, drop)
                    self.assertTrue(drop.isAccepted())
                    first, second, third = controller.data['jobs']

                    controller.active = controller.display_job = first
                    first.update(state='running', message='准备分析')
                    controller.contentChanged.emit()
                    controller.changed.emit()
                    controller.log_file = root / 'worker.log'
                    event = 'VPL_EVENT {"progress":35,"message":"分离和声"}\n'.encode()
                    split = event.index('分'.encode()) + 1
                    controller.process = Mock()
                    controller.process.readAllStandardOutput.side_effect = (event[:split], event[split:])
                    controller.read_progress()
                    controller.read_progress()
                    QTest.qWait(50)
                    self.assertEqual(title.property('text'), sources[0].name)
                    self.assertEqual(status.property('text'), '分离和声')
                    self.assertTrue(progress.isVisible())
                    self.assertAlmostEqual(progress.property('progress'), .35)
                    self.assertEqual(window.findChild(QObject, 'queueCurrentName').property('text'), sources[0].name)
                    window.findChild(QObject, 'queueManagerButton').click()
                    QTest.qWait(30)
                    row_status = window.findChild(QObject, 'jobRowStatus')
                    self.assertTrue(row_status.isVisible())
                    self.assertEqual(row_status.property('text'), '分离和声')

                    original = root/'decoded.wav';sf.write(original,np.zeros(44100,dtype='float32'),44100)
                    curve = root/'curve.csv';curve.write_text('time_seconds,midi_float,periodicity_or_probability\n0,57,1\n')
                    notes = root/'notes.json';notes.write_text('{"notes": []}')
                    controller.result_file = root / 'result.json'
                    controller.result_file.write_text(json.dumps(dict(song=dict(name=sources[0].stem,
                        duration=1, audio=dict(original=str(original),vocals=str(original)),
                        curves=dict(crepe_full=str(curve)), main_notes=str(notes),algorithm=dict(separation='original')))), encoding='utf-8')
                    with patch.object(controller,'queue_presentation'), patch.object(controller,'load_audio'):
                        controller.finished(0, job_done=True)
                    self.app.processEvents()
                    self.assertEqual(first['state'],'complete')
                    self.assertTrue(card.isVisible())
                    self.assertEqual(title.property('text'), sources[1].name)
                    self.assertEqual(status.property('text'), '等待分析')
                    self.assertFalse(progress.isVisible())
                    self.assertEqual(progress.property('progress'), 0)

                    controller.removeDisplayedJob()
                    self.assertNotIn(second, controller.data['jobs'])
                    self.assertIn(third, controller.data['jobs'])
                    self.assertEqual(title.property('text'), sources[2].name)
            finally:
                controller.process = None
                controller.shutdown()
                window.close()
                engine.deleteLater()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_only_one_batch_write_and_one_repair_for_damaged_recording(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'take.wav';decoded=root/'original.wav'
            for path in (source,decoded):sf.write(path,np.zeros(44100,dtype='float32'),44100)
            from vocalpitchlab.analysis.analysis_cache import digest_file
            from vocalpitchlab.analysis.recording import source_signature
            curve=root/'curve.csv';curve.write_text('time_seconds,midi_float,periodicity_or_probability\n0,60,1\n')
            notes=root/'notes.json';notes.write_text('{')
            song=dict(song_id='existing',name='take',duration=1,source=str(source),source_sha256=digest_file(source),
                      source_signature=source_signature(source),audio=dict(original=str(decoded),vocals=str(decoded)),
                      curves=dict(crepe_full=str(curve)),main_notes=str(notes),algorithm=dict(separation='original'))
            (root/'index.json').write_text(json.dumps(dict(songs=[song])))
            b=Controller(root,bootstrap=False)
            self.assertIsNone(b.song)
            addition=root/'new.wav';addition.touch()
            try:
                with patch.object(b,'start_next') as start,patch.object(b,'save',wraps=b.save) as save:
                    b.enqueueBatch([str(source),str(source),str(addition),str(root/'wrong.txt')])
                    self.assertTrue(b.import_hashes.wait(3000))
                    self.app.processEvents()
                    self.assertIsNone(b.import_hashes)
                    save.assert_called_once();start.assert_called_once()
                repair,new=b.data['jobs']
                self.assertEqual(repair['target_id'],'existing')
                self.assertEqual(repair['separation'],'original')
                self.assertEqual(new['source'],str(addition))
                self.assertEqual(b.data['songs'],[song])
            finally:
                b.shutdown()

    def test_stage_transition_clears_segment_estimate(self):
        with tempfile.TemporaryDirectory() as folder:
            controller = Controller(folder, bootstrap=False)
            controller.process = Mock()
            controller.log_file = Path(folder) / 'worker.log'
            controller.job_started = 100.
            controller.active = dict(id='current', state='running', source='sample.mp3', message='提取人声',
                                     hardware={'device': 'cuda'}, computeStatus='GPU 加速')
            engine = create_engine(controller)
            window = engine.rootObjects()[0]
            ring = window.findChild(QObject, 'analysisProgressFill')
            segments = window.findChild(QObject, 'analysisSegments')
            elapsed = window.findChild(QObject, 'analysisElapsed')
            estimate = window.findChild(QObject, 'analysisStageEta')
            device = window.findChild(QObject, 'analysisDevice')
            try:
                controller.process.readAllStandardOutput.side_effect = [
                    b'VPL_EVENT {"progress":25,"segmentDone":5,"segmentTotal":10,"segmentEta":61}\n',
                    ('VPL_EVENT ' + json.dumps(dict(progress=35, message='分离和声')) + '\n').encode()]
                with patch('vocalpitchlab.ui.app.time.monotonic', return_value=532.):
                    controller.read_progress()
                    self.assertAlmostEqual(ring.property('progress'), .25)
                    self.assertEqual(segments.property('text'), '5 / 10 段')
                    self.assertEqual(elapsed.property('text'), '07:12')
                    self.assertEqual(estimate.property('text'), '01:01')
                    self.assertEqual(device.property('text'), 'GPU')
                    controller.read_progress()
                    self.assertAlmostEqual(ring.property('progress'), .35)
                    self.assertFalse(segments.isVisible())
                    self.assertEqual(estimate.property('text'), '—')
                    self.assertEqual(elapsed.property('text'), '07:12')
                    controller.active['computeStatus'] = '显存不足，部分阶段使用 CPU，分析较慢'
                    controller.changed.emit()
                    self.assertEqual(device.property('text'), 'GPU + CPU')
                    self.assertIn('显存不足', controller.state['jobText'])
            finally:
                controller.process = controller.active = None
                controller.shutdown()
                window.close()
                engine.deleteLater()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_background_import_preserves_order_settings_and_source_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / 'recording.mp4'
            audio = root / 'next.wav'
            video.write_bytes(b'new')
            audio.touch()
            controller = Controller(root, bootstrap=False)
            controller.data['songs'] = [dict(song_id='old', source=str(video), name='old', duration=5,
                                              source_sha256='different')]
            try:
                with patch.object(controller, 'start_next'):
                    controller.enqueueBatch([str(video), str(video)], True)
                    controller.setting('separationModel', 'mel_roformer')
                    controller.enqueue(str(audio))
                    self.assertEqual(controller.data['jobs'], [])
                    self.assertTrue(controller.import_hashes.wait(3000))
                    self.app.processEvents()
                    first, second = controller.data['jobs']
                    self.assertEqual((first['source'], first['separation']), (str(video), 'mel_bs'))
                    self.assertTrue(first['stems_only'])
                    self.assertEqual((second['source'], second['separation']), (str(audio), 'mel_roformer'))
                    self.assertNotIn('stems_only', second)
                    controller.enqueue(str(video))
                    self.assertTrue(controller.import_hashes.wait(3000))
                    video.write_bytes(b'replaced during the check')
                    self.app.processEvents()
                    self.assertEqual(len(controller.data['jobs']), 2)
                    self.assertIn('发生变化', controller.message)
            finally:
                controller.shutdown()

    def test_stem_reimport_rebuilds_missing_tracks_once(self):
        from vocalpitchlab.analysis.analysis_cache import digest_file
        from vocalpitchlab.analysis.recording import source_signature
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'take.m4v'
            source.write_bytes(b'video')
            original, lead, full = [root / name for name in ('original.wav', 'lead.wav', 'full.wav')]
            for path in (original, lead, full):
                sf.write(path, np.zeros((64, 2), dtype='float32'), 44100, subtype='FLOAT')
            stems = dict(source_sha256=digest_file(source), algorithm=dict(separation='mel_bs'),
                         audio=dict(original=str(original), vocals=str(lead)), full_vocals=str(full))
            ready = dict(id='old', source=str(source), signature=source_signature(source),
                         state='stems_ready', separation='mel_bs', stems_only=True, stems=stems)
            controller = Controller(root, bootstrap=False)
            controller.data['jobs'].append(ready)

            def enqueue():
                controller.enqueueBatch([str(source), str(source)], True)
                self.assertTrue(controller.import_hashes.wait(3000))
                self.app.processEvents()

            try:
                with patch.object(controller, 'start_next') as start:
                    enqueue()
                    start.assert_not_called()
                    self.assertIn('音轨已就绪', controller.message)
                    full.unlink()
                    self.assertEqual(controller.jobStemExportOptions('old'), ['lead-vocals'])
                    enqueue()
                    start.assert_called_once()
                self.assertEqual(ready['state'], 'retried')
                self.assertEqual([j['state'] for j in controller.jobs], ['queued'])
                replacement = controller.data['jobs'][-1]
                self.assertTrue(replacement['stems_only'])
                self.assertEqual(replacement['separation'], 'mel_bs')
                self.assertEqual(replacement['source'], str(source))
            finally:
                controller.shutdown()

    def test_stem_reimport_checks_content_when_signature_is_unchanged(self):
        from vocalpitchlab.analysis.analysis_cache import digest_file
        from vocalpitchlab.analysis.recording import source_signature
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'take.wav'
            source.write_bytes(b'old')
            original, vocals = root / 'original.wav', root / 'vocals.wav'
            for path in (original, vocals):
                sf.write(path, np.zeros((64, 2), dtype='float32'), 44100, subtype='FLOAT')
            stems = dict(source_sha256=digest_file(source), algorithm=dict(separation='mel_roformer'),
                         audio=dict(original=str(original), vocals=str(vocals)))
            signature = source_signature(source)
            source.write_bytes(b'new')
            os.utime(source, ns=(signature[1], signature[1]))
            self.assertEqual(source_signature(source), signature)
            controller = Controller(root, bootstrap=False)
            controller.setAnalysisMode('mel_roformer')
            controller.data['jobs'].append(dict(id='old', source=str(source), signature=signature,
                                                state='stems_ready', separation='mel_roformer', stems=stems))
            try:
                with patch.object(controller, 'start_next') as start:
                    controller.enqueueBatch([str(source)], True)
                    self.assertTrue(controller.import_hashes.wait(3000))
                    self.app.processEvents()
                    start.assert_called_once()
                self.assertEqual([j['state'] for j in controller.jobs], ['stems_ready', 'queued'])
            finally:
                controller.shutdown()

    def test_song_finished_during_duplicate_check_is_not_queued_again(self):
        from vocalpitchlab.analysis.analysis_cache import digest_file
        with tempfile.TemporaryDirectory() as folder:
            controller = Controller(folder, bootstrap=False)
            paths = [Path(folder) / name for name in ('existing.mp4', 'running.wav')]
            for path in paths:
                path.touch()
            songs = [dict(song_id=p.stem, source=str(p), name=p.stem, duration=5,
                          source_sha256=digest_file(p)) for p in paths]
            controller.data['songs'].append(songs[0])
            try:
                with patch.object(controller, 'start_next'), patch('vocalpitchlab.ui.app.load_song_result'):
                    controller.enqueueBatch([str(p) for p in paths])
                    controller.data['songs'].append(songs[1])
                    for _ in paths:
                        if controller.import_hashes is not None:
                            self.assertTrue(controller.import_hashes.wait(3000))
                            self.app.processEvents()
                    self.assertIsNone(controller.import_hashes)
                    self.assertFalse(controller.pending_imports)
                    self.assertEqual(controller.data['jobs'], [])
            finally:
                controller.shutdown()

    def test_volume_changes_are_saved_together_on_release_or_shutdown(self):
        with tempfile.TemporaryDirectory() as folder:
            controller = Controller(folder, bootstrap=False)
            try:
                with patch.object(controller, 'save', wraps=controller.save) as save:
                    for step in range(1, 11):
                        controller.setVolume(step / 20)
                        controller.setPianoVolume(step / 40)
                    self.assertAlmostEqual(controller.output.volume(), .5)
                    save.assert_not_called()
                    controller.flushVolume()
                    controller.flushVolume()
                    save.assert_called_once()
                settings = json.loads(controller.path.read_text(encoding='utf-8'))['settings']
                self.assertEqual((settings['volume'], settings['pianoVolume']), (.5, .25))
                controller.setVolume(.75)
            finally:
                controller.shutdown()
            self.assertEqual(json.loads(controller.path.read_text(encoding='utf-8'))['settings']['volume'], .75)

    def test_completed_song_waits_for_explicit_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            controller = Controller(folder, bootstrap=False)
            current = dict(song_id='current', name='current', duration=5, source='current.wav')
            controller.data['songs'] = [current]
            controller.song = current
            controller.selected = 0
            controller.loop = True
            try:
                with patch('vocalpitchlab.ui.app.load_song_result', return_value=()), \
                        patch.object(controller, 'select_song') as select:
                    controller.finish_analysis({}, dict(name='next', duration=10, source='next.wav'))
                    select.assert_not_called()
                    self.assertTrue(controller.loop)
                    self.assertTrue(controller.state['canOpenResult'])
                    controller.openCompletedSong()
                    select.assert_called_once_with(1, ())
            finally:
                controller.song = None
                controller.shutdown()

    def test_silent_video_keeps_the_queue_and_does_not_refresh_playing_content(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            controller = Controller(root, bootstrap=False)
            worker = Mock()
            controller.process = worker
            changed = Mock()
            controller.contentChanged.connect(changed)
            try:
                sources = [root/'silent.mp4', root/'song.wav']
                for path in sources:
                    path.touch()
                with patch.object(controller, 'save', wraps=controller.save) as save:
                    controller.enqueueBatch([str(path) for path in sources])
                    save.assert_called_once()
                first, second = controller.data['jobs']
                event = dict(id=first['id'], code=1, error='No audio', reusable=True)
                worker.readAllStandardOutput.return_value = ('VPL_JOB_DONE ' + json.dumps(event) + '\n').encode()
                controller.read_progress()
                self.app.processEvents()
                self.assertEqual(first['state'], 'failed')
                self.assertEqual(first['message'], 'No audio')
                self.assertIs(controller.active, second)
                worker.closeWriteChannel.assert_not_called()
                self.assertEqual(worker.write.call_count, 2)
                changed.assert_not_called()
                # A crash immediately after dispatch must still leave the task recoverable.
                recovered = Controller(root, bootstrap=False)
                try:
                    self.assertEqual([j['state'] for j in recovered.data['jobs']], ['failed', 'interrupted'])
                finally:
                    recovered.shutdown()
            finally:
                controller.active = controller.process = None
                controller.shutdown()

    def test_only_the_matching_job_can_publish_ready_tracks(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            original=root/'take.wav';vocals=root/'vocals.wav'
            for path in (original,vocals):sf.write(path,np.zeros(44100,dtype='float32'),44100)
            b=Controller(root,bootstrap=False)
            engine=create_engine(b);window=engine.rootObjects()[0]
            job=dict(id='current',source=str(original),state='running',separation='mel_roformer')
            b.active=b.display_job=job;b.data['jobs']=[job]
            b.log_file=root/'worker.log';b.process=Mock()
            descriptor=dict(name='take',source=str(original),audio=dict(original=str(original),vocals=str(vocals)),
                            algorithm=dict(separation='mel_roformer'))
            def ready(key):
                return ('VPL_STEMS_READY '+json.dumps(dict(id=key,stems=descriptor))+'\n').encode()
            export=window.findChild(QObject,'analysisJobExport')
            try:
                b.process.readAllStandardOutput.side_effect=(ready('unrelated'),ready('current'))
                b.changed.emit();b.read_progress()
                self.assertFalse(export.isVisible())
                b.read_progress()
                self.assertTrue(export.isVisible())
                self.assertEqual(job['state'],'running')
                self.assertIsNone(b.song)
                self.assertEqual(b.jobStemExportOptions('current'),['vocals','instrumental'])
            finally:
                b.process=None;b.active=None
                b.shutdown();window.close();engine.deleteLater()
                self.app.sendPostedEvents(None,QEvent.Type.DeferredDelete)
