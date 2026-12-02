"""Run these fixture and geometry checks in the optional bench environment."""

import tempfile
import unittest
from pathlib import Path as File

import numpy as np
from metrics import contacts, iou, mask, section_edges
from run import (
    ROOT,
    baseline,
    corners,
    scenes,
    valley_error,
    vertical_hits,
    warp_height_delta,
)
from solids import envelope


class EnvelopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = dict(scenes())

    def candidates(self, name):
        for project, offsets in ((False, False), (True, False), (True, True)):
            yield envelope(self.inputs[name], project=project, offsets=offsets)[:2]

    def test_detector_controls(self):
        face = np.array([[0.0, 0, 0], [2, 0, 0], [0, 2, 0]])
        for other, expected in [
            ([[0.2, 0.2, -1], [0.4, 0.4, 1], [1.4, 0.4, 0]], (1, 0)),
            ([[0.1, 0.1, 0], [1, 0.1, 0], [0.1, 1, 0]], (0, 1)),
            ([[0, 0, 0], [2, 0, 0], [0, -2, 0]], (0, 0)),
            # Exact duplicates, with the same and the opposite winding.
            ([[0, 0, 0], [2, 0, 0], [0, 2, 0]], (0, 1)),
            ([[0, 0, 0], [0, 2, 0], [2, 0, 0]], (0, 1)),
        ]:
            result = contacts(np.vstack([face, other]), np.arange(6).reshape(2, 3))[0]
            self.assertEqual((result["transverse"], result["coplanar"]), expected)

    def test_viewer_builds_from_the_checkout(self):
        """The default --viewer is the checkout's viewer.js; the harness must
        build with whatever helpers that builder needs."""
        with tempfile.TemporaryDirectory() as tmp:
            blob = File(tmp) / "input.bin"
            self.inputs["elbow"].write(blob)
            v, f, _, times = baseline(
                ROOT / "src/threejs_viewer/viewer/viewer.js",
                blob,
                File(tmp) / "mesh.json",
                1,
            )
        self.assertEqual(len(times), 1)
        np.testing.assert_allclose(vertical_hits(v, f), [-3.96, 0.0], atol=0.01)

    def test_warp_delta_fails_on_a_missing_surface(self):
        reference = [[-3.96, 0.0], [-3.96, 0.0]]
        self.assertEqual(
            warp_height_delta(reference, [[-3.95, 0.02], [-3.96, 0.0]]),
            dict(max_height_delta_mm=0.02, missing_probes=0),
        )
        for lost in ([-3.96], []):
            self.assertEqual(
                warp_height_delta(reference, [[-3.95, 0.02], lost]),
                dict(max_height_delta_mm=None, missing_probes=1),
            )

    def test_valley_error_fails_on_a_missing_surface(self):
        v, f = next(self.candidates("parallel"))
        whole = valley_error(v, f)
        self.assertEqual(whole["valley_missing"], 0)
        self.assertLess(whole["valley_max_mm"], 0.16)
        # Drop the upper surface over part of the valley.
        t = v[f]
        hole = (abs(t[:, :, 1].mean(1) - 9) < 0.5) & (t[:, :, 2].mean(1) > -1.5)
        holed = valley_error(v, f[~hole])
        self.assertGreater(holed["valley_missing"], 0)
        self.assertIsNone(holed["valley_max_mm"])

    def test_full_fixture(self):
        self.assertEqual(len(corners(self.inputs["stack"])), 77)
        for v, f in self.candidates("stack"):
            stats = contacts(v, f)[0]
            self.assertEqual((stats["transverse"], stats["coplanar"]), (0, 0))
            self.assertAlmostEqual(v[:, 2].min(), 140.04, places=3)
            self.assertAlmostEqual(v[:, 2].max(), 172.0, places=3)

    def test_arc_absolute_elevations(self):
        for v, f in self.candidates("arc"):
            for run in self.inputs["arc"].runs():
                z = self.inputs["arc"].points[run[0], 2]
                x, y = self.inputs["arc"].points[run[len(run) // 2], :2] + 0.013
                hits = np.array(vertical_hits(v, f, x, y))
                self.assertLess(abs(hits - z).min(), 1e-4)
                self.assertLess(abs(hits - (z - 3.96)).min(), 1e-4)

    def test_straight_subdivision(self):
        grid = np.arange(-48, 49, 0.25) + 0.117
        for (v, f), (w, g) in zip(
            self.candidates("elbow"), self.candidates("subdivided")
        ):
            a = mask(section_edges(v, f, -1.977), grid, grid)
            b = mask(section_edges(w, g, -1.977), grid, grid)
            self.assertEqual(iou(a, b), 1.0)

    def test_crossing_heights(self):
        for name, expected in [
            ("cross_low", [-3.96, 0.1]),
            ("cross_high", [-3.96, 0, 1.04, 5]),
        ]:
            for v, f in self.candidates(name):
                np.testing.assert_allclose(
                    vertical_hits(v, f),
                    expected,
                    atol=0.15 if name == "cross_low" else 1e-4,
                )

    def test_travel_gap(self):
        for v, f in self.candidates("break"):
            self.assertEqual(vertical_hits(v, f), [])

    def test_parallel_passes(self):
        for v, f in self.candidates("parallel"):
            hits = vertical_hits(v, f, y=9.0)
            self.assertEqual(len(hits), 2)
            np.testing.assert_allclose(hits, [-2.98, -0.98], atol=0.16)


if __name__ == "__main__":
    unittest.main()
