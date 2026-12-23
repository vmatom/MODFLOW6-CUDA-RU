"""Private sorted CSR for the MF6 residual, preserving SciPy's operation order."""
import numpy as np


class OrderedMatrix:
    def __init__(self):
        self.raw = None
        self.sent = False
        self.reused = False

    def prepare(self, a):
        """Use exactly the same off-diagonal and index checks as the wire protocol.

        A zero residual can skip a request entirely. Keep the need for a full
        upload until a server actually receives this version of the matrix.
        """
        pos = a.indptr[:-1]
        diag = a.data[pos]
        fixed = diag == -1
        old = self.raw
        same = (old is not None and a.shape == old.shape
                and np.array_equal(old.indptr, a.indptr)
                and np.array_equal(old.indices, a.indices)
                and np.array_equal(fixed, self.fixed))
        if same:
            old.data[pos] = diag
            same = np.array_equal(old.data, a.data)
        if same:
            self.sorted.data[self.pos] = diag
        else:
            rows = np.arange(a.shape[0], dtype=a.indices.dtype)
            if not np.array_equal(a.indices[pos], rows):
                raise ValueError('Expected MF6 diagonal-first CSR')
            self.sorted = a.sorted_indices()
            self.pos = np.flatnonzero(self.sorted.indices == np.repeat(rows, np.diff(a.indptr)))
            if len(self.pos) != len(rows):
                raise ValueError('Expected one diagonal entry per row')
            self.raw = a.copy()
            self.fixed = fixed
            self.sent = False
        self.diag = diag
        self.reused = same
        return self.sorted

    def diagonal_only(self, rhs):
        return (self.sent and not np.any(rhs[self.fixed])
                and np.all(self.diag[~self.fixed] > 0))
