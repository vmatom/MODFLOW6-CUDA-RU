"""Run real kernels on the current GPU. Optional offline target compile is a separate check."""
from pathlib import Path
from types import SimpleNamespace
import argparse
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
sys.path.insert(0, str(APP))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rtx50", action="store_true")
    parser.add_argument("--compile-120", action="store_true")
    args = parser.parse_args()
    import numpy as np
    import torch
    from scipy.sparse import csr_matrix
    from cuda_profile import probe
    from cuda_nvrtc import compile_image
    from particle_cuda import compute
    from torch_solver import solve_cuda
    torch.set_num_threads(1)
    dev = probe("cu128" if args.rtx50 or args.compile_120 else None)
    if args.rtx50 and (dev["sm"] != 120 or "RTX 50" not in dev["gpu"].upper()):
        raise RuntimeError("Требуется RTX 50. Обнаружена " + dev["gpu"])
    if args.compile_120 or args.rtx50:
        for file, flags in [("particle_track", ["--fmad=false"]),
                            ("wet_assembly", ["--fmad=false"]),
                            ("newton_assembly", ["--fmad=false"]),
                            ("transient_pcg", ["-DN=4099", "-DWIDTH=3", "-DBLOCK=128"])]:
            source = APP / (file+".cu")
            ptx = compile_image(torch, source, flags, 120)
            cubin = compile_image(torch, source, flags, 120, cubin=True)
            if b".target sm_120" not in ptx or not cubin.startswith(b"\x7fELF"):
                raise RuntimeError(file)
            print(file, "sm_120 только компиляция PTX / CUBIN", len(ptx), len(cubin))
    for solver, rows in (("pcg", [[4., -1.], [-1., 3.]]),
                         ("bicgstab", [[4., -1.], [-2., 3.]])):
        mat = csr_matrix(rows)
        expected = np.array([1.5, -2.25])
        x, it, flags = solve_cuda(mat, mat @ expected, 1e-10)
        if flags[:2] != ["torch.cuda", solver] or it <= 0 or "torch.float64" not in flags:
            raise RuntimeError(flags)
        np.testing.assert_allclose(x, expected, atol=1e-10, rtol=0)
        print(dev["gpu"], flags, "OK")
    # Two unit cubes. At vx = 0.5 the first face is reached in 1.5 time units.
    data = SimpleNamespace(g=dict(NLAY=1, NROW=1, NCOL=2),
        geometry=np.array([[i, i+1, 0, 1, 0, 1, .5, .5, 0, 0, 0, 0] for i in range(2)], np.float64),
        nb=np.array([[-1, 1, -1, -1, -1, -1], [0, -1, -1, -1, -1, -1]], np.int32),
        sink=np.array([0, 1], np.int32),
        points=np.tile([.25, .5, .5, 2., 0.], (257, 1)))
    metrics = {}
    rows = np.vstack(list(compute(data, metrics)))
    if metrics["particles_on_gpu"] != 257 or rows.shape != (771, 7):
        raise RuntimeError(metrics)
    np.testing.assert_array_equal(rows[:,0], np.repeat(np.arange(1,258),3))
    np.testing.assert_array_equal(rows[2::3,1:], np.tile([1.,.5,.5,3.5,1,5], (257,1)))
    print("PRT CUDA FP64", dev["gpu"], "257/257 OK", flush=True)


if __name__ == "__main__":
    main()
