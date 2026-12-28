"""Adaptive PCG or BiCGSTAB on CUDA, with FP64 CSR and Jacobi."""
import numpy as np
import torch


def solve_cuda(A, rhs, atol, fast=True):
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA unavailable. Check the NVIDIA driver and PyTorch build.")
    def gpu(array):
        return torch.from_numpy(array).to("cuda")

    reduced = _symmetric_system(A, rhs) if fast else None
    if reduced is not None:
        csr = torch.sparse_csr_tensor(gpu(reduced.indptr), gpu(reduced.indices),
                                      gpu(reduced.data), size=A.shape, device="cuda")
        r = gpu(rhs)
        result = _pcg(csr, gpu(reduced.diagonal()).reciprocal(), r,
                      max(atol, 1e-14 * r.norm().item()))
        if result is not None:
            x, iteration = result
            correction = x.cpu().numpy()
            # Check the original unsymmetrized system before accepting PCG.
            if np.max(np.abs(rhs - A @ correction)) <= atol:
                return correction, iteration, ["torch.cuda", "pcg", str(csr.layout),
                                               str(csr.dtype), torch.cuda.get_device_name()]
    matrix = torch.sparse_csr_tensor(gpu(A.indptr), gpu(A.indices), gpu(A.data),
                                     size=A.shape, device="cuda")
    inv = gpu(A.diagonal()).reciprocal()
    r = gpu(rhs)
    target = max(atol, 1e-14 * r.norm().item())
    x, iteration = _bicgstab(matrix, r, target, inv.mul)
    return x.cpu().numpy(), iteration, ["torch.cuda", "bicgstab", str(matrix.layout),
                                        str(matrix.dtype), torch.cuda.get_device_name()]


def _bicgstab(matrix, rhs, target, apply, restart=0):
    """Right preconditioning. Restarts recompute the original residual."""
    x = torch.zeros_like(rhs)
    for iteration in range(1, 3001):
        fresh = iteration == 1 or (restart and (iteration-1) % restart == 0)
        if fresh:
            r = rhs if iteration == 1 else rhs - matrix.mv(x)
            shadow = r
            p = r
        rho = shadow.dot(r)
        if not fresh:
            beta = (rho / previous) * (alpha / omega)
            p = r + beta * (p - omega * v)
        z = apply(p)
        v = matrix.mv(z)
        alpha = rho / shadow.dot(v)
        x.addcmul_(alpha, z)
        s = r - alpha * v
        if s.norm().item() <= target:
            break
        y = apply(s)
        t = matrix.mv(y)
        omega = t.dot(s) / t.dot(t)
        x.addcmul_(omega, y)
        r = s - omega * t
        norm = r.norm().item()
        if norm <= target:
            break
        if not norm < float("inf"):
            raise ArithmeticError(f"BiCGSTAB breakdown at iteration {iteration}")
        previous = rho
    else:
        raise ArithmeticError("CUDA BiCGSTAB exceeded 3000 iterations")
    return x, iteration

def _symmetric_system(A, rhs):
    """Remove zero corrections on fixed-head identity rows from a private CSR."""
    diag = A.diagonal()
    fixed = diag == -1
    if np.any(rhs[fixed]) or np.any(diag[~fixed] <= 0):
        return None
    if A[fixed].count_nonzero() != fixed.sum():
        return None
    matrix = A.copy()
    matrix.data[fixed[matrix.indices]] = 0
    diag[fixed] = 1
    matrix.setdiag(diag)
    if (matrix != matrix.T).nnz:
        return None
    return matrix


def _pcg(matrix, inv, r, target, cycle=None):
    x = torch.zeros_like(r)
    z = cycle(r) if cycle else inv * r
    p = z.clone()
    rho = r.dot(z)
    for iteration in range(1, 3001):
        v = matrix.mv(p)
        curvature = p.dot(v)
        # A nonpositive curvature invalidates CG. Propagate it to the next
        # batched norm check without synchronizing the device each iteration.
        alpha = torch.where(curvature > 0, rho / curvature, float("nan"))
        x.addcmul_(alpha, p)
        r.addcmul_(-alpha, v)
        if iteration % 8 == 0 or r.numel() < 100:
            norm = r.norm().item()
            if norm <= target:
                return x, iteration
            if not norm < float("inf"):
                return None
        if cycle:
            z = cycle(r)
        else:
            torch.mul(inv, r, out=z)
        new_rho = r.dot(z)
        p.mul_(new_rho / rho).add_(z)
        rho = new_rho
    return None
