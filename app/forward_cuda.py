"""Single forward simulation. Identify each IMS matrix by its actual BMI X vector."""
import ctypes as ct
import json
import math
import time
import traceback
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
import torch
from calibration import APP, require
from graph_solver import GraphSolver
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
            f'Нет вектора BMI {name}/X')
    return ptr.value,size.value//8


def main():
    out=Path.cwd().parent
    models=json.loads((out/'manifest.json').read_text())['models']
    lib=ct.CDLL(str(APP.parent/'app/build/windows/libmf6.dll'))
    lib.register_solver.argtypes=[Hook]
    lib.register_solver.restype=None
    torch.set_num_threads(1)
    torch.cuda.init()
    device=torch.cuda.get_device_name()
    print('GPU',device,flush=True)
    disv=models[0]['grid']=='DISV6' and len(models)==1
    if disv:
        from gpu_assembly import DisvAssembly
        from polygon_reader import PolygonReader
        assembly=DisvAssembly(lib)
        reader=PolygonReader(lib)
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
            require(key in identity,'Не удалось сопоставить систему IMS с вектором BMI модели')
            model=identity[key]
            name=model['name']
            require(vector(lib,name)==key,f'Изменился адрес {name}/X')
            solver=solvers[name]
            start=time.perf_counter()
            mat=csr_matrix((-arr(a,m),arr(ja,m)-1,arr(ia,n+1)-1),shape=(n,n))
            if not disv:mat.sort_indices()
            X=arr(x,n)
            B=-arr(b,n)
            rhs=B-mat@X
            initial=float(np.linalg.norm(rhs))
            require(math.isfinite(initial),'Нечисловая правая часть')
            info=dict(model=name,kind=model['kind'],bmi=name+'/X',pointer_match=True,step=step,
                      rows=n,nnz=m,initial_norm=initial,iterations=0,cuda=False)
            if initial>TOL:
                before=torch.cuda.Event(enable_timing=True)
                after=torch.cuda.Event(enable_timing=True)
                before.record()
                fn=solver.solve_mf6 if disv else solver.solve
                dx,it,types=fn(mat,rhs,TOL)
                after.record()
                after.synchronize()
                require(it>0 and types[0]=='torch.cuda' and types[-1]==device,'Нет подтверждения CUDA')
                X+=dx
                info.update(iterations=it,cuda=True,solver=types[1],types=types,
                            stream_interval_ms=before.elapsed_time(after))
            err=float(np.max(np.abs(B-mat@X)))
            require(math.isfinite(err) and err<=1e-5,f'{name} — невязка {err}')
            info.update(residual_inf=err,seconds=time.perf_counter()-start)
            with (out/'linear.jsonl').open('a') as f:print(json.dumps(info,allow_nan=False),file=f)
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
        require(key not in identity,'Несколько моделей с общим вектором IMS')
        identity[key]=model
        solvers[name]=GraphSolver()
        print(name,model['kind'],'BMI X',key[1],'rows',flush=True)
    end,now=D(),D()
    call('get_end_time',ct.byref(end))
    call('get_current_time',ct.byref(now))
    while now.value<end.value:
        step+=1
        prev=now.value
        call('update')
        call('get_current_time',ct.byref(now))
        require(not failures and now.value>prev,'Ошибка шага MODFLOW')
        save(out/'step.json',dict(step=step,time=now.value,end=end.value))
    call('finalize')
    require(not failures and step>0,'Не выполнены шаги MODFLOW')
    save(out/'cuda.json',dict(device=device,steps=step,assembly=assembly.report() if disv else None,
                               tolerance=TOL,peak_allocated_mib=torch.cuda.max_memory_allocated()/2**20))


if __name__=='__main__':main()
