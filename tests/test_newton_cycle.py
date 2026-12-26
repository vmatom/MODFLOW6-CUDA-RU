"""Check nonsymmetric Galerkin refresh, invalidation and V-cycle graph replay."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __name__ == '__main__' and '--app' in sys.argv:
    pos = sys.argv.index('--app')
    app = Path(sys.argv[pos+1]).resolve()
    del sys.argv[pos:pos+2]
else:
    app = Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0, str(app))
import numpy as np
from scipy.sparse import diags
import torch
import graph_solver
from newton_cycle import NewtonCycle, _aggregate_plan


def chain(n=4300, symmetric=False):
    lower = np.linspace(-.93, -.95, n-1)
    upper = lower if symmetric else np.linspace(-1., -.97, n-1)
    return diags((lower, np.full(n, 2.08), upper), (-1,0,1), format="csr")


class SymbolicTests(unittest.TestCase):
    def test_structural_zero(self):
        a = chain(20)
        p = np.arange(20,dtype=np.int32)//4
        a[3,4] = 0.
        order, offsets, keys = _aggregate_plan(a, p, 5)
        self.assertEqual(offsets[-1], a.nnz)
        for val in [0., -.6, .1]:
            a[3,4] = val
            agg = np.eye(5)[p]
            check = np.zeros(25)
            check[keys] = np.add.reduceat(a.data[order],offsets[:-1])
            np.testing.assert_allclose(check.reshape(5,5), agg.T @ a @ agg, atol=2e-14)


@unittest.skipUnless(torch.cuda.is_available() and not torch.version.hip, 'NVIDIA GPU required')
class CycleTests(unittest.TestCase):
    def test_new_coefficients_at_every_level(self):
        a = chain()
        a[17,18] = 0.
        cycle = NewtonCycle(a,graph_solver.graph_groups)
        self.assertGreater(len(cycle.levels),1)
        op = cycle.matrix.values().data_ptr()
        for value in [-.83, -.7]:
            a[17,18] = value
            a.setdiag(a.diagonal()+.01)
            self.assertTrue(cycle.matches(a))
            cycle.refresh(a)
            self.assertEqual(op, cycle.matrix.values().data_ptr())
            mat = a.copy()
            for k,(operator,_,parent) in enumerate(cycle.levels):
                ptr = operator.crow_indices().cpu().numpy()
                col = operator.col_indices().cpu().numpy()
                from scipy.sparse import csr_matrix
                current = csr_matrix((operator.values().cpu().numpy(),col,ptr),shape=mat.shape)
                self.assertLess(np.max(np.abs((current-mat).data),initial=0.),1e-12)
                np.testing.assert_allclose(cycle.weights[k].cpu().numpy(), .72/mat.diagonal(),atol=1e-12)
                p = parent.cpu().numpy()
                restr = csr_matrix((np.ones(len(p)), (p,np.arange(len(p)))))
                mat = (restr @ mat @ restr.T).tocsr()
            np.testing.assert_allclose(cycle.bottom.cpu().numpy(), mat.toarray(), atol=1e-12)
            np.testing.assert_allclose((cycle.bottom @ cycle.inverse).cpu().numpy(),
                                       np.eye(mat.shape[0]),atol=1.e-12)

    def test_capture_replay(self):
        a = chain()
        c = NewtonCycle(a,graph_solver.graph_groups,capture=True)
        if c.graph is None:
            self.skipTest(c.capture_error or 'CUDA graph capture unavailable')
        for value in (0., .15):
            a.setdiag(a.diagonal()+value)
            a[11,12] = -.95 + value
            c.refresh(a)
            rhs = torch.randn(len(c.diag),dtype=torch.float64,device='cuda')
            torch.testing.assert_close(c.apply(rhs), c(rhs),rtol=1.e-12,atol=1.e-12)

    def test_reuse_and_new_structure(self):
        a = chain()
        rhs = np.random.default_rng(33).normal(size=a.shape[0])
        solver = graph_solver.GraphSolver(reuse_newton=True)
        solver.prefer_general_cycle = True
        for i in range(3):
            if i==1:
                a[1,0] = -.67
                a.setdiag(a.diagonal()+.05)
            if i==2:
                a[101,102] = 0.
                a.eliminate_zeros()
            dx, _, tags = solver.solve_mf6(a.copy(), rhs, 1.e-7)
            self.assertEqual(tags[1],'bicgstab-graph-restart')
            self.assertLessEqual(np.linalg.norm(rhs-a@dx),1e-7)
            self.assertEqual(solver.stats['reused'], i==1)
        self.assertEqual(solver.mg_stats['builds'],2)
        self.assertEqual(solver.mg_stats['refreshes'],1)
        self.assertEqual(solver.mg_stats['retries'],0)

    def test_symmetric_transition_and_ineligible_diagonal(self):
        a = chain()
        rhs = np.random.default_rng(667).normal(size=a.shape[0])
        solver = graph_solver.GraphSolver(reuse_newton=True)
        solver.prefer_general_cycle = True
        solver.solve_mf6(a.copy(),rhs,1.e-7)
        bad = a.copy()
        bad[7,7] = -1.
        self.assertFalse(solver.newton.matches(bad))
        b = chain(symmetric=True)
        x,_,types = solver.solve_mf6(b.copy(),rhs,1.e-7)
        self.assertEqual(types[1],'pcg')
        self.assertIsNone(solver.newton)
        self.assertLessEqual(np.max(np.abs(rhs-b@x)),1e-7)

    def test_bad_cached_correction_is_never_accepted(self):
        a = chain()
        rhs = np.random.default_rng(223).normal(size=a.shape[0])
        solver = graph_solver.GraphSolver(reuse_newton=True)
        solver.prefer_general_cycle = True
        solver.solve_mf6(a.copy(),rhs,1.e-7)
        original = graph_solver._bicgstab
        def fail_cached(op,b,tol,apply,restart):
            if getattr(apply,'__self__',None) is not None:
                return torch.zeros_like(b),1
            return original(op,b,tol,apply,restart)
        with patch.object(graph_solver,'_bicgstab',side_effect=fail_cached):
            x,_,_ = solver.solve_mf6(a.copy(),rhs,1.e-7)
        self.assertIn('residual',solver.mg_stats['last_retry'])
        self.assertEqual(solver.mg_stats['retries'],1)
        self.assertLessEqual(np.linalg.norm(rhs-a@x),1e-7)
        self.assertIsNone(solver.newton)


if __name__=='__main__':
    unittest.main()
