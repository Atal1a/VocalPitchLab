"""Inventory and reclaim published analysis outputs with no remaining references."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from vocalpitchlab.analysis.analysis_cache import analysis_active, cleanup_lock, digest_file, locked, stage_key


# The file set and names must agree with the producer, not just the manifest.
_OUTPUTS = {
    'decode': {'audio': 'original.wav'},
    'vocals': {'audio': 'vocals.wav'},
    'lead': {'audio': 'vocals.wav'},
    'game': {'notes': 'game.json'},
    'crepe-full': {'curve': 'full.csv', 'edges': 'edges.npz'},
    'rmvpe': {'raw': 'rmvpe.csv', 'tracked': 'tracked.csv'},
    'presentation': {'notes': 'notes.json', 'evidence': 'evidence.npz'},
    'loudness': {'loudness': 'loudness.npz', 'gain': 'gain.json'},
    'beats': {'beats': 'beats.npz', 'tempo': 'tempo.json'},
    'harmony': {'audio': 'harmony.wav'},
    'instrumental': {'audio': 'instrumental.wav'},
}
_KEY = re.compile('[a-f0-9]{64}')
_WORK = re.compile(r'(?:w-[a-z0-9_]{8}|work-[a-f0-9]{32})')


@dataclass(frozen=True)
class _File:
    path: Path
    size: int
    modified: int
    identity: int
    digest: str


@dataclass(frozen=True)
class CachePlan:
    usage: tuple
    candidates: tuple

    @property
    def total(self):
        return sum(used for used, _ in self.usage)

    @property
    def available(self):
        return sum(size for _, size in self.usage)

    @property
    def count(self):
        return sum(len(files) for files in self.candidates)


def _link(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _directory(path):
    info = path.lstat()
    if _link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError('Invalid cache directory')


def _regular(path):
    info = path.lstat()
    if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Not a private cache file')
    return info


def _indexes(folder, stages):
    # The worker also publishes historical indexes separate from the live library.
    with os.scandir(folder) as entries:
        for entry in entries:
            path = Path(entry.path)
            if path == stages:
                continue
            name = entry.name.lower()
            if name in ('index.json', 'index.backup.json') or name.endswith('-result.json'):
                yield path
            elif entry.is_dir(follow_symlinks=False):
                _directory(path)
                yield from _indexes(path, stages)


def _references(root, extra):
    library = root / 'library'
    results = root / 'results'
    _directory(library)
    _directory(results)
    protected = set()

    def collect(value):
        if isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                collect(item)
        elif isinstance(value, str):
            # Includes stage_cache, decode_key, presentation.cache, old absolute
            # paths in relocated libraries, and every saved analysis version.
            keys = _KEY.findall(value.lower())
            protected.update(keys)
            if not keys and ('/' in value or '\\' in value):
                path = Path(value)
                if path.is_absolute():
                    # A linked source or Windows short path can hide the stage key.
                    protected.update(_KEY.findall(str(path.resolve()).lower()))

    collect(extra)
    main = library / 'index.json'
    found = False
    for folder in (library, results):
        for path in _indexes(folder, results / 'stages'):
            if _link(path.lstat()):
                raise ValueError('Redirected index')
            record = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(record, dict):
                raise ValueError('Invalid result record')
            if path.name.lower() in ('index.json', 'index.backup.json'):
                if not isinstance(record.get('songs'), list) or not isinstance(record.get('jobs', []), list):
                    raise ValueError('Invalid library index')
            found |= path == main
            collect(record)
    if not found:
        raise ValueError('Missing library index')
    return protected


def _size(folder):
    total = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name == '.lock':
                continue
            info = entry.stat(follow_symlinks=False)
            if _link(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                total += _size(Path(entry.path))
            elif stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def _verified(folder, interrupted):
    manifest = folder / 'complete.json'
    info = _regular(manifest)
    raw = manifest.read_bytes()
    record = json.loads(raw)
    signature, files = record['signature'], record['files']
    if not isinstance(signature, dict) or stage_key(signature) != folder.name:
        return ()
    expected = _OUTPUTS[folder.parent.name]
    if not isinstance(files, dict) or files.keys() != expected.keys():
        return ()
    verified = []
    for role, filename in expected.items():
        item = files[role]
        if not isinstance(item, dict) or not isinstance(item.get('path'), str):
            return ()
        work, name = item['path'].split('/')
        if name != filename or not _WORK.fullmatch(work):
            return ()
        path = folder / work / name
        _directory(path.parent)
        details = _regular(path)
        if details.st_size != item['size'] or not details.st_size:
            return ()
        digest = digest_file(path, interrupted)
        if not digest or digest != item['sha256']:
            return ()
        verified.append(_File(path, details.st_size, details.st_mtime_ns, details.st_ino, digest))
    verified.append(_File(manifest, info.st_size, info.st_mtime_ns, info.st_ino, hashlib.sha256(raw).hexdigest()))
    return tuple(verified)


def scan_cache(root, extra, interrupted=lambda: False):
    """Return a read-only preview. Unverified data counts towards usage only."""
    protected = _references(root, extra)
    stages = root / 'results' / 'stages'
    used, available, candidates = [0] * 3, [0] * 3, []
    if stages.exists():
        _directory(stages)
        for name in _OUTPUTS:
            group = 0 if name == 'decode' else 1 if name in ('lead', 'vocals') else 2
            base = stages / name
            if not base.exists():
                continue
            _directory(base)
            for folder in base.iterdir():
                if interrupted():
                    raise InterruptedError()
                if not _KEY.fullmatch(folder.name):
                    continue
                try:
                    _directory(folder)
                    used[group] += _size(folder)
                    if folder.name in protected:
                        continue
                    lock = folder / '.lock'
                    _regular(lock)
                    with locked(lock, blocking=False):
                        files = _verified(folder, interrupted)
                    if files:
                        candidates.append(files)
                        available[group] += sum(item.size for item in files)
                except (OSError, ValueError, KeyError, TypeError):
                    # A busy, incomplete or malformed stage is never a candidate.
                    continue
    return CachePlan(tuple(zip(used, available)), tuple(candidates))


def clean_cache(root, extra, plan, interrupted=lambda: False):
    """Recheck references and file identities. Never expand a confirmed plan."""
    with cleanup_lock(root, wait=False) as acquired:
        if not acquired or analysis_active(root):
            return 0
        return _clean_locked(root, extra, plan, interrupted)


def _clean_locked(root, extra, plan, interrupted):
    protected = _references(root, extra)
    stages = root / 'results' / 'stages'
    removed = 0
    for files in plan.candidates:
        if interrupted():
            break
        folder = files[-1].path.parent
        if folder.name in protected or folder.parent.parent != stages or folder.parent.name not in _OUTPUTS:
            continue
        try:
            for parent in (root / 'results', stages, folder.parent, folder):
                _directory(parent)
            lock = folder / '.lock'
            _regular(lock)
            with locked(lock, blocking=False):
                if _verified(folder, interrupted) != files or interrupted():
                    continue
                for item in files:
                    _directory(item.path.parent)
                    info = _regular(item.path)
                    if (info.st_size, info.st_mtime_ns, info.st_ino) != (item.size, item.modified, item.identity):
                        break
                    item.path.unlink()
                    removed += item.size
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return removed
