"""Symmetric aggregation V-cycle for geometric or graph-based DISV coarsening."""
import numpy as np
import torch
from scipy.sparse import csr_matrix


def _gpu(a):
    return torch.from_numpy(a).cuda()


def _csr(a):
    a.sort_indices()
    return torch.sparse_csr_tensor(_gpu(a.indptr), _gpu(a.indices), _gpu(a.data),
                                   size=a.shape, device="cuda")


class CoarseningError(RuntimeError):
    pass


class VCycle:
    """Build Galerkin operators once. Only the fine diagonal changes with time."""

    def __init__(self, fine, diagonal, shape, fixed, group=None):
        self.fixed = fixed
        self.levels = []
        self.reference = diagonal.clone()
        a = csr_matrix((fine.values().cpu().numpy(), fine.col_indices().cpu().numpy(),
                        fine.crow_indices().cpu().numpy()), shape=fine.shape)
        operator = fine
        self.sizes = [a.shape[0]]
        while a.shape[0] > 512:
            ids = np.arange(a.shape[0], dtype=np.int32)
            mask = fixed.cpu().numpy() if not self.levels else np.zeros(ids.size, bool)
            active = ids[~mask]
            if group is None:
                # Rectangular benchmark with known numbering.
                nz, ny, nx = shape
                shape = tuple((d+1)//2 for d in shape)
                parent = ((ids//(2*nx*ny) * shape[1] + (ids//nx % ny)//2)
                          * shape[2] + (ids % nx)//2)
                count = int(np.prod(shape))
            else:
                parent, count = group(a, mask)
                if not count or count > 0.9 * ids.size:
                    raise CoarseningError("Insufficient connected cells to coarsen")
                parent[mask] = 0  # masked out again on prolongation
            restriction = csr_matrix((np.ones(active.size), (parent[active], active)),
                                     shape=(count, ids.size))
            coarse = (restriction @ a @ restriction.T).tocsr()
            coarse.sort_indices()
            self.levels.append((operator, _csr(restriction), _gpu(parent)))
            self.sizes.append(coarse.shape[0])
            a = coarse
            if a.shape[0] > 512:
                operator = _csr(a)
        self.bottom = _gpu(a.toarray())
        self.diags = []
        for op, _, _ in self.levels[1:]:
            rows = torch.repeat_interleave(torch.arange(op.size(0), device='cuda'),
                                           op.crow_indices().diff(), output_size=op._nnz())
            pos = (op.col_indices() == rows).nonzero().flatten()
            self.diags.append((pos, op.values()[pos]))
        self.update(diagonal)

    def update(self, diagonal):
        delta = diagonal - self.reference
        self.weights = []
        for i, (op, restrict, _) in enumerate(self.levels):
            if i:
                pos, base = self.diags[i-1]
                diagonal = base + delta
                op.values()[pos] = diagonal
            self.weights.append(0.72 / diagonal)
            delta = restrict.mv(delta)
        # Only a few hundred unknowns remain on the final grid.
        self.inverse = torch.cholesky_inverse(torch.linalg.cholesky(
            self.bottom + torch.diag(delta)))

    def __call__(self, rhs, level=0):
        if level == len(self.levels):
            return self.inverse.mv(rhs)
        op, restrict, parent = self.levels[level]
        weight = self.weights[level]
        x = weight * rhs
        residual = rhs - op.mv(x)
        coarse = self(restrict.mv(residual), level + 1)
        x.add_(coarse.index_select(0, parent))
        if not level:
            x.masked_fill_(self.fixed, 0)
        return x.addcmul_(weight, rhs - op.mv(x))
