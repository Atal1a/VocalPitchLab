"""Conservative resource policy; only allocation failures trigger retries."""
import os,gc
_configured=False
_hardware=None

def cpu_fallback():
    import json
    print('VPL_EVENT '+json.dumps(dict(computeStatus='显存不足，部分阶段使用 CPU，分析较慢'),ensure_ascii=False),flush=True)

def hardware(replay=False):
    global _hardware
    if _hardware is None:
        from vocalpitchlab.runtime.hardware_check import probe
        _hardware=probe()
        replay=True
    if replay:
        import json
        status='GPU 加速' if _hardware['device']=='cuda' else 'CPU 分析较慢：'+_hardware['reason']
        print('VPL_EVENT '+json.dumps(dict(hardware=_hardware,computeStatus=status),ensure_ascii=False),flush=True)
    return _hardware
def request_cpu_performance():
    """Request HighQoS only for a mains-powered CPU worker managed by Windows."""
    if os.name != 'nt':
        return False
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [('ac', ctypes.c_ubyte), ('battery', ctypes.c_ubyte),
                    ('percent', ctypes.c_ubyte), ('saver', ctypes.c_ubyte),
                    ('remaining', ctypes.c_uint32), ('lifetime', ctypes.c_uint32)]

    class Throttling(ctypes.Structure):
        _fields_ = [('version', ctypes.c_uint32), ('control', ctypes.c_uint32), ('state', ctypes.c_uint32)]

    kernel = ctypes.windll.kernel32
    power = PowerStatus()
    if not kernel.GetSystemPowerStatus(ctypes.byref(power)) or power.ac != 1 or power.saver:
        return False
    process = ctypes.c_void_p(-1)  # Current process pseudo-handle.
    process_power_throttling = 4
    execution_speed = 1
    policy = Throttling(1, 0, 0)
    if not kernel.GetProcessInformation(process, process_power_throttling, ctypes.byref(policy), ctypes.sizeof(policy)):
        return False
    if policy.control & execution_speed:
        return False  # Respect an explicit process policy, including efficiency mode.
    policy.control |= execution_speed
    policy.state &= ~execution_speed
    return bool(kernel.SetProcessInformation(process, process_power_throttling, ctypes.byref(policy), ctypes.sizeof(policy)))

def device():
    global _configured
    import torch
    selected=hardware()['device']
    if selected=='cpu' and not _configured:
        request_cpu_performance()
        _configured=True
    if selected=='cuda' and not _configured:
        limit=float(os.environ.get('VPL_CUDA_MEMORY_GIB','0'))
        if limit>0:torch.cuda.set_per_process_memory_fraction(min(1,limit*1024**3/torch.cuda.get_device_properties(0).total_memory))
        _configured=True
    return selected
def is_oom(error):
    import torch
    return isinstance(error,torch.cuda.OutOfMemoryError) or ('cuda' in str(error).lower() and 'out of memory' in str(error).lower())
def clear():
    import torch
    gc.collect()
    if torch.cuda.is_available():torch.cuda.empty_cache()

def limit_analysis_threads():
    import torch
    if torch.get_num_threads() > 4:
        torch.set_num_threads(4)

def batches(dev):
    if dev=='cpu':return [32]
    import torch
    free,_=torch.cuda.mem_get_info()
    start=256 if free>=8*1024**3 else 64
    return [start,32,8]
def separation_segments(dev):
    if dev=='cpu':return [256]
    import torch
    free,_=torch.cuda.mem_get_info()
    return [None,512,256] if free>=8*1024**3 else [512,256]

def overlap_game(dev,duration,available_bytes=None,cpu_count=None):
    """Allow one CPU note worker beside GPU pitch inference on roomy hosts."""
    if dev!='cuda' or ((os.cpu_count() or 1) if cpu_count is None else cpu_count)<8:return False
    if available_bytes is None:
        if os.name!='nt':return False
        import ctypes
        class MemoryStatus(ctypes.Structure):
            _fields_=[('length',ctypes.c_ulong),('load',ctypes.c_ulong)]+[(name,ctypes.c_ulonglong) for name in
                ['total_phys','avail_phys','total_page','avail_page','total_virtual','avail_virtual','extended']]
        status=MemoryStatus();status.length=ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):return False
        available_bytes=status.avail_phys
    return available_bytes>=8*1024**3+4*duration*44100*2*4
