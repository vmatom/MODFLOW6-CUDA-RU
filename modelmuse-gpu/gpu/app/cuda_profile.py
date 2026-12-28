"""Windows CUDA profile selection. No torch import until the runtime check."""
import ctypes as C
import os
from pathlib import Path
import sys

VERSIONS = {"cu121": "2.5.1+cu121", "cu128": "2.11.0+cu128"}
RUNTIMES = {"cu121": "12.1", "cu128": "12.8"}
FRESH = "Extract the archive to a new folder. The existing environment was left intact."
DRIVER = "Update the NVIDIA driver for this card and run Check.cmd."


def detect():
    """Inspect the first visible device via CUDA Driver API, including CUDA_VISIBLE_DEVICES."""
    dll = Path(os.environ["SystemRoot"]) / "System32/nvcuda.dll"
    drv = C.WinDLL(str(dll))
    def call(name, *args):
        rc = getattr(drv, name)(*args)
        if rc:
            raise RuntimeError(f"{name} ({rc}). {DRIVER}")
    api, dev, major, minor = (C.c_int() for _ in range(4))
    buf = C.create_string_buffer(256)
    call("cuInit", 0)
    call("cuDriverGetVersion", C.byref(api))
    call("cuDeviceGet", C.byref(dev), 0)
    call("cuDeviceGetName", buf, len(buf), dev)
    call("cuDeviceComputeCapability", C.byref(major), C.byref(minor), dev)
    info = {"gpu": buf.value.decode(errors="replace"), "sm": 10*major.value + minor.value,
            "driver_api": api.value}
    try:
        ver = C.create_string_buffer(80)
        nvml = C.WinDLL(str(dll.with_name("nvml.dll")))
        if nvml.nvmlInit_v2() == 0:
            try:
                if nvml.nvmlSystemGetDriverVersion(ver, len(ver)) == 0:
                    info["driver"] = ver.value.decode(errors="replace")
            finally:
                nvml.nvmlShutdown()
    except (AttributeError, OSError):
        pass  # Telemetry is optional.
    return info


def choose(request, sm, installed=None):
    if request not in ("auto", *VERSIONS):
        raise ValueError("MF6_CUDA = auto / cu121 / cu128")
    old = next((key for key, version in VERSIONS.items() if installed == version), None)
    selected = request if request != "auto" else ("cu128" if sm >= 100 else old or "cu121")
    if sm >= 100 and selected != "cu128":
        raise ValueError(f"sm_{sm} requires Start.cmd --cu128. {FRESH}")
    if installed and old != selected:
        raise ValueError(f"torch {installed} → {VERSIONS[selected]}. {FRESH}")
    return selected


def compatible(sm, archs, runtime, driver_api):
    if runtime not in RUNTIMES.values():
        raise RuntimeError(f"CUDA {runtime}. Use the pinned build. {FRESH}")
    if sm >= 100 and (runtime != "12.8" or f"sm_{sm}" not in archs):
        raise RuntimeError(f"sm_{sm} / CUDA {runtime} / {archs}. Requires Start.cmd --cu128. {FRESH}")
    # CUDA 12.1 can run Ada (8.9) with the native 8.6 binary.
    if not any(f"sm_{x}" in archs for x in range(sm//10 * 10, sm+1)):
        raise RuntimeError(f"No compatible CUDA kernel sm_{sm} / {archs}")
    if driver_api < (12080 if runtime == "12.8" else 12000):
        raise RuntimeError(f"Driver API {driver_api}, CUDA {runtime}. {DRIVER}")


def require_cuda(torch, expected=None):
    try:
        dev = detect()
        torch.cuda.init()
    except (OSError, RuntimeError, AssertionError) as exc:
        raise RuntimeError(f"{DRIVER} {exc}") from exc
    version = str(torch.__version__)
    runtime = torch.version.cuda
    if expected and (version != VERSIONS[expected] or runtime != RUNTIMES[expected]):
        raise RuntimeError(f"{expected} / torch {version} / CUDA {runtime}. {FRESH}")
    major, minor = torch.cuda.get_device_capability()
    if dev["sm"] != 10*major + minor:
        raise RuntimeError("CUDA device 0 / torch.cuda.current_device()")
    archs = torch.cuda.get_arch_list()
    compatible(dev["sm"], archs, runtime, dev["driver_api"])
    return dict(dev, torch=version, cuda=runtime, archs=archs)


def probe(expected=None):
    import torch
    info = require_cuda(torch, expected)
    print(info, flush=True)
    x = torch.arange(1, 5, device="cuda", dtype=torch.float64)
    if x.dot(x).item() != 30.:
        raise RuntimeError("FP64 dot")
    with torch.sparse.check_sparse_tensor_invariants():
        a = torch.sparse_csr_tensor([0, 2, 3], [0, 1, 1], [2., -1., 3.],
                                    size=(2, 2), device="cuda", dtype=torch.float64)
    if a.mv(x[:2]).tolist() != [0., 6.]:
        raise RuntimeError("FP64 CSR SpMV")
    print("CUDA FP64 + CSR OK", flush=True)
    return info


if __name__ == "__main__":
    if sys.argv[1:] == ["--pest"]:
        import scipy
        for name in ("libmf6.dll", "aggregate.dll"):
            C.CDLL(str(Path(__file__).resolve().parent / "build/windows" / name))
        probe()
    else:
        probe(sys.argv[1] if len(sys.argv) > 1 else None)
