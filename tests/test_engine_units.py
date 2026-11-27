"""Phase 1 regression tests for the existing editing engine's pure functions.

Stdlib unittest only (no new dependencies). Run from the project root:
    python -m unittest discover -s tests -v

These lock in the engine's current behaviour so the SaaS integration (Phase 4) can't silently break it.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import cut, presets, render, util  # noqa: E402
from engine.captions import _timeline_words  # noqa: E402


class CutPlanning(unittest.TestCase):
    def test_invert_basic(self):
        self.assertEqual(cut.invert([[2, 3], [5, 6]], 0, 10), [[0, 2], [3, 5], [6, 10]])

    def test_invert_overlapping_and_out_of_window(self):
        self.assertEqual(cut.invert([[-1, 1], [0.5, 2], [9, 12]], 0, 10), [[2, 9]])

    def test_invert_nothing_removed(self):
        self.assertEqual(cut.invert([], 1, 4), [[1, 4]])

    def test_merge_with_gap(self):
        self.assertEqual(cut.merge([[0, 1], [1.04, 2], [3, 4]], gap=0.05), [[0, 2], [3, 4]])

    def test_remap_inside_and_cut(self):
        keeps = [[0, 2], [5, 8]]
        self.assertAlmostEqual(cut.remap(1.0, keeps), 1.0)
        self.assertAlmostEqual(cut.remap(6.0, keeps), 3.0)
        self.assertIsNone(cut.remap(3.0, keeps))  # removed
        self.assertIsNone(cut.remap(9.0, keeps))  # past the end

    def test_limit_duration(self):
        keeps = [[0, 20], [30, 60], [70, 100]]
        out = cut.limit_duration(keeps, 45)
        self.assertEqual(out, [[0, 20], [30, 55.0]])
        self.assertAlmostEqual(sum(b - a for a, b in out), 45)

    def test_limit_duration_none(self):
        self.assertEqual(cut.limit_duration([[0, 5]], None), [[0, 5]])

    def test_filler_ranges(self):
        words = [{"word": "Um,", "start": 0, "end": 0.3}, {"word": "hello", "start": 0.3, "end": 0.6}]
        self.assertEqual(cut.filler_ranges(words, ["um"]), [[0, 0.3]])


class RenderHelpers(unittest.TestCase):
    def test_snap_to_frame_grid(self):
        out = render.snap([[0.01, 1.02], [2.0, 2.01]], 30)
        self.assertEqual(len(out), 1)  # sub-frame segment dropped
        a, b = out[0]
        self.assertAlmostEqual(a * 30, round(a * 30))
        self.assertAlmostEqual(b * 30, round(b * 30))

    def test_sum_expr_groups_long_sums(self):
        terms = [f"t{i}" for i in range(500)]
        expr = render.sum_expr(terms)
        self.assertIn("(", expr)
        self.assertEqual(expr.replace("(", "").replace(")", "").split("+"), terms)
        # no flat run longer than the group size
        self.assertLessEqual(max(len(p.split("+")) for p in expr.replace(")", "(").split("(")), 50)

    def test_reframe_filters(self):
        for mode in ("fit", "crop", "blur"):
            f = render.reframe_filter(mode, 1080, 1920)
            self.assertIn("1080", f)
            self.assertIn("setsar=1", f)


class Captions(unittest.TestCase):
    def test_words_remapped_and_fillers_dropped(self):
        words = [{"word": "hi", "start": 0.0, "end": 0.2},
                 {"word": "um", "start": 1.0, "end": 1.2},
                 {"word": "there", "start": 5.5, "end": 5.8}]
        out = _timeline_words(words, [[0, 2], [5, 8]], {"um"})
        texts = [w["word"] if "word" in w else w.get("text") for w in out]
        self.assertNotIn("um", texts)
        self.assertEqual(len(out), 2)


class PresetsAndUtil(unittest.TestCase):
    def test_all_types_load(self):
        for t in presets.TYPES:
            p = presets.load(t)
            for key in ("width", "height", "fps", "loudness", "silence_cut", "captions", "qc"):
                self.assertIn(key, p, f"{t} missing {key}")

    def test_platform_override(self):
        self.assertEqual(presets.load("reels", "tiktok")["max_duration"], 90)

    def test_unknown_type_rejected(self):
        with self.assertRaises(SystemExit):
            presets.load("nope")

    def test_safe_name_blocks_traversal(self):
        for bad in ("../../etc/passwd", "..\\..\\win", "a/b\\c", "..."):
            name = util.safe_name(bad)
            self.assertNotIn("/", name)
            self.assertNotIn("\\", name)
            self.assertNotIn("..", name)
        self.assertEqual(util.safe_name(""), "video")


if __name__ == "__main__":
    unittest.main()
