"""Bench-only swept envelopes. All coordinates are millimetres."""

from dataclasses import dataclass
import numpy as np
from offsets import planar_mesh
from manifold3d import Manifold, OpType


@dataclass
class Path:
    points: np.ndarray
    widths: np.ndarray
    heights: np.ndarray
    breaks: np.ndarray

    @classmethod
    def read(cls, file):
        data = file.read_bytes()
        if len(data) % 21:
            raise ValueError("invalid tube payload size")
        n = len(data) // 21
        values = np.frombuffer(data, "<f4", 5 * n).astype(float) * 1000
        return cls(
            values[: 3 * n].reshape(n, 3),
            values[3 * n : 4 * n],
            values[4 * n :],
            np.frombuffer(data, "u1", n, 20 * n),
        )

    def write(self, file):
        values = np.r_[self.points.ravel(), self.widths, self.heights]
        file.write_bytes(
            (values / 1000).astype("<f4").tobytes() + self.breaks.astype("u1").tobytes()
        )

    def runs(self):
        return np.split(
            np.arange(len(self.points)), np.flatnonzero(self.breaks[1:]) + 1
        )


def union(solids):
    return Manifold.batch_boolean(solids, OpType.Add)


def sweep(points, widths, heights, sides):
    # Each station is the solid of revolution of the viewer's wide, chamfered bead.
    if np.any(widths < heights) or np.any(heights <= 0):
        raise ValueError("bench profile requires width >= height > 0")
    angle = np.arange(sides) * (2 * np.pi / sides)
    circle = np.column_stack([np.cos(angle), np.sin(angle)])
    radius = np.column_stack([widths - heights, widths, widths - heights]) / 2
    rings = np.empty((len(points), 3, sides, 3))
    rings[:, :, :, :2] = radius[:, :, None, None] * circle
    rings[:, :, :, 2] = heights[:, None, None] * np.array([-1, -0.5, 0])[None, :, None]
    rings += points[:, None, None, :]
    return union(
        [
            Manifold.hull_points(rings[i : i + 2].reshape(-1, 3))
            for i in range(len(points) - 1)
        ]
    )


def drape(points, widths, tolerance):
    """Fit an affine field plus one longitudinal quadratic. Bound errors along segments."""
    xy = points[:, :2]
    origin = xy.mean(axis=0)
    centered = xy - origin
    axis = np.linalg.svd(centered, full_matrices=False)[2][0]
    along = centered @ axis
    scale = max(np.ptp(along), 1)
    design = np.column_stack([np.ones(len(xy)), centered / scale, (along / scale) ** 2])
    mean_z = points[:, 2].mean()
    coeff = np.linalg.lstsq(design, points[:, 2] - mean_z, rcond=None)[0]
    curvature = coeff[3] / scale**2

    def height(coords):
        delta = coords - origin
        return (
            mean_z
            + coeff[0]
            + delta @ coeff[1:3] / scale
            + curvature * (delta @ axis) ** 2
        )

    # The largest departure from a linear chord of a quadratic is attained at its midpoint.
    residual = (
        np.max(np.abs(points[:, 2] - height(xy)))
        + abs(curvature) * max(np.diff(along) ** 2) / 4
    )
    radius = widths.max() / 2
    slope = max(
        np.linalg.norm(coeff[1:3] / scale + 2 * curvature * t * axis)
        for t in (along.min() - radius, along.max() + radius)
    )
    # The lift also shifts material laterally away from the spine's sampled heights.
    bound = residual + radius * slope
    return height, curvature, float(bound), bound <= tolerance


def patches(path, project, tolerance):
    for run in path.runs():
        if len(run) < 2:
            continue
        if not project or drape(path.points[run], path.widths[run], tolerance)[3]:
            yield run
            continue
        # Keep every transition segment, sharing its endpoint with each adjacent planar patch.
        flat = np.diff(path.points[run, 2]) == 0
        limits = np.r_[0, 1 + np.flatnonzero(flat[1:] != flat[:-1]), len(run) - 1]
        for a, b in zip(limits, limits[1:]):
            yield run[a : b + 1]


def envelope(path, sides=24, project=False, tolerance=0.25, offsets=False, bands=1):
    solids, bounds, projected = [], [], 0
    for run in patches(path, project, tolerance):
        p = path.points[run].copy()
        w, h = path.widths[run], path.heights[run]
        if project:
            height, curve, bound, ok = drape(p, w, tolerance)
            bounds.append(bound)
            if ok:
                projected += 1
                p[:, 2] = 0
                if offsets and np.ptp(h) == 0 and np.min(w) > h[0]:
                    solid = planar_mesh(p, w, h, sides, bands)
                else:
                    solid = sweep(p, w, h, sides)
                if abs(curve) > 1e-10:
                    solid = solid.refine_to_length(
                        np.sqrt(tolerance / (4 * abs(curve)))
                    )

                def lift(vertices):
                    v = vertices.copy()
                    v[:, 2] += height(v[:, :2])
                    return v

                solids.append(solid.warp_batch(lift))
                continue
        solids.append(sweep(p, w, h, sides))
    result = union(solids)
    mesh = result.to_mesh64()
    if str(result.status()).split(".")[-1] != "NoError":
        raise RuntimeError(str(result.status()))
    return (
        np.asarray(mesh.vert_properties[:, :3]),
        np.asarray(mesh.tri_verts, dtype=np.int64),
        dict(lifted_patches=projected, patches=len(solids), bounds_mm=bounds),
    )
