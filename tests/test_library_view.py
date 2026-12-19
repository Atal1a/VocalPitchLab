"""Keep presentation order separate from the library indices used for playback and removal."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from vocalpitchlab.ui.app import Controller, create_engine


class LibraryViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.library = Path(folder.name)
        self.controller = Controller(self.library, bootstrap=False)
        self.addCleanup(self.controller.shutdown)
        songs = [('周杰伦+-+搁浅 Live', 90), ('Other', 109), ('周杰伦+-+不该', 6120),
                 ('Hidden', 72), ('周杰伦+-+搁浅', 120)]
        self.controller.data['songs'] = [
            dict(song_id=str(i), name=name, source=str(self.library / (name + '.mp3')), duration=duration)
            for i, (name, duration) in enumerate(songs)]
        self.controller.save()

    def indices(self):
        return [row['index'] for row in self.controller.visibleSongs]

    def test_filter_and_sort_preserve_the_original_recording_order(self):
        c = self.controller
        self.assertEqual(self.indices(), [4, 3, 2, 1, 0])
        c.searchLibrary('  LIVE   周杰伦 ')
        self.assertEqual(self.indices(), [0])
        c.searchLibrary('周杰伦')
        c.sortLibrary('duration', False)
        self.assertEqual(self.indices(), [0, 4, 2])
        c.sortLibrary('duration', True)
        self.assertEqual(self.indices(), [2, 4, 0])
        c.searchLibrary('')
        c.sortLibrary('name', False)
        ascending = self.indices()
        self.assertLess(ascending.index(3), ascending.index(1))
        c.sortLibrary('name', True)
        self.assertEqual(self.indices(), ascending[::-1])
        c.sortLibrary('import', False)
        self.assertEqual(self.indices(), list(range(5)))
        saved = json.loads(c.path.read_text(encoding='utf8'))
        self.assertEqual(saved['songs'], c.data['songs'])
        self.assertFalse(saved['settings']['libraryDescending'])

    def test_recording_numbers_sort_numerically(self):
        c = self.controller
        for song, number in zip(c.data['songs'], [10, 2, 100, 1, 0]):
            song['name'] = f'练习录音 {number}'
        c.sortLibrary('name', False)
        self.assertEqual(self.indices(), [4, 3, 1, 0, 2])

    def test_tag_search_includes_new_imports_and_preserves_name_matches(self):
        import soundfile as sf
        c = self.controller
        path = self.library / 'song.wav'
        with sf.SoundFile(path, 'w', samplerate=44100, channels=1) as audio:
            audio.artist = '周杰伦'
            audio.title = '搁浅'
            audio.write([0., 0.])
        c.data['songs'][1]['audio'] = dict(original=str(self.library / 'missing.wav'))
        c.searchLibrary('周杰伦 搁浅')
        self.assertTrue(c.tag_reader.wait(3000))
        self.app.processEvents()
        self.assertEqual(self.indices(), [4, 0])
        c.data['songs'].append(dict(song_id='5', name='recording', duration=3, audio=dict(original=str(path))))
        c.save()
        self.assertTrue(c.tag_reader.wait(3000))
        self.app.processEvents()
        self.assertEqual(self.indices(), [5, 4, 0])
        c.searchLibrary('other')
        self.assertEqual(self.indices(), [1])
        self.assertIsNone(c.tag_reader)

    def test_filtered_range_and_select_all_use_only_visible_rows(self):
        c = self.controller
        engine = create_engine(c)
        window = engine.rootObjects()[0]
        window.resize(1060, 720)
        self.app.installEventFilter(c)

        def click(name):
            item = window.findChild(QObject, name)
            self.assertTrue(item.isVisible() and item.isEnabled(), name)
            QTest.mouseClick(window, Qt.MouseButton.LeftButton,
                             pos=item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(35)

        try:
            QTest.qWait(150)
            click('songSearch')
            field = window.findChild(QObject, 'songSearch')
            field.setProperty('text', '周杰伦')
            with patch.object(c, 'togglePlay') as toggle:
                QTest.keyClick(window, Qt.Key.Key_Space)
                self.assertEqual(field.property('text'), '周杰伦 ')
                toggle.assert_not_called()
                QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=QPointF(350, 24).toPoint())
                QTest.keyClick(window, Qt.Key.Key_Space)
                toggle.assert_called_once()
            click('librarySortButton')
            click('sortByDuration')
            self.assertEqual(self.indices(), [0, 4, 2])
            listing = window.findChild(QObject, 'songList')
            for row, modifier in [(0, Qt.KeyboardModifier.ControlModifier), (1, Qt.KeyboardModifier.ShiftModifier)]:
                point = listing.mapToScene(QPointF(40, row * 70 + 30)).toPoint()
                QTest.mouseClick(window, Qt.MouseButton.LeftButton, modifier, point)
                QTest.qWait(50)
            self.assertEqual(window.property('selectedSongs').toVariant(), [0, 4])
            field.setProperty('text', '不存在')
            self.assertFalse(window.findChild(QObject, 'deleteButton').isEnabled())
            self.assertTrue(window.findChild(QObject, 'noSongMatches').isVisible())
            field.setProperty('text', '周杰伦')
            click('selectVisibleSongs')
            with patch.object(c, 'selectSong'):
                click('deleteButton')
                self.assertEqual([s['song_id'] for s in c.data['songs']], ['1', '3'])
                click('undoDeleteButton')
            self.assertEqual(self.indices(), [0, 4, 2])
            click('clearSongSearch')
            self.assertEqual(self.indices(), [3, 0, 1, 4, 2])
        finally:
            self.app.removeEventFilter(c)
            window.close()
            engine.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
