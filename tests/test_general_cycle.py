"""Exercise the DISV fallback without relying on device-specific rounding."""
from pathlib import Path
import sys, unittest
from unittest.mock import patch
import numpy as np
import torch
from scipy.sparse import diags

if __name__ == '__main__' and '--app' in sys.argv:
    pos=sys.argv.index('--app')
    app=Path(sys.argv[pos+1]).resolve()
    del sys.argv[pos:pos+2]
else:
    app=Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0,str(app))
import graph_solver
from torch_solver import _bicgstab


def system():
    n=1300
    a=diags((-.97,2.04,-1.),(-1,0,1),shape=(n,n),format='csr',dtype=float)
    return a,np.random.default_rng(39).standard_normal(n)


@unittest.skipUnless(torch.cuda.is_available() and not torch.version.hip,'NVIDIA GPU required')
class NewtonTests(unittest.TestCase):
    def test_restart(self):
        a,b=system()
        x,it=_bicgstab(graph_solver._csr(a),graph_solver._gpu(b),1e-7,lambda r: r/2.04,restart=20)
        self.assertGreater(it,20)
        self.assertLessEqual(np.linalg.norm(b-a@x.cpu().numpy()),1e-7)

    def test_fallback_and_changed_matrix(self):
        solver=graph_solver.GraphSolver()
        a,b=system()
        with patch.object(graph_solver,'solve_cuda',side_effect=ArithmeticError('breakdown')) as normal:
            for k in (0.1,0.2):
                a[1,0]=-.97+k
                dx,it,info=solver.solve_mf6(a.copy(),b,1e-7)
                self.assertEqual(info[1],'bicgstab-graph-restart')
                self.assertLessEqual(np.linalg.norm(b-a@dx),1e-7)
                self.assertIsNone(solver.cycle)
            self.assertEqual(normal.call_count,1)

    def test_no_fallback_outside_disv(self):
        a,b=system()
        with patch.object(graph_solver,'solve_cuda',side_effect=ArithmeticError('breakdown')):
            with self.assertRaisesRegex(ArithmeticError,'breakdown'):
                graph_solver.GraphSolver().solve(a,b,1e-7)

    def test_reject_wrong_solution(self):
        a,b=system()
        with patch.object(graph_solver,'solve_cuda',side_effect=ArithmeticError('breakdown')), \
             patch.object(graph_solver,'_bicgstab',return_value=(torch.zeros(len(b),device='cuda'),1)):
            with self.assertRaisesRegex(ArithmeticError,'residual'):
                graph_solver.GraphSolver().solve_mf6(a,b,1e-7)


if __name__=='__main__':
    unittest.main()
