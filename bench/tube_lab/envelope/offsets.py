"""Mesh nested round offsets in XY, including outline merges and disappearing holes."""

import numpy as np
import shapely
from manifold3d import Manifold, Mesh64


def clearance(point, xy, radii):
    """Maximum disk radius minus distance along the linear, variable-width segments."""
    edges = np.diff(xy, axis=0)
    length = np.linalg.norm(edges, axis=1)
    tangent = edges / np.maximum(length, 1e-20)[:, None]
    q = point - xy[:-1]
    along = (q * tangent).sum(1)
    perp = np.linalg.norm(q - along[:, None] * tangent, axis=1)
    dr = np.diff(radii)
    slope = dr / np.maximum(length, 1e-20)
    advance = along + perp * slope / np.sqrt(np.maximum(1 - slope * slope, 1e-20))
    s = np.clip(advance, 0, length)
    frac = s / np.maximum(length, 1e-20)
    frac = np.where(slope >= 1, 1, np.where(slope <= -1, 0, frac))
    return np.max(
        radii[:-1] + dr * frac - np.linalg.norm(q - frac[:, None] * edges, axis=1)
    )


def planar_mesh(points, widths, heights, sides, bands=4):
    """Triangulate each chamfer band in plan so contours need no vertex correspondence."""
    xy = points[:, :2]
    radii, half = widths / 2, heights[0] / 2
    angle = np.arange(sides) * 2 * np.pi / sides
    circle = np.column_stack([np.cos(angle), np.sin(angle)])
    vertices, triangles, thickness = [], [], {}
    fasten = {}

    def vertex(coord, z):
        key = (*coord, z - half)
        if key not in fasten:
            fasten[key] = len(vertices)
            vertices.append(key)
        return fasten[key]

    def face(coords):
        top = [vertex(q, thickness[q]) for q in coords]
        bottom = [vertex(q, -thickness[q]) for q in coords]
        triangles.extend((top, bottom[::-1]))

    def polygon(depth):
        ring = xy[:, None, :] + (radii - depth)[:, None, None] * circle
        hulls = shapely.convex_hull(
            shapely.multipoints(np.concatenate((ring[:-1], ring[1:]), axis=1))
        )
        return shapely.union_all(hulls)

    def remember(poly, depth):
        for ring in shapely.get_rings(shapely.get_parts(poly)):
            for coord in ring.coords:
                thickness[coord] = depth

    depths = np.linspace(0, half, bands + 1)
    shell = polygon(0.0)
    remember(shell, 0.0)
    for i, depth in enumerate(depths):
        if i == bands:
            region = shell
        else:
            core = polygon(depths[i + 1])
            remember(core, depths[i + 1])
            region = shell.difference(core)
            shell = core
        for part in shapely.get_parts(region):
            triangulation = shapely.constrained_delaunay_triangles(part)
            for poly in shapely.get_parts(triangulation):
                coords = list(shapely.orient_polygons(poly).exterior.coords)[:3]
                boundary = []
                for a, b in zip(coords, coords[1:] + coords[:1]):
                    boundary.append(a)
                    if i == bands or thickness[a] != thickness[b]:
                        continue
                    # Same-level diagonals can bridge a valley or pinch the two skins together.
                    edge = shapely.LineString([a, b])
                    if part.boundary.covers(edge):
                        continue
                    mid = tuple((np.array(a) + b) * 0.5)
                    thickness[mid] = np.clip(
                        clearance(mid, xy, radii), max(1e-8, depth), depths[i + 1]
                    )
                    boundary.append(mid)
                if len(boundary) == 3 and any(thickness[q] for q in coords):
                    face(coords)
                else:
                    center = tuple(np.mean(coords, axis=0))
                    thickness[center] = np.clip(
                        clearance(center, xy, radii), max(1e-8, depth), depths[i + 1]
                    )
                    for a, b in zip(boundary, boundary[1:] + boundary[:1]):
                        face((a, b, center))
    result = Manifold(Mesh64(np.array(vertices), np.array(triangles, dtype=np.uint64)))
    if result.is_empty():
        raise ValueError(f"offset triangulation produced {result.status()}")
    return result
