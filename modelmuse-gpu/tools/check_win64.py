"""Fail before packaging an absent, stock or wrong-architecture GUI."""
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]


def check(path, gui=False):
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError(f"Not a Windows binary: {path.name}")
        stream.seek(60)
        offset, = struct.unpack("<I", stream.read(4))
        stream.seek(offset)
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError(f"Expected an x64 binary: {path.name}")
        stream.seek(offset + 24)
        if stream.read(2) != b"\x0b\x02":
            raise ValueError(f"Expected PE32+ format: {path.name}")
        if gui and b"btnRunGPU" not in stream.read():
            raise ValueError("The native GPU button is missing from the compiled form.")
    print("x64 OK", path.name)


if __name__ == "__main__":
    try:
        if "--solver-only" not in sys.argv:
            check(ROOT / "bin/ModelMuse_GPU.exe", gui=True)
        if "--gui-only" not in sys.argv:
            for rel in ("bin/ModelMonitor.exe", "gpu/solver/mf6.exe", "gpu/solver/libmf6.dll",
                        "gpu/runtime/python.exe", "gpu/runtime/python311.dll"):
                check(ROOT / rel)
            for rel in ("gpu/app/forward_cuda.py", "gpu/app/opencl_amd.py", "gpu/solver/src/launch.py",
                        "gpu/solver/src/worker.py", "gpu/solver/src/gpu_devices.py",
                        "gpu/runtime/Lib/site-packages/torch/lib/torch_cuda.dll", "bin/Help/ModelMuse.chm"):
                if not (ROOT / rel).is_file():
                    raise ValueError(f"Missing file: {rel}")
    except (OSError, ValueError, struct.error) as error:
        raise SystemExit(f"Build incomplete. {error}")
