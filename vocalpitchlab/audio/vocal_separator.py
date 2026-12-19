"""Local-only high quality separation using the validated pinned RoFormer."""
import sys,os,logging,gc,time
from pathlib import Path
import numpy as np,soundfile as sf

from vocalpitchlab.runtime.paths import APP_ROOT, MODEL_ROOT
ROOT=APP_ROOT
VERSION='mel-kim-87201f4d-adaptive-overlap4-v2'
VOCAL_MODEL = (MODEL_ROOT/'roformer', 'vocals_mel_band_roformer.ckpt', 'vocals_mel_band_roformer.yaml')
HARMONY_MODEL = (MODEL_ROOT/'lead-separation', 'bs_roformer_karaoke_frazer_becruily.ckpt',
                 'config_bs_roformer_karaoke_frazer_becruily.yaml')

def prepare_decoded_mix(instance,path):
    """Pass our decoded float32 stereo audio through upstream validation."""
    audio=instance.vpl_decoded_mix
    instance.input_bit_depth=32;instance.input_subtype='FLOAT'
    return type(instance).prepare_mix(instance,audio)

def available(lead=False):
    folder, checkpoint, config = HARMONY_MODEL if lead else VOCAL_MODEL
    return all(p.is_file() for p in (folder/checkpoint, folder/config,
        ROOT/'vendor/separation-runtime/audio_separator/__init__.py'))

def separate_file(model, source, progress):
    instance = model.model_instance
    if progress is not None:
        # The pinned MDXC loop iterates this schedule once, including its short tail.
        starts = instance._roformer_chunk_starts
        instance._roformer_chunk_starts = lambda *args: progress.iterate(starts(*args))
    try:
        return model.separate(str(source), custom_output_names={'Vocals': 'v'})
    finally:
        if progress is not None:
            del instance._roformer_chunk_starts


def separate(audio,sr,device,folder,lead=False,*,progress=None):
    if not available(lead):raise FileNotFoundError('Separation model/runtime missing')
    if sr!=44100:raise ValueError('RoFormer expects 44100 Hz decoded audio')
    import torch
    from vocalpitchlab.audio.audio_io import ffmpeg_path
    runtime=str(ROOT/'vendor/separation-runtime')
    if sys.path[:1] != [runtime]:sys.path.insert(0,runtime)
    bin_dir=str(Path(ffmpeg_path()).parent)
    if os.environ['PATH'].partition(os.pathsep)[0] != bin_dir:
        os.environ['PATH']=bin_dir+os.pathsep+os.environ['PATH']
    from audio_separator.separator import Separator
    from vocalpitchlab.runtime.resource_policy import limit_analysis_threads, separation_segments, is_oom, clear
    limit_analysis_threads()
    work=Path(folder)/('lead-separation' if lead else 'separation');work.mkdir(exist_ok=True)
    peak=max(abs(float(audio.min())),abs(float(audio.max())))
    gain=min(1.,.95/max(peak,1e-8))
    # Logical filename is used only to name output stems by the pinned runtime.
    # Keep FLOAT-WAV-equivalent rounding, without writing then rereading input.
    source=work/'input.wav';scaled_audio=np.asarray(audio if gain==1 else audio*gain,dtype=np.float32)
    from vocalpitchlab.audio.separation_execution import select, configure_attention, cpu_rotations, precision_failure
    import vocalpitchlab.audio.separation_pool as separation_pool
    policy=select(device);mode=policy['mode']
    attempts=[(device,segment,mode) for segment in separation_segments(device)]
    if device=='cuda':
        if mode=='amp':attempts.append(('cuda',256,'fp32'))
        attempts.append(('cpu',256,'fp32'))
    rejected_amp=False
    for attempt,(target,segment,precision) in enumerate(attempts):
        if rejected_amp and precision=='amp':precision='fp32'
        if target=='cpu' and device=='cuda':
            from vocalpitchlab.runtime.resource_policy import cpu_fallback
            cpu_fallback()
        model=None
        try:
            load_start=time.perf_counter()
            model_dir, filename, _ = HARMONY_MODEL if lead else VOCAL_MODEL
            identity=tuple((str(p.resolve()),p.stat().st_size,p.stat().st_mtime_ns) for p in [model_dir/filename]+sorted(model_dir.glob('*.yaml')))
            key=(target,segment,precision,identity)
            model=separation_pool.take(key)
            reused=model is not None
            params={'batch_size':1,'overlap':4}
            if segment:params.update(segment_size=segment,override_model_segment_size=True)
            if reused:
                model.output_dir=str(work);model.model_instance.output_dir=str(work)
                model.model_instance.model_run.to(torch.device(target))
            else:
                model=Separator(log_level=logging.WARNING,model_file_dir=str(model_dir),output_dir=str(work),
                    output_format='WAV',output_single_stem='Vocals',normalization_threshold=1.,amplification_threshold=0.,
                    use_soundfile=True,mdxc_params=params,use_autocast=precision=='amp')
                model.torch_device=torch.device(target)
                model.load_model(model_filename=filename)
            if precision=='amp':configure_attention(model.model_instance)
            load_seconds=time.perf_counter()-load_start
            from types import MethodType
            model.model_instance.vpl_decoded_mix=scaled_audio
            model.model_instance.prepare_mix=MethodType(prepare_decoded_mix,model.model_instance)
            # WAV/soundfile is fixed here; bypass the generic writer's input-file
            # duration lookup, retaining its validation, normalization and atomic export.
            model.model_instance.write_audio=model.model_instance.write_audio_soundfile
            inference_start=time.perf_counter()
            # Keep upstream atomic export paths below the Windows path limit in
            # long user profiles; the cache already identifies model and input.
            if target=='cpu':
                with cpu_rotations(lead):
                    paths=separate_file(model,source,progress)
            else:
                paths=separate_file(model,source,progress)
            path=Path(paths[0]);path=path if path.is_absolute() else work/path
            separation_seconds=time.perf_counter()-inference_start
            read_start=time.perf_counter()
            voice,rate=sf.read(path,dtype='float32',always_2d=True);voice/=gain
            if voice.shape!=audio.shape or rate!=sr:raise ValueError('Invalid separated audio shape or rate')
            if not np.isfinite(voice).all():raise ValueError('Non-finite separated audio')
            read_seconds=time.perf_counter()-read_start
            cache_start=time.perf_counter()
            separation_pool.put(key,model)
            cache_store_seconds=time.perf_counter()-cache_start
            import json
            (work/'resources.json').write_text(json.dumps(dict(device=target,segment=segment,overlap=4,
                requested_policy=policy,precision=precision,precision_fallback=rejected_amp,
                successful_attempt=attempt+1,model_reused=reused,load_seconds=round(load_seconds,4),
                separation_and_export_seconds=round(separation_seconds,4),read_and_validate_seconds=round(read_seconds,4),
                cache_store_seconds=round(cache_store_seconds,4))))
            return voice
        except (RuntimeError,ValueError) as error:
            separation_pool.clear()
            if is_oom(error):
                print('VPL_RESOURCE: reducing separation window or using CPU',flush=True)
            elif precision=='amp' and precision_failure(error):
                rejected_amp=True
                attempts.insert(attempt+1,(target,segment,'fp32'))
                print('VPL_RESOURCE: separation precision fallback to FP32',flush=True)
            else:raise
            if progress is not None:
                progress.update(0, 0)
        finally:
            del model;clear()
    raise RuntimeError('Separation exhausted allocation retries')
