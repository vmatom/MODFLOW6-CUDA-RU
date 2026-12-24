"""Test-only large transient PCG dispatch, using the application's FP64 CUDA kernels."""
from make480 import *
from scipy.sparse import csr_matrix

def pattern(a):
    # This Voronoi mesh has variable face counts plus up to two vertical neighbors.
    n=a.shape[0]
    rows=a.indptr[:-1]
    width=int(np.diff(a.indptr).max())-1
    if not (n==475056 and a.shape==(n,n) and 1<=width<=20 and
            a.indptr.dtype==a.indices.dtype==np.int32 and a.indptr[0]==0 and
            a.indptr[-1]==a.indices.size==a.data.size and
            np.diff(a.indptr).min()>=1 and a.indices.min()>=0 and a.indices.max()<n and
            np.array_equal(a.indices[rows],np.arange(n))):
        return None
    ordered=csr_matrix((np.arange(a.nnz,dtype=np.int32),a.indices.copy(),a.indptr.copy()),shape=a.shape)
    ordered.sort_indices()
    transpose=ordered.T.tocsr()
    if not (ordered.has_canonical_format and np.array_equal(ordered.indptr,transpose.indptr)
            and np.array_equal(ordered.indices,transpose.indices)):
        return None
    reverse=np.empty_like(ordered.data)
    reverse[ordered.data]=transpose.data
    cols=np.zeros((width,n),dtype=np.int32)
    lengths=np.diff(a.indptr)
    for k in range(1,width+1):
        valid=lengths>k
        cols[k-1,valid]=a.indices[rows[valid]+k]
    return reverse,cols

def install():
    import forward_cuda, transient_pcg
    from graph_solver import GraphSolver
    transient_pcg.pattern=pattern
    class LargeSolver(GraphSolver):
        def __init__(self):
            super().__init__()
            self.pcg480=transient_pcg.TransientPCG()
        def __del__(self):
            if hasattr(self,'pcg480'):
                self.pcg480.close()
        def solve_mf6(self,a,rhs,tol):
            ans=self.pcg480.solve(a,rhs,tol)
            if ans is None:
                if not hasattr(self,'reported'):
                    self.reported=True
                    print('Default solver fallback',self.pcg480.disabled,flush=True)
                return super().solve_mf6(a,rhs,tol)
            return ans
    forward_cuda.GraphSolver=LargeSolver
