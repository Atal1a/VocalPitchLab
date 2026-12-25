"""Multi-track result state, visibility, active-track playback and lazy notes jobs."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import soundfile as sf
from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

from vocalpitchlab.analysis.analysis_cache import digest_file
from vocalpitchlab.ui.app import Controller, PitchView, TRACK_COLORS, create_engine


class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class FakeProcess(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.finished = FakeSignal()
        self.errorOccurred = FakeSignal()
        self.args = None
        self.program = None
        self.killed = False

    def setWorkingDirectory(self, value):
        pass

    def setStandardOutputFile(self, value):
        pass

    def setStandardErrorFile(self, value):
        pass

    def start(self, program, args):
        self.program = program
        self.args = args

    def deleteLater(self):
        pass

    def blockSignals(self, value):
        pass

    def kill(self):
        self.killed = True

    def waitForFinished(self, timeout=0):
        return True


class MultiTrackUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.original = self.root / 'original.wav'
        self.melody = self.root / 'melody.wav'
        self.harmony = self.root / 'harmony.wav'
        self.inst = self.root / 'instrumental.wav'
        for path in (self.original, self.melody, self.harmony, self.inst):
            sf.write(path, np.full((44100, 2), .2, dtype='float32'), 44100)
        self.curve = self.root / 'curve.csv'
        self.curve.write_text('time_seconds,midi_float,rmvpe_max_salience\n0,60,1\n0.1,61,1\n0.2,62,1\n', encoding='utf-8')
        curves = dict(crepe_full=str(self.curve), rmvpe_vocals=str(self.curve), rmvpe_tracked=str(self.curve))
        tracks = {}
        for track_id, path in [('melody', self.melody), ('harmony', self.harmony), ('instrumental', self.inst)]:
            tracks[track_id] = dict(id=track_id, audio=str(path), audio_sha256=digest_file(path), curves=curves,
                                    stage_cache={}, notes=None, presentation=None, status='curves', error=None)
        self.song = dict(
            song_id='song-1', name='demo', duration=1., source=str(self.original), source_sha256=digest_file(self.original),
            source_signature=[self.original.stat().st_size, self.original.stat().st_mtime_ns],
            audio=dict(original=str(self.original), vocals=str(self.melody)), result_format=3,
            algorithm=dict(pipeline='lead-default-v2', separation='mel_bs'),
            stage_cache=dict(decode=dict(content=dict(audio=digest_file(self.original)))),
            tracks=tracks, beats={},
        )
        self.controller = Controller(self.root, bootstrap=False)
        self.addCleanup(self.controller.shutdown)
        self.controller.data['songs'] = [self.song]
        with patch.object(self.controller, 'load_audio'):
            self.controller.selectSong(0)

    def test_default_track_rows_and_visibility(self):
        c = self.controller
        state = c.state
        self.assertEqual([row['id'] for row in state['tracks']], ['melody', 'harmony', 'instrumental'])
        melody, harmony, inst = state['tracks']
        self.assertTrue(melody['active'] and melody['visible'])
        self.assertFalse(harmony['visible'] or inst['visible'])
        self.assertTrue(all(row['needsNotes'] for row in state['tracks']))
        self.assertTrue(c.tracks_need_notes())
        self.assertEqual(melody['color'], TRACK_COLORS['melody'][0 if c.dark else 1])
        self.assertEqual(len(c.plot_tracks()), 1)
        self.assertEqual(c.plot_tracks()[0]['id'], 'melody')
        self.assertEqual(c.notes, [])
        self.assertFalse(hasattr(c, 'setSongHarmony'))
        self.assertFalse(hasattr(c, 'apply_song_separation'))

        c.toggleTrackVisible('harmony')
        layers = c.plot_tracks()
        self.assertEqual([row['id'] for row in layers], ['harmony', 'melody'])
        self.assertEqual(layers[0]['opacity'], .55)
        self.assertEqual(layers[1]['opacity'], 1.)
        self.assertEqual(layers[0]['color'], TRACK_COLORS['harmony'][0 if c.dark else 1])
        self.assertNotEqual(layers[0]['color'], layers[1]['color'])

    def test_active_track_switch_keeps_other_tracks_and_persists_view(self):
        c = self.controller
        c.toggleTrackVisible('harmony')
        with patch.object(c, 'swap_vocal_source') as swap:
            c.setActiveTrack('harmony')
        self.assertEqual(c.active_track, 'harmony')
        self.assertEqual(c.active_track_audio(), str(self.harmony))
        swap.assert_not_called()
        self.assertTrue(any(row['id'] == 'melody' and row['visible'] for row in c.state['tracks']))
        layers = c.plot_tracks()
        self.assertEqual(layers[-1]['id'], 'harmony')
        self.assertEqual(layers[-1]['opacity'], 1.)
        self.assertEqual(c.notes, [])
        self.assertTrue(all(not row['hasNotes'] for row in c.state['tracks']))
        c.remember_view()
        view = c.song_view(c.song)
        self.assertEqual(view.get('activeTrack'), 'harmony')
        self.assertEqual(sorted(view.get('visibleTracks', [])), ['harmony', 'melody'])

    def test_missing_track_cannot_be_shown_or_activated(self):
        c = self.controller
        c.song['tracks'].pop('instrumental')
        c.track_states = c._build_track_states(c.song)
        c.toggleTrackVisible('instrumental')
        self.assertNotIn('instrumental', c.visible_tracks)
        c.setActiveTrack('instrumental')
        self.assertEqual(c.active_track, 'melody')

    def test_lazy_note_job_runs_in_background_and_merges_patch(self):
        c = self.controller
        processes = []

        def make_process(parent=None):
            process = FakeProcess(parent)
            processes.append(process)
            return process

        notes_file = self.root / 'notes.json'
        notes_file.write_text(json.dumps(dict(notes=[dict(start=0., end=.5, duration=.5, midi=60, note='C4')])), encoding='utf-8')
        presentation = dict(notes=str(notes_file))
        times = np.array([0., .1]); values = np.array([60., 60.])
        with patch('vocalpitchlab.ui.app.QProcess', make_process), \
                patch('vocalpitchlab.analysis.presentation_results.load', return_value=([{'midi': 60}], (times, values), (times, values))):
            c.extractTrackNotes('harmony')
            self.assertEqual(len(processes), 1)
            process = processes[0]
            self.assertIn('--track-notes', process.args)
            self.assertEqual(process.args[process.args.index('--track') + 1], 'harmony')
            state = c.state
            harmony = next(row for row in state['tracks'] if row['id'] == 'harmony')
            self.assertTrue(harmony['notesBusy'])
            self.assertEqual(harmony['status'], '提取中…')
            # The UI remains usable while the note worker runs.
            c.toggleTrackVisible('harmony')
            self.assertIn('harmony', c.visible_tracks)
            target = Path(process.args[process.args.index('--result-file') + 1])
            target.write_text(json.dumps(dict(track_id='harmony', audio_sha256=self.song['tracks']['harmony']['audio_sha256'],
                                               notes=str(notes_file), presentation=presentation,
                                               game={'key': 'game-key'}, status='notes')), encoding='utf-8')
            process.finished.emit(0)
        track = self.song['tracks']['harmony']
        self.assertEqual(track['notes'], str(notes_file))
        self.assertEqual(track['presentation'], presentation)
        self.assertEqual(track['status'], 'notes')
        self.assertEqual(track['stage_cache']['game'], {'key': 'game-key'})
        harmony = next(row for row in c.state['tracks'] if row['id'] == 'harmony')
        self.assertFalse(harmony['notesBusy'])
        self.assertTrue(harmony['hasNotes'])
        self.assertEqual(c.state['message'], '和声音符已就绪。')
        self.assertEqual(c.track_states['melody']['notes'], [])
        saved = json.loads(c.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['songs'][0]['tracks']['harmony']['notes'], str(notes_file))

    def test_failed_note_job_records_error_for_retry(self):
        c = self.controller
        processes = []

        def make_process(parent=None):
            process = FakeProcess(parent)
            processes.append(process)
            return process

        with patch('vocalpitchlab.ui.app.QProcess', make_process):
            c.extractTrackNotes('melody')
            process = processes[0]
            target = Path(process.args[process.args.index('--result-file') + 1])
            target.write_text(json.dumps(dict(track_id='melody', failed=True, error='GAME model unavailable')), encoding='utf-8')
            process.finished.emit(1)
        melody = next(row for row in c.state['tracks'] if row['id'] == 'melody')
        self.assertFalse(melody['notesBusy'])
        self.assertEqual(melody['notesError'], 'GAME model unavailable')
        self.assertTrue(melody['needsNotes'])
        self.assertIsNone(self.song['tracks']['melody']['notes'])

    def test_per_track_volume_mute_and_export_are_independent(self):
        c = self.controller
        c.apply_audio()
        self.assertEqual(set(c.mix_outputs), {'melody', 'harmony', 'instrumental'})
        self.assertTrue(all(not output.isMuted() for output in c.mix_outputs.values()))
        self.assertTrue(all(abs(output.volume() - 1.) < 1e-6 for output in c.mix_outputs.values()))
        self.assertTrue(c.output.isMuted())
        self.assertTrue(c.vocal_output.isMuted())
        changes = []
        c.changed.connect(lambda: changes.append(1))
        c.setTrackVolume('harmony', .4)
        self.assertFalse(changes)
        c.commitTrackVolume('harmony', .4)
        self.assertTrue(changes)
        changes.clear()
        c.setTrackVolume('melody', .8)
        self.assertFalse(changes)
        rows = {row['id']: row for row in c.state['tracks']}
        self.assertAlmostEqual(rows['harmony']['volume'], .4)
        self.assertAlmostEqual(rows['melody']['volume'], .8)
        self.assertAlmostEqual(c.mix_outputs['harmony'].volume(), .4, places=3)
        self.assertAlmostEqual(c.mix_outputs['melody'].volume(), .8, places=3)
        self.assertAlmostEqual(c.mix_outputs['instrumental'].volume(), 1., places=3)
        c.toggleTrackMute('harmony')
        rows = {row['id']: row for row in c.state['tracks']}
        self.assertTrue(rows['harmony']['muted'])
        self.assertFalse(rows['melody']['muted'])
        self.assertTrue(c.mix_outputs['harmony'].isMuted())
        self.assertFalse(c.mix_outputs['melody'].isMuted())
        c.setTrackVolume('harmony', .5)
        self.assertFalse(c.track_states['harmony']['muted'])
        c.apply_audio()
        self.assertFalse(c.mix_outputs['harmony'].isMuted())
        self.assertAlmostEqual(c.mix_outputs['harmony'].volume(), .5, places=3)
        c.flushTrackSettings()
        view = c.song_view(c.song)
        self.assertAlmostEqual(view['trackVolumes']['harmony'], .5)
        self.assertFalse(view['trackMuted']['harmony'])
        with patch.object(c, 'swap_vocal_source'):
            c.setActiveTrack('melody')
        url = c.prepareTrackExport('harmony')
        self.assertTrue(url.toLocalFile().endswith('-harmony.wav'))
        self.assertEqual(c.stem_export_request[1], (Path(self.harmony),))
        c.discardStemExport()
        self.assertIsNone(c.stem_export_request)
        class FakePlayer:
            def __init__(self):
                self.played = 0; self.position = None; self.stopped = False
            def source(self): return QUrl('file:///fake.wav')
            def setPosition(self, ms): self.position = ms
            def play(self): self.played += 1
            def stop(self): self.stopped = True
            def playbackState(self): return QMediaPlayer.PlaybackState.StoppedState
        real_players = dict(c.mix_players)
        try:
            with patch.object(c, '_ensure_mix_outputs'):
                c.mix_players = {key: FakePlayer() for key in ('melody', 'harmony', 'instrumental')}
                c.mix_load_queue = []; c.mix_loading = None
                c.player.setPosition(1234)
                c._play_mix()
                self.assertTrue(all(player.played == 1 and player.position == c.player.position()
                                    for player in c.mix_players.values()))
        finally:
            c.mix_players = real_players

    def test_switching_between_multi_and_legacy_results_removes_stale_layers(self):
        c = self.controller
        legacy = dict(
            song_id='legacy-1', name='old', duration=1., source=str(self.original),
            source_sha256=digest_file(self.original), result_format=1,
            audio=dict(original=str(self.original), vocals=str(self.melody)),
            curves={'rmvpe_tracked': str(self.curve)},
            stage_cache=dict(decode=dict(content=dict(audio=digest_file(self.original)))),
            algorithm=dict(pipeline='rmvpe-continuous-v1', separation='mel_bs'),
        )
        c.data['songs'].append(legacy)
        c.toggleTrackVisible('harmony')
        view = PitchView(); view._controller = c
        view.setWidth(800); view.setHeight(360)
        window = QQuickWindow(); window.resize(800, 360)
        view.setParentItem(window.contentItem())
        try:
            window.show(); view.request_frame(); QTest.qWait(40)
            layers = view.layers
            self.assertEqual({key[0] for key in layers.track_tiles}, {'melody', 'harmony'})
            with patch.object(c, 'load_audio'):
                c.selectSong(1)
            view.request_frame(); QTest.qWait(40)
            self.assertEqual(layers.track_tiles, {})
            self.assertIsNone(layers.track_song)
            self.assertTrue(layers.tiles)
            with patch.object(c, 'load_audio'):
                c.selectSong(0)
            view.request_frame(); QTest.qWait(40)
            self.assertEqual(layers.tiles, {})
            self.assertFalse(layers.highlights)
            self.assertEqual({key[0] for key in layers.track_tiles}, {'melody', 'harmony'})
        finally:
            view.setParentItem(None); window.close()

    def test_multi_layer_canvas_caches_tiles_and_reuses_them_for_toggles(self):
        c = self.controller
        c.toggleTrackVisible('harmony')
        view = PitchView()
        view._controller = c
        view.setWidth(800)
        view.setHeight(360)
        window = QQuickWindow()
        window.resize(800, 360)
        view.setParentItem(window.contentItem())
        try:
            window.show()
            view.request_frame()
            QTest.qWait(50)
            layers = view.layers
            self.assertTrue(layers.active)
            self.assertIn('notes_hint', layers.parts)
            self.assertTrue(layers.parts['notes_hint'][-1].isVisible())
            self.assertEqual({key[0] for key in layers.track_tiles}, {'melody', 'harmony'})
            builds = layers.tile_builds
            c.toggleTrackVisible('harmony')
            view.request_frame()
            QTest.qWait(30)
            self.assertFalse(any(item.isVisible() for key, (_, item) in layers.track_tiles.items()
                                 if key[0] == 'harmony'))
            self.assertEqual(layers.tile_builds, builds)
            c.toggleTrackVisible('harmony')
            view.request_frame()
            QTest.qWait(30)
            self.assertTrue(all(item.isVisible() for key, (_, item) in layers.track_tiles.items()
                                if key[0] == 'harmony'))
            self.assertEqual(layers.tile_builds, builds)
            with patch.object(c, 'swap_vocal_source'):
                c.setActiveTrack('harmony')
            view.request_frame()
            QTest.qWait(30)
            harmony = [item for key, (_, item) in layers.track_tiles.items() if key[0] == 'harmony']
            melody = [item for key, (_, item) in layers.track_tiles.items() if key[0] == 'melody']
            self.assertTrue(all(item.opacity() == 1. for item in harmony))
            self.assertTrue(all(abs(item.opacity() - .55) < 1e-6 for item in melody))
            self.assertEqual(layers.tile_builds, builds)
        finally:
            view.setParentItem(None)
            window.close()

    def test_mix_sources_load_one_player_at_a_time(self):
        c = self.controller
        c.apply_audio()
        class QueuePlayer:
            def __init__(self):
                self.sources = []; self.positions = []; self.stopped = False
            def stop(self): self.stopped = True
            def setSource(self, url): self.sources.append(url.toString())
            def setPosition(self, ms): self.positions.append(ms)
            def mediaStatus(self): return QMediaPlayer.MediaStatus.LoadedMedia
        fakes = {key: QueuePlayer() for key in ('melody', 'harmony', 'instrumental')}
        real = dict(c.mix_players)
        try:
            with patch.object(c, '_ensure_mix_outputs'):
                c.mix_players = fakes
                c.changing = True
                c._load_mix_sources(123)
                c._pump_mix_load()
                self.assertEqual([item[0] for item in c.mix_load_queue], ['harmony', 'instrumental'])
                self.assertEqual(c.mix_loading, 'melody')
                self.assertTrue(fakes['melody'].sources)
                self.assertFalse(fakes['harmony'].sources)
                c._mix_media_status('melody', QMediaPlayer.MediaStatus.LoadedMedia)
                self.assertEqual(c.mix_loading, 'harmony')
                self.assertFalse(c.mix_players['instrumental'].sources)
                c._mix_media_status('harmony', QMediaPlayer.MediaStatus.LoadedMedia)
                self.assertEqual(c.mix_loading, 'instrumental')
                c._mix_media_status('instrumental', QMediaPlayer.MediaStatus.LoadedMedia)
                self.assertIsNone(c.mix_loading)
                self.assertFalse(c.mix_load_queue)
                self.assertEqual(fakes['melody'].positions, [123])
                self.assertEqual(fakes['harmony'].positions, [123])
                self.assertEqual(fakes['instrumental'].positions, [123])
        finally:
            c.mix_players = real
            c.changing = False
            c.mix_load_queue = []; c.mix_loading = None

    def test_qml_track_bar_loads_and_reflects_active_layers(self):
        c = self.controller
        c.toggleTrackVisible('harmony')
        engine = create_engine(c)
        self.addCleanup(engine.deleteLater)
        window = engine.rootObjects()[0]
        self.addCleanup(window.close)
        def visual_find(item, name):
            if item.objectName() == name:
                return item
            children = list(item.childItems()) if hasattr(item, 'childItems') else []
            for child in children:
                found = visual_find(child, name)
                if found is not None:
                    return found
            return None

        content = window.contentItem()
        bar = window.findChild(QObject, 'trackBar')
        self.assertIsNotNone(bar)
        self.assertFalse(bar.isVisible())
        button = window.findChild(QObject, 'trackButton')
        self.assertIsNotNone(button)
        position = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=position)
        QTest.qWait(30)
        self.assertTrue(bar.isVisible())
        self.assertIsNotNone(visual_find(content, 'trackVisible-harmony'))
        self.assertIsNotNone(visual_find(content, 'extractNotes-melody'))
        self.assertIsNotNone(visual_find(content, 'trackVolume-harmony'))
        self.assertIsNotNone(visual_find(content, 'trackMute-melody'))
        self.assertIsNotNone(visual_find(content, 'exportTrack-harmony'))
        self.assertIsNone(visual_find(content, 'audioSourceChoice'))
        self.assertIsNone(visual_find(content, 'stemExportButton'))
        self.assertIsNone(visual_find(content, 'volumeBar'))
        self.assertIsNotNone(visual_find(content, 'loopButton'))
        self.assertIsNotNone(visual_find(content, 'seekBar'))


if __name__ == '__main__':
    unittest.main()
