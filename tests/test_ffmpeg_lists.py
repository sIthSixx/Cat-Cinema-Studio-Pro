"""Lectura de `ffmpeg -filters` y `ffmpeg -encoders` en FFmpeg 6 y FFmpeg 9 (que cambió las columnas de banderas)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyedit import hardware as hw  # noqa: E402
from pyedit.effects import parse_filters  # noqa: E402

FILTERS_FFMPEG6 = """Filters:
  T.. = Timeline support
  .S. = Slice threading
  ..C = Command support
  A = Audio input/output
  V = Video input/output
  N = Dynamic number and/or type of input/output
  | = Source or sink filter
 ... abench            A->A       Benchmark part of a filtergraph.
 TSC colorbalance      V->V       Adjust the color balance.
 T.C hue               V->V       Adjust the hue and saturation of the input video.
 ... amix              N->A       Audio mixing.
 ... color             |->V       Provide an uniformly colored input.
"""

FILTERS_FFMPEG9 = """Filters:
  T.. = Timeline support
  .S. = Slice threading
  A = Audio input/output
  V = Video input/output
  N = Dynamic number and/or type of input/output
  | = Source or sink filter
  ------
 .. abench            A->A       Benchmark part of a filtergraph.
 TS colorbalance      V->V       Adjust the color balance.
 T. hue               V->V       Adjust the hue and saturation of the input video.
 .. amix              N->A       Audio mixing.
 .. color             |->V       Provide an uniformly colored input.
"""

ENCODERS_FFMPEG9 = """Encoders:
 V..... = Video
 A..... = Audio
 ------
 V....D libx264              libx264 H.264 / AVC / MPEG-4 AVC / MPEG-4 part 10 (codec h264)
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder (codec h264)
 A....D aac                  AAC (Advanced Audio Coding)
"""

EXPECTED = {"abench", "colorbalance", "hue", "amix", "color"}


class FilterListTests(unittest.TestCase):
    def test_ffmpeg6_columns(self):
        self.assertEqual(parse_filters(FILTERS_FFMPEG6), EXPECTED)

    def test_ffmpeg9_columns(self):
        self.assertEqual(parse_filters(FILTERS_FFMPEG9), EXPECTED)

    def test_legend_is_not_a_filter(self):
        self.assertNotIn("=", parse_filters(FILTERS_FFMPEG9))


class EncoderListTests(unittest.TestCase):
    def test_ffmpeg9_encoders_without_legend(self):
        self.assertEqual(hw.parse_encoders(ENCODERS_FFMPEG9), ["libx264", "h264_nvenc"])


if __name__ == "__main__":
    unittest.main()
