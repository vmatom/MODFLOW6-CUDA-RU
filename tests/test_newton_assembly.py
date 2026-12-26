"""Small standalone Newton kernel tests. No simulation or solve."""
import ctypes as c
import sys
from pathlib import Path
import unittest

import numpy as np
import torch

app=Path(__file__).resolve().parents[1]/"app"
sys.path.insert(0,str(app))
from newton_assembly import NewtonAssembly,mesh,ip,dp


def smooth(h,t,b):
    f=1.e-6
    v=1./(1.-f)
    r=min(1.,max(0.,(h-b)/(t-b)))
    if r<f:
        s,d=v*.5*(r*r)/f, v*r/f
    elif r<1.-f:
        s,d=v*r+.5*(1.-v),v
    else:
        q=1.-r
        s,d=1.-v*.5*(q*q)/f,v*q/f
    return s,d/(t-b)


class TestNewtonAssembly(unittest.TestCase):
    @unittest.skipUnless(torch.cuda.is_available() and not torch.version.hip, "requires NVIDIA CUDA")
    def test_workspace(self):
        from newton_assembly import NewtonWorkspace
        from newton_cycle import _capture_stream
        device=torch.cuda.current_stream().device
        self.assertTrue(_capture_stream(device) is _capture_stream(device))
        w=NewtonWorkspace()
        try:
            layout=tuple(np.array(a,dtype=np.int32) for a in [[1,3,5],[1,2,2,1],[1,1,1,1],[1,2,3,4]])
            geometry=(np.ones(1,np.int32),np.ones(2,np.int32),np.ones(2,np.int32),
                      np.full(2,5.),np.zeros(2),np.ones(2))
            coeff=(np.array([1.]),np.array([2.,3.]),np.array([.1,.2]))
            def bind():return w.prepare((2,4,1),layout,geometry,coeff,True)[:2]
            self.assertTrue(bind()==(False,False))
            addresses=[t.data_ptr() for t in w.buffers]
            handle=w.module.value
            for i,x in enumerate((*geometry,*coeff)):
                x[0]+=1
            self.assertTrue(bind()==(True,True))
            self.assertTrue([t.data_ptr() for t in w.buffers]==addresses and w.module.value==handle)
            for idx,x in zip((4,5,6,8,9,10,7,11,12),(*geometry,*coeff)):
                self.assertTrue(np.array_equal(w.buffers[idx].cpu().numpy(),x))
            # In-place change to MF6 mapping without changing cell count or NNZ.
            layout[-1][:]=[4,3,2,1]
            self.assertTrue(bind()==(False,True) and w.module.value==handle)
            self.assertTrue(w.buffers[3].cpu().tolist()==[3,2,1,0])
            self.assertTrue(bind()==(True,True))
            layout[-1][0]=2
            try:bind()
            except ValueError:pass
            else:self.fail('invalid mapping accepted')
        finally:w.close()
        self.assertTrue(w.module is w.buffers is w.layout is w.geometry is None)

    def test_slots(self):
        def v(*x):return np.array(x,dtype=np.int32)
        rows,cols,edges,dest=mesh(3,9,3,v(1,4,7,10),v(1,3,2,2,3,1,3,2,1),
                                    v(0,1,2,0,3,2,0,3,1),v(*range(1,10)))
        np.testing.assert_array_equal(dest,[0,1,2,3,5,4,6,8,7])
        np.testing.assert_array_equal(cols,[0,2,1,1,0,2,2,0,1])
        with self.assertRaises(ValueError):
            mesh(2,4,1,v(1,3,5),v(1,2,2,1),v(0,1,0,1),v(1,2,2,4))

    @unittest.skipUnless(torch.cuda.is_available() and not torch.version.hip,"requires NVIDIA CUDA")
    def test_cuda_rows(self):
        dll=app/'build/windows/libmf6.dll'
        lib=c.CDLL(str(dll))
        kernel=NewtonAssembly(lib,audit=True)
        try:
            # Asymmetric slot order, vertical and horizontal edges, mixed
            # confined and convertible cells and a nonzero initial matrix.
            rng=np.random.default_rng(2468)
            n=11
            pairs=[(i,j) for i in range(n) for j in range(i+1,n) if j-i<4]
            ns=len(pairs)
            ia=[1]; ja=[]; jas=[]; pos={}
            for i in range(n):
                pos[i,i]=len(ja)
                ja.append(i+1); jas.append(0)
                for j in range(n):
                    if 0<abs(j-i)<4:
                        pos[i,j]=len(ja)
                        ja.append(j+1); jas.append(pairs.index(tuple(sorted((i,j))))+1)
                ia.append(len(ja)+1)
            m=len(ja)
            perm=rng.permutation(m)
            ihc=[int(k%3!=1) for k in range(ns)]
            ict=[1,1,0,1,0,1,1,1,1,1,1]
            cv=[1,0,1,1,1,1,0,1,1,1,1]
            ints=[np.array(x,np.int32) for x in [ia,ja,jas,perm+1,ihc,ict,cv]]
            top=np.linspace(9.,19.,n)
            bot=top-10.
            area=rng.uniform(7.,800.,n)
            cs=rng.uniform(.01,3.e3,ns)
            ss=rng.uniform(.001,.03,n)
            sy=rng.uniform(.05,.2,n)
            for j in range(4):
                h=bot+np.roll([-1.,0.,1.e-6,2.,3.,6.,9.999999,10.,12.,13.,14.],j)
                h[4]=h[5]
                old=bot+rng.uniform(-1,12,n)
                sat=np.array([smooth(h[i],top[i],bot[i])[0] if ict[i] else 1. for i in range(n)])
                a=rng.normal(size=m); b=rng.normal(size=n)
                doubles=[cs,top,bot,area,ss,sy,sat,old,h,a,b]
                params=[x.ctypes.data_as(ip) for x in ints]+[x.ctypes.data_as(dp) for x in doubles]
                dt=1.8+j
                def idx(i,k):return perm[pos[i,k]]
                for phase in (0,1):
                    if phase:
                        # Simulate arbitrary host changes before derivatives.
                        a+=rng.normal(size=m)
                        b+=rng.normal(size=n)
                    aa,bb=a.copy(),b.copy()
                    for e,(i,k) in enumerate(pairs):
                        u,v=(i,k) if h[i]>h[k] else (k,i)
                        if not phase:
                            cond=cs[e]
                            if ihc[e] and (ict[i] or ict[k]):cond*=sat[u]
                            for r,s in ((i,k),(k,i)):
                                aa[idx(r,r)]-=cond
                                aa[idx(r,s)]+=cond
                        elif ihc[e] and ict[u]:
                            term=-cs[e]*(h[u]-h[v])*smooth(h[u],top[u],bot[u])[1]
                            aa[idx(u,u)]+=term
                            aa[idx(v,u)]-=term
                            bb[u]+=term*h[u];bb[v]-=term*h[u]
                    for i in range(n):
                        d=idx(i,i)
                        t,z=top[i],bot[i]
                        sn,ds=smooth(h[i],t,z)
                        so=smooth(old[i],t,z)[0]
                        r1=ss[i]*area[i]*(1./dt)
                        r2=sy[i]*area[i]*(1./dt)
                        if not phase:
                            if cv[i]==0:
                                aa[d]-=r1
                                bb[i]-=r1*old[i]
                                continue
                            q=-r1*(old[i]-t) if so==1 else 0.
                            if sn==1:
                                aa[d]-=r1
                                q-=r1*t
                            bb[i]+=q
                            if 0.<sn<1.:
                                aa[d]-=r2
                                bb[i]+=-r2*(t-z)*so-r2*z
                            else:
                                bb[i]+=(t-z)*(r2*sn-r2*so)
                        elif cv[i] and 0.<sn<1.:
                            deriv=-r2*(t-z)*ds
                            aa[d]+=deriv+r2
                            bb[i]=bb[i]+r2*(t-z)*sn+deriv*h[i]+r2*z
                    self.assertEqual(kernel.callback(phase,n,m,ns,dt,*params),0,kernel.disabled)
                    np.testing.assert_allclose(a,aa,rtol=0.,atol=1.e-10)
                    np.testing.assert_allclose(b,bb,rtol=0.,atol=1.e-10)
            self.assertEqual(kernel.calls,[4,4])
        finally:
            kernel.close()


if __name__=='__main__':
    unittest.main(verbosity=2)
