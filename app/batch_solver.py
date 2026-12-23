"""Block diagonal FP64 multigrid. Each model has its own PCG scalars and stopping test."""
import numpy as np
import torch
from scipy.sparse import csr_matrix
from graph_solver import graph_groups
from multigrid import _csr, _gpu, VCycle
from torch_solver import _symmetric_system


def pack(blocks):
    nnz = 0
    cols = 0
    indices, pointers, data = [], [], []
    for a in blocks:
        a.sort_indices()
        indices.append(a.indices + cols)
        pointers.append(a.indptr[:-1] + nnz)
        data.append(a.data)
        nnz += a.nnz
        cols += a.shape[1]
    pointers.append(np.array([nnz], np.int32))
    return _csr(csr_matrix((np.concatenate(data), np.concatenate(indices),
                            np.concatenate(pointers)), shape=(sum(a.shape[0] for a in blocks), cols)))


class Batch(VCycle):
    def __init__(self, matrices, rhs):
        self.count = len(matrices)
        self.n = len(rhs[0])
        blocks = [_symmetric_system(a, r) for a, r in zip(matrices, rhs)]
        if any(b is None or b.shape != (self.n,self.n) for b in blocks):
            raise ValueError('Incompatible PCG systems')
        masks = [a.diagonal() == -1 for a in matrices]
        self.fixed = _gpu(np.concatenate(masks))
        self.levels, self.diags = [], []
        self.sizes = []
        while max(b.shape[0] for b in blocks) > 512:
            self.sizes.append([b.shape[0] for b in blocks])
            restrict, parents, coarse, positions, diagonals = [], [], [], [], []
            offset = nnz = 0
            for a, mask in zip(blocks, masks):
                a.sort_indices()
                diagonal = a.diagonal()
                ids = np.arange(a.shape[0], dtype=np.int32)
                pos = np.flatnonzero(a.indices == np.repeat(ids,np.diff(a.indptr)))
                if len(pos)!=len(ids) or np.any(diagonal<=0):
                    raise ValueError('Invalid diagonal')
                positions.append(pos + nnz)
                nnz += a.nnz
                diagonals.append(diagonal)
                parent, k = graph_groups(a,mask)
                if not 0 < k <= 0.9*len(ids):
                    raise ValueError('Cannot coarsen')
                parent[mask] = 0
                active = ids[~mask]
                p = csr_matrix((np.ones(len(active)),(parent[active],active)),shape=(k,len(ids)))
                restrict.append(p)
                parents.append(parent+offset)
                offset += k
                coarse.append((p @ a @ p.T).tocsr())
            self.levels.append((pack(blocks),pack(restrict),_gpu(np.concatenate(parents))))
            self.diags.append((_gpu(np.concatenate(positions)),_gpu(np.concatenate(diagonals))))
            blocks = coarse
            masks = [np.zeros(b.shape[0],bool) for b in blocks]
        if not self.levels:
            raise ValueError('Small system')
        sizes = [a.shape[0] for a in blocks]
        self.sizes.append(sizes)
        width = max(sizes)
        bottom = np.tile(np.eye(width),(self.count,1,1))
        for i,(size,a) in enumerate(zip(sizes,blocks)):
            bottom[i,:size,:size] = a.toarray()
        self.bottom = _gpu(bottom)
        self.index = _gpu(np.concatenate([np.arange(n)+i*width for i,n in enumerate(sizes)]))
        self.pad = self.bottom.new_zeros((self.count,width,1))

    def __call__(self,rhs,level=0):
        if level < len(self.levels):
            return super().__call__(rhs,level)
        self.pad.view(-1)[self.index] = rhs
        return torch.bmm(self.inverse,self.pad).view(-1)[self.index]

    def update(self,diags):
        d = _gpu(np.concatenate(diags))
        d.masked_fill_(self.fixed,1.)
        delta = d - self.diags[0][1]
        self.weights = []
        for (op,restrict,_),(pos,base) in zip(self.levels,self.diags):
            diag = base + delta
            op.values()[pos] = diag
            self.weights.append(0.72/diag)
            delta = restrict.mv(delta)
        self.pad.view(-1)[self.index] = delta
        self.inverse = torch.cholesky_inverse(torch.linalg.cholesky(
            self.bottom + torch.diag_embed(self.pad.squeeze(-1))))

    def solve(self, rhs, tol):
        r = _gpu(np.stack(rhs))
        x = torch.zeros_like(r)
        target = (r.norm(dim=1)*1e-14).clamp_min(tol)
        dot = lambda a,b: (a*b).sum(dim=1,keepdim=True)
        pre = lambda a: self(a.view(-1)).view_as(r)
        z = pre(r)
        p = z.clone()
        rho = dot(r,z)
        done = torch.zeros_like(rho,dtype=torch.bool)
        steps = torch.zeros_like(rho,dtype=torch.int32)
        for i in range(1,3001):
            v = self.levels[0][0].mv(p.view(-1)).view_as(r)
            curvature = dot(p,v)
            alpha = torch.where(done,0.,torch.where(curvature>0,rho/curvature,float('nan')))
            x.addcmul_(alpha,p)
            r.addcmul_(-alpha,v)
            if i%8 == 0:
                norm = r.norm(dim=1)
                hit = ((norm<=target) | ~norm.isfinite()).view(-1,1)
                steps.masked_fill_(hit & ~done,i)
                done |= hit
                if done.all().item():break
            z = pre(r)
            new = dot(r,z)
            p.mul_(new/rho).add_(z).masked_fill_(done,0.)
            rho = new
        return x.cpu().numpy(),steps.flatten().tolist()
