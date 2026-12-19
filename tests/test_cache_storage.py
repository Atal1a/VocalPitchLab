"""Exercise cleanup against published stages in an isolated data directory."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vocalpitchlab.analysis import analysis_cache
from vocalpitchlab.analysis.cache_storage import clean_cache, scan_cache


class CacheStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'profile'
        self.index = self.root / 'library/index.json'
        self.index.parent.mkdir(parents=True)
        analysis_cache.atomic_json(self.index, dict(songs=[], jobs=[]))
        self.stages = self.root / 'results/stages'
        self.stages.mkdir(parents=True)

    def publish(self, name, label):
        field, filename = {'decode': ('audio', 'original.wav'), 'vocals': ('audio', 'vocals.wav'),
                           'game': ('notes', 'game.json'), 'personal': ('audio', 'original.wav')}[name]
        source = 'source' if name == 'decode' else 'input'
        signature = {'version': 'test-v1', source: hashlib.sha256(label.encode()).hexdigest()}

        def produce(work):
            output = work / filename
            output.write_bytes(label.encode())
            return {field: output}

        with patch.object(analysis_cache, 'DATA_ROOT', self.root):
            files, _ = analysis_cache.stage(name, signature, produce)
        return files[field]

    def snapshot(self):
        return {p: p.read_bytes() for p in self.root.parent.rglob('*') if p.is_file()}

    def test_preview_is_read_only_and_reclaims_only_published_files(self):
        orphan = self.publish('decode', 'orphan')
        manifest = orphan.parent.parent / 'complete.json'
        self.publish('personal', 'not an application stage')
        (self.stages / 'user.wav').write_bytes(b'user file')
        (self.root.parent / 'recording.mp3').write_bytes(b'original')
        before = self.snapshot()
        plan = scan_cache(self.root, [])
        self.assertEqual(self.snapshot(), before)
        expected = len(before.pop(orphan)) + len(before.pop(manifest))
        self.assertEqual(plan.available, expected)
        self.assertEqual(plan.count, 2)
        self.assertGreaterEqual(plan.total, plan.available)
        self.assertEqual(clean_cache(self.root, [], plan), expected)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(scan_cache(self.root, []).available, 0)

    def test_protects_undo_history_recordings_and_saved_results(self):
        undo = self.publish('game', 'undo')
        vocals = self.publish('vocals', 'historical')
        decode = self.publish('decode', 'retry')
        saved = self.publish('game', 'saved')
        previous = self.publish('decode', 'previous')
        old = previous.parent.with_name('work-' + 'a' * 32)
        previous.parent.rename(old)
        manifest = old.parent / 'complete.json'
        record = json.loads(manifest.read_text(encoding='utf-8'))
        record['files']['audio']['path'] = old.name + '/original.wav'
        analysis_cache.atomic_json(manifest, record)
        path = str(old / 'original.wav')
        history = dict(audio=dict(original=path), stage_cache=dict(vocals=dict(key=vocals.parent.parent.name)))
        retry = dict(state='interrupted', recording=dict(decode_key=decode.parent.parent.name))
        analysis_cache.atomic_json(self.index, dict(songs=[dict(analysis_versions=dict(mel_bs=history))], jobs=[retry]))
        result = self.root / 'results/analysis-test/index.json'
        result.parent.mkdir()
        analysis_cache.atomic_json(result, dict(songs=[dict(game_notes=str(saved))]))
        extra = {'trash': [[0, dict(game_notes=str(undo))]]}
        before = self.snapshot()
        plan = scan_cache(self.root, extra)
        self.assertEqual(plan.available, 0)
        self.assertEqual(clean_cache(self.root, extra, plan), 0)
        self.assertEqual(self.snapshot(), before)

    def test_confirmation_rechecks_files_and_references_and_never_expands_preview(self):
        pending, undo, changed, replaced = [self.publish('decode', label) for label in ('a', 'b', 'c', 'd')]
        plan = scan_cache(self.root, [])
        self.assertEqual(plan.count, 8)
        self.publish('game', 'added later')
        original = changed.stat()
        changed.write_bytes(b'X')
        os.utime(changed, ns=(original.st_atime_ns, original.st_mtime_ns))
        substitute = self.root / 'other.wav'
        substitute.write_bytes(replaced.read_bytes())
        substitute.replace(replaced)
        analysis_cache.atomic_json(self.index, dict(songs=[], jobs=[dict(state='queued', source=str(pending))]))
        before = self.snapshot()
        self.assertEqual(clean_cache(self.root, [dict(audio=dict(original=str(undo)))], plan), 0)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_manifests_links_and_unlisted_files_are_not_deleted(self):
        escaped = self.publish('decode', 'escape')
        external = self.root.parent / 'original.wav'
        external.write_bytes(escaped.read_bytes())
        manifest = escaped.parent.parent / 'complete.json'
        record = json.loads(manifest.read_text(encoding='utf-8'))
        record['files']['audio']['path'] = os.path.relpath(external, manifest.parent)
        analysis_cache.atomic_json(manifest, record)
        broken = self.publish('game', 'incomplete')
        (broken.parent.parent / 'complete.json').write_bytes(b'{')
        linked = self.publish('vocals', 'linked')
        (self.root.parent / 'song.wav').hardlink_to(linked)
        before = self.snapshot()
        plan = scan_cache(self.root, [])
        self.assertEqual(clean_cache(self.root, [], plan), 0)
        self.assertEqual(self.snapshot(), before)

    def test_unlisted_file_beside_valid_output_survives(self):
        output = self.publish('vocals', 'orphan')
        personal = output.parent / 'personal.wav'
        personal.write_bytes(b'keep')
        plan = scan_cache(self.root, [])
        clean_cache(self.root, [], plan)
        self.assertEqual(personal.read_bytes(), b'keep')

    def test_busy_stage_is_not_cleaned(self):
        output = self.publish('decode', 'in use')
        plan = scan_cache(self.root, [])
        self.assertGreater(plan.available, 0)
        before = self.snapshot()
        with analysis_cache.locked(output.parent.parent / '.lock'):
            self.assertEqual(clean_cache(self.root, [], plan), 0)
        self.assertEqual(self.snapshot(), before)

    def test_unreadable_library_prevents_cleanup(self):
        self.publish('decode', 'possibly in use')
        self.index.write_bytes(b'{')
        with self.assertRaises(ValueError):
            scan_cache(self.root, [])
