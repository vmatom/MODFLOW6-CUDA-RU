"""CUDA graph PCG for transient, strictly diagonally dominant DISV systems.

Only connectivity and scratch buffers persist across solves. A new matrix and
residual are uploaded on every call. Unsupported systems use GraphSolver.
"""
import ctypes as C
from pathlib import Path
import time

import numpy as np
import torch
from scipy.sparse import csr_matrix

P = C.c_void_p
BLOCK = 128
BATCH = 32
LIMIT = 320


def _check(code):
    if code:
        raise RuntimeError(f"CUDA error {code}")


def _compile(n, width):
    return compile_nvrtc(Path(__file__).with_suffix(".cu"),
                         f"-DN={n}", f"-DWIDTH={width}", f"-DBLOCK={BLOCK}")


def compile_nvrtc(source, *flags):
    nv = C.WinDLL(str(Path(torch.__file__).parent / "lib/nvrtc64_120_0.dll"))
    driver = C.WinDLL("nvcuda.dll")
    src = source.read_bytes()
    prog = P()
    _check(nv.nvrtcCreateProgram(C.byref(prog), src, source.name.encode(), 0, None, None))
    try:
        major, minor = torch.cuda.get_device_capability()
        options = (C.c_char_p * (1 + len(flags)))(
            f"--gpu-architecture=compute_{min(90, major*10+minor)}".encode(),
            *(flag.encode() for flag in flags))
        size = C.c_size_t()
        if nv.nvrtcCompileProgram(prog, len(options), options):
            _check(nv.nvrtcGetProgramLogSize(prog, C.byref(size)))
            log = C.create_string_buffer(size.value)
            _check(nv.nvrtcGetProgramLog(prog, log))
            raise RuntimeError(log.value.decode(errors="replace")[:1200])
        _check(nv.nvrtcGetPTXSize(prog, C.byref(size)))
        ptx = C.create_string_buffer(size.value)
        _check(nv.nvrtcGetPTX(prog, ptx))
    finally:
        nv.nvrtcDestroyProgram(C.byref(prog))
    module = P()
    _check(driver.cuModuleLoadData(C.byref(module), ptx))
    return driver, module


def pattern(a):
    """Return the transposed edge lookup and slot-major column indices."""
    n = a.shape[0]
    rows = a.indptr[:-1]
    lengths = np.diff(a.indptr)
    if (not n or a.shape != (n, n) or a.indptr.dtype != np.int32 or a.indices.dtype != np.int32
            or a.indptr[0] != 0 or a.indptr[-1] != a.data.size
            or a.indices.size != a.data.size or np.any(a.indices < 0) or np.any(a.indices >= n)
            or lengths.min() < 1 or lengths.max() > 9 or lengths.max() < 2
            or not np.array_equal(a.indices[rows], np.arange(n))):
        return None
    order = csr_matrix((np.arange(a.nnz, dtype=np.int32), a.indices.copy(),
                        a.indptr.copy()), shape=a.shape)
    order.sort_indices()
    trans = order.T.tocsr()
    if (not order.has_canonical_format or not np.array_equal(trans.indptr, order.indptr)
            or not np.array_equal(trans.indices, order.indices)):
        return None
    reverse = np.empty_like(order.data)
    reverse[order.data] = trans.data
    cols = np.zeros((int(lengths.max())-1, n), dtype=np.int32)
    for slot, col in enumerate(cols, 1):
        mask = lengths > slot
        col[mask] = a.indices[rows[mask] + slot]
    return reverse, cols


class TransientPCG:
    """One instance per direct run. The solver never modifies the host CSR."""
    def __init__(self):
        self.disabled = None
        self.driver = self.module = None
        self.stats = dict(solves=0, batches=0, setup_s=0., upload_s=0.,
                          iterate_s=0., download_s=0., check_s=0.)

    def _kernel(self, name, blocks, *args):
        fn = P()
        _check(self.driver.cuModuleGetFunction(C.byref(fn), self.module, name.encode()))
        values = [P(x.data_ptr()) if isinstance(x, torch.Tensor) else C.c_double(x)
                  for x in args]
        # Retain the argument storage until graph capture has finished.
        params = (P * len(values))(*(C.cast(C.pointer(x), P) for x in values))

        def launch():
            stream = P(torch.cuda.current_stream().cuda_stream)
            _check(self.driver.cuLaunchKernel(fn, blocks, 1, 1, BLOCK, 1, 1, 0,
                                              stream, params, None))
        return launch

    def _setup(self, a, tol, reverse, cols):
        width, n = cols.shape
        grid = (n + BLOCK - 1) // BLOCK
        self.ptr, self.j, self.tol = a.indptr.copy(), a.indices.copy(), tol
        self.pattern_gpu = [torch.from_numpy(x).cuda() for x in (self.ptr, self.j, reverse, cols)]
        self.driver, self.module = _compile(n, width)

        def alloc(count):
            return torch.empty(count, device="cuda", dtype=torch.float64)

        self.raw = alloc(a.nnz)
        self.b = alloc(n)
        self.v = alloc((width+1)*n)
        self.inv, self.x, self.r, self.p, self.q = [alloc(n) for _ in range(5)]
        self.partial, self.state = alloc(grid * 2), alloc(6)
        self.host = torch.empty(6, dtype=torch.float64, pin_memory=True)
        self.output = torch.empty(n, dtype=torch.float64, pin_memory=True)
        prepare = self._kernel("prepare", grid, *self.pattern_gpu[:3], self.raw, self.b,
                               self.v, self.inv, self.x, self.r, self.p, self.partial, self.state)
        rho = self._kernel("init_rho", 1, self.partial, self.state)
        operations = [
            self._kernel("product", grid, self.pattern_gpu[3], self.v, self.p, self.q,
                         self.partial, self.state),
            self._kernel("alpha", 1, self.partial, self.state),
            self._kernel("correct", grid, self.inv, self.p, self.q, self.x, self.r,
                         self.partial, self.state),
            self._kernel("beta", 1, self.partial, self.state, tol**2),
            self._kernel("direction", grid, self.inv, self.r, self.p, self.state)]
        self.first = torch.cuda.CUDAGraph()
        self.more = torch.cuda.CUDAGraph()
        for graph in (self.first, self.more):
            with torch.cuda.graph(graph):
                if graph is self.first:
                    self.state.zero_()
                    prepare()
                    rho()
                for _ in range(BATCH):
                    for kernel in operations:
                        kernel()

    def close(self):
        if self.module:
            torch.cuda.synchronize()
            self.first = self.more = None
            self.driver.cuModuleUnload(self.module)
            self.module = None

    def _disable(self, reason):
        self.disabled = reason
        self.stats["fallback"] = reason
        print("Transient PCG fallback:", reason, flush=True)
        return None

    def solve(self, a, rhs, tol):
        """Return a correction valid until the next call, or None for fallback."""
        if self.disabled:
            return None
        if rhs.shape != (a.shape[0],) or a.data.dtype != np.float64 or rhs.dtype != np.float64:
            return self._disable("incompatible vectors or precision")
        t = time.perf_counter()
        if self.module is None:
            layout = pattern(a)
            if layout is None:
                return self._disable("unsupported CSR pattern")
            try:
                self._setup(a, tol, *layout)
            except (OSError, RuntimeError, AttributeError) as error:
                return self._disable(str(error))
            self.stats["setup_s"] = time.perf_counter() - t
            t = time.perf_counter()
        elif (tol != self.tol or not np.array_equal(self.ptr, a.indptr)
              or not np.array_equal(self.j, a.indices)):
            return self._disable("changed pattern or tolerance")
        self.raw.copy_(torch.from_numpy(a.data))
        self.b.copy_(torch.from_numpy(rhs))
        start = time.perf_counter()
        self.stats["upload_s"] += start - t
        for i in range(0, LIMIT, BATCH):
            (self.more if i else self.first).replay()
            self.stats["batches"] += 1
            self.host.copy_(self.state)
            it, done, invalid = self.host.numpy()[3:]
            if done:
                break
        if done != 1.:
            return self._disable("ineligible matrix" if invalid else "PCG breakdown or iteration cap")
        end = time.perf_counter()
        self.stats["iterate_s"] += end - start
        dx = self.output.copy_(self.x).numpy()
        check = time.perf_counter()
        self.stats["download_s"] += check - end
        # Independent check with the original, unmodified CPU system.
        if not np.max(np.abs(rhs - a @ dx)) <= tol:
            return self._disable("correction residual")
        self.stats["check_s"] += time.perf_counter() - check
        self.stats["solves"] += 1
        return dx, int(it), ["torch.cuda", "pcg", "transient-graph-jacobi",
                             "torch.float64", torch.cuda.get_device_name()]
