"""Reusable FP64 Galerkin hierarchy for nonsymmetric NVIDIA DISV solves."""
import threading

import numpy as np
import torch
from scipy.sparse import csr_matrix
from multigrid import CoarseningError, VCycle, _csr, _gpu


_streams = threading.local()


def _capture_stream(device):
    """Reuse only the capture stream. Graphs, matrices and vectors are per solve."""
    # A fresh stream for every ensemble member can retain a fresh cuBLAS
    # workspace per stream. Keep one per host thread and CUDA device.
    if not hasattr(_streams, 'by_device'):
        _streams.by_device = {}
    if device not in _streams.by_device:
        _streams.by_device[device] = torch.cuda.Stream(device=device)
    return _streams.by_device[device]


def _aggregate_plan(a, parent, count):
    """Coarse (i,j) gets every fine (r,c) with parent[r]=i and parent[c]=j.

    Include structural zeros. A previously dry edge can acquire a coefficient.
    Sorting once lets each refresh sum contiguous segments without atomics.
    """
    keys = np.repeat(parent, np.diff(a.indptr)).astype(np.int64)
    keys *= count
    keys += parent[a.indices]
    order = np.argsort(keys, kind="stable").astype(np.int32)
    keys = keys[order]
    starts = np.r_[0, np.flatnonzero(keys[1:] != keys[:-1]) + 1]
    offsets = np.append(starts, len(keys)).astype(np.int32)
    return order, offsets, keys[starts]


def _diagonal_slots(a):
    pos = np.flatnonzero(a.indices == np.repeat(np.arange(a.shape[0], dtype=np.int32),
                                               np.diff(a.indptr)))
    if len(pos) != a.shape[0]:
        raise CoarseningError("Missing diagonal in Newton grid")
    return pos.astype(np.int32)


def _asymmetry(a):
    """Find a cheap sufficient test for nonsymmetry on later matrices."""
    transposed = a.T.tocsr()
    if not (np.array_equal(a.indptr, transposed.indptr) and
            np.array_equal(a.indices, transposed.indices)):
        return None
    diff = a.data != transposed.data
    if not diff.any():
        return None
    i = int(diff.argmax())
    r = int(np.searchsorted(a.indptr, i, side="right") - 1)
    c = a.indices[i]
    j = a.indptr[c] + np.searchsorted(a.indices[a.indptr[c]:a.indptr[c+1]], r)
    return i, int(j)


class NewtonCycle(VCycle):
    """Keep the sparsity pattern and transfers, never lag the coefficients.

    The host already owns the sorted fine matrix. Build the initial numerical
    coarse grids there, then refresh all levels from one upload of A.data.
    """
    def __init__(self, a, group, capture=False):
        self.ptr = a.indptr.copy()
        self.cols = a.indices.copy()
        self.pair = _asymmetry(a)
        self.fixed = torch.zeros(a.shape[0], dtype=torch.bool, device='cuda')
        self.levels, self.weights, self.plans = [], [], []
        self.sizes = [a.shape[0]]
        self.graph = None
        self.capture_error = None
        while a.shape[0] > 512:
            n = a.shape[0]
            parent, count = group(a, np.zeros(n, dtype=np.uint8))
            if not count or count > 0.9*n:
                raise CoarseningError("Insufficient connected cells to coarsen")
            slots = _diagonal_slots(a)
            if not self.levels:
                self.diag = slots
            op = _csr(a)
            diag = _gpu(slots)
            self.weights.append(0.72 / op.values().index_select(0, diag))
            restriction = csr_matrix((np.ones(n), (parent, np.arange(n, dtype=np.int32))),
                                     shape=(count, n))
            self.levels.append((op, _csr(restriction), _gpu(parent)))
            self.sizes.append(count)
            order, offsets, keys = _aggregate_plan(a, parent, count)
            self.plans.append((diag, _gpu(order), _gpu(offsets)))
            coarse = (restriction @ a @ restriction.T).tocsr()
            coarse.sort_indices()
            # SciPy drops cancellations from the product. Keep their slots in
            # the fixed pattern, including for the next level's aggregation.
            if coarse.nnz != len(keys):
                rows = np.repeat(np.arange(count, dtype=np.int64), np.diff(coarse.indptr))
                values = np.zeros(len(keys))
                values[np.searchsorted(keys, rows*count + coarse.indices)] = coarse.data
                coarse = csr_matrix((values, (keys//count, keys%count)), shape=(count, count))
            a = coarse
        self.bottom_slots = _gpu(keys)
        self.bottom = _gpu(a.toarray())
        self.inverse = torch.linalg.inv(self.bottom)
        self.matrix = self.levels[0][0]
        if capture:
            self._capture()

    def matches(self, a):
        if (a.data.dtype != np.float64 or a.shape != self.matrix.shape
                or not np.array_equal(a.indptr, self.ptr)
                or not np.array_equal(a.indices, self.cols)):
            return False
        return bool(np.all(a.data[self.diag] > 0))

    def nonsymmetric(self, a):
        return self.pair is not None and a.data[self.pair[0]] != a.data[self.pair[1]]

    def refresh(self, a):
        """Requires matches(a). Update in place to retain captured addresses."""
        self.matrix.values().copy_(torch.from_numpy(a.data))
        for k, (diag, order, offsets) in enumerate(self.plans):
            values = self.levels[k][0].values()
            self.weights[k].copy_(0.72 / values.index_select(0, diag))
            grouped = values.index_select(0, order)
            coarse = torch.segment_reduce(grouped, 'sum', offsets=offsets, unsafe=True)
            if k+1 < len(self.levels):
                self.levels[k+1][0].values().copy_(coarse)
            else:
                self.bottom.view(-1).index_copy_(0, self.bottom_slots, coarse)
        self.inverse.copy_(torch.linalg.inv(self.bottom))

    def _capture(self):
        # Only capture the fixed V-cycle. BiCGSTAB keeps its usual stopping
        # tests and recurrence, and the hierarchy is updated outside capture.
        current = torch.cuda.current_stream()
        stream = _capture_stream(current.device)
        stream.wait_stream(current)
        try:
            with torch.cuda.stream(stream):
                self.buffer = torch.zeros_like(self.weights[0])
                for _ in range(3):
                    self(self.buffer)
                graph = torch.cuda.CUDAGraph()
                with torch.cuda.graph(graph, stream=stream):
                    self.output = self(self.buffer)
                self.graph = graph
        except RuntimeError as exc:
            self.capture_error = str(exc)[:300]
        finally:
            current.wait_stream(stream)

    def apply(self, rhs):
        if self.graph is None:
            return self(rhs)
        self.buffer.copy_(rhs)
        self.graph.replay()
        return self.output.clone()
