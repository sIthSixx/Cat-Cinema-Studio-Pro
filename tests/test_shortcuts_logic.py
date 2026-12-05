import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import shortcuts_logic as sl  # noqa: E402


class ShortcutsTest(unittest.TestCase):
    D = {"a": ["Ctrl+K"], "b": ["Space"], "c": [], "d": ["Q", "Shift+Q"]}

    def test_effective_diff_and_conflicts(self):
        cur = sl.effective(self.D, {"a": ["Ctrl+J", "Ctrl+J"], "c": ["Space"], "zzz": ["X"], "d": []})
        self.assertEqual(cur["a"], ["Ctrl+J"])
        self.assertEqual(cur["d"], [])
        self.assertNotIn("zzz", cur)
        self.assertEqual(sl.diff(self.D, cur), {"a": ["Ctrl+J"], "c": ["Space"], "d": []})
        self.assertEqual(sl.conflicts(cur), {"space": ["b", "c"]})
        self.assertEqual(sl.diff(self.D, sl.effective(self.D, {})), {})
        self.assertEqual(sl.normalize([" ", "A", "A", "b"]), ["A", "b"])


if __name__ == "__main__":
    unittest.main()
