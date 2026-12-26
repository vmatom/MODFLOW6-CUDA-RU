"""Preflight estimation only. No model runtime or PyTorch is needed."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if __name__=='__main__' and '--app' in sys.argv:
    i=sys.argv.index('--app')
    app=Path(sys.argv[i+1]).resolve()
    del sys.argv[i:i+2]
else:
    app=Path(__file__).resolve().parents[1]/'app'
sys.path.insert(0,str(app))
import forward_memory as mem


class PreviewTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root=Path(directory.name)
        self.sim=self.root/'mfsim.nam'
        self.sim.write_text('BEGIN MODELS\n GWF6 "mine model.nam" M\nEND MODELS\n')
        self.model=self.root/'mine model.nam'
        self.model.write_text('BEGIN packages\n DISV6 abc.disv\nEND packages\n')
        self.grid=self.root/'abc.disv'
        self.grid.write_text('BEGIN DIMENSIONS\n NLAY 5\n NCPL 125522\nEND DIMENSIONS\n')

    def test_dimensions_and_growth(self):
        self.assertEqual(mem.geometry(self.sim),(627610,5397446,True))
        lo,hi=mem.budget(*mem.geometry(self.root),'gpu')
        self.assertLess(lo,hi)
        self.assertLess(hi,mem.budget(2000000,17000000,True,'gpu')[1])
        self.assertLess(mem.budget(*mem.geometry(self.root),'opencl')[1],hi)

    def test_dis_and_gwt(self):
        self.model.write_text('BEGIN packages\n DIS6 abc.disv\nEND packages\n')
        self.grid.write_text('begin dimensions\nnlay 1\nnrow 3\nncol 40\nend dimensions\n')
        self.sim.write_text('BEGIN MODELS\n GWF6 "mine model.nam" M\n GWT6 "mine model.nam" T\nEND MODELS\n')
        self.assertEqual(mem.geometry(self.sim),(240,1028,False))

    def test_headroom_and_missing_counters(self):
        for free,expected in ((3200,False),(1400,True),(100,True)):
            with patch.object(mem,'available',return_value=(8192,free)):
                line,warn=mem.preview(self.root,'gpu')
                self.assertIn('627 610',line)
                self.assertEqual(warn,expected)
        with patch.object(mem,'available',side_effect=OSError('No NVML')):
            self.assertIn('≈',mem.preview(self.root,'gpu')[0])
        with patch.object(mem,'available') as meter:
            self.assertFalse(mem.preview(self.root,'cpu')[1])
            meter.assert_not_called()

    def test_ignored_unsafe_and_missing_input(self):
        for path in ('../alternative.disv','unknown.disv','other.cmd'):
            self.model.write_text(f'BEGIN PACKAGES\nDISV6 {path}\nEND PACKAGES\n')
            with patch.object(mem,'available') as meter:
                self.assertNotIn('≈',mem.preview(self.sim,'gpu')[0])
                meter.assert_not_called()


if __name__=='__main__':
    unittest.main()
