"""Campo numérico arrastrable: arrastre, pasos, escritura y barrita de rango (sin Qt)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor import scrub_logic as sl  # noqa: E402


class DragTests(unittest.TestCase):
    def test_one_step_per_pixel(self):
        self.assertEqual(sl.drag_value(100.0, 25, 1.0, 0, 400, 1), 125.0)
        self.assertEqual(sl.drag_value(100.0, -30, 1.0, 0, 400, 1), 70.0)

    def test_shift_is_faster_and_ctrl_finer(self):
        self.assertEqual(sl.drag_value(0.0, 5, 1.0, -1000, 1000, 1, shift=True), 50.0)
        self.assertAlmostEqual(sl.drag_value(0.0, 5, 1.0, -1000, 1000, 1, ctrl=True), 0.5)

    def test_clamped_to_range(self):
        self.assertEqual(sl.drag_value(390.0, 500, 1.0, 0, 400, 0), 400.0)
        self.assertEqual(sl.drag_value(10.0, -500, 1.0, 0, 400, 0), 0.0)

    def test_small_ranges_use_their_step(self):
        self.assertAlmostEqual(sl.drag_value(0.5, 10, 0.01, 0, 1, 2), 0.6)

    def test_no_float_noise(self):
        self.assertEqual(sl.drag_value(0.1, 2, 0.1, 0, 10, 1), 0.3)


class StepAndTextTests(unittest.TestCase):
    def test_arrow_steps(self):
        self.assertEqual(sl.step_value(10, 1, 1.0, 0, 100, 0), 11)
        self.assertEqual(sl.step_value(10, -1, 1.0, 0, 100, 0, shift=True), 0)

    def test_parse_with_units_and_comma(self):
        self.assertEqual(sl.parse_text("75 %"), 75.0)
        self.assertEqual(sl.parse_text("640,5 px"), 640.5)
        self.assertEqual(sl.parse_text("-12.5°"), -12.5)
        self.assertIsNone(sl.parse_text("hola"))
        self.assertIsNone(sl.parse_text(""))

    def test_relative_typing(self):
        self.assertEqual(sl.apply_typed(100, "+=20", 0, 400, 1), 120.0)
        self.assertEqual(sl.apply_typed(100, "-=20", 0, 400, 1), 80.0)
        self.assertEqual(sl.apply_typed(100, "*2", 0, 400, 1), 200.0)
        self.assertEqual(sl.apply_typed(100, "/4", 0, 400, 1), 25.0)
        self.assertIsNone(sl.apply_typed(100, "/0", 0, 400, 1))
        self.assertEqual(sl.apply_typed(100, "999", 0, 400, 1), 400.0)

    def test_format(self):
        self.assertEqual(sl.format_value(640, 1, "X ", " px"), "X 640.0 px")
        self.assertEqual(sl.format_value(12.0, 0, suffix=" %"), "12 %")
        self.assertEqual(sl.format_value(-0.0, 1), "0.0")


class FillTests(unittest.TestCase):
    def test_fraction(self):
        self.assertEqual(sl.fill_fraction(50, 0, 100), 0.5)
        self.assertEqual(sl.fill_fraction(500, 0, 100), 1.0)
        self.assertEqual(sl.fill_fraction(5, 10, 10), 0.0)

    def test_bipolar_ranges_fill_from_zero(self):
        self.assertEqual(sl.bipolar(-100, 100), (True, 0.5))
        self.assertEqual(sl.bipolar(0, 100), (False, 0.0))


if __name__ == "__main__":
    unittest.main()
