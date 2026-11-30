"""Run these fixture and geometry checks in the optional bench environment."""

import unittest

import numpy as np
from metrics import contacts, iou, mask, section_edges
from run import corners, scenes, vertical_hits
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
        ]:
            result = contacts(np.vstack([face, other]), np.arange(6).reshape(2, 3))[0]
            self.assertEqual((result["transverse"], result["coplanar"]), expected)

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
