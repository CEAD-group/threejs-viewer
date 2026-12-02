# Deposited bead envelope bench

Compare the viewer with three ways to construct the exterior of a wide, top-anchored bead. This experiment tests the final deposited shape. It includes an 801-station continuous path with seven stacked layers, a 110-station arc with seven disconnected ribbons, and eight synthetic controls. Dimensions are in millimetres internally. The two fixture blobs use the viewer's metre-based layout (XYZ, width, height and break mask).

## Reproduce

From the repository root, with Node and uv installed, run:

```sh
uv venv --python 3.13 bench/tube_lab/out/envelope-env
uv pip install --python bench/tube_lab/out/envelope-env/bin/python -r bench/tube_lab/envelope/requirements.txt
source bench/tube_lab/out/envelope-env/bin/activate
cd bench/tube_lab/envelope
python -m unittest -v test_envelope
python run.py
python sections.py ../out/envelope
python visuals.py ../out/envelope
```

Open `../out/envelope/comparison.html` in a WebGL 2 browser. The file embeds the input paths and indexed meshes. All panels share the same camera. For PNGs, install Chromium using `playwright install chromium` and run `python visuals.py ../out/envelope --capture`. An existing Chromium executable can be passed with `--chromium`.

The runner writes raw meshes as compressed NumPy arrays, individual build times in `summary.json`, viewer source hashes in `config.json` and one row per sharp corner or arc ribbon in `corners.csv`. Use `--viewer PATH` to select a revision, `--scenes stack parallel` to restrict inputs, and `--out PATH` for each experiment. The resolution sweep used `--sides 12`, `--sides 48`, or `--bands 4` with three timed repetitions.

## Geometry

- **Viewer** runs the viewer's LOD worker script under Node, assembled from `viewer.js` as the viewer assembles it, and builds through the worker's `buildGeometry`, so every helper the builder needs comes with it. It builds at full resolution with default round joins and budget and with `bead_ends="nozzle"`, the revolved-section end the other candidates also use. It receives the binary path, unbiased anchor offset and the viewer's deposition-order bias. The main fixture fits under the viewer's default LOD threshold.
- **3D swept union** revolves the chamfered section around the vertical axis at each station, takes the convex hull of successive station solids and unions those hulls with Manifold. For a constant profile this is a polyhedral Minkowski sweep. With changing dimensions the convex hull defines the interpolation. It preserves segment heights at crossings.
- **Projected solid + lift** fits an affine height field with a quadratic term along the dominant XY direction. A conservative screen uses station residual, chord sag and maximum slope times bead radius. The threshold is 0.25 mm. A rejected ribbon splits into horizontal and connecting runs. Each piece is tested independently. Accepted pieces are flattened, swept, tessellated for curvature and lifted through the fitted field. The remainder uses the 3D sweep. A final solid union resolves contact between pieces. The fit threshold controls projection error only. It gives no topology guarantee for gaps smaller than the tolerance.
- **2D offsets + lift** uses the same guard and assembly. On each eligible constant-height piece, GEOS unions variable-radius segment capsules in plan at the widest outline and at the edges of the flat top and bottom. The chamfer occupies the difference between two nested polygons. Constrained Delaunay triangulation of that region handles holes and changes in component count. Where an internal mesh edge connects samples of equal thickness, a midpoint and adjacent face samples recover the valley using the maximum disk clearance along the path. Mirrored skins join at the outer rim. Additional bands sample intermediate offsets using the same construction.

Both polygonal methods use 24 azimuth samples by default. A regular 24-gon inscribed in a 10 mm circle has 0.086 mm maximum chord sag. All candidates use round ribbon endpoints, and with round joins the viewer also rounds both ends at an interior travel break. The break test checks for an air gap, and the arc shape comparison uses a common interior window.

## Measurements

CGAL through libigl enumerates self-contact candidates after exact-coordinate welding and exclusion of triangles with double area below 1e-10 mm². The transverse count requires each triangle to straddle the other's plane and a positive shared line interval. The coplanar count requires plane distances below 1e-8 mm and projected overlap above 1e-10 mm². Faces on the same three welded vertices, with either winding, are counted as coplanar pairs as well, because CGAL does not report them. Boundary-only and ambiguous contacts are reported separately. These counts measure geometric overlap. Near-coplanar depth-buffer flicker calls for a separate camera and depth-precision experiment.

Shape is measured at 0.25 mm sample spacing using nonzero winding of actual mesh sections. For each of 77 sharp corners we align a 28 mm square on the programmed vertex and compare the section just off mid-height against the same site on layer one. Eleven layer-one self-comparisons are excluded from the reported consistency mean. A second score compares all windows with an independent high-resolution buffered-disk hull union of the planar stations. The full mesh includes the layer transitions that this planar reference omits. Corner contact counts use a 14 mm cylinder, and adjacent windows can overlap. For the seven arc ribbons we register X at Y = 680 mm and measure a shared 30 mm interior span. The input really changes between layers, so perfect consistency would be an inappropriate target.

Times are medians of five warm builds on one arm64 Mac. JS timings cover mesh construction, including normals. Python timings include patch selection, solid operations and extraction of positions and faces. They exclude file I/O, contact analysis, rendering and GPU upload. Different implementations and runtimes limit the interpretation of these timings.

## Full fixture results

The viewer row is for threejs-viewer 0.0.83 (`f53760d`), which has the fan joins and fold trim of #367.

| Method | Triangles | Transverse pairs | Coplanar pairs | Layer consistency, mean IoU | Planar reference, mean IoU | Build ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Viewer | 14,856 | 857 | 76 | 0.9615 | 0.9893 | 13.9 |
| 3D swept union | 57,382 | 0 | 0 | 0.9763 | 0.9910 | 483 |
| Projected solid + lift | 57,448 | 0 | 0 | 0.9763 | 0.9910 | 665 |
| 2D offsets + lift | 13,670 | 0 | 0 | 0.9763 | 0.9910 | 298 |

Seven planar patches passed the height screen, and seven connector patches used the 3D sweep. The worst sharp-corner reference IoU was 0.871 for the viewer and 0.915 for 2D offsets. On the seven-ribbon arc, offsets removed 387 transverse pairs and reduced triangle count from 3,024 to 2,218. The viewer scored **better** against the arc's interior footprint reference, 0.9995 versus 0.9948. Polygonal disks also approximate the support width along straight segments.

## Where projection loses information

- A high crossing with 5 mm centerline separation has four distinct boundary hits and **1.04 mm** of air. All candidates reproduce them. The 0.1 mm crossing has two exterior hits after union. At the probe, the reference top is 0.100 mm and the 2D lift gives 0.037 mm. This error comes from representing both passes with a shared height field.
- The gently warped scene has 0.30 mm of bow. Across 45 probes the 2D lift differs from the 3D reference by up to **0.086 mm** at the boundary. Every probe must hit the same number of surfaces as the reference; otherwise the comparison fails and reports the missing probes. The probes sit 0.013 mm off the station grid, because a ray through a mesh vertex can miss a surface. The tests also check that each ribbon in the arc fixture stays at its own absolute elevation.
- Two 18 mm-spaced passes touch at the middle and separate near the top. Across 99 samples the single-band valley has **0.131 mm** maximum upper-surface error. Every sample must hit a lower and an upper surface; otherwise the comparison fails and reports the missing samples. Four bands reduce it to **0.069 mm**, cost about 898 ms and increase the full fixture to **36,126 triangles**. Doubling the angular resolution alone leaves the valley error at 0.131 mm and increases the fixture to **18,960 triangles**. Local error-driven refinement across valleys is a better target.
- Subdividing the elbow 1 mm on either side of the vertex gives identical sampled mid-height occupancy for each candidate. Retraces and the travel gap are also included.

The solid union provides an independent reference for the projected methods. The offset approach warrants further work on local chamfer refinement, directional support on long segments, worker performance, and flat cut boundaries. All three use a vertical bead frame and approximate the exterior of the final material. Arbitrary tool orientations, UV ownership where passes meet, source-segment picking, previewing the active prefix and LOD transitions require additional design and tests before a viewer change.

A separate in-progress local-patch mesher also uses planar offsets and retains a cheaper strip between patches. Passing its raw full-fixture mesh through the same contact detector gave 13,862 triangles, 929 transverse pairs and 241 coplanar pairs. That was a single snapshot of an evolving experiment (mesher SHA-256 prefix `24f54268081a`). The whole-solid union in this bench also resolves contact between distant patches.
