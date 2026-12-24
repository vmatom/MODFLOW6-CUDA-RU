"""Regression checks for the transient fast path using the embedded runtime."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import numpy as np
from scipy.sparse import csr_matrix

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from transient_pcg import TransientPCG, pattern
import torch


def chain(n, edge=1., storage=.2, fixed=0):
    # Diagonal-first, including two boundary rows with fewer entries.
    cols = np.column_stack((np.arange(n),np.arange(n)-1,np.arange(n)+1))
    keep = (cols >= 0) & (cols < n)
    ptr = np.r_[0,np.cumsum(keep.sum(1))]
    values = np.full((n,3), -float(edge))
    values[:,0] = 2*edge + storage
    values[fixed] = [-1.,0.,0.]
    rhs = np.random.default_rng(15).normal(size=n)
    rhs[fixed] = 0.
    return csr_matrix((values[keep],cols[keep],ptr),shape=(n,n)), rhs


class PatternTests(unittest.TestCase):
    def test_reverse_and_padding(self):
        a,_ = chain(20)
        rev, cols = pattern(a)
        j = np.arange(a.nnz)
        np.testing.assert_array_equal(rev[rev],j)
        np.testing.assert_array_equal(a.indices[rev],np.repeat(np.arange(20),np.diff(a.indptr)))
        np.testing.assert_array_equal(cols[:,0],[1,0])

    def test_bad_patterns(self):
        a,_ = chain(15)
        a.indices[1] = 3
        self.assertIsNone(pattern(a))
        a.indices[1] = 0
        self.assertIsNone(pattern(a))
        a,_ = chain(15)
        a.sort_indices()
        self.assertIsNone(pattern(a))

    def test_no_compiler(self):
        a,r = chain(60)
        engine = TransientPCG()
        with patch.object(engine,'_setup',side_effect=OSError('NVRTC unavailable')):
            self.assertIsNone(engine.solve(a,r,1e-7))
        self.assertIsNone(engine.solve(a,r,1e-7))


@unittest.skipUnless(torch.cuda.is_available(), 'requires CUDA')
class SolverTests(unittest.TestCase):
    def setUp(self):
        self.engine = TransientPCG()
        self.addCleanup(self.engine.close)

    def test_changing_coefficients_and_fixed_rows(self):
        for k,dt,idx in [(1.,.02,0),(3.5,.5,150),(1.,.1,4098)]:
            a,r = chain(4099,k,dt,idx)
            original = a.data.copy()
            x,it,types = self.engine.solve(a,r,1e-7)
            self.assertGreater(it,0)
            self.assertEqual(x[idx],0.)
            self.assertLess(np.linalg.norm(r-a@x),1.01e-7)
            np.testing.assert_array_equal(a.data,original)
        self.assertEqual(self.engine.stats['solves'],3)
        # Same size but a different column order must not reuse the stale layout.
        a.indices[3:5] = a.indices[3:5][::-1]
        self.assertIsNone(self.engine.solve(a,r,1e-7))

    def test_nonsymmetric(self):
        a,r = chain(2081)
        self.assertIsNotNone(self.engine.solve(a,r,1e-7))
        a.data[4] *= .9
        self.assertIsNone(self.engine.solve(a,r,1e-7))
        self.assertEqual(self.engine.disabled,'ineligible matrix')

    def test_fixed_head_correction(self):
        a,r = chain(2053)
        r[0] = 1.
        self.assertIsNone(self.engine.solve(a,r,1e-7))

    def test_dominance(self):
        a,r = chain(2053,storage=0.)
        self.assertIsNone(self.engine.solve(a,r,1e-7))

    def test_limit(self):
        a,r = chain(2053,storage=1.e-6)
        self.assertIsNone(self.engine.solve(a,r,1e-7))
        self.assertIn('iteration cap',self.engine.disabled)


if __name__=='__main__':
    torch.set_num_threads(1)
    unittest.main(verbosity=2)
