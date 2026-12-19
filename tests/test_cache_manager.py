"""Verify the desktop cache manager against a private library."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from vocalpitchlab.analysis import analysis_cache
from vocalpitchlab.ui.app import Controller, create_engine


class CacheManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.controller = Controller(self.root / 'library', bootstrap=False)
        self.addCleanup(self.controller.shutdown)

        def produce(work):
            path = work / 'original.wav'
            path.write_bytes(b'private audio')
            return {'audio': path}

        with patch.object(analysis_cache, 'DATA_ROOT', self.root):
            files, _ = analysis_cache.stage('decode', {'source': 'clip', 'version': 'v1'}, produce)
        self.audio = files['audio']

    def settle(self):
        for _ in range(300):
            if self.controller.cache_task is None:
                return
            QTest.qWait(10)
        self.fail('Cache operation did not finish')

    def test_rapid_reopen_protects_undo_and_rejects_busy_cleanup(self):
        c = self.controller
        c.scanCache()
        c.closeCache()
        c.trash = [(0, {'audio': {'original': str(self.audio)}})]
        c.scanCache()
        self.settle()
        self.assertFalse(c.cacheInfo['error'])
        self.assertGreater(c.cacheInfo['total'], 0)
        self.assertFalse(c.cacheInfo['available'])
        c.trash.clear()
        c.scanCache()
        self.settle()
        self.assertTrue(c.cacheInfo['canClean'])
        c.pending_imports.append(([self.audio], False, 'original', None))
        c.cleanCache()
        self.assertFalse(c.cacheInfo['canClean'])
        self.assertIsNone(c.cache_task)
        self.assertTrue(self.audio.is_file())
        c.pending_imports.clear()

    def test_cleanup_requires_confirmation_and_rechecks_the_index(self):
        c = self.controller
        engine = create_engine(c)
        window = engine.rootObjects()[0]
        window.resize(1060, 720)

        def click(name):
            button = window.findChild(QObject, name)
            self.assertTrue(button.isVisible() and button.isEnabled(), name)
            button.click()
            QTest.qWait(25)

        try:
            click('settingsButton')
            click('cacheManagerButton')
            self.settle()
            click('reviewCacheCleanup')
            click('cancelCacheCleanup')
            self.assertTrue(self.audio.is_file())
            click('reviewCacheCleanup')
            c.data['jobs'].append(dict(id='keep', state='interrupted', source=str(self.audio)))
            c.save()
            click('confirmCacheCleanup')
            self.settle()
            self.assertEqual(c.cacheInfo['removed'], 0)
            self.assertTrue(self.audio.is_file())
            c.removeJob('keep')
            click('rescanCache')
            self.settle()
            size = c.cacheInfo['available']
            click('reviewCacheCleanup')
            click('confirmCacheCleanup')
            self.settle()
            self.assertGreater(size, 0)
            self.assertEqual(c.cacheInfo['removed'], size)
            self.assertFalse(self.audio.exists())
            self.assertFalse(c.cacheInfo['canClean'])
            click('closeCacheManager')
            self.assertTrue(window.findChild(QObject, 'settingsPopup').property('visible'))
        finally:
            window.close()
            engine.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
