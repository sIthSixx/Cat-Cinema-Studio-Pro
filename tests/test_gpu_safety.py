"""Cat AI en la GPU hace un trabajo a la vez (dos redes en DirectML a la vez tumbaban el driver y el programa) y la
carpeta de datos es la real aunque Python venga de la Microsoft Store (FFmpeg no ve la carpeta desviada)."""
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import studio_state  # noqa: E402
from pyedit import catai  # noqa: E402


class FakeSession:
    def __init__(self, log):
        self.log, self.busy = log, False

    def run(self, *_a):
        if FakeSession.active:
            self.log.append("a la vez")
        FakeSession.active = True
        time.sleep(0.02)
        FakeSession.active = False
        return ["ok"]

    def get_inputs(self):
        return ["x"]


FakeSession.active = False


class GpuLockTests(unittest.TestCase):
    def test_two_networks_never_run_at_the_same_time(self):
        log = []
        a, b = catai._GpuSession(FakeSession(log)), catai._GpuSession(FakeSession(log))
        threads = [threading.Thread(target=lambda s=s: [s.run(None, {}) for _ in range(8)]) for s in (a, b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(log, [])
        self.assertEqual(a.get_inputs(), ["x"])                 # lo demás pasa tal cual

    def test_cpu_sessions_are_not_wrapped(self):
        with mock.patch.object(catai, "_make_session", return_value="cpu-session"):
            self.assertEqual(catai._session("m.onnx", "cpu"), "cpu-session")
            self.assertIsInstance(catai._session("m.onnx", "gpu"), catai._GpuSession)

    def test_release_waits_for_the_gpu(self):
        from pyedit import transcribe
        order = []
        with catai.GPU_LOCK:
            t = threading.Thread(target=lambda: (transcribe.release(), order.append("soltado")))
            t.start()
            time.sleep(0.1)
            order.append("trabajo terminado")
        t.join()
        self.assertEqual(order, ["trabajo terminado", "soltado"])


class DataFolderTests(unittest.TestCase):
    def test_store_python_uses_the_real_folder(self):
        with mock.patch.object(studio_state, "packaged_local_dir", return_value=os.path.join("X", "LocalCache", "Local")), \
                mock.patch.object(os, "makedirs"):
            path = studio_state.app_data_dir()
        self.assertTrue(path.startswith(os.path.join("X", "LocalCache", "Local")))
        self.assertTrue(path.endswith(os.path.join(studio_state.APP_VENDOR, studio_state.APP_NAME)))

    def test_detection_never_fails(self):
        found = studio_state.packaged_local_dir()
        self.assertTrue(found is None or "LocalCache" in found)


if __name__ == "__main__":
    unittest.main()
