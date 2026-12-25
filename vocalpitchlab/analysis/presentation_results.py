"""Prepare reusable note/display data without running any neural models."""
import csv
import hashlib
import io
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile
import numpy as np
from vocalpitchlab.analysis.analysis_cache import stage, digest_file, atomic_json
from vocalpitchlab.analysis.beat_grid import BEATS_VERSION

PRESENTATION_VERSION = 'presentation-v2'
CURVE_CACHE_VERSION = 1
CURVE_FIELDS = ('time', 'midi', 'score')


def parse_curve(data):
    rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline='')))
    times = np.array([float(r['time_seconds']) for r in rows])
    midi = np.array([float(r['midi_float']) if r['midi_float'] else np.nan for r in rows])
    score = np.array([float(r.get('rmvpe_max_salience', r.get('periodicity_or_probability', 0)) or 0) for r in rows])
    if len(times) and (not np.isfinite(times).all() or np.any(np.diff(times) <= 0)):
        raise ValueError('Invalid curve timestamps')
    return times, midi, score


def read_curve(path):
    path = Path(path)
    sidecar = path.with_suffix('.curve.npz')
    data = path.read_bytes()
    identity = hashlib.sha256(data).hexdigest()
    try:
        with sidecar.open('rb') as stream, np.load(stream, allow_pickle=False) as stored:
            if stored['version'].item() == CURVE_CACHE_VERSION and stored['source'].item() == identity:
                arrays = tuple(stored[key] for key in CURVE_FIELDS)
                if arrays[0].ndim == 1 and all(a.dtype == np.float64 and a.shape == arrays[0].shape for a in arrays):
                    return arrays
    except (OSError, ValueError, KeyError, TypeError, EOFError, BadZipFile):
        pass

    arrays = parse_curve(data)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.curve-', suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            np.savez(stream, version=CURVE_CACHE_VERSION, source=identity, **dict(zip(CURVE_FIELDS, arrays)))
        temporary.replace(sidecar)
    except OSError:
        # A read-only imported result is still usable through its CSV.
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return arrays


def prepare(song, *, audio_digests=None):
    from vocalpitchlab.analysis.game_notes import display_cache_path, reconcile_notes, REFINEMENT_VERSION, RECONCILE_SETTINGS
    from vocalpitchlab.analysis.curve_reliability import display_weight, note_evidence, NOTE_EVIDENCE_VERSION as evidence_version, VERSION as display_version
    from vocalpitchlab.analysis.main_notes import extract, current_settings
    curves = song['curves']
    key = next(k for k in ['rmvpe_tracked', 'rmvpe_vocals', 'tuned_vocals', 'crepe_full'] if k in curves)
    raw = display_cache_path(song)
    has_game = raw.is_file()
    signatures = {k: digest_file(curves[k]) for k in [key, 'crepe_full', 'rmvpe_vocals'] if k in curves}
    signature = dict(version=PRESENTATION_VERSION, refinement=REFINEMENT_VERSION, evidence=evidence_version, display=display_version, edge_evidence=1,
                     curves=signatures, game=digest_file(raw) if has_game else None,
                     fallback=current_settings() if not has_game else None, duration=song['duration'], settings=RECONCILE_SETTINGS)

    beats_value, beat_meta = prepare_beats(song)
    # Cascade on the beats key so a BEATS_VERSION bump cannot be swallowed here.
    signature['beats'] = beat_meta['key']

    def build(folder):
        times, midi, tracked_score = read_curve(curves[key])
        scores = []
        for name in ['crepe_full', 'rmvpe_vocals']:
            if name in curves:
                t, _, s = read_curve(curves[name])
                scores.append(np.interp(times, t, s, left=0, right=0) if len(t) else np.zeros(len(times)))
            else:
                scores.append(np.zeros(len(times)))
        c, r = scores
        if key == 'rmvpe_tracked':
            # The auxiliary tracks only cover the normal band. The primary curve
            # carries its own CREPE evidence for accepted peaks beyond that band.
            hz = 440 * np.exp2((midi - 69) / 12)
            outside = (hz < 65) | (hz > 1100)
            c[outside] = tracked_score[outside]
        weight = display_weight(midi, c, r) if len(times) else np.array([])
        evidence = note_evidence(midi, c, r)
        original = json.loads(raw.read_text(encoding='utf-8'))['notes'] if has_game else extract(times, midi)
        notes = reconcile_notes(original, times, midi, reliability=evidence)
        # Copy and bound records; never mutate model output or pitch samples.
        bounded = []
        for item in notes:
            n = dict(item); n['start'] = max(0., float(n['start'])); n['end'] = min(float(song['duration']), float(n['end']))
            if n['end'] <= n['start']:
                continue
            if bounded and n['start'] < bounded[-1]['end'] - 1e-7:
                raise ValueError('Overlapping final note events')
            n.update(duration=round(n['end']-n['start'], 4), note_id=len(bounded)+1)
            n.setdefault('status', 'GAME' if has_game else 'curve_fallback')
            bounded.append(n)
        atomic_json(folder/'notes.json', dict(version=REFINEMENT_VERSION, source='GAME' if has_game else 'curve_fallback', notes=bounded))
        np.savez_compressed(folder/'evidence.npz', time=times, weight=weight, evidence=evidence)
        return dict(notes=folder/'notes.json', evidence=folder/'evidence.npz')

    paths, meta = stage('presentation', signature, build)
    # Loudness depends on audio, not note rules, and can be reused independently.
    audio = Path(song['audio']['vocals'])
    def loudness(folder):
        from vocalpitchlab.ui.plot_support import vocal_loudness, vocal_gain
        t, v = vocal_loudness(audio, folder)
        np.savez_compressed(folder/'loudness.npz', time=t, level=v)
        atomic_json(folder/'gain.json', dict(gain=vocal_gain(song['audio']['original'], audio)))
        return dict(loudness=folder/'loudness.npz', gain=folder/'gain.json')
    # Only the current analysis has verified both files. A separate refresh must hash them again.
    if audio_digests is None:
        original = Path(song['audio']['original'])
        vocal_hash = digest_file(audio)
        original_hash = vocal_hash if audio == original else digest_file(original)
    else:
        vocal_hash, original_hash = audio_digests
    levels, loud_meta = stage('loudness', dict(version='rms-display-v2', audio=vocal_hash, original=original_hash), loudness)
    return dict(version=PRESENTATION_VERSION, refinement=REFINEMENT_VERSION, evidence_version=evidence_version,
                display_version=display_version,
                settings=RECONCILE_SETTINGS, fallback_settings=current_settings() if not has_game else None,
                primary=key, notes=str(paths['notes']), evidence=str(paths['evidence']), loudness=str(levels['loudness']),
                gain=json.loads(levels['gain'].read_text(encoding='utf-8'))['gain'],
                beats=beats_value,
                game_available=has_game, cache=dict(beats=beat_meta, presentation=meta, loudness=loud_meta))


def load(value):
    from vocalpitchlab.analysis.game_notes import REFINEMENT_VERSION, RECONCILE_SETTINGS
    from vocalpitchlab.analysis.main_notes import current_settings
    from vocalpitchlab.analysis.curve_reliability import NOTE_EVIDENCE_VERSION as VERSION, VERSION as display_version
    if value.get('version') != PRESENTATION_VERSION or value.get('refinement') != REFINEMENT_VERSION or value.get('evidence_version') != VERSION or value.get('display_version') != display_version:
        raise ValueError('Presentation needs refresh')
    if value.get('settings')!=RECONCILE_SETTINGS or (not value.get('game_available') and value.get('fallback_settings')!=current_settings()):
        raise ValueError('Note settings changed')
    notes = json.loads(Path(value['notes']).read_text(encoding='utf-8'))['notes']
    with Path(value['evidence']).open('rb') as stream, np.load(stream, allow_pickle=False) as d:
        evidence = (d['time'], d['weight'])
    with Path(value['loudness']).open('rb') as stream, np.load(stream, allow_pickle=False) as d:
        loudness = (d['time'], d['level'])
    for times,values in (evidence,loudness):
        if times.ndim!=1 or values.shape!=times.shape or not np.isfinite(times).all() or not np.isfinite(values).all() or np.any(np.diff(times)<=0):
            raise ValueError('Invalid presentation timeline')
    if not all(np.isfinite([n['start'],n['end'],n['midi']]).all() and 0<=n['start']<n['end'] for n in notes):
        raise ValueError('Invalid presentation note')
    if not all(a['end']<=b['start']+1e-7 for a,b in zip(notes,notes[1:])):
        raise ValueError('Overlapping presentation notes')
    return notes, evidence, loudness


def prepare_beats(song):
    """Cache the shared beat grid from the original recording once per song."""
    original = Path(song['audio']['original'])
    beats_signature = dict(version=BEATS_VERSION, audio=digest_file(original), duration=round(float(song['duration']), 4))
    if song.get('rebuild'):
        beats_signature['rebuild'] = song['rebuild']

    def beats(folder):
        from vocalpitchlab.analysis.beat_grid import detect
        result = detect(original, song['duration'])
        np.savez_compressed(folder/'beats.npz', time=np.zeros(0, float) if result is None else result['time'],
                            accent=np.zeros(0, float) if result is None else result['accent'])
        atomic_json(folder/'tempo.json', dict(version=BEATS_VERSION, bpm=0. if result is None else result['bpm']))
        return dict(beats=folder/'beats.npz', tempo=folder/'tempo.json')

    beat_paths, beat_meta = stage('beats', beats_signature, beats)
    return dict(beats=str(beat_paths['beats']), tempo=str(beat_paths['tempo'])), beat_meta


def load_beats(value):
    """Beat arrays bypass load() so its three-way contract stays untouched.

    A cached failure stores an empty array and bpm=0; that reads back as
    "no beat grid", never as an exception.
    """
    cache = (value or {}).get('beats')
    if not cache:
        return None, None, None
    try:
        with np.load(cache['beats'], allow_pickle=False) as d:
            time = np.asarray(d['time'], float)
            accent = np.asarray(d['accent'], float)
        bpm = float(json.loads(Path(cache['tempo']).read_text(encoding='utf-8'))['bpm'])
    except (OSError, ValueError, KeyError, TypeError):
        return None, None, None
    if not time.size or time.ndim != 1 or accent.shape != time.shape or bpm <= 0:
        return None, None, None
    if not np.isfinite(time).all() or not np.isfinite(accent).all() or np.any(np.diff(time) <= 0):
        return None, None, None
    return time, accent, bpm


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--song-file',required=True);parser.add_argument('--result-file',required=True)
    args=parser.parse_args()
    song=json.loads(Path(args.song_file).read_text(encoding='utf-8'))
    atomic_json(Path(args.result_file),prepare(song))
