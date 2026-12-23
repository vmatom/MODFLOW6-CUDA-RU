"""Compile the bundled CUDA source with NVRTC from the local PyTorch installation."""
import ctypes as C
from pathlib import Path
import time
import numpy as np
from calibration import require

P=C.c_void_p


def compile_kernel(torch):
    nv=C.WinDLL(str(Path(torch.__file__).parent/'lib/nvrtc64_120_0.dll'))
    driver=C.WinDLL('nvcuda.dll')
    source=Path(__file__).with_name('particle_track.cu').read_bytes()
    prog=P()
    def check(rc):
        if rc:raise RuntimeError(f'Ошибка CUDA {rc}')
    check(nv.nvrtcCreateProgram(C.byref(prog),source,b'particle_track.cu',0,None,None))
    try:
        major,minor=torch.cuda.get_device_capability()
        arch=f'--gpu-architecture=compute_{min(90,major*10+minor)}'.encode()
        opts=(C.c_char_p*2)(arch,b'--fmad=false')
        code=nv.nvrtcCompileProgram(prog,2,opts)
        size=C.c_size_t()
        if code:
            nv.nvrtcGetProgramLogSize(prog,C.byref(size))
            msg=C.create_string_buffer(size.value)
            nv.nvrtcGetProgramLog(prog,msg)
            raise RuntimeError(msg.value.decode(errors='replace')[:700])
        check(nv.nvrtcGetPTXSize(prog,C.byref(size)))
        ptx=C.create_string_buffer(size.value)
        check(nv.nvrtcGetPTX(prog,ptx))
    finally:nv.nvrtcDestroyProgram(C.byref(prog))
    module=P()
    fn=P()
    check(driver.cuModuleLoadData(C.byref(module),ptx))
    check(driver.cuModuleGetFunction(C.byref(fn),module,b'follow'))
    return driver,module,fn


def compute(c,metrics):
    start=time.perf_counter()
    import torch
    torch.cuda.init()
    torch.empty(1,device='cuda')
    driver,module,fn=compile_kernel(torch)
    stream=torch.cuda.current_stream()
    cap=min(4096,2*(c.g['NLAY']+c.g['NROW']+c.g['NCOL'])+10)
    free,total=torch.cuda.mem_get_info()
    static=c.geometry.nbytes+c.nb.nbytes+c.sink.nbytes
    block=min(16384,(min(256*2**20,int(free*.5)-static))//(cap*48+64))
    require(block>=1 and free>512*2**20,'Недостаточно свободной VRAM')
    metrics.update(device=torch.cuda.get_device_name(),cuda_version=torch.version.cuda,backend='CUDA NVRTC FP64',
                   kernel='follow',threads_per_block=128,blocks=0,launches=0,particles_on_gpu=0,
                   setup_s=time.perf_counter()-start,h2d_s=0.,d2h_s=0.,kernel_s=0.,capacity=cap)
    before,after=(torch.cuda.Event(enable_timing=True) for _ in range(2))
    try:
        t=time.perf_counter()
        domain=[torch.from_numpy(np.ascontiguousarray(x)).cuda() for x in (c.geometry,c.nb,c.sink)]
        torch.cuda.synchronize()
        metrics['h2d_s']+=time.perf_counter()-t
        for i in range(0,len(c.points),block):
            part=c.points[i:i+block]
            n=len(part)
            out=torch.empty((n,cap,6),device='cuda',dtype=torch.float64)
            count=torch.empty(n,device='cuda',dtype=torch.int32)
            t=time.perf_counter()
            seed=torch.from_numpy(np.ascontiguousarray(part)).cuda()
            torch.cuda.synchronize()
            metrics['h2d_s']+=time.perf_counter()-t
            args=[P(v.data_ptr()) for v in [*domain,seed,out,count]]+[C.c_int(n),C.c_int(cap)]
            argp=(P*len(args))(*(C.addressof(a) for a in args))
            grid=(n+127)//128
            before.record(stream)
            rc=driver.cuLaunchKernel(fn,grid,1,1,128,1,1,0,P(stream.cuda_stream),argp,None)
            require(rc==0,f'Не запущено ядро CUDA, код {rc}')
            after.record(stream)
            after.synchronize()
            metrics['kernel_s']+=before.elapsed_time(after)/1000
            metrics['launches']+=1
            metrics['blocks']+=grid
            metrics['particles_on_gpu']+=n
            t=time.perf_counter()
            counts=count.cpu().numpy()
            events=out.cpu().numpy()
            metrics['d2h_s']+=time.perf_counter()-t
            bad=np.flatnonzero(counts<2)
            if len(bad):
                why={-1:'лимит пересечений',-2:'время до грани',-3:'точка стагнации',-4:'шаг времени',
                     -5:'точное попадание в ребро',-6:'выход за грань',-7:'внешняя граница без условия стока'}
                raise ValueError(f'Частица {i+bad[0]+1} — '+why.get(int(counts[bad[0]]),'ошибка интегрирования'))
            mask=np.arange(cap)<counts[:,None]
            yield np.column_stack((np.repeat(np.arange(i+1,i+n+1),counts),events[mask]))
            del out,count,seed
    finally:driver.cuModuleUnload(module)
