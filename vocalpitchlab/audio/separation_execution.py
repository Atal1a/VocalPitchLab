"""Hardware-adaptive separation execution; model settings stay unchanged."""
from contextlib import contextmanager
from functools import cache, lru_cache

VERSION='amp-sdpa-v1'

def eligible(device,capability,name):
    # GTX Turing variants lack Tensor Cores despite sharing compute capability.
    return device=='cuda' and tuple(capability)>=(7,0) and 'GTX' not in name.upper()

@lru_cache(maxsize=4)
def select(device):
    import torch
    result=dict(policy=VERSION,mode='fp32',capability=None)
    if device!='cuda':return result
    try:
        capability=torch.cuda.get_device_capability()
        result['capability']=list(capability)
        if not eligible(device,capability,torch.cuda.get_device_name()):return result
        with torch.no_grad(),torch.autocast('cuda',dtype=torch.float16):
            x=torch.ones((64,64),device='cuda');y=x@x
            q=torch.ones((1,4,64,32),device='cuda',dtype=torch.float16)
            z=torch.nn.functional.scaled_dot_product_attention(q,q,q)
            torch.cuda.synchronize()
            if not bool(torch.isfinite(y).all() and torch.isfinite(z).all()):return result
        result['mode']='amp'
    except (RuntimeError,NotImplementedError):
        result['mode']='fp32'
    return result

def configure_attention(instance):
    from audio_separator.separator.uvr_lib_v5.roformer.attend import Attend,FlashAttentionConfig
    for module in instance.model_run.modules():
        if isinstance(module,Attend):
            module.cuda_config=FlashAttentionConfig(True,True,True)

@contextmanager
def cpu_rotations(lead):
    """Use the pinned models' full-head FP32 rotary embeddings in the sequential worker."""
    import torch
    from audio_separator.separator.uvr_lib_v5.roformer import bs_roformer, mel_band_roformer
    from audio_separator.separator.uvr_lib_v5.roformer.rotary import _float32_frequencies

    @cache
    def factors(embedding, length):
        # Each pair shares an angle. All layers reuse the same time and frequency embeddings.
        angles = _float32_frequencies(embedding, seq_len=length, device=torch.device('cpu'))[:, ::2]
        return torch.complex(angles.cos(), angles.sin())

    def rotate(embedding, tensor):
        # The packed Q/K projections already contain adjacent real/imaginary pairs.
        pairs = torch.view_as_complex(tensor.unflatten(-1, (-1, 2)))
        return torch.view_as_real(pairs * factors(embedding, tensor.shape[-2])).flatten(-2)

    module = bs_roformer if lead else mel_band_roformer
    original = module._rotate_queries_or_keys
    module._rotate_queries_or_keys = rotate
    try:
        yield
    finally:
        module._rotate_queries_or_keys = original

def precision_failure(error):
    if isinstance(error,NotImplementedError):return True
    message=str(error).lower()
    return any(token in message for token in [
        'no available kernel','no viable backend','not supported for half',
        "not implemented for 'half'",'not supported for float16',
        'cublas_status_not_supported','no kernel image is available',
        'non-finite','nonfinite','contains nan','contains inf'])
