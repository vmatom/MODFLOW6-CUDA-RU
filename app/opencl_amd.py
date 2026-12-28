"""AMD GPU via the system OpenCL ICD. No PyTorch or CUDA dependency."""
import ctypes as c
from contextlib import contextmanager
from pathlib import Path
import os
import time
import numpy as np

P, S, Flags = c.c_void_p, c.c_size_t, c.c_ulonglong
cl = c.WinDLL("OpenCL.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
W = 128


def check(rc):
    if rc:
        raise RuntimeError(f"OpenCL error {rc}")


def create(fn, *args):
    fn.restype = P
    error = c.c_int()
    obj = fn(*args, c.byref(error))
    check(error.value)
    return P(obj)


def info(device, key):
    buf = c.create_string_buffer(8192)
    check(cl.clGetDeviceInfo(device, key, len(buf), buf, None))
    return buf.value.decode(errors="replace").strip()


def compatible_devices():
    ps = (P*32)()
    check(cl.clGetPlatformIDs(len(ps), ps, None))
    for platform in filter(None, ps):
        ds = (P*64)()
        if cl.clGetDeviceIDs(P(platform), 4, len(ds), ds, None):
            continue
        for d in map(P, filter(None, ds)):
            vendor = c.c_uint()
            check(cl.clGetDeviceInfo(d, 0x1001, 4, c.byref(vendor), None))
            if vendor.value == 0x1002 and "cl_khr_fp64" in info(d, 0x1030).split():
                yield d


def find_device():
    for device in compatible_devices():
        return device
    raise RuntimeError("AMD Radeon GPU with OpenCL FP64 not found. Check the AMD driver.")


class Radeon:
    def __init__(self, source="opencl_solver.cl", *, device=None):
        d = find_device() if device is None else device
        name = info(d, 0x102b)
        board = info(d, 0x4038) if "cl_amd_device_attribute_query" in info(d, 0x1030) else "AMD"
        self.device = f"{board} ({name})"
        self.driver = info(d, 0x102d)
        self.ctx = self.queue = self.prog = None
        self.kernels = {}
        try:
            self.ctx = create(cl.clCreateContext, None, 1, c.byref(d), None, None)
            self.queue = create(cl.clCreateCommandQueue, self.ctx, d, Flags(2))
            self.newton_mode = source=="opencl_solver.cl" and os.environ.get("MF6_OPENCL_NEWTON")=="1"
            code = Path(__file__).with_name(source).read_bytes()
            if self.newton_mode:
                code += b"\n" + Path(__file__).with_name("opencl_newton.cl").read_bytes()
            src = c.c_char_p(code)
            self.prog = create(cl.clCreateProgramWithSource, self.ctx, 1, c.byref(src), None)
            if cl.clBuildProgram(self.prog, 1, c.byref(d), None, None, None):
                log = c.create_string_buffer(65536)
                cl.clGetProgramBuildInfo(self.prog, d, 0x1183, len(log), log, None)
                raise RuntimeError(log.value.decode(errors="replace"))
        except BaseException:
            self.close()
            raise

    def close(self):
        for kernel in self.kernels.values():
            cl.clReleaseKernel(kernel)
        self.kernels.clear()
        if self.prog: cl.clReleaseProgram(self.prog)
        if self.queue: cl.clReleaseCommandQueue(self.queue)
        if self.ctx: cl.clReleaseContext(self.ctx)
        self.ctx = self.queue = self.prog = None

    @contextmanager
    def buffers(self):
        handles = []
        def alloc(data):
            if isinstance(data, int):
                buf = create(cl.clCreateBuffer, self.ctx, Flags(1), S(data), None)
            else:
                v = np.ascontiguousarray(data)
                buf = create(cl.clCreateBuffer, self.ctx, Flags(33), S(v.nbytes), P(v.ctypes.data))
            handles.append(buf)
            return buf
        try:
            yield alloc
        finally:
            for buf in handles:
                cl.clReleaseMemObject(buf)

    def read(self, buf, v):
        check(cl.clEnqueueReadBuffer(self.queue, buf, 1, S(0), S(v.nbytes), P(v.ctypes.data), 0, None, None))

    def bind(self, name, groups, *args):
        if name not in self.kernels:
            self.kernels[name] = create(cl.clCreateKernel, self.prog, name.encode())
        fn = self.kernels[name]
        for i, arg in enumerate(args):
            if isinstance(arg, int): arg = c.c_int(arg)
            check(cl.clSetKernelArg(fn, i, S(c.sizeof(arg)), c.byref(arg)))
        size, local = S(groups*W), S(W)
        def launch(event=None):
            check(cl.clEnqueueNDRangeKernel(self.queue, fn, 1, None, c.byref(size), c.byref(local),
                                            0, None, event))
        return launch

    def solve(self, a, b, tol):
        n = len(b)
        if (a.shape != (n,n) or not n or a.data.dtype != np.float64 or b.dtype != np.float64
                or a.indices.dtype != np.int32 or a.indptr.dtype != np.int32):
            raise ValueError("OpenCL requires FP64 vectors and a square int32 CSR")
        a.check_format(full_check=True)
        diag = a.diagonal()
        if np.any(diag == 0) or not np.isfinite(diag).all():
            raise ValueError("Invalid Jacobi diagonal")
        if self.newton_mode and n>512 and np.all(diag>0.):
            from opencl_newton import solve
            return solve(self,a,b,tol)
        fixed = diag == -1.
        pcg = np.all(diag[~fixed] > 0) and not np.any(b[fixed])
        if pcg:
            active = a[~fixed][:,~fixed]
            pcg = (active != active.T).nnz == 0 and a[fixed].count_nonzero() == fixed.sum()
        groups = (n+W-1)//W
        with self.buffers() as alloc:
            matrix = [alloc(v) for v in (a.indptr, a.indices, a.data)]
            p, q = alloc(b.nbytes), alloc(b.nbytes)
            self.stats = dict(backend="OpenCL",driver=self.driver)
            if pcg:
                result = self._pcg(n, groups, matrix, q, diag, fixed, b, tol)
                if result is not None:
                    x, it = result
                    if np.max(np.abs(b-a@x)) <= tol:
                        return x, it, ["opencl","pcg","FP64",self.device]
            # Asymmetric systems use host BiCGSTAB with device CSR products.
            from scipy.sparse.linalg import LinearOperator, bicgstab
            launch = self.bind("spmv", groups, n, *matrix, p, q)
            calls = 0
            def mv(v):
                nonlocal calls
                v = np.ascontiguousarray(v)
                check(cl.clEnqueueWriteBuffer(self.queue,p,1,S(0),S(v.nbytes),P(v.ctypes.data),0,None,None))
                launch()
                calls += 1
                y = np.empty_like(v)
                self.read(q,y)
                return y
            steps = []
            op = LinearOperator(a.shape,matvec=mv,dtype=np.float64)
            pre = LinearOperator(a.shape,matvec=lambda v:v/diag,dtype=np.float64)
            x, code = bicgstab(op,b,atol=tol,rtol=0.,M=pre,maxiter=3000,callback=lambda _:steps.append(1))
            if code or not calls or not np.max(np.abs(b-a@x)) <= tol:
                raise RuntimeError(f"OpenCL BiCGSTAB residual check failed ({code})")
            self.stats.update(products=calls)
            return x, max(1,len(steps)), ["opencl","bicgstab-host-opencl-spmv","FP64",self.device]

    def _pcg(self, n, groups, matrix, q, diag, fixed, b, tol):
        inv = 1./diag
        inv[fixed] = 0.
        z = inv*b
        x = np.zeros_like(b)
        state = np.array([b@z,0.,0.,0.,0.])
        with self.buffers() as alloc:
            r, p, dx, jac, s = map(alloc,(b,z,x,inv,state))
            partial = alloc(groups*16)
            ops = (self.bind("product",groups,n,*matrix,p,q,partial,s),
                   self.bind("alpha",1,groups,partial,s),
                   self.bind("correct",groups,n,dx,r,p,q,jac,partial,s),
                   self.bind("beta",1,groups,partial,s,c.c_double(tol*tol)),
                   self.bind("direction",groups,n,p,r,jac,s))
            for _ in range(375):
                for _ in range(8):
                    for launch in ops: launch()
                self.read(s,state)
                if state[4]:
                    if state[4] == 1:
                        self.read(dx,x)
                        return x,int(state[3])
                    break


def compute(case, metrics):
    start = time.perf_counter()
    gpu = Radeon("opencl_track.cl")
    try:
        cap = min(4096, 2*sum(case.g[k] for k in ("NLAY","NROW","NCOL"))+10)
        block = min(16384, (32*2**20)//(cap*48))
        metrics.update(backend="OpenCL FP64",device=gpu.device,driver=gpu.driver,
                       kernel_s=0.,h2d_s=0.,d2h_s=0.,launches=0,particles_on_gpu=0,
                       setup_s=time.perf_counter()-start,capacity=cap)
        with gpu.buffers() as alloc:
            t = time.perf_counter()
            domain = [alloc(np.asarray(a,dtype=d)) for a,d in zip(
                (case.geometry,case.nb,case.sink),(np.float64,np.int32,np.int32))]
            metrics["h2d_s"] += time.perf_counter()-t
            for i in range(0,len(case.points),block):
                seeds = np.asarray(case.points[i:i+block],dtype=np.float64)
                n = len(seeds)
                out = np.empty((n,cap,6),np.float64)
                counts = np.empty(n,np.int32)
                with gpu.buffers() as buf:
                    t = time.perf_counter()
                    inp, events, num = buf(seeds),buf(out.nbytes),buf(counts.nbytes)
                    metrics["h2d_s"] += time.perf_counter()-t
                    launch = gpu.bind("follow",(n+W-1)//W,*domain,inp,events,num,n,cap)
                    event = P()
                    launch(c.byref(event))
                    try:
                        check(cl.clWaitForEvents(1,c.byref(event)))
                        def stamp(key):
                            v = Flags()
                            check(cl.clGetEventProfilingInfo(event,key,8,c.byref(v),None))
                            return v.value
                        metrics["kernel_s"] += (stamp(0x1283)-stamp(0x1282))*1.e-9
                    finally:
                        cl.clReleaseEvent(event)
                    t = time.perf_counter()
                    gpu.read(num,counts)
                    gpu.read(events,out)
                    metrics["d2h_s"] += time.perf_counter()-t
                bad = np.flatnonzero((counts<2)|(counts>cap))
                if len(bad):
                    raise ValueError(f"Particle {i+bad[0]+1}: OpenCL tracking error {counts[bad[0]]}")
                metrics["particles_on_gpu"] += n
                metrics["launches"] += 1
                mask = np.arange(cap)<counts[:,None]
                yield np.column_stack((np.repeat(np.arange(i+1,i+n+1),counts),out[mask]))
    finally:
        gpu.close()


if __name__ == "__main__":
    gpu = Radeon()
    print(gpu.device, gpu.driver)
    gpu.close()
