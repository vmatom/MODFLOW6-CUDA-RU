"""Keep libgfortran's locale changes local to the MODFLOW worker thread."""
from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import locale
from pathlib import Path
import sys
import threading


def solve():
    # libgfortran changes LC_NUMERIC around formatted reads. A mixed global
    # locale can fail inside UCRT setlocale during concurrent CUDA activity.
    crt = ctypes.CDLL("ucrtbase.dll")
    if crt._configthreadlocale(1) == -1:  # _ENABLE_PER_THREAD_LOCALE
        raise RuntimeError("Cannot isolate MODFLOW's C runtime locale")
    locale.setlocale(locale.LC_ALL, "C")
    import forward_cuda
    from gpu_devices import resolve
    requested = json.loads(Path("../manifest.json").read_text()).get("device")
    selected, handle = resolve(requested["id"] if requested else None)
    if requested and (selected["name"], selected["id"]) != (requested["name"], requested["id"]):
        raise RuntimeError("The selected GPU changed before the solver started.")
    if selected["backend"] == "cuda" and selected["index"] != 0:
        raise RuntimeError("The selected CUDA device could not be isolated.")
    print("Selected device", selected["id"], flush=True)
    library = Path(__file__).resolve().parents[1] / "libmf6.dll"
    forward_cuda.main(opencl=selected["backend"] == "opencl", opencl_device=handle, library=library)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    # Reserve native stack space for the Fortran package readers.
    threading.stack_size(64 * 1024 * 1024)
    with ThreadPoolExecutor(max_workers=1) as executor:
        executor.submit(solve).result()
