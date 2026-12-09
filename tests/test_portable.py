"""Versión portable: con `portable.txt` junto al .exe los datos van a la carpeta `datos` de al lado."""
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import studio_state as st  # noqa: E402


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.exe_dir = self.tmp.name

    def test_installed_uses_appdata(self):
        base = os.path.join(self.tmp.name, "appdata")
        self.assertIsNone(st.portable_data_dir(self.exe_dir))
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": base}):
            path = st.app_data_dir(exe_dir=self.exe_dir)
        self.assertTrue(path.startswith(base))

    def test_portable_marker_keeps_data_next_to_exe(self):
        Path(self.exe_dir, st.PORTABLE_MARKER).write_text("portable", encoding="utf-8")
        path = st.app_data_dir(exe_dir=self.exe_dir)
        self.assertEqual(path, os.path.join(self.exe_dir, st.PORTABLE_DATA))
        self.assertTrue(os.path.isdir(path))

    def test_explicit_base_wins(self):
        Path(self.exe_dir, st.PORTABLE_MARKER).write_text("portable", encoding="utf-8")
        base = os.path.join(self.tmp.name, "otra")
        self.assertTrue(st.app_data_dir(base, exe_dir=self.exe_dir).startswith(base))


if __name__ == "__main__":
    unittest.main()
