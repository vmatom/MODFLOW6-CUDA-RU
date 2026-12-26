"""Algebraic aggregation for serial MODFLOW DISV systems on Windows."""
import ctypes as ct
from functools import lru_cache
from pathlib import Path
import time

import numpy as np
import torch

from multigrid import CoarseningError, VCycle, _csr, _gpu
from torch_solver import _bicgstab, _pcg, _symmetric_system, solve_cuda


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


class _GeneralCycle(VCycle):
    """A fresh Galerkin hierarchy for one nonsymmetric Newton matrix."""
    def update(self, diagonal):
        # The bottom operator need not be symmetric. Cholesky would discard
        # half of it. Rebuild every solve, including off-diagonal changes.
        self.weights = [0.72 / diagonal] + [0.72 / d for _, d in self.diags]
        self.inverse = torch.linalg.inv(self.bottom)


class GraphSolver:
    """Keep separate reuse rules for symmetric PCG and Newton BiCGSTAB."""
    def __init__(self, *, reuse_newton=False, capture_newton=False):
        self.cycle = None
        self.builds = 0
        self.stats = {}
        self.prefer_general_cycle = False
        self.reuse_newton = reuse_newton and not torch.version.hip
        self.capture_newton = capture_newton
        self.newton = None
        self.mg_stats = dict(builds=0, refreshes=0, retries=0, captured=0,
                             build_s=0., refresh_s=0., upload_bytes=0)

    def solve_mf6(self, a, rhs, tol):
        """Compare the complete native CSR before reusing the reduced system.

        The caller owns a private, diagonal-first copy. Check all coefficients,
        including boundaries added on the host after the GPU callback.
        """
        if self.newton is not None and self.prefer_general_cycle:
            # A Newton cycle cannot use the diagonal-only PCG update below.
            self.raw = None
            a.sort_indices()
            return self.solve(a, rhs, tol, retry_general=True)
        pos = a.indptr[:-1]
        diag = a.data[pos]
        fixed = diag == -1.
        if not np.array_equal(a.indices[pos], np.arange(a.shape[0], dtype=np.int32)):
            self.raw = None
            a.sort_indices()
            return self.solve(a, rhs, tol, retry_general=True)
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
            result = self.solve(a, rhs, tol, retry_general=True)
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

    def _cached_general(self, a, rhs, tol):
        from newton_cycle import NewtonCycle
        start = time.perf_counter()
        stats = self.mg_stats
        reused = self.newton is not None
        if reused:
            self.newton.refresh(a)
            stats["refreshes"] += 1
            stats["refresh_s"] += time.perf_counter() - start
        else:
            self.newton = NewtonCycle(a, graph_groups, capture=self.capture_newton)
            stats["builds"] += 1
            stats["build_s"] += time.perf_counter() - start
            stats["upload_bytes"] += a.indptr.nbytes + a.indices.nbytes
            stats["levels"] = self.newton.sizes
            if self.newton.capture_error:
                stats["capture_error"] = self.newton.capture_error
                self.capture_newton = False
        stats["upload_bytes"] += a.data.nbytes
        if self.newton.graph is not None:
            stats["captured"] += 1
        return self._iterate_general(a, rhs, tol, self.newton.matrix, _gpu(rhs),
                                     self.newton.apply, self.newton.sizes, reused)

    def _general_cycle(self, a, rhs, tol):
        a.sort_indices()
        if self.reuse_newton and a.dtype == np.float64 and a.indices.dtype == np.int32:
            try:
                return self._cached_general(a, rhs, tol)
            except (CoarseningError, ArithmeticError, RuntimeError) as error:
                # If an old aggregation becomes unsuitable, retry this very
                # matrix with fresh groups. Never accept a failed correction.
                self.mg_stats["retries"] += 1
                self.mg_stats["last_retry"] = str(error)[:300]
                self.newton = None
                if isinstance(error, RuntimeError) and not isinstance(error, torch.linalg.LinAlgError):
                    self.reuse_newton = False
        matrix = _csr(a)
        b = _gpu(rhs)
        cycle = _GeneralCycle(matrix, _gpu(a.diagonal()), None,
                              torch.zeros_like(b, dtype=torch.bool), group=graph_groups)
        return self._iterate_general(a, rhs, tol, matrix, b, cycle, cycle.sizes, False)

    def _iterate_general(self, a, rhs, tol, matrix, b, apply, sizes, reused):
        x, it = _bicgstab(matrix, b, tol, apply, restart=80)
        dx = x.cpu().numpy()
        residual = np.linalg.norm(rhs - a @ dx)
        if not np.isfinite(residual) or residual > tol:
            raise ArithmeticError(f"Graph BiCGSTAB residual {residual} exceeds {tol}")
        self.stats.update(levels=sizes, reused=reused, residual=residual)
        return dx, it, ["torch.cuda", "bicgstab-graph-restart", "nonsymmetric-vcycle",
                        "torch.float64", torch.cuda.get_device_name()]

    def solve(self, a, rhs, tol, *, retry_general=False):
        self.stats = {}
        matched = (retry_general and self.newton is not None and self.newton.matches(a))
        # One unequal transpose pair proves asymmetry. If that pair becomes
        # equal, check the entire matrix before deciding which solver to use.
        reduced = None if matched and self.newton.nonsymmetric(a) else _symmetric_system(a, rhs)
        if not matched or reduced is not None:
            self.newton = None
        if reduced is None:
            # Never reuse the symmetric hierarchy across a Newton solve.
            self.cycle = None
            self.stats["fallback"] = "non-symmetric or incompatible fixed rows"
            eligible = (retry_general and not torch.version.hip and a.shape[0] > 512
                        and (matched or np.all(a.diagonal() > 0)) and a.has_canonical_format)
            if eligible and self.prefer_general_cycle:
                try:
                    return self._general_cycle(a, rhs, tol)
                except (CoarseningError, torch.linalg.LinAlgError, ArithmeticError):
                    self.prefer_general_cycle = False
                    return solve_cuda(a, rhs, tol, fast=False)
            try:
                return solve_cuda(a, rhs, tol, fast=False)
            except ArithmeticError:
                if not eligible:
                    raise
                result = self._general_cycle(a, rhs, tol)
                self.prefer_general_cycle = True
                return result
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
