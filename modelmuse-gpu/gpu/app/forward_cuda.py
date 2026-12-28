"""Single forward simulation. Identify each IMS matrix by its actual BMI X vector."""
import ctypes as ct
import json
import math
import os
import time
import traceback
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from calibration import APP, require
from gpu_control import save

I,D=ct.c_int,ct.c_double
ip,dp=ct.POINTER(I),ct.POINTER(D)
Hook=ct.CFUNCTYPE(I,I,I,ip,ip,dp,dp,dp)
TOL=1e-7


def vector(lib,name):
    address=(name+'/X').encode('ascii')
    ptr=ct.c_void_p()
    size=I()
    require(lib.get_value_ptr_double(address,ct.byref(ptr))==0 and ptr.value and
            lib.get_var_nbytes(address,ct.byref(size))==0 and size.value>0 and size.value%8==0,
            f'Missing BMI vector {name}/X')
    return ptr.value,size.value//8


def main(opencl=False, *, newton_workspace=None, opencl_device=None, library=None):
    out=Path.cwd().parent
    models=json.loads((out/'manifest.json').read_text())['models']
    disv=not opencl and models[0]['grid']=='DISV6' and len(models)==1
    use_wet=disv and os.environ.get('MF6_WET_ASSEMBLY','1')!='0'
    newton_enabled=disv and os.environ.get('MF6_NEWTON_ASSEMBLY','0')=='1'
    dll=library or APP.parent/'app/build/windows/libmf6.dll'
    lib=ct.CDLL(str(dll))
    lib.register_solver.argtypes=[Hook]
    lib.register_solver.restype=None
    if opencl:
        from opencl_amd import Radeon
        amd=Radeon(device=opencl_device)
        device=amd.device
    else:
        import torch
        from graph_solver import GraphSolver
        torch.set_num_threads(1)
        from cuda_profile import require_cuda
        device_info = require_cuda(torch)
        device=torch.cuda.get_device_name()
    print('GPU',device,flush=True)
    wet=None
    if use_wet:
        from wet_assembly import WetAssembly
        wet=WetAssembly(lib,os.environ.get('MF6_AUDIT_WET')=='1')
    if disv:
        from gpu_assembly import DisvAssembly
        from polygon_reader import PolygonReader
        assembly=DisvAssembly(lib)
        reader=PolygonReader(lib)
    newton=None
    if newton_enabled and not torch.version.hip:
        from newton_assembly import NewtonAssembly
        newton=NewtonAssembly(lib,os.environ.get('MF6_AUDIT_NEWTON')=='1',workspace=newton_workspace)
    fast=None
    if disv and os.environ.get('MF6_TRANSIENT_PCG','1')!='0':
        from transient_pcg import TransientPCG
        fast=TransientPCG()
        native_reason=I.in_dll(lib,'cuda_native_reason')
    solvers={}
    identity={}
    step=0
    failures=[]
    def call(name,*args):
        require(getattr(lib,name)(*args)==0,f'MODFLOW BMI {name}')
    def arr(p,n):return np.ctypeslib.as_array(p,shape=(n,))

    @Hook
    def solve(n,m,ia,ja,a,b,x):
        try:
            key=(ct.cast(x,ct.c_void_p).value,n)
            require(key in identity,'Could not match the IMS system to the model BMI vector')
            model=identity[key]
            name=model['name']
            require(vector(lib,name)==key,f'Address of {name}/X changed')
            solver=solvers[name]
            start=time.perf_counter()
            mat=csr_matrix((-arr(a,m),arr(ja,m)-1,arr(ia,n+1)-1),shape=(n,n))
            if not disv:mat.sort_indices()
            X=arr(x,n)
            B=-arr(b,n)
            rhs=B-mat@X
            initial=float(np.linalg.norm(rhs))
            require(math.isfinite(initial),'Non-numeric right-hand side')
            info=dict(model=name,kind=model['kind'],bmi=name+'/X',pointer_match=True,step=step,
                      rows=n,nnz=m,initial_norm=initial,iterations=0,cuda=False)
            if initial>TOL and opencl:
                dx,it,types=solver.solve(mat,rhs,TOL)
                require(it>0 and types[0]=='opencl' and types[-1]==device,'OpenCL solve missing')
                X+=dx
                info.update(iterations=it,opencl=True,solver=types[1],types=types,**solver.stats)
            elif initial>TOL:
                before=torch.cuda.Event(enable_timing=True)
                after=torch.cuda.Event(enable_timing=True)
                before.record()
                result=None
                # MF6 reports 4 when convertible or other nonstandard flows
                # need native assembly. The fast solver also checks each CSR.
                if fast is not None and (native_reason.value==4 or (wet and wet.calls)) and 2048<=n<=131072:
                    result=fast.solve(mat,rhs,TOL)
                if result is None:
                    fn=solver.solve_mf6 if disv else solver.solve
                    result=fn(mat,rhs,TOL)
                dx,it,types=result
                after.record()
                after.synchronize()
                require(it>0 and types[0]=='torch.cuda' and types[-1]==device,'CUDA not verified')
                X+=dx
                info.update(iterations=it,cuda=True,solver=types[1],types=types,
                            stream_interval_ms=before.elapsed_time(after))
            err=float(np.max(np.abs(B-mat@X)))
            require(math.isfinite(err) and err<=1e-5,f'{name} — residual {err}')
            info.update(residual_inf=err,seconds=time.perf_counter()-start)
            print(json.dumps(info,allow_nan=False),file=log)
            return info['iterations']
        except BaseException:
            failures.append(True)
            traceback.print_exc()
            return -1

    lib.register_solver(solve)
    call('initialize')
    for model in models:
        name=model['name']
        key=vector(lib,name)
        require(key not in identity,'Multiple models share an IMS vector')
        identity[key]=model
        solvers[name]=amd if opencl else GraphSolver(
            reuse_newton=disv and os.environ.get('MF6_NEWTON_REUSE','1')!='0',
            capture_newton=disv and os.environ.get('MF6_NEWTON_GRAPH','1')!='0')
        print(name,model['kind'],'BMI X',key[1],'rows',flush=True)
    end,now=D(),D()
    call('get_end_time',ct.byref(end))
    call('get_current_time',ct.byref(now))
    next_progress=0.
    with (out/'linear.jsonl').open('a') as log:
        while now.value<end.value:
            step+=1
            prev=now.value
            call('update')
            call('get_current_time',ct.byref(now))
            require(not failures and now.value>prev,'MODFLOW time step failed')
            if time.monotonic()>=next_progress or now.value>=end.value:
                log.flush()
                save(out/'step.json',dict(step=step,time=now.value,end=end.value))
                next_progress=time.monotonic()+.2
        call('finalize')
    if fast is not None:
        fast.close()
    report=assembly.report() if disv else None
    if wet:
        wet.close()
        check=wet.report()
        report['unconfined']=check
        report['gpu_npf_calls']+=wet.calls
        report['gpu_storage_calls']+=wet.calls
        report['topology_builds']+=int(wet.calls>0)
        report['seconds']+=wet.elapsed
        if wet.audit:
            require(check['checks']==wet.calls and max(check['max_a'],check['max_rhs'])<=1.e-9,
                    f"GPU assembly mismatch: {check}")
    if newton:
        newton.close()
        report['newton']=newton.report()
        report['gpu_npf_calls']+=newton.calls[0]
        report['gpu_storage_calls']+=newton.calls[0]
        report['topology_builds']+=int(newton.calls[0]>0 and not newton.mesh_hit)
        report['seconds']+=sum(newton.seconds)
    require(not failures and step>0,'No MODFLOW time steps completed')
    if opencl:
        amd.close()
        save(out/'opencl.json',dict(device=device,backend='OpenCL',driver=amd.driver,
                                    steps=step,assembly='MF6 CPU',tolerance=TOL))
    else:
        save(out/'cuda.json',dict(device=device,cuda_profile=device_info,steps=step,assembly=report,
                                   transient_pcg=fast.stats if fast is not None else None,
                                   newton_mg={k:s.mg_stats for k,s in solvers.items()} if disv else {},
                                   tolerance=TOL,peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20))
    # A persistent IES worker releases this load after a successful BMI finalize.
    return lib


if __name__=='__main__':
    import sys
    main(opencl='--opencl' in sys.argv[1:])
