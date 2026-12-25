"""Sequential JSON-line worker; EOF releases the process and model runtimes."""
import json
import sys
import traceback


def main():
    import vocalpitchlab.audio.separation_pool as separation_pool
    separation_pool.enable()
    try:return run_jobs()
    finally:separation_pool.enable(False)


def run_jobs():
    from vocalpitchlab.analysis.analyze_song import NoAudioTrack, execute
    from vocalpitchlab.analysis.recording import QueuedFileChanged
    for line in sys.stdin:
        job_id=None
        try:
            request=json.loads(line)
            job_id=request['id']
            separation=request.get('separation','mel_bs')
            execute(request['source'],request['result_file'],True,separation,recording=request.get('recording'),
                    stems_only=request.get('stems_only',False),job_id=job_id,expected_signature=request.get('signature'),
                    rebuild=request.get('rebuild',0))
        except (NoAudioTrack, QueuedFileChanged) as error:
            # Input checks fail before inference starts.
            print('VPL_JOB_DONE '+json.dumps(dict(id=job_id,code=1,error=str(error),reusable=True)),flush=True)
            continue
        except (Exception,SystemExit):
            traceback.print_exc()
            print('VPL_JOB_DONE '+json.dumps(dict(id=job_id,code=1)),flush=True)
            # Do not reuse a potentially damaged GPU context after failure.
            return 1
        print('VPL_JOB_DONE '+json.dumps(dict(id=job_id,code=0)),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
