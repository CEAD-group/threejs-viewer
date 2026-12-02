"""Independent triangle-pair and cross-section measurements in millimetres."""

from itertools import combinations

import numpy as np
import shapely
from igl.copyleft import cgal


def contacts(vertices, faces):
    # Weld identical coordinates so seams with duplicate normal/UV vertices count as adjacency.
    unique, inverse = np.unique(vertices, axis=0, return_inverse=True)
    f = inverse[faces]
    tri = unique[f]
    cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    area2 = np.linalg.norm(cross, axis=1)
    valid = area2 > 1e-10
    tri, f = tri[valid], f[valid]
    normals = cross[valid] / area2[valid, None]
    _, _, pairs, _, _ = cgal.remesh_self_intersections(unique, f, detect_only=True)
    pairs = np.asarray(pairs, dtype=np.int64).reshape(-1, 2)
    # CGAL skips faces on the same three welded vertices (either winding); add those pairs.
    _, group, counts = np.unique(
        np.sort(f, axis=1), axis=0, return_inverse=True, return_counts=True
    )
    group = group.ravel()
    known = {tuple(sorted(p)) for p in pairs.tolist()}
    duplicates = [
        p
        for g in np.flatnonzero(counts > 1)
        for p in combinations(np.flatnonzero(group == g).tolist(), 2)
        if p not in known
    ]
    pairs = np.vstack([pairs, np.array(duplicates, dtype=np.int64).reshape(-1, 2)])
    a, b = pairs.T
    ta, tb, na, nb = tri[a], tri[b], normals[a], normals[b]
    da = np.einsum("nij,nj->ni", ta - tb[:, :1], nb)
    db = np.einsum("nij,nj->ni", tb - ta[:, :1], na)
    eps = 1e-8
    proper = (
        (da.min(1) < -eps) & (da.max(1) > eps) & (db.min(1) < -eps) & (db.max(1) > eps)
    )
    flat = (abs(da).max(1) < eps) & (abs(db).max(1) < eps)
    overlap = np.zeros(len(a), dtype=bool)
    locations = np.zeros((len(a), 3))
    for axis in range(3):
        selected = np.flatnonzero(flat & (abs(na).argmax(1) == axis))
        if not len(selected):
            continue
        dims = np.arange(3) != axis
        polygons = shapely.intersection(
            shapely.polygons(ta[selected][:, :, dims]),
            shapely.polygons(tb[selected][:, :, dims]),
        )
        overlap[selected] = shapely.area(polygons) > 1e-10
        positive = overlap[selected]
        selected = selected[positive]
        centers = shapely.get_coordinates(shapely.centroid(polygons[positive]))
        locations[np.ix_(selected, dims)] = centers
        locations[selected, axis] = (
            ta[selected, 0, axis]
            - ((centers - ta[selected, 0][:, dims]) * na[selected][:, dims]).sum(1)
            / na[selected, axis]
        )
    # Intersect each triangle with the other's plane, then intersect the two line intervals.
    sel = np.flatnonzero(proper)
    for idx in sel:

        def cuts(t, d):
            pts = [t[i] for i in range(3) if abs(d[i]) <= eps]
            for i in range(3):
                j = (i + 1) % 3
                if d[i] * d[j] < 0:
                    pts.append(t[i] + (t[j] - t[i]) * (d[i] / (d[i] - d[j])))
            return np.array(pts)

        p, q = cuts(ta[idx], da[idx]), cuts(tb[idx], db[idx])
        line = np.cross(na[idx], nb[idx])
        line /= np.linalg.norm(line)
        pp, qq = (p - p[0]) @ line, (q - p[0]) @ line
        lo, hi = max(pp.min(), qq.min()), min(pp.max(), qq.max())
        proper[idx] = hi - lo > eps
        locations[idx] = p[0] + line * (lo + hi) / 2
    return (
        dict(
            triangles=len(faces),
            degenerate=int((~valid).sum()),
            transverse=int(proper.sum()),
            coplanar=int(overlap.sum()),
            other_contacts=int(len(a) - proper.sum() - overlap.sum()),
        ),
        locations[proper],
        locations[overlap],
    )


def section_edges(vertices, faces, z):
    tri = vertices[faces]
    tri = tri[(tri[:, :, 2].min(1) < z) & (tri[:, :, 2].max(1) > z)]
    edges = []
    for t in tri:
        pts = []
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            if (a[2] <= z) != (b[2] <= z):
                pts.append(a[:2] + (b[:2] - a[:2]) * ((z - a[2]) / (b[2] - a[2])))
        if len(pts) == 2:
            normal = np.cross(t[1] - t[0], t[2] - t[0])
            if (pts[1] - pts[0]) @ [-normal[1], normal[0]] < 0:
                pts.reverse()
            edges.append(pts)
    return np.asarray(edges).reshape(-1, 2, 2)


def mask(edges, xs, ys):
    """Sample nonzero winding on horizontal scanlines; overlapping oriented shells count as filled."""
    a, b = edges[:, 0], edges[:, 1]
    image = np.zeros((len(ys), len(xs)), dtype=bool)
    for i, y in enumerate(ys):
        active = (a[:, 1] <= y) != (b[:, 1] <= y)
        start, end = a[active], b[active]
        dx = end[:, 0] - start[:, 0]
        dy = end[:, 1] - start[:, 1]
        at = start[:, 0] + dx * ((y - start[:, 1]) / dy)
        order = np.argsort(at)
        winding = np.r_[0, np.cumsum(np.sign(dy[order]))]
        image[i] = winding[np.searchsorted(at[order], xs, side="right")] != 0
    return image


def iou(a, b):
    return float((a & b).sum() / (a | b).sum()) if (a | b).any() else 1.0
