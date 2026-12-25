"""Lazy per-track GAME notes and presentation generation in a background worker."""
import argparse
import json
from pathlib import Path

from vocalpitchlab.analysis.analysis_cache import digest_file, stage, atomic_json


def track_of(song, track_id):
    track = (song.get('tracks') or {}).get(track_id)
    if not track:
        raise ValueError('Unknown track')
    audio = Path(track.get('audio') or '')
    if not audio.is_file():
        raise FileNotFoundError('Track audio is missing')
    if not track.get('curves'):
        raise ValueError('Track pitch curves are missing')
    return track


def extract_notes(song, track_id):
    """Return a JSON-mergeable patch for one track; other tracks stay untouched."""
    from vocalpitchlab.analysis.game_notes import GameNotes, VERSION
    track = track_of(song, track_id)
    audio_digest = track.get('audio_sha256') or digest_file(track['audio'])
    duration = float(song['duration'])

    def game(folder):
        import soundfile as sf
        audio, sr = sf.read(track['audio'], dtype='float32', always_2d=True)
        notes = GameNotes().transcribe(audio, sr)
        if (not all(0 <= n['start'] < n['end'] <= duration+.001 for n in notes)
                or not all(a['end'] <= b['start'] for a, b in zip(notes, notes[1:]))):
            raise ValueError('Invalid GAME note events')
        atomic_json(folder/'game.json', dict(version=VERSION, notes=notes))
        return dict(notes=folder/'game.json')

    game_paths, game_meta = stage('game', dict(input=audio_digest, version=VERSION), game)
    original = Path(song['audio']['original'])
    if Path(track['audio']).resolve() == original.resolve():
        original_digest = audio_digest
    else:
        original_digest = song.get('stage_cache', {}).get('decode', {}).get('content', {}).get('audio') or digest_file(original)
    pseudo = dict(duration=song['duration'], curves=track['curves'],
                  audio=dict(original=str(original), vocals=track['audio']),
                  game_notes=str(game_paths['notes']), game_notes_version=VERSION)
    from vocalpitchlab.analysis.presentation_results import prepare
    value = prepare(pseudo, audio_digests=(audio_digest, original_digest))
    return dict(track_id=track_id, audio_sha256=audio_digest, notes=value['notes'], presentation=value,
                game=game_meta, status='notes', error=None)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--song-file', required=True)
    parser.add_argument('--track', required=True)
    parser.add_argument('--result-file', required=True)
    args = parser.parse_args(argv)
    try:
        song = json.loads(Path(args.song_file).read_text(encoding='utf-8'))
        patch = extract_notes(song, args.track)
    except Exception as error:
        atomic_json(Path(args.result_file), dict(track_id=args.track, error=str(error) or type(error).__name__,
                                                 status='failed', failed=True))
        return 1
    atomic_json(Path(args.result_file), patch)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
