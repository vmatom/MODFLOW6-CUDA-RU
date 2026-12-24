"""Offline selection, binary compatibility and failure paths. No GPU needed."""
import sys
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
from cuda_profile import VERSIONS, choose, compatible, require_cuda


class Selection(unittest.TestCase):
    def test_default(self):
        for sm in (0,75,80,86,89):
            self.assertEqual(choose("auto", sm), "cu121")
        self.assertEqual(choose("auto",120), "cu128")

    def test_override(self):
        self.assertEqual(choose("cu128",0), "cu128")
        self.assertEqual(choose("cu128",86), "cu128")
        with self.assertRaises(ValueError):
            choose("cu121",120)
        with self.assertRaises(ValueError):
            choose("other",86)

    def test_no_replacement(self):
        for sm in (0,86,120):
            self.assertEqual(choose("auto",sm,VERSIONS["cu128"]),"cu128")
        for mode, sm, old in (("auto",120,VERSIONS["cu121"]), ("cu121",86,VERSIONS["cu128"]),
                              ("cu128",86,VERSIONS["cu121"]), ("auto",86,"2.0.0")):
            with self.assertRaises(ValueError):
                choose(mode,sm,old)

    def test_device_arch(self):
        compatible(89,["sm_86"],"12.1",12010)
        compatible(120,["sm_120"],"12.8",12080)
        for sm, arch, cuda, api in ((120,"sm_90","12.8",12080), (120,"sm_120","12.1",12080),
                                    (120,"sm_120","12.8",12060), (86,"sm_89","12.1",12010),
                                    (120,"sm_120",None,13000), (121,"sm_120","12.8",13000)):
            with self.assertRaises(RuntimeError):
                compatible(sm,[arch],cuda,api)

    def test_profile_check(self):
        fake = SimpleNamespace(__version__=VERSIONS["cu128"], version=SimpleNamespace(cuda="12.8"),
            cuda=SimpleNamespace(init=lambda:None, get_device_capability=lambda:(12,0),
                                 get_arch_list=lambda:["sm_86","sm_120"]))
        with patch("cuda_profile.detect",return_value=dict(sm=120,driver_api=12080)):
            self.assertEqual(require_cuda(fake,"cu128")["sm"],120)
            with self.assertRaises(RuntimeError):
                require_cuda(fake,"cu121")
        with patch("cuda_profile.detect",return_value=dict(sm=86,driver_api=12080)):
            with self.assertRaises(RuntimeError):
                require_cuda(fake)
        with patch("cuda_profile.detect",side_effect=OSError("nvcuda")):
            with self.assertRaisesRegex(RuntimeError, "Check.cmd"):
                require_cuda(fake)


if __name__ == "__main__":
    unittest.main(verbosity=2)
