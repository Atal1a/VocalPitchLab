"""Analyze one song through the fixed, cached production pipeline."""
import argparse
import json
import time
from pathlib import Path
from vocalpitchlab.audio import VIDEO_FORMATS
from vocalpitchlab.runtime.paths import DATA_ROOT, prepare
from vocalpitchlab.analysis.analysis_cache import atomic_json, using_cache


class NoAudioTrack(ValueError):
    """The input container has no audio stream to decode."""


def execute(file,result_file=None,standalone=True,separation='mel_bs',*,recording=None,stems_only=False,job_id=None,
            expected_signature=None,rebuild=0):
    prepare()
    # Stage locks expire before downstream stages read their inputs. Keep the
    # whole run protected until its final index and result have been published.
    with using_cache(DATA_ROOT):
        _execute(file, result_file, standalone, separation, recording, stems_only, job_id, expected_signature, rebuild)


def _execute(file, result_file, standalone, separation, recording, stems_only, job_id, expected_signature, rebuild):
    def progress(value, message):
        print('VPL_EVENT '+json.dumps(dict(progress=value, message=message), ensure_ascii=False), flush=True)
    def segment_progress(**event):
        # The separator writes carriage-return progress on the merged stderr stream.
        print('\nVPL_EVENT '+json.dumps(event), flush=True)
    def ready(stems):
        print('VPL_STEMS_READY '+json.dumps(dict(id=job_id, stems=stems), ensure_ascii=False), flush=True)
    def vocals_ready(stems):
        print('VPL_VOCALS_READY '+json.dumps(dict(id=job_id, stems=stems), ensure_ascii=False), flush=True)
    def curve_ready(song):
        print('VPL_CURVE_READY '+json.dumps(dict(id=job_id, song=song), ensure_ascii=False), flush=True)
    source = Path(file)
    if recording is None and source.suffix.lower() in VIDEO_FORMATS:
        from vocalpitchlab.audio.audio_io import audio_stream_count
        tracks = audio_stream_count(source)
        if tracks == 0:
            raise NoAudioTrack("这个文件没有音轨，请换一个文件。")
        if tracks is not None and tracks > 1:
            print('VPL_EVENT '+json.dumps(dict(notice="{name} 包含多条音轨，将自动选择其中一条。"), ensure_ascii=False), flush=True)
    from vocalpitchlab.analysis.production_pipeline import analyze
    song = analyze(source, separation, progress, recording=recording, stems_only=stems_only,
                   stems_ready=ready, segment_progress=segment_progress, curve_ready=curve_ready, vocals_ready=vocals_ready,
                   expected_signature=expected_signature, rebuild=rebuild)
    if stems_only:
        if result_file:
            atomic_json(Path(result_file), dict(stems=song))
        progress(100, '音轨已就绪')
        return
    previous = [] if standalone else sorted((DATA_ROOT/'results').glob('rmvpe-*/index.json'))
    old = json.loads(previous[-1].read_text(encoding='utf-8')) if previous else dict(songs=[])
    prefix = 'analysis-' if standalone else 'rmvpe-'
    folder = DATA_ROOT/'results'/(time.strftime(prefix+'%Y%m%d-%H%M%S')+'-'+str(time.time_ns())[-6:])
    folder.mkdir()
    old['songs'] = [s for s in old['songs'] if s['name'] != song['name']] + [song]
    old['created'] = song['created']
    atomic_json(folder/'resource-metrics.json', song['stage_cache'])
    atomic_json(folder/'index.json', old)
    if result_file:
        atomic_json(Path(result_file), dict(song=song, index=str(folder/'index.json')))
    progress(100, '分析完成，结果已保存')
    print(json.dumps(dict(index=str(folder/'index.json'), song=song['name'], duration=song['duration']), ensure_ascii=False), flush=True)


def main():
    from vocalpitchlab.analysis.production_pipeline import SEPARATION_MODES
    p = argparse.ArgumentParser()
    p.add_argument('file'); p.add_argument('--result-file'); p.add_argument('--standalone', action='store_true')
    p.add_argument('--separation', choices=SEPARATION_MODES, default='mel_bs')
    p.add_argument('--stems-only', action='store_true')
    p.add_argument('--recording', type=json.loads)
    p.add_argument('--rebuild', type=int, default=0)
    args = p.parse_args()
    execute(args.file,args.result_file,args.standalone,args.separation,recording=args.recording,stems_only=args.stems_only,
            rebuild=args.rebuild)


if __name__ == '__main__':
    main()
