"""Transient single-model DISV assembly. See patch_wet.py for eligibility."""
import ctypes as c
from pathlib import Path
import time
import traceback

import numpy as np
import torch

from gpu_assembly import I, D, ip, dp, view
from transient_pcg import P, compile_nvrtc

WetFill = c.CFUNCTYPE(I, I, I, I, D, *([ip] * 5), *([dp] * 14))


class WetAssembly:
    def __init__(self, lib, audit):
        self.lib = lib
        self.module = None
        self.audit = audit
        self.calls = 0
        self.elapsed = self.setup = 0.
        self.disabled = None
        self.callback = WetFill(self.fill)
        lib.register_wet.argtypes = [WetFill, I]
        lib.register_wet.restype = None
        lib.register_wet(self.callback, int(audit))

    def _prepare(self, n, m, ns, ia, ja, jas, mapping, static):
        if m != n + 2*ns or not np.array_equal(view(mapping,m), np.arange(1,m+1,dtype=np.int32)):
            raise ValueError("non-identity matrix map")
        rows, cols, edges = view(ia,n+1)-1, view(ja,m)-1, view(jas,m)-1
        if (rows[0] != 0 or rows[-1] != m or np.any(np.diff(rows) <= 0)
                or cols.min() < 0 or cols.max() >= n
                or not np.array_equal(cols[rows[:-1]], np.arange(n))):
            raise ValueError("invalid DISV row layout")
        edges[rows[:-1]] = 0
        if edges.min() < 0 or edges.max() >= ns:
            raise ValueError("invalid conductance indices")
        arrays = [rows, cols, edges]
        # Single immutable mesh, no TVK, TVS, viscosity or external BMI edits.
        arrays.extend(view(ptr, ns if j < 3 else n) for j,ptr in enumerate(static))
        if np.any(arrays[6] <= arrays[7]):
            raise ValueError("nonpositive layer thickness")
        self.const = [torch.from_numpy(x).cuda() for x in arrays]
        self.inputs = torch.empty((3,n),dtype=torch.float64,pin_memory=True)
        self.host = self.inputs.numpy()
        self.dynamic = torch.empty_like(self.inputs,device="cuda")
        self.ib = torch.empty(n,dtype=torch.int32,device="cuda")
        self.result = torch.empty(m+n,dtype=torch.float64,device="cuda")
        self.buffer = torch.empty(m+n,dtype=torch.float64,pin_memory=True)
        self.values = self.buffer.numpy()
        self.driver,self.module = compile_nvrtc(Path(__file__).with_suffix(".cu"),"--fmad=false")
        self.fn = P()
        if self.driver.cuModuleGetFunction(c.byref(self.fn),self.module,b"wet"):
            raise RuntimeError("missing wet kernel")
        self.invdt = D()
        args = [I(n), I(m), self.invdt]
        args.extend(P(t.data_ptr()) for t in [*self.const,*self.dynamic,self.ib,self.result])
        self.params = (P*len(args))(*(c.cast(c.pointer(x),P) for x in args))
        self.size = n,m,ns

    def fill(self,n,m,ns,dt,ia,ja,jas,mapping,ib,cl1,cl2,width,top,bot,area,
             hk,ss,sy,sat,old,x,a,b):
        if self.disabled:
            return 1
        try:
            start = time.perf_counter()
            if self.module is None:
                try:
                    self._prepare(n,m,ns,ia,ja,jas,mapping,(cl1,cl2,width,top,bot,area,hk,ss,sy))
                except (ValueError,RuntimeError,OSError,AttributeError) as exc:
                    self.disabled = str(exc)
                    print("Native assembly:", self.disabled, flush=True)
                    return 1
                self.setup = time.perf_counter()-start
            if self.size != (n,m,ns):
                return 1
            self.invdt.value = 1./dt
            self.host[0] = view(sat,n)
            self.host[1] = view(old,n)
            self.host[2] = view(x,n)
            self.dynamic.copy_(self.inputs,non_blocking=True)
            self.ib.copy_(torch.from_numpy(view(ib,n)),non_blocking=True)
            stream = P(torch.cuda.current_stream().cuda_stream)
            rc = self.driver.cuLaunchKernel(self.fn,(n+127)//128,1,1,128,1,1,0,stream,self.params,None)
            if rc:
                raise RuntimeError(f"wet kernel launch error {rc}")
            self.buffer.copy_(self.result)
            # MF6 still adds boundaries on the host. Preserve existing terms.
            view(a,m)[:] += self.values[:m]
            view(b,n)[:] += self.values[m:]
            self.calls += 1
            self.elapsed += time.perf_counter()-start
            return 0
        except BaseException:
            traceback.print_exc()
            return -1

    def report(self):
        return dict(calls=self.calls,seconds=self.elapsed,setup_s=self.setup,
                    fallback=self.disabled,audit=self.audit,
                    checks=I.in_dll(self.lib,'wet_checks').value,
                    max_a=D.in_dll(self.lib,'wet_a_error').value,
                    max_rhs=D.in_dll(self.lib,'wet_b_error').value)

    def close(self):
        if self.module:
            self.driver.cuModuleUnload(self.module)
            self.module=None
