"""NVRTC for the installed Windows torch wheel. No toolkit search via PATH."""
import ctypes as C
import os
from pathlib import Path

from cuda_profile import require_cuda


def check(rc, op):
    if rc:
        raise RuntimeError(f"{op} (ошибка CUDA {rc}). Check.cmd")


def compiler(torch):
    directory = Path(torch.__file__).resolve().parent / "lib"
    # NVIDIA keeps the Windows NVRTC ABI file name stable across CUDA 12.x.
    path = directory / "nvrtc64_120_0.dll"
    suffix = torch.version.cuda.replace(".", "")
    builtins = directory / f"nvrtc-builtins64_{suffix}.dll"
    for f in (path, builtins):
        if not f.is_file():
            raise RuntimeError(f"Отсутствует {f}. Start.cmd --repair")
    nv = C.WinDLL(str(path))
    major, minor, n = C.c_int(), C.c_int(), C.c_int()
    check(nv.nvrtcVersion(C.byref(major), C.byref(minor)), "nvrtcVersion")
    if f"{major.value}.{minor.value}" != torch.version.cuda:
        raise RuntimeError(f"NVRTC {major.value}.{minor.value} / CUDA {torch.version.cuda}. Start.cmd --repair")
    check(nv.nvrtcGetNumSupportedArchs(C.byref(n)), "nvrtcGetNumSupportedArchs")
    targets = (C.c_int * n.value)()
    check(nv.nvrtcGetSupportedArchs(targets), "nvrtcGetSupportedArchs")
    return nv, tuple(targets)


def compile_image(torch, source, flags, sm, *, cubin=False):
    nv, supported = compiler(torch)
    if sm not in supported:
        raise RuntimeError(f"NVRTC {torch.version.cuda} / sm_{sm}. Доступны {supported}")
    target = f"{'sm' if cubin else 'compute'}_{sm}"
    args = [f"--gpu-architecture={target}", *flags]
    opts = (C.c_char_p * len(args))(*(arg.encode() for arg in args))
    prog = C.c_void_p()
    size = C.c_size_t()
    check(nv.nvrtcCreateProgram(C.byref(prog), source.read_bytes(), source.name.encode(),
                                0, None, None), "nvrtcCreateProgram")
    try:
        if nv.nvrtcCompileProgram(prog, len(opts), opts):
            check(nv.nvrtcGetProgramLogSize(prog, C.byref(size)), "nvrtcGetProgramLogSize")
            log = C.create_string_buffer(size.value)
            check(nv.nvrtcGetProgramLog(prog, log), "nvrtcGetProgramLog")
            raise RuntimeError(f"{source.name} / {target} " + log.value.decode(errors="replace")[:1400])
        kind = "CUBIN" if cubin else "PTX"
        check(getattr(nv, "nvrtcGet"+kind+"Size")(prog, C.byref(size)), "nvrtcGet"+kind+"Size")
        image = C.create_string_buffer(size.value)
        check(getattr(nv, "nvrtcGet"+kind)(prog, image), "nvrtcGet"+kind)
        return image.raw
    finally:
        nv.nvrtcDestroyProgram(C.byref(prog))


def load(torch, source, *flags):
    sm = require_cuda(torch)["sm"]
    torch.empty(1, device="cuda")  # Make the primary context current on this thread.
    image = compile_image(torch, source, flags, sm)
    driver = C.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32/nvcuda.dll"))
    module = C.c_void_p()
    check(driver.cuModuleLoadData(C.byref(module), image), f"cuModuleLoadData / {source.name} / compute_{sm}")
    return driver, module
