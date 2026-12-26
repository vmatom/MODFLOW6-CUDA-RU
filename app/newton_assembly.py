"""Two-stage FP64 NPF/STO assembly for a single, fixed DISV Newton model."""
import ctypes as c
import time
import traceback
from pathlib import Path

import numpy as np
import torch

from gpu_assembly import I, D, ip, dp, view
from transient_pcg import P, compile_nvrtc

NewtonFill = c.CFUNCTYPE(I, I, I, I, I, D, *([ip] * 7), *([dp] * 11))


def mesh(n, m, ns, ia, ja, jas, mapping):
    """Return ordered rows, columns, conductance IDs and solution matrix slots."""
    if n <= 0 or ns <= 0 or m != n + 2*ns:
        raise ValueError("invalid dimensions")
    rows, cols, edges, slots = ia-1, ja-1, jas-1, mapping-1
    if (rows[0] != 0 or rows[-1] != m or np.any(np.diff(rows) < 1)
            or cols.min() < 0 or cols.max() >= n
            or not np.array_equal(cols[rows[:-1]],np.arange(n))
            or slots.min() < 0 or slots.max() >= m or not np.all(np.bincount(slots) == 1)):
        raise ValueError("invalid CSR or solution mapping")
    edges[rows[:-1]] = 0
    if edges.min() < 0 or edges.max() >= ns:
        raise ValueError("invalid edge indices")
    # An earlier node contributes to this diagonal before the native loop
    # visits this row. Keep the original order of the outgoing edges.
    owners = np.repeat(np.arange(n,dtype=np.int32),np.diff(rows))
    key = np.minimum(owners,cols)
    key[rows[:-1]] = -1
    if np.any((owners[1:]==owners[:-1]) & (key[1:] < key[:-1])):
        order = np.lexsort((key,owners))
        cols,edges,slots = (x[order] for x in (cols,edges,slots))
    return rows,cols,edges,slots


class NewtonWorkspace:
    """One serial CUDA workspace. Never retain a view into an MF6 DLL."""
    def __init__(self):
        self.module = None
        self.device = None
        self.layout = None
        self.geometry = None
        self.buffers = None
        self.args = self.params = None

    def close(self):
        # All successful launches end with blocking copies back to MF6.
        if self.module:
            with torch.cuda.device(self.device):
                self.driver.cuModuleUnload(self.module)
        self.module = self.device = self.layout = self.geometry = None
        self.buffers = self.args = self.params = None

    def prepare(self, size, layout, geometry, coefficients, persistent):
        n,m,ns = size
        device = torch.cuda.current_device()
        if self.module and self.device != device:
            self.close()
        kernel_hit = bool(self.module)
        mesh_hit = (self.layout is not None and self.size == size and
                    all(np.array_equal(x,y) for x,y in zip(layout,self.layout)))
        if not mesh_hit:
            # Dimensions alone are insufficient: MF6 may renumber cells or slots.
            self.layout = self.geometry = self.buffers = self.args = self.params = None
            ordered = mesh(n,m,ns,*layout)
            self.size = size
            if persistent:
                self.layout = tuple(x.copy() for x in layout)
        if not kernel_hit:
            self.device = device
            self.driver,self.module = compile_nvrtc(Path(__file__).with_suffix(".cu"),"--fmad=false")
            self.fn = P()
            if self.driver.cuModuleGetFunction(c.byref(self.fn),self.module,b"newton_assemble"):
                raise RuntimeError("missing CUDA Newton assembly kernel")
        # The ABI fixes the order of static geometry and per-member coefficients.
        ihc,ict,cv,top,bot,area = geometry
        cs,ss,sy = coefficients
        if not mesh_hit:
            inputs = [*ordered,ihc,ict,cv,cs,top,bot,area,ss,sy]
            data = [torch.from_numpy(x).cuda() for x in inputs]
            work = [torch.empty(k,device="cuda",dtype=torch.float64) for k in (n,n,n,m,n)]
            self.buffers = data + work
            if persistent:
                self.geometry = tuple(x.copy() for x in geometry)
            self.phase,self.invdt = I(),D()
            self.args = [I(n),self.phase,self.invdt] + [P(v.data_ptr()) for v in self.buffers]
            self.params = (P*len(self.args))(*(c.cast(c.pointer(v),P) for v in self.args))
            uploaded = sum(x.nbytes for x in inputs)
        else:
            # Refresh conductances and storage even when the grid is identical.
            # Compare other arrays against owned CPU copies, never DLL addresses.
            uploads = [(7,cs),(11,ss),(12,sy)]
            for slot,x,old in zip((4,5,6,8,9,10),geometry,self.geometry):
                if not np.array_equal(x,old):
                    uploads.append((slot,x))
                    np.copyto(old,x)
            for slot,x in uploads:
                self.buffers[slot].copy_(torch.from_numpy(x),non_blocking=True)
            uploaded = sum(x.nbytes for _,x in uploads)
        return mesh_hit,kernel_hit,uploaded


class NewtonAssembly:
    def __init__(self, lib, audit=False, workspace=None):
        self.lib = lib
        self.stride = 1 if audit else 512
        self.calls = [0,0]
        self.seconds = [0.,0.]
        self.setup = 0.
        self.persistent = workspace is not None
        self.workspace = workspace if self.persistent else NewtonWorkspace()
        self.prepared = self.mesh_hit = self.kernel_hit = False
        self.setup_bytes = 0
        self.disabled = None
        self.uploaded = self.downloaded = 0
        self.callback = NewtonFill(self.fill)
        lib.register_newton_assembly.argtypes = [NewtonFill,I]
        lib.register_newton_assembly.restype = None
        lib.register_newton_assembly(self.callback,self.stride)

    def prepare(self,n,m,ns,ia,ja,jas,mapping,ihc,ict,cv,cs,top,bot,area,ss,sy):
        if n <= 0 or ns <= 0 or m != n + 2*ns:
            raise ValueError("invalid dimensions")
        if np.any(view(top,n) <= view(bot,n)):
            raise ValueError("zero or negative active thickness")
        layout = (view(ia,n+1),view(ja,m),view(jas,m),view(mapping,m))
        geometry = (view(ihc,ns),view(ict,n),view(cv,n),view(top,n),view(bot,n),view(area,n))
        coefficients = (view(cs,ns),view(ss,n),view(sy,n))
        self.mesh_hit,self.kernel_hit,self.setup_bytes = self.workspace.prepare(
            (n,m,ns),layout,geometry,coefficients,self.persistent)
        self.uploaded += self.setup_bytes
        self.prepared = True

    def fill(self,phase,n,m,ns,dt,ia,ja,jas,mapping,ihc,ict,cv,cs,top,bot,area,
             ss,sy,sat,old,x,a,b):
        if self.disabled:
            return 1
        try:
            start = time.perf_counter()
            if not self.prepared:
                try:
                    if phase:
                        raise ValueError("missing base assembly")
                    self.prepare(n,m,ns,ia,ja,jas,mapping,ihc,ict,cv,cs,top,bot,area,ss,sy)
                except (ValueError,RuntimeError,OSError,AttributeError) as exc:
                    self.workspace.close()
                    self.disabled = str(exc)
                    print("Native Newton assembly:",self.disabled,flush=True)
                    return 1
                self.setup = time.perf_counter()-start
            w = self.workspace
            if w.size != (n,m,ns) or phase not in (0,1) or dt <= 0.:
                raise ValueError("changed mesh, phase or time step")
            w.phase.value = phase
            w.invdt.value = 1./dt
            # Every FC overwrites the old state before FN can read any of it.
            dsat,dold,dx,da,db = w.buffers[-5:]
            # FC must keep earlier terms. FN must include everything added by
            # native boundary packages. Do not assume off-diagonals are intact.
            ha,hb = torch.from_numpy(view(a,m)),torch.from_numpy(view(b,n))
            da.copy_(ha,non_blocking=True)
            db.copy_(hb,non_blocking=True)
            dx.copy_(torch.from_numpy(view(x,n)),non_blocking=True)
            self.uploaded += (m+2*n)*8
            if not phase:
                dsat.copy_(torch.from_numpy(view(sat,n)),non_blocking=True)
                dold.copy_(torch.from_numpy(view(old,n)),non_blocking=True)
                self.uploaded += 2*n*8
            stream = P(torch.cuda.current_stream().cuda_stream)
            rc = w.driver.cuLaunchKernel(w.fn,(n+127)//128,1,1,128,1,1,0,stream,w.params,None)
            if rc:
                raise RuntimeError(f"CUDA Newton kernel launch error {rc}")
            ha.copy_(da)
            hb.copy_(db)
            self.downloaded += (m+n)*8
            self.calls[phase] += 1
            self.seconds[phase] += time.perf_counter()-start
            return 0
        except BaseException:
            traceback.print_exc()
            return -1

    def report(self):
        def counter(dtype,name):
            return list((dtype*2).in_dll(self.lib,'nwt_'+name))
        if self.calls != counter(I,'calls'):
            raise RuntimeError("Native and CUDA assembly counts disagree")
        checks = counter(I,'checks')
        if checks != [(v+self.stride-1)//self.stride for v in self.calls]:
            raise RuntimeError("Missing native Newton checks")
        return dict(base_calls=self.calls[0],derivative_calls=self.calls[1],
                    stage_order=['NPF/STO FC','NPF/STO FN'],checks=checks,
                    max_a=counter(D,'max_a'),max_rhs=counter(D,'max_b'),
                    seconds=self.seconds,setup_s=self.setup,stride=self.stride,
                    persistent=self.persistent,mesh_reused=self.mesh_hit,buffers_reused=self.mesh_hit,
                    kernel_reused=self.kernel_hit,setup_upload_bytes=self.setup_bytes,
                    upload_bytes=self.uploaded,download_bytes=self.downloaded,
                    fallback=self.disabled)

    def close(self):
        if not self.persistent:
            self.workspace.close()
