"""Build a self-contained mesh inspector and capture matched-camera comparison plates."""

import argparse
import base64
import json
import zlib
from pathlib import Path

import numpy as np


def encode(array, dtype):
    return base64.b64encode(
        zlib.compress(np.ascontiguousarray(array, dtype).tobytes())
    ).decode()


def view(scene, title, caption, center, camera):
    return dict(scene=scene, title=title, caption=caption, center=center, camera=camera)


def html(out):
    stats = json.loads((out / "summary.json").read_text())
    views = {}
    models = {}
    titles = dict(
        stack="Whole stack",
        arc="Sampled arc",
        elbow="Sparse elbow",
        subdivided="Subdivided elbow",
        retrace="Exact retrace",
        cross_low="Crossing at 0.1 mm",
        cross_high="Crossing at 5 mm",
        warp="Gently warped path",
        parallel="Parallel passes",
        **{"break": "Travel break"},
    )
    captions = dict(
        stack="Seven layers and their height-changing connections.",
        arc="Seven independently sampled curved paths with slightly different bead widths.",
        elbow="A 90° turn between two 35 mm legs.",
        subdivided="The same elbow with an extra point 1 mm from the turn on each leg.",
        retrace="A 70 mm pass followed by an exact return along the same line.",
        cross_low="The centerlines cross with a 0.1 mm height difference.",
        cross_high="The centerlines cross with a 5 mm height difference. The expected air gap is 1.04 mm.",
        warp="A gently curved, nonplanar centerline with 0.30 mm of longitudinal bow.",
        parallel="Passes spaced 18 mm apart overlap at mid-height and separate near their tops.",
        **{
            "break": "Two disconnected passes with a travel move between their endpoints."
        },
    )
    if any(r["scene"] == "stack" for r in stats):
        views["corner"] = view(
            "stack",
            "Stacked sharp corner",
            "The same programmed turn on seven layers, viewed from outside the elbow.",
            [504.9, 1061.67, 154.5],
            [0.95, 0.32, 66],
        )
    for name in dict.fromkeys(r["scene"] for r in stats):
        inp = np.load(out / f"{name}_input.npz")
        pts = inp["points"]
        pairs = np.arange(len(pts) - 1)[inp["breaks"][1:] == 0]
        models[name] = dict(
            input=dict(
                v=encode(pts, "<f4"),
                f=encode(np.column_stack([pairs, pairs + 1]), "<u4"),
                stat=f"{len(pts):,} spine points",
            )
        )
        for r in (r for r in stats if r["scene"] == name):
            mesh = np.load(out / f"{name}_{r['method']}.npz")
            models[name][r["method"]] = dict(
                v=encode(mesh["v"], "<f4"),
                f=encode(mesh["f"], "<u4"),
                stat=f"{r['triangles']:,} triangles · {r['transverse']:,} crossing pairs",
            )
        center = (np.min(pts, axis=0) + np.max(pts, axis=0)) / 2
        center[2] -= 2
        az, el, ext = (-1.4, 0.72, max(np.ptp(pts, axis=0)[:2]) * 1.15 + 22)
        if name == "stack":
            az, el, ext = -1.43, 0.81, 370
        if name == "arc":
            az, el, ext = 0.2, 0.42, 115
        if name == "cross_high":
            az, el, ext = -1.1, 0.21, 85
        views[name] = view(
            name, titles[name], captions[name], center.tolist(), [az, el, ext]
        )
    result = out / "comparison.html"
    result.write_text(
        Path(__file__)
        .with_name("compare.html")
        .read_text()
        .replace(
            "PAYLOAD",
            json.dumps(dict(scenes=models, views=views), separators=(",", ":")),
        )
    )
    return result, views


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--capture", action="store_true")
    ap.add_argument("--chromium", type=Path)
    opts = ap.parse_args()
    file, views = html(opts.out)
    if opts.capture:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=opts.chromium, args=["--enable-unsafe-swiftshader"]
            )
            page = browser.new_page(
                viewport={"width": 1800, "height": 720}, device_scale_factor=1
            )
            page.goto(file.resolve().as_uri())
            page.wait_for_function("window.ready === true")
            for key in views:
                page.evaluate("(k)=>window.showScene(k)", key)
                page.locator("main").screenshot(path=opts.out / f"{key}.png")
                if key == "corner":
                    page.locator("#wire").check()
                    page.locator("main").screenshot(path=opts.out / "corner_wire.png")
                    page.locator("#wire").uncheck()
            browser.close()


if __name__ == "__main__":
    main()
