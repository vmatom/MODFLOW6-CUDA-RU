"""Opt-in OpenCL V-cycle + restarted BiCGSTAB for positive-diagonal Newton systems."""
import ctypes as ct
import math
from pathlib import Path
import time

import numpy as np
from scipy.sparse import csr_matrix

BLOCK=128

def grouping(a):
    n=a.shape[0]
    lib=ct.CDLL(str(Path(__file__).parent/'build/windows/aggregate.dll'))
    array=np.ctypeslib.ndpointer
    ints=array(np.int32,ndim=1,flags='C_CONTIGUOUS')
    lib.aggregate.argtypes=[ct.c_int,ints,ints,array(np.float64,ndim=1,flags='C_CONTIGUOUS'),
                            array(np.uint8,ndim=1,flags='C_CONTIGUOUS'),ints]
    lib.aggregate.restype=ct.c_int
    parent=np.empty(n,np.int32)
    count=lib.aggregate(n,a.indptr,a.indices,a.data,np.zeros(n,np.uint8),parent)
    if count<1 or count>n*.9 or parent.min()<0 or parent.max()>=count:
        raise ValueError('OpenCL: cannot aggregate this matrix')
    return parent,count


class Plan:
    """Only the graph and aggregation maps persist across changing matrices."""
    def __init__(self,a):
        self.indptr=a.indptr.copy()
        self.indices=a.indices.copy()
        self.maps=[]
        self.sizes=[a.shape[0]]
        while a.shape[0]>512:
            parent,count=grouping(a)
            # Store every coarse slot, including cancellations and dry edges.
            pair=np.repeat(parent,np.diff(a.indptr)).astype(np.int64)
            pair*=count
            pair+=parent[a.indices]
            unique,slots=np.unique(pair,return_inverse=True)
            slots=slots.reshape(-1).astype(np.int32)
            coarse=csr_matrix((np.bincount(slots,weights=a.data),(unique//count,unique%count)),
                              shape=(count,count))
            children=np.argsort(parent,kind='stable').astype(np.int32)
            starts=np.r_[0,np.cumsum(np.bincount(parent))].astype(np.int32)
            self.maps.append((parent,count,children,starts,slots,coarse))
            self.sizes.append(count)
            a=coarse

    def matches(self,a):
        return np.array_equal(a.indptr,self.indptr) and np.array_equal(a.indices,self.indices)

    def upload(self,alloc,a):
        layers=[]
        for parent,count,children,starts,slots,coarse in self.maps:
            n=a.shape[0]
            diag=a.diagonal()
            if not np.all(diag>0.):raise ArithmeticError('Nonpositive OpenCL smoother diagonal')
            matrix=[alloc(t) for t in (a.indptr,a.indices,a.data)]
            layers.append((n,matrix,alloc(.72/diag),alloc(parent),alloc(starts),alloc(children),
                           count,alloc(n*8),alloc(count*8),alloc(n*8)))
            coarse.data[:]=np.bincount(slots,weights=a.data,minlength=coarse.nnz)
            a=coarse
        inv=np.linalg.inv(a.toarray())
        if not np.isfinite(inv).all():raise ArithmeticError('OpenCL: invalid coarse solve')
        return layers,alloc(inv),alloc(a.shape[0]*8)


def groups(n):
    return (n+BLOCK-1)//BLOCK


def iterate(gpu,a,b,tol,plan):
    n=len(b)
    g=groups(n)
    with gpu.buffers() as alloc:
        layers,inv,small=plan.upload(alloc,a)
        fine=layers[0][1]
        rhs=alloc(b)
        x,r,shadow,p,v,t=[alloc(n*8) for _ in range(6)]
        partial=alloc(16*g)
        host=np.empty((g,2),np.float64)
        def launch(name,blocks,*args):
            gpu.bind(name,blocks,*args)()
        def sums(name,*args):
            launch(name,g,n,*args)
            gpu.read(partial,host)
            pair=host.sum(axis=0)
            if not np.isfinite(pair).all():raise ArithmeticError('Non-finite OpenCL dot product')
            return float(pair[0]),float(pair[1])
        def cycle(source):
            level_rhs=[]
            for size,m,w,par,ptr,child,count,res,coarse,_ in layers:
                level_rhs.append(source)
                launch('mg_residual',groups(size),size,*m,w,source,res)
                launch('mg_restrict',groups(count),count,ptr,child,res,coarse)
                source=coarse
            launch('mg_coarsest',count,count,inv,source,small)
            curr=small
            for size,m,w,par,_,_,_,_,_,out in reversed(layers):
                launch('mg_prolong',groups(size),size,*m,w,level_rhs.pop(),par,curr,out)
                curr=out
            return curr
        # Keep convergence decisions on the host. Recompute the residual from
        # the current solution at every restart instead of recursively updating.
        restart=True
        products=cycles=0
        for i in range(1,3001):
            if restart or (i-1)%80==0:
                rho,_=sums('mg_start',*fine,rhs,x,r,shadow,p,partial,int(i==1))
                products+=int(i!=1)
                restart=False
                if rho<=tol*tol:break
            z=cycle(p)
            cycles+=1
            den,_=sums('mg_product',*fine,z,v,shadow,partial)
            products+=1
            if den==0. or rho==0.:
                restart=True
                continue
            alpha=rho/den
            _,sn=sums('mg_axpy',ct.c_double(alpha),x,z,r,v,shadow,partial)
            if sn<=tol*tol:break
            y=cycle(r)
            cycles+=1
            ts,tt=sums('mg_product',*fine,y,t,r,partial)
            products+=1
            if tt==0. or ts==0.:
                restart=True
                continue
            omega=ts/tt
            rho_new,rn=sums('mg_axpy',ct.c_double(omega),x,y,r,t,shadow,partial)
            if rn<=tol*tol:break
            beta=(rho_new/rho)*(alpha/omega)
            if not math.isfinite(beta):raise ArithmeticError('OpenCL BiCGSTAB breakdown')
            launch('mg_dir',g,n,ct.c_double(beta),ct.c_double(omega),p,v,r)
            rho=rho_new
        else:
            raise ArithmeticError('OpenCL BiCGSTAB reached 3000 iterations')
        delta=np.empty_like(b)
        gpu.read(x,delta)
    if not products:raise ArithmeticError('No OpenCL products')
    return delta,i,products,cycles


def solve(gpu,a,b,tol):
    a.sort_indices()
    if not a.has_canonical_format or not np.all(a.diagonal()>0.):
        raise ValueError('OpenCL Newton requires canonical CSR with a positive diagonal')
    plan=getattr(gpu,'newton_plan',None)
    reused=plan is not None and plan.matches(a)
    start=time.perf_counter()
    if not reused:plan=Plan(a)
    gpu.newton_plan=plan
    total=products=cycles=0
    dx=np.zeros_like(b)
    residual=b
    for attempt in range(3):
        try:
            step,it,mv,vc=iterate(gpu,a,residual,tol if not attempt else tol*.5,plan)
        except (ArithmeticError,np.linalg.LinAlgError):
            if attempt or not reused:raise
            plan=gpu.newton_plan=Plan(a)
            continue
        total+=it
        products+=mv
        cycles+=vc
        dx+=step
        residual=b-a@dx
        norm=float(np.linalg.norm(residual))
        if not math.isfinite(norm):raise ArithmeticError('Non-finite OpenCL residual')
        if norm<=tol:
            gpu.stats=dict(backend='OpenCL',driver=gpu.driver,products=products,cycles=cycles,
                           residual_l2=norm,levels=plan.sizes,refinements=attempt,
                           elapsed_opencl_s=time.perf_counter()-start)
            return dx,total,['opencl','bicgstab-opencl-vcycle','FP64',gpu.device]
    raise ArithmeticError(f'OpenCL correction residual {norm} > {tol}')
