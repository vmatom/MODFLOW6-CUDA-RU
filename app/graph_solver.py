"""Algebraic aggregation for serial MODFLOW DISV systems on Windows."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path

import numpy as np
import torch

from multigrid import CoarseningError, VCycle, _csr, _gpu
from torch_solver import _pcg, _symmetric_system, solve_cuda


@lru_cache(maxsize=1)
def _kernel():
    lib = ct.CDLL(str(Path(__file__).resolve().parent.parent / "app/build/windows/aggregate.dll"))
    array = np.ctypeslib.ndpointer
    ints = array(np.int32, ndim=1, flags="C_CONTIGUOUS")
    lib.aggregate.argtypes = [ct.c_int, ints, ints,
                              array(np.float64, ndim=1, flags="C_CONTIGUOUS"),
                              array(np.uint8, ndim=1, flags="C_CONTIGUOUS"), ints]
    lib.aggregate.restype = ct.c_int
    return lib.aggregate


def graph_groups(matrix, fixed):
    n = matrix.shape[0]
    if matrix.shape != (n, n) or fixed.shape != (n,) or not matrix.has_canonical_format:
        raise ValueError("Expected canonical square CSR and one mask entry per row")
    matrix.check_format(full_check=True)
    parent = np.empty(n, np.int32)
    count = _kernel()(n, matrix.indptr, matrix.indices, matrix.data,
                      np.ascontiguousarray(fixed, dtype=np.uint8), parent)
    if count < 0:
        raise MemoryError("Graph aggregation failed")
    return parent, count


class GraphSolver:
    """Reuse Galerkin levels only when all non-diagonal coefficients match."""
    def __init__(self):
        self.cycle = None
        self.builds = 0
        self.stats = {}

    def solve_mf6(self, a, rhs, tol):
        """Compare the complete native CSR before reusing the reduced system.

        The caller owns a private, diagonal-first copy. Check all coefficients,
        including boundaries added on the host after the GPU callback.
        """
        pos = a.indptr[:-1]
        diag = a.data[pos]
        fixed = diag == -1.
        if not np.array_equal(a.indices[pos], np.arange(a.shape[0], dtype=np.int32)):
            self.raw = None
            a.sort_indices()
            return self.solve(a, rhs, tol)
        previous = getattr(self, 'raw', None)
        a.data[pos] = 0.
        same = (previous is not None and self.cycle is not None
                and np.array_equal(self.fixed, fixed) and not np.any(rhs[fixed])
                and np.all(diag[~fixed] > 0)
                and np.array_equal(previous.indptr, a.indptr)
                and np.array_equal(previous.indices, a.indices)
                and np.array_equal(previous.data, a.data))
        if not same:
            self.raw = a.copy()
        a.data[pos] = diag
        if not same:
            a.sort_indices()
            result = self.solve(a, rhs, tol)
            if "graph-vcycle" not in result[2]:
                self.raw = None
            return result
        self.stats = {}
        diag[fixed] = 1.
        d = _gpu(diag)
        self.op.values()[self.pos] = d
        try:
            self.cycle.update(d)
        except torch.linalg.LinAlgError:
            self.cycle = None
            self.stats["fallback"] = "coarse Cholesky failed"
            a.sort_indices()
            return solve_cuda(a, rhs, tol)
        return self._iterate(a, rhs, tol, d, True)

    def solve(self, a, rhs, tol):
        self.stats = {}
        reduced = _symmetric_system(a, rhs)
        if reduced is None:
            self.stats["fallback"] = "non-symmetric or incompatible fixed rows"
            return solve_cuda(a, rhs, tol, fast=False)
        if a.shape[0] <= 512:
            self.stats["fallback"] = "small system"
            return solve_cuda(a, rhs, tol)
        fixed = a.diagonal() == -1
        diag = reduced.diagonal()
        reduced.setdiag(0.)
        if reduced.data.max() > 0:
            self.stats["fallback"] = "positive off-diagonal"
            return solve_cuda(a, rhs, tol)
        same = (self.cycle is not None and np.array_equal(fixed, self.fixed)
                and np.array_equal(reduced.indptr, self.edges.indptr)
                and np.array_equal(reduced.indices, self.edges.indices)
                and np.array_equal(reduced.data, self.edges.data))
        d = _gpu(diag)
        try:
            if not same:
                self.cycle = None
                self.edges = reduced
                self.fixed = fixed
                self.op = _csr(reduced)
                rows = torch.repeat_interleave(torch.arange(len(diag), device="cuda"),
                    self.op.crow_indices().diff(), output_size=self.op._nnz())
                self.pos = (self.op.col_indices() == rows).nonzero().flatten()
                self.op.values()[self.pos] = d
                self.cycle = VCycle(self.op, d, None, _gpu(fixed), group=graph_groups)
                self.builds += 1
            else:
                self.op.values()[self.pos] = d
                self.cycle.update(d)
        except (torch.linalg.LinAlgError, CoarseningError) as error:
            self.cycle = None
            self.stats["fallback"] = str(error)
            return solve_cuda(a, rhs, tol)
        return self._iterate(a, rhs, tol, d, same)

    def _iterate(self, a, rhs, tol, d, same):
        self.stats.update(levels=self.cycle.sizes, reused=same, builds=self.builds)
        r = _gpu(rhs)
        result = _pcg(self.op, d.reciprocal(), r, max(tol, 1e-14*r.norm().item()), self.cycle)
        if result is not None:
            x, iterations = result
            dx = x.cpu().numpy()
            if np.max(np.abs(rhs - a @ dx)) <= tol:
                return dx, iterations, ["torch.cuda", "pcg", "graph-vcycle",
                                         "torch.float64", torch.cuda.get_device_name()]
        a.sort_indices()
        self.stats["fallback"] = "graph PCG residual or convergence"
        return solve_cuda(a, rhs, tol)
