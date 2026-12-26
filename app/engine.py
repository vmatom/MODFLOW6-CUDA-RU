"""Run one sequential MF6 BMI simulation in the working directory."""
import ctypes as c
import sys,time,traceback,json
from pathlib import Path
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import bicgstab,LinearOperator

mode=sys.argv[1]
disv_gpu = mode == 'torch-disv'
if disv_gpu:
    mode='torch-graph'
root=Path(__file__).resolve().parent
lib=c.CDLL(str(root.parent/'app'/('build/windows/libmf6.dll' if sys.platform=='win32' else 'build/srcbmi/libmf6.so')))
tol=1e-7
if mode in ('petsc','cuda'):
    from petsc4py import PETSc as P
    if P.ScalarType!=np.float64 or P.COMM_WORLD.getSize()!=1:
        raise RuntimeError('Requires sequential real FP64 PETSc')
elif mode in ('torch','torch-bicgstab','torch-assembly','torch-grid','torch-mg','torch-graph'):
    # ctypes releases the GIL during MF6 initialization.
    from concurrent.futures import ThreadPoolExecutor
    def load_cuda():
        from torch_solver import solve_cuda, torch
        from cuda_profile import require_cuda
        print(require_cuda(torch), flush=True)
        import os
        if 'PESTGPU_TUNE_FRACTION' in os.environ:
            torch.cuda.set_per_process_memory_fraction(float(os.environ['PESTGPU_TUNE_FRACTION']))
        return solve_cuda
    pool=ThreadPoolExecutor(max_workers=1)
    cuda_ready=pool.submit(load_cuda)
elif mode=='batch':
    from batch_client import Client
    graph=Client()
elif mode=='opencl':
    from opencl_amd import Radeon
    graph=Radeon()
elif mode!='scipy':
    raise ValueError(mode)

def petsc(A,r):
    gpu=mode=='cuda'
    mat=P.Mat().createAIJ(size=A.shape,csr=(A.indptr.astype(P.IntType),A.indices.astype(P.IntType),A.data),comm=P.COMM_SELF)
    mat.assemble()
    if gpu:mat=mat.convert('seqaijcusparse')
    b=P.Vec().create(comm=P.COMM_SELF)
    b.setSizes(len(r))
    b.setType('seqcuda' if gpu else 'seq')
    b.setUp()
    b.getArray()[:]=r
    x=b.duplicate()
    x.set(0.)
    solver=P.KSP().create(comm=P.COMM_SELF)
    solver.setOperators(mat)
    solver.setType('bcgs')
    solver.getPC().setType('jacobi')
    solver.setNormType(P.KSP.NormType.UNPRECONDITIONED)
    solver.setTolerances(rtol=1e-14,atol=tol,max_it=3000)
    types=[mat.getType(),b.getType(),x.getType()]
    if gpu and types!=['seqaijcusparse','seqcuda','seqcuda']:
        raise RuntimeError(types)
    if gpu and any(obj.boundToCPU() for obj in (mat,b,x)):
        raise RuntimeError("PETSc object bound to CPU")
    solver.solve(b,x)
    if solver.getConvergedReason()<=0:raise RuntimeError(solver.getConvergedReason())
    result=x.getArray(readonly=True).copy(),solver.getIterationNumber(),types
    for obj in (solver,x,b,mat):obj.destroy()
    return result

I,D=c.c_int,c.c_double
ip,dp=c.POINTER(I),c.POINTER(D)
Hook=c.CFUNCTYPE(I,I,I,ip,ip,dp,dp,dp)
def view(p,n):return np.ctypeslib.as_array(p,shape=(n,))
@Hook
def solve(n,m,ia,ja,a,b,x):
    try:
        t=time.perf_counter()
        # MF6 stores diagonal first. Sort private copies, leaving MF6 untouched.
        A=csr_matrix((-view(a,m),view(ja,m)-1,view(ia,n+1)-1),shape=(n,n))
        if assembly is None and not disv_gpu and mode!='batch': A.sort_indices()
        X=view(x,n)
        B=-view(b,n)
        if mode=='batch':
            ordered=graph.matrix.prepare(A)
            r=B-ordered@X
        else:r=B-A@X
        it=0
        types=[]
        if np.linalg.norm(r)>tol:
            if mode=='scipy':
                inv=1/A.diagonal()
                def count(_):
                    nonlocal it
                    it+=1
                dx,info=bicgstab(A,r,atol=tol,rtol=1e-14,maxiter=3000,
                                 M=LinearOperator(A.shape,matvec=lambda z:inv*z),callback=count)
                if info:raise RuntimeError(info)
            elif disv_gpu:
                dx,it,types=graph.solve_mf6(A,r,tol)
            elif mode=='batch':
                dx,it,types=graph.solve_prepared(r,tol)
            elif mode in ('torch-graph','opencl'):
                dx,it,types=graph.solve(A,r,tol)
            elif assembly is not None:
                dx,it,types=assembly.solve(A,r,tol)
            elif mode in ('torch','torch-bicgstab'):
                dx,it,types=solve_cuda(A,r,tol,fast=mode!='torch-bicgstab')
            else:
                dx,it,types=petsc(A,r)
            X+=dx
        err=float(np.max(np.abs(B-(ordered if mode=='batch' else A)@X)))
        if not np.isfinite(err) or err>1e-5:raise RuntimeError(('residual',err))
        with open('linear.jsonl','a') as f:
            print(json.dumps(dict(rows=n,nnz=m,iterations=it,seconds=time.perf_counter()-t,
                                  residual_inf=err,types=types, **(graph.stats if mode in ("torch-graph","batch","opencl") and it else {}))),file=f)
        return it
    except BaseException:
        traceback.print_exc()
        return -1

def call(name,*args):
    if getattr(lib,name)(*args)!=0:raise RuntimeError(name)
lib.register_solver.argtypes=[Hook]
lib.register_solver.restype=None
lib.register_solver(solve)
assembly=None
if disv_gpu:
    from gpu_assembly import DisvAssembly
    disv=DisvAssembly(lib)
    from polygon_reader import PolygonReader
    reader=PolygonReader(lib)
if mode in ('torch-assembly','torch-grid','torch-mg'):
    from gpu_assembly import Assembly, grid_size
    ngrid=grid_size()
    if not ngrid:
        raise ValueError('GPU assembly requires an unmodified benchmark')
    assembly=Assembly(lib,ngrid)
    if mode in ('torch-grid','torch-mg'):
        from gpu_assembly import read_mesh
        lib.register_disv_reader.argtypes=[type(read_mesh)]
        lib.register_disv_reader.restype=None
        lib.register_disv_reader(read_mesh)
        I.in_dll(lib,'benchmark_nx').value=400 if ngrid==1000000 else 40
    assembly.use_mg=(mode=='torch-mg')
init_start=time.perf_counter()
call('initialize')
init_seconds=time.perf_counter()-init_start
if mode in ('torch','torch-bicgstab','torch-assembly','torch-grid','torch-mg','torch-graph'):
    pool.shutdown()
    solve_cuda=cuda_ready.result()
if mode=='torch-graph':
    from graph_solver import GraphSolver
    graph=GraphSolver()
end=D()
now=D()
call('get_end_time',c.byref(end))
call('get_current_time',c.byref(now))
while now.value<end.value:
    prev=now.value
    call('update')
    call('get_current_time',c.byref(now))
    if now.value<=prev:raise RuntimeError('time stalled')
call('finalize')
if mode in ('batch','opencl'):graph.close()
if disv_gpu:
    Path('assembly.json').write_text(json.dumps(dict(disv.report(),bulk_grids=reader.loads,native_grids=reader.native,init_s=init_seconds),indent=2))
if assembly:
    if not assembly.calls:raise RuntimeError('No GPU assembly calls')
    Path('assembly.json').write_text(json.dumps(dict(calls=assembly.calls,levels=assembly.cycle.sizes if assembly.cycle else [],seconds=assembly.seconds,init_s=init_seconds,connect_s=D.in_dll(lib,'connect_seconds').value)))
