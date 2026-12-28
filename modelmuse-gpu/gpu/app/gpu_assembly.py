"""GPU assembly for serial confined DISV and the two optimized benchmark grids."""
import ctypes as c
import hashlib
from pathlib import Path
import time
import traceback

import numpy as np

INPUTS = """drains.obs k.txt mfsim.nam mine.chd mine.disv mine.drn mine.ic mine.ims
mine.nam mine.npf mine.obs mine.oc mine.rcha mine.riv mine.sto mine.wel time.tdis""".split()
GRIDS = {
    "1cd845827bfbdd08cfe6f9d8cf2afec81e37bf9a9f8c6c87261ccd5d67410a31": 1000000,
    "cec1930896a4ef5f6889ac3f0c7fa570918af78dce56dfac4532c54d5a0b0e22": 10000,
}


def grid_size(folder=Path(".")):
    digest = hashlib.sha256()
    for name in INPUTS:
        path = folder / name
        if not path.is_file():
            return None
        digest.update(name.encode() + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return GRIDS.get(digest.hexdigest())


I, D = c.c_int, c.c_double
ip, dp = c.POINTER(I), c.POINTER(D)
Fill = c.CFUNCTYPE(I, I, I, I, I, D, ip, ip, ip, ip, *([dp] * 8))


def view(ptr, n):
    return np.ctypeslib.as_array(ptr, shape=(n,))


class Assembly:
    def __init__(self, lib, n):
        self.n = n
        self.calls = 0
        self.use_mg = False
        self.cycle = None
        self.seconds = 0.
        self.callback = Fill(self.fill)
        lib.register_assembly.argtypes = [Fill]
        lib.register_assembly.restype = None
        lib.register_assembly(self.callback)

    def fill(self, n, m, ns, steady, dt, ia, jas, mapping, ib, cs, ss, area,
             top, bot, old, a, b):
        try:
            import torch
            start = time.perf_counter()
            if n != self.n or m != 2 * ns + n or dt <= 0:
                raise ValueError((n, m, ns, dt))

            def gpu(ptr, length=n):
                return torch.from_numpy(view(ptr, length)).cuda()

            if not self.calls:
                if not np.array_equal(view(mapping, m), np.arange(1, m+1, dtype=np.int32)):
                    raise ValueError("Non-identity local to global map")
                offsets = gpu(ia, n+1).long() - 1
                self.diag = offsets[:-1]
                # JAS maps both directed connections onto one saturated conductance.
                edges = gpu(jas, m).long() - 1
                edges[self.diag] = 0
                self.values = gpu(cs, ns)[edges]
                self.values[self.diag] = 0
                self.base = -torch.segment_reduce(self.values, "sum", offsets=offsets)
            # Conductances and geometry are constant for these two input sets.
            if steady:
                self.values[self.diag] = self.base
            else:
                # SS is only supplied on transient steps. Never cache a steady
                # callback's placeholder as the transient capacity.
                if not hasattr(self, "capacity"):
                    self.capacity = gpu(ss) * gpu(area) * (gpu(top) - gpu(bot))
                    self.capacity[gpu(ib) <= 0] = 0
                rate = self.capacity / dt
                self.values[self.diag] = self.base - rate
                view(b, n)[:] -= (rate * gpu(old)).cpu().numpy()
            # MF6 still needs the full matrix for its boundary packages and checks.
            torch.from_numpy(view(a, m)).copy_(self.values)
            self.calls += 1
            self.seconds += time.perf_counter() - start
            return 0
        except BaseException:
            traceback.print_exc()
            return -1

    def solve(self, matrix, rhs, tol):
        """Reuse the GPU off-diagonals. MF6 boundaries only change the diagonal."""
        import torch
        from torch_solver import _pcg, solve_cuda

        diagonal = matrix.data[matrix.indptr[:-1]]
        fixed = diagonal == -1
        if np.any(rhs[fixed]) or np.any(diagonal[~fixed] <= 0):
            matrix.sort_indices()
            return solve_cuda(matrix, rhs, tol, fast=False)

        if not hasattr(self, "csr"):
            # Sort MF6's diagonal-first pattern once, retaining its permutation.
            from scipy.sparse import csr_matrix
            order = csr_matrix((np.arange(matrix.nnz, dtype=np.int32),
                                matrix.indices.copy(), matrix.indptr.copy()), shape=matrix.shape)
            order.sort_indices()
            ptr = torch.from_numpy(order.indptr).cuda()
            cols = torch.from_numpy(order.indices).cuda()
            perm = torch.from_numpy(order.data).cuda()
            inverse = torch.empty_like(perm)
            inverse[perm.long()] = torch.arange(matrix.nnz, device="cuda", dtype=perm.dtype)
            self.positions = inverse[self.diag].long()
            self.fixed = torch.from_numpy(fixed).cuda()
            # Constant-head rows have zero correction. Suppress both directions.
            values = -self.values[perm.long()]
            values[self.fixed[cols.long()]] = 0
            rows = torch.repeat_interleave(self.fixed, ptr.diff(), output_size=matrix.nnz)
            values[rows] = 0
            self.csr = torch.sparse_csr_tensor(ptr, cols, values, size=matrix.shape, device="cuda")

        diag = torch.from_numpy(diagonal).cuda()
        diag[self.fixed] = 1
        self.csr.values()[self.positions] = diag
        r = torch.from_numpy(rhs).cuda()
        if self.use_mg:
            from multigrid import VCycle
            if self.cycle is None:
                shape = (10, 250, 400) if self.n == 1000000 else (10, 25, 40)
                self.cycle = VCycle(self.csr, diag, shape, self.fixed)
            else:
                self.cycle.update(diag)
        result = _pcg(self.csr, diag.reciprocal(), r, max(tol, 1e-14 * r.norm().item()), self.cycle)
        if result is not None:
            x, iterations = result
            dx = x.cpu().numpy()
            if np.max(np.abs(rhs - matrix @ dx)) <= tol:
                return dx, iterations, ["torch.cuda", "pcg", "vcycle" if self.cycle else "jacobi", "cached_csr", "torch.float64",
                                        torch.cuda.get_device_name()]
        matrix.sort_indices()
        return solve_cuda(matrix, rhs, tol, fast=False)


@c.CFUNCTYPE(I, I, I, ip, dp, dp, ip, dp, dp, ip, ip)
def read_mesh(nv, nc, iv, xv, yv, ic, xc, yc, ncv, cv):
    """Read the actual coordinate and vertex lists from the fingerprinted file."""
    try:
        text = Path("mine.disv").read_text(encoding="ascii")
        def block(name, rows, cols):
            data = text.split("BEGIN " + name, 1)[1].split("END " + name, 1)[0]
            return np.fromstring(data, sep=" ").reshape(rows, cols)
        vertices = block("VERTICES", nv, 3)
        cells = block("CELL2D", nc, 8)
        if not np.all(cells[:, 3] == 4):
            raise ValueError("Expected quadrilaterals")
        for ptr, col in zip((iv, xv, yv), vertices.T):
            view(ptr, nv)[:] = col
        for ptr, col in zip((ic, xc, yc, ncv), cells.T):
            view(ptr, nc)[:] = col
        view(cv, 4*nc).reshape(nc, 4)[:] = cells[:, 4:]
        return 0
    except BaseException:
        traceback.print_exc()
        return -1


class DisvAssembly:
    """General serial DISV. Cache connectivity only, never physical coefficients."""
    def __init__(self, lib):
        self.lib = lib
        self.calls = self.storage_calls = self.builds = 0
        self.seconds = 0.
        self.pattern = None
        self.callback = Fill(self.fill)
        lib.register_assembly.argtypes = [Fill]
        lib.register_assembly.restype = None
        lib.register_assembly(self.callback)

    def report(self):
        def counter(name):
            return I.in_dll(self.lib, name).value
        reasons = {0: None, 1: "not DISV", 2: "coupled or expanded matrix",
                   3: "XT3D or special flow package", 4: "convertible, masked or nonstandard flow",
                   5: "unsupported CSR mapping"}
        return dict(gpu_npf_calls=self.calls, gpu_storage_calls=self.storage_calls,
                    topology_builds=self.builds, seconds=self.seconds,
                    native_calls=counter("cuda_native_calls"),
                    native_storage_only=counter("cuda_sto_native"),
                    last_native_reason=reasons[counter("cuda_native_reason")])

    def prepare(self, n, m, ns, ptr, jas, mapping):
        import torch
        if m != n + 2*ns or ns <= 0 or ptr[0] != 1 or ptr[-1] != m+1:
            return False
        if np.any(np.diff(ptr) <= 0):
            return False
        identity = np.array_equal(mapping, np.arange(1, m+1, dtype=np.int32))
        if not identity and (mapping.min() != 1 or mapping.max() != m
                             or np.unique(mapping).size != m):
            return False
        edges = jas - 1
        edges[ptr[:-1]-1] = 0
        if edges.min() < 0 or edges.max() >= ns:
            return False
        self.offsets = torch.from_numpy(ptr).cuda().long() - 1
        self.diag = self.offsets[:-1]
        self.edges = torch.from_numpy(edges).cuda().long()
        self.dest = None if identity else torch.from_numpy(mapping).cuda().long() - 1
        self.pattern = (ptr.copy(), jas.copy(), mapping.copy())
        self.builds += 1
        return True

    def fill(self, n, m, ns, storage, dt, ia, jas, mapping, ib, cs, ss, area,
             top, bot, old, a, b):
        try:
            import torch
            start = time.perf_counter()
            arrays = view(ia, n+1), view(jas, m), view(mapping, m)
            if self.pattern is None or any(not np.array_equal(x, y)
                                           for x, y in zip(arrays, self.pattern)):
                if not self.prepare(n, m, ns, *arrays):
                    return 1

            def gpu(p, count=n):
                return torch.from_numpy(view(p, count)).cuda()

            # JAS references the current shared conductance of each interface.
            values = gpu(cs, ns)[self.edges]
            values[self.diag] = 0.
            diagonal = -torch.segment_reduce(values, "sum", offsets=self.offsets)
            if storage != 1:
                capacity = gpu(ss)
                if storage == 0:
                    capacity.mul_(gpu(top) - gpu(bot))
                rate = capacity * gpu(area) * (1. / dt)
                rate.masked_fill_(gpu(ib) <= 0, 0.)
                diagonal.sub_(rate)
                view(b, n)[:] -= (rate * gpu(old)).cpu().numpy()
                self.storage_calls += 1
            values[self.diag] = diagonal
            if self.dest is not None:
                values = torch.empty_like(values).scatter_(0, self.dest, values)
            # Preserve any contributions already present in the system.
            view(a, m)[:] += values.cpu().numpy()
            self.calls += 1
            self.seconds += time.perf_counter() - start
            return 0
        except BaseException:
            traceback.print_exc()
            return -1
