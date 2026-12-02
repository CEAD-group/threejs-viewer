"""Compare final deposited surfaces, save metrics, raw meshes, and browser-ready panels."""

import argparse
import csv
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path as File
from time import perf_counter

import numpy as np
import shapely
from metrics import contacts, iou, mask, section_edges
from solids import Path, envelope

HERE = File(__file__).resolve().parent
ROOT = HERE.parents[2]


def path(points, breaks=()):
    pts = np.array(points, dtype=float)
    n = len(pts)
    flags = np.zeros(n, dtype=np.uint8)
    flags[list(breaks)] = 1
    return Path(pts, np.full(n, 20.0), np.full(n, 3.96), flags)


def scenes():
    fixtures = ROOT / "tests/fixtures"
    yield "stack", Path.read(fixtures / "stacked_corner_tube.bin")
    yield "arc", Path.read(fixtures / "stacked_arc_tube.bin")
    coarse = [[-35, 0, 0], [0, 0, 0], [0, 35, 0]]
    yield "elbow", path(coarse)
    yield (
        "subdivided",
        path([[-35, 0, 0], [-1, 0, 0], [0, 0, 0], [0, 1, 0], [0, 35, 0]]),
    )
    yield "retrace", path([[-35, 0, 0], [35, 0, 0], [-35, 0, 0]])
    for name, dz in (("cross_low", 0.1), ("cross_high", 5.0)):
        yield (
            name,
            path([[-35, 0, 0], [35, 0, 0], [35, 35, dz], [0, 35, dz], [0, -35, dz]]),
        )
    x = np.linspace(-45, 45, 19)
    yield "warp", path(np.column_stack([x, 12 * np.sin(x / 21), 0.00015 * x * x]))
    yield "parallel", path([[-35, 0, 0], [35, 0, 0], [35, 18, 0], [-35, 18, 0]])
    yield "break", path([[-50, 0, 0], [-18, 0, 0], [18, 0, 0], [50, 0, 0]], [2])


def baseline(source, blob, result, repeats):
    subprocess.run(
        ["node", HERE / "baseline.cjs", source, blob, result, str(repeats)], check=True
    )
    data = json.loads(result.read_text())
    return (
        np.array(data["vertices"]).reshape(-1, 3) * 1000,
        np.array(data["faces"]).reshape(-1, 3),
        {},
        data["times"],
    )


def build(path, sides, method, repeats, bands):
    projected = method != "solid"
    offsets = method == "offset"
    envelope(path, sides, projected, offsets=offsets, bands=bands)
    times = []
    for _ in range(repeats):
        start = perf_counter()
        v, f, info = envelope(path, sides, projected, offsets=offsets, bands=bands)
        times.append((perf_counter() - start) * 1000)
    return v, f, info, times


def corners(p):
    d = np.diff(p.points, axis=0)
    lens = np.linalg.norm(d, axis=1)
    turns = (d[:-1] * d[1:]).sum(1) < 0.5 * lens[:-1] * lens[1:]
    return 1 + np.flatnonzero(turns & (d[:-1, 2] == 0) & (d[1:, 2] == 0))


def footprint(p, z, offset):
    # Convex hull of the two independently buffered endpoint disks handles width interpolation.
    disks = shapely.buffer(
        shapely.points(p.points[:, :2]), p.widths / 2 - offset, quad_segs=64
    )
    segments = [
        shapely.convex_hull(shapely.union(disks[i], disks[i + 1]))
        for i in range(len(disks) - 1)
        if p.points[i, 2] == p.points[i + 1, 2] == z and not p.breaks[i + 1]
    ]
    return shapely.union_all(segments)


def sharp_metrics(p, v, f, crossings, overlaps):
    delta = np.arange(-14, 14, 0.25) + 0.125
    indices = corners(p)
    reference = {}
    rows = []
    for z in np.unique(p.points[indices, 2]):
        selected = indices[p.points[indices, 2] == z]
        edges = section_edges(v, f, z - 1.977)
        target = footprint(p, z, 0.003)
        for index in selected:
            x, y, _ = p.points[index]
            first = indices[p.points[indices, 2] == p.points[indices[0], 2]]
            site = int(np.argmin(np.linalg.norm(p.points[first, :2] - [x, y], axis=1)))
            xs, ys = delta + x, delta + y
            image = mask(edges, xs, ys)
            oracle = shapely.contains_xy(target, xs[None, :], ys[:, None])

            def local(points):
                return int(
                    np.count_nonzero(
                        (np.linalg.norm(points[:, :2] - [x, y], axis=1) < 14)
                        & (points[:, 2] <= z)
                        & (points[:, 2] > z - 3.96)
                    )
                )

            rows.append(
                dict(
                    index=int(index),
                    site=site,
                    top_mm=z,
                    layer_iou=iou(image, reference.setdefault(site, image)),
                    offset_iou=iou(image, oracle),
                    transverse=local(crossings),
                    coplanar=local(overlaps),
                )
            )
    return rows


def arc_metrics(p, v, f, crossings, overlaps):
    result = []
    reference = None
    for layer, run in enumerate(p.runs()):
        z = p.points[run[0], 2]
        # Align X at an interior station; all seven runs traverse this common Y range.
        pts = p.points[run]
        x = np.interp(680.0, pts[::-1, 1], pts[::-1, 0])
        xs = x + np.arange(-15, 15, 0.25) + 0.125
        ys = np.arange(663, 693, 0.25) + 0.125
        image = mask(section_edges(v, f, z - 1.977), xs, ys)
        target = shapely.contains_xy(footprint(p, z, 0.003), xs[None, :], ys[:, None])
        if reference is None:
            reference = image

        def within(points):
            return int(
                np.count_nonzero((points[:, 2] < z + 0.01) & (points[:, 2] > z - 3.97))
            )

        result.append(
            dict(
                index=int(run[0]),
                site="arc",
                top_mm=z,
                layer_iou=iou(image, reference),
                offset_iou=iou(image, target),
                transverse=within(crossings),
                coplanar=within(overlaps),
            )
        )
    return result


def vertical_hits(v, f, x=0.123, y=0.267):
    t = v[f]
    a, b, c = t[:, 0], t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    det = b[:, 0] * c[:, 1] - c[:, 0] * b[:, 1]
    ok = abs(det) > 1e-12
    a, b, c, det = a[ok], b[ok], c[ok], det[ok]
    u = ((x - a[:, 0]) * c[:, 1] - (y - a[:, 1]) * c[:, 0]) / det
    w = ((y - a[:, 1]) * b[:, 0] - (x - a[:, 0]) * b[:, 1]) / det
    inside = (u >= 0) & (w >= 0) & (u + w <= 1)
    return np.unique(
        np.round((a[:, 2] + b[:, 2] * u + c[:, 2] * w)[inside], 6)
    ).tolist()


def warp_height_delta(reference, probes):
    """Largest boundary height difference from the 3D reference. A probe with a
    different number of hits has lost or gained a surface: the comparison
    fails (None) and reports how many probes did."""
    missing = sum(len(r) != len(h) for r, h in zip(reference, probes, strict=True))
    delta = max(
        (abs(a - b) for r, h in zip(reference, probes) for a, b in zip(r, h)),
        default=0.0,
    )
    return dict(max_height_delta_mm=None if missing else delta, missing_probes=missing)


def valley_error(v, f):
    """Largest upper-surface error across the valley between the parallel
    passes. Every sample must hit a lower and an upper surface; otherwise the
    comparison fails (None) and reports how many samples did not."""
    ys = np.linspace(8.03, 9.97, 99)
    errors, missing = [], 0
    for y in ys:
        hits = vertical_hits(v, f, y=y)
        if len(hits) < 2:
            missing += 1
            continue
        ideal = -1.98 + min(1.98, 10 - min(y, 18 - y))
        errors.append(abs(hits[-1] - ideal))
    return dict(
        valley_max_mm=None if missing else max(errors),
        valley_samples=len(ys),
        valley_missing=missing,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=File, default=HERE.parent / "out/envelope")
    ap.add_argument(
        "--viewer", type=File, default=ROOT / "src/threejs_viewer/viewer/viewer.js"
    )
    ap.add_argument("--other-viewer", type=File)
    ap.add_argument("--sides", type=int, default=24)
    ap.add_argument("--bands", type=int, default=1)
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--scenes", nargs="+")
    opts = ap.parse_args()
    if opts.sides < 8 or opts.repeats < 1 or opts.bands < 1:
        ap.error("requires >=8 sides and positive bands and repeats")
    out = opts.out
    out.mkdir(parents=True, exist_ok=True)
    stats, corner_table = [], []
    source = {"viewer": opts.viewer}
    if opts.other_viewer:
        source["sector"] = opts.other_viewer
    meta = {k: hashlib.sha256(v.read_bytes()).hexdigest() for k, v in source.items()}
    meta.update(sides=opts.sides, bands=opts.bands, repeats=opts.repeats)
    (out / "config.json").write_text(json.dumps(meta, indent=2))
    with tempfile.TemporaryDirectory() as tmp:
        blob = File(tmp) / "input.bin"
        for name, p in scenes():
            if opts.scenes and name not in opts.scenes:
                continue
            p.write(blob)
            p = Path.read(blob)
            np.savez_compressed(
                out / f"{name}_input.npz", points=p.points, breaks=p.breaks
            )
            for method in [*source, "solid", "lift", "offset"]:
                if method in source:
                    v, f, info, times = baseline(
                        source[method], blob, File(tmp) / "mesh.json", opts.repeats
                    )
                else:
                    v, f, info, times = build(
                        p, opts.sides, method, opts.repeats, opts.bands
                    )
                row, crossings, overlaps = contacts(v, f)
                row.update(
                    scene=name,
                    method=method,
                    ms=float(np.median(times)),
                    times_ms=times,
                    **info,
                )
                if name in ("stack", "arc"):
                    metrics = sharp_metrics if name == "stack" else arc_metrics
                    for item in metrics(p, v, f, crossings, overlaps):
                        corner_table.append(dict(scene=name, method=method, **item))
                elif name.startswith("cross") or name == "break":
                    row["ray_heights_mm"] = vertical_hits(v, f)
                elif name in ("elbow", "subdivided", "retrace", "parallel"):
                    grid = np.arange(-49, 50, 0.25) + 0.113
                    edges = section_edges(v, f, -1.977)
                    target = footprint(p, 0, 0.003)
                    row["offset_iou"] = iou(
                        mask(edges, grid, grid),
                        shapely.contains_xy(target, grid[None, :], grid[:, None]),
                    )
                if name == "parallel":
                    row.update(valley_error(v, f))
                if name == "warp":
                    # Off the station grid: a ray through a mesh vertex can miss a surface.
                    probes = [
                        vertical_hits(v, f, x=x + 0.013, y=y + dy + 0.013)
                        for x, y, _ in p.points[2:-2]
                        for dy in (-7.0, 0.0, 7.0)
                    ]
                    if method == "solid":
                        reference_probes = probes
                    if method in ("lift", "offset"):
                        row.update(warp_height_delta(reference_probes, probes))
                np.savez_compressed(out / f"{name}_{method}.npz", v=v, f=f)
                stats.append(row)
                print(
                    name,
                    method,
                    row["triangles"],
                    row["transverse"],
                    row["coplanar"],
                    round(row["ms"], 1),
                    flush=True,
                )
    (out / "summary.json").write_text(json.dumps(stats, indent=2))
    if corner_table:
        with (out / "corners.csv").open("w") as f:
            writer = csv.DictWriter(f, fieldnames=corner_table[0])
            writer.writeheader()
            writer.writerows(corner_table)


if __name__ == "__main__":
    main()
