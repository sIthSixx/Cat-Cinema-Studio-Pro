import os
import tempfile
import unittest

from editor import studio_state as ss


class VendorMoveTest(unittest.TestCase):
    def test_old_label_data_moves_to_kimera(self):
        with tempfile.TemporaryDirectory() as base:
            old = os.path.join(base, "VibeCodeLab", ss.APP_NAME)
            os.makedirs(old)
            with open(os.path.join(old, "settings.json"), "w", encoding="utf-8") as fh:
                fh.write("{}")
            path = ss.app_data_dir(base)
            self.assertEqual(path, os.path.join(base, "KimeraStudios", ss.APP_NAME))
            self.assertTrue(os.path.isfile(os.path.join(path, "settings.json")))
            self.assertFalse(os.path.exists(os.path.join(base, "VibeCodeLab")))

    def test_existing_new_folder_is_kept(self):
        with tempfile.TemporaryDirectory() as base:
            os.makedirs(os.path.join(base, "VibeCodeLab", ss.APP_NAME))
            new = os.path.join(base, "KimeraStudios", ss.APP_NAME)
            os.makedirs(new)
            self.assertEqual(ss.app_data_dir(base), new)
            self.assertTrue(os.path.isdir(os.path.join(base, "VibeCodeLab", ss.APP_NAME)))


if __name__ == "__main__":
    unittest.main()
