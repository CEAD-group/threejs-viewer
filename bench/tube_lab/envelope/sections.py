"""Compare the actual triangle-plane intersections of the generated meshes."""

import sys
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import numpy as np
from metrics import section_edges

out = Path(sys.argv[1])
columns = [
    ("viewer", "Viewer baseline"),
    ("solid", "3D swept union"),
    ("lift", "Projected solid + lift"),
    ("offset", "2D offsets + lift"),
]
fig, axes = plt.subplots(
    3, 4, figsize=(15, 7.8), sharex="row", sharey="row", layout="constrained"
)
for j, (method, title) in enumerate(columns):
    for i, (scene, perm, cut, xlim, ylim) in enumerate(
        [
            ("cross_low", [0, 2, 1], 0.267, (-12, 12), (-4.6, 0.8)),
            ("cross_high", [0, 2, 1], 0.267, (-12, 12), (-4.7, 5.8)),
            ("parallel", [1, 2, 0], 0.123, (7.3, 10.7), (-4.3, 0.4)),
        ]
    ):
        mesh = np.load(out / f"{scene}_{method}.npz")
        segments = section_edges(mesh["v"][:, perm], mesh["f"], cut)
        ax = axes[i, j]
        ax.add_collection(LineCollection(segments, colors="#12616d", linewidths=1.6))
        if scene == "parallel":
            y = np.linspace(*xlim, 301)
            depth = np.minimum(1.98, 10 - np.minimum(y, 18 - y))
            for z in (-1.98 - depth, -1.98 + depth):
                ax.plot(y, z, "--", lw=0.9, color="#b96227")
        if i == 0:
            ax.set_title(title, loc="left", fontsize=12, fontweight="bold")
        if j == 0:
            ax.set_ylabel(
                ["0.1 mm crossing", "5 mm crossing", "18 mm parallel passes"][i]
                + "\nHeight (mm)"
            )
        if i == 2:
            ax.set_xlabel("Across the passes (mm)")
        ax.set(xlim=xlim, ylim=ylim, facecolor="#f5f8f6")
        ax.grid(alpha=0.2)
fig.suptitle(
    "Cross-sections through the generated meshes", x=0.005, ha="left", fontsize=19
)
fig.supxlabel(
    "Solid lines show mesh sections. Dashed orange lines show the analytic chamfer in the valley.",
    fontsize=11,
)
fig.savefig(out / "sections.png", dpi=150)
