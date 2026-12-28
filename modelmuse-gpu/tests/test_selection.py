"""No GPU or model run required. Simulate reordered, duplicate and missing adapters."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gpu" / "solver" / "src"))
import gpu_devices


def card(kind, addr, index):
    return dict(id=kind + ":" + addr, backend=kind, bus=addr, name="Same board", index=index)


class DeviceSelection(unittest.TestCase):
    def setUp(self):
        self.nvidia = [(card("cuda", "A", 0), None), (card("cuda", "B", 1), None)]
        self.amd = [(card("opencl", "11", 0), 11), (card("opencl", "22", 1), 22)]
        for name, pairs in (("cuda_devices", self.nvidia), ("amd_devices", self.amd)):
            stub = patch.object(gpu_devices, name, return_value=pairs)
            stub.start()
            self.addCleanup(stub.stop)

    def test_reordered_adapters(self):
        ids = [d["id"] for d in gpu_devices.inventory()["devices"]]
        self.assertEqual(ids, ["cuda:A", "cuda:B", "opencl:11", "opencl:22"])
        self.nvidia.reverse()
        self.amd.reverse()
        for group in (self.nvidia, self.amd):
            for i, (d, handle) in enumerate(group):
                d["index"] = i
        self.assertEqual(gpu_devices.resolve(ids[1])[0]["index"], 0)
        self.assertEqual(gpu_devices.resolve(ids[3])[1], 22)
        self.assertEqual(gpu_devices.resolve("opencl:1")[1], 11)

    def test_removal_does_not_redirect_explicit_choice(self):
        self.amd.pop()
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            gpu_devices.resolve("opencl:22")
        self.nvidia.clear()
        self.assertEqual(gpu_devices.resolve(None)[1], 11)
        self.amd.clear()
        self.assertEqual(gpu_devices.inventory()["devices"], [])
        with self.assertRaisesRegex(RuntimeError, "No compatible GPU"):
            gpu_devices.resolve(None)

    def test_ambiguous_devices_removed(self):
        self.amd[1][0]["id"] = self.amd[0][0]["id"]
        result = gpu_devices.inventory()
        self.assertEqual([item["id"] for item in result["devices"]], ["cuda:A", "cuda:B"])
        self.assertTrue(result["warnings"])
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            gpu_devices.resolve("opencl:11")

    def test_driver_error_does_not_hide_other_vendor(self):
        with patch.object(gpu_devices, "cuda_devices", side_effect=OSError("Driver unavailable")):
            result = gpu_devices.inventory()
            self.assertEqual(len(result["devices"]), 2)
            self.assertEqual(result["devices"][0]["backend"], "opencl")
            self.assertTrue(result["warnings"])


if __name__ == "__main__":
    unittest.main()
