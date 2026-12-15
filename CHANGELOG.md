# Changelog

## 0.0.89

### Sharp glTF textures at shallow angles (#414)

- Textures of glTF and GLB models are filtered anisotropically at the GPU's maximum (16 on most GPUs), so a decal or label on a surface turned away from the camera no longer blurs. glTF has no anisotropy field, so these textures were filtered at 1 before. The setting is applied once per cached model and applies to every texture slot. A GPU without anisotropic filtering renders as before.

## 0.0.88

### Exact tube colours (#410, #411)

- New `exactColors` on `add_parametric_tube_binary` and `update_parametric_tube_colors`, Python `exact_colors=` on `add_parametric_tube` and `update_parametric_tube_colors`, shows per-ring colours as given, for a colour map that should match its legend. The viewer decodes the bytes from sRGB, skips tone mapping and leaves out the environment lighting for that tube; the sun and ambient light still shade it. On a tube coloured from `hot` under ACES at exposure 1.9, the mean per-channel error against the map fell from 81 to 15 of 255.
- With the flag, the add's `color` tints the ring colours as `set_color` does, and Python defaults it to white. Omitted on an update, the tube keeps its mode; a reset can carry the flag. LOD rebuilds and strand collapse use the same colours. `hasFeature('tube_exact_colors')` marks the API.
- Without the flag a tube renders as before, including the white tint under ring colours.

## 0.0.87

### Rail tabs on a short viewer (#407, #408)

- On a viewer shorter than its tab stack, such as a phone, the right rail scrolls instead of running past the bottom of the view, and an open body no longer follows its tab out. Wheel and touch drag scroll the tabs without moving the camera, and the left and right tabs share one scroll.
- An opened tab, including one opened from code or by `addMenu`, is scrolled whole into view beside its body, also after a resize. A body stays inside the rail. Where the stack fits, the rail is unchanged.

### Changelog (#406)

- The 0.0.86 section lists the dropdown fix from #405, which shipped in 0.0.86.

## 0.0.86

### Gizmo reference frame (#392)

- New `viewer.setViewHelperFrame(rotation, label)`, Python `client.set_view_helper_frame(rotation, label="G54")` and the `set_view_helper_frame` message orient the corner gizmo to a named work frame. Its axis bubbles, label and side-view clicks follow the frame. `rotation` is an XYZW quaternion or a row-major orthonormal 3×3 matrix with the local axes as columns; reflected frames are accepted. `None` restores world axes. The scene and camera do not move.
- After a side view of a rolled frame, the first turntable orbit levels the view toward world +Z. Free orbit and camera tracking keep their own orientation.
- The last frame is replayed on reconnect, and a new Python session clears the previous session's frame. `hasFeature('view_helper_frame')` marks the API.

### Eased side views (#396)

- Clicking an axis bubble from perspective eases the camera rotation and field of view together over 1.2 s into the orthographic side view, and objects at the orbit target keep their apparent size. Orbiting away eases back to the original lens. A flip between two orthographic views keeps the 450 ms turn, and reduced-motion mode switches immediately.
- A pan or wheel during the turn takes over at the current orientation with the original lens, and the next click on that bubble completes the side view.
- `onCameraChange` events carry `transitioning`, true during a gizmo turn or lens ease. Save camera presets from an event where it is false.

### Idle viewer after live object access (#393, #401)

- **Behaviour change.** `getObject(id)` no longer switches the viewer to drawing every frame for the rest of the session, so a settled scene stays idle. After editing a returned object or its material, call `requestRender()`, or `requestShadowUpdate()` when the edit changes a shadow. Read-only callers need no change.
- New option `continuousOverlayRendering: false` lets an embedder whose overlay calls `requestRender()` after its own edits keep the viewer idle. Overlays still draw every frame by default.
- A menu eye switched from code with `setItem` now redraws an idle viewer.

### WebSocket liveness (#394)

- The viewer detects a socket that stays open but stops delivering messages, and reconnects through the normal retry and state replay. After 15 s of silence it sends one `ping`. Any message counts as the reply, and after another 15 s without one the socket is retired. Returning to a visible tab or coming back online checks at once.
- The Python server advertises `supports_ping: true` in its hello and answers `pong`. Viewers connected to older servers do not ping. The `livenessTimeoutMs` option sets another interval, or `0` disables the check.
- The Python server reads the socket on its own thread, so pings and replies to viewer queries keep flowing while a callback runs, including queries made from inside a callback. Callbacks still run in order. While a callback is busy, a queued gizmo or axis-control `move` is replaced by the next move of the same object, so a slow callback receives the latest pose and the `end` or `cancel` event.

### Joint pose preview (#395)

- New `viewer.previewAnimationJoints(seconds)` poses the articulated chains from the loaded animation at any time in the animation, with the same sampling, interpolation and kinematics as a seek. The playhead, playback window, camera, path reveal, time listeners and other channels stay at the transport time. The next seek or playback tick takes over. `hasFeature('preview_animation_joints')` marks it.

### Clipping-plane moves (#397)

- Streaming a new distance to an active clipping plane or slab no longer rescans the scene for material bindings and slider bounds on every step. In a test scene, 20 distance updates went from 40 bounds scans and 20 material passes to none. Adding objects, changing mode, and animation or geometry changes refresh them.
- Point-cloud LOD nodes that load while a plane is active are clipped.

### Cancelled gizmo drags (#398)

- Losing pointer capture, a pointer cancellation or losing window focus during a transform-gizmo drag returns the object to its grab-time pose, removes the ghost and restores orbit input. JavaScript and Python move callbacks get one final `cancel` phase with the restored pose; a normal release still reports `end`. Embedders that mirror poses through `onObjectChange` should restore their copy on `cancel`. Axis-control drags are unchanged.

### VS Code preview (#399)

- The preview stamps a fresh nonce on its viewer scripts and import map at each render, and the content security policy no longer allows inline scripts without it. Viewer HTML from 0.0.84 still loads.
- A scene sent as a slice of a pooled Node buffer sends only its own bytes, and clearing the preview cancels scene updates still in progress. The extension README documents the scene record lifetime and asks for a new array when the bytes change.

### Dropdown menus and armed tools (#402, #405)

- A dropdown rail menu stays open while a dimension, point or polyline tool armed from it takes viewport clicks, so several annotations can be placed without reopening the menu. Other outside clicks close it again once the tool has ended. This fixes a regression from 0.0.81.

### Tool panels and mesh caps (#400)

- Opening the Clipping or Lighting panel with C, E or a Python call shows its tab for the current viewer only. Only the View menu's Tools toggles store a choice, and stored choices apply only while the View menu is shown, so tabs saved by older versions no longer appear on a viewer without the toolbar.
- Space and Enter on a focused tab activate it without toggling playback. The View tab matches the other tabs in width, and its accessible name includes the connection state.
- Mesh caps take the UV channel and base colour of each material group, so an untextured group keeps its own colour. Animated maps are read back only when a colour bake is due. Cap edge analysis uses at most 24 bytes per triangle for edges, and a failed analysis is not retried on every plane move.

## 0.0.85

### Viewer readiness ignores host page errors (#381, #385)

- A host page with a failing inline script of its own no longer rejects `window.threejsViewerReady` (a 0.0.84 regression). The standalone page now loads the viewer module with `import()`, so the promise rejects only when the viewer itself fails to load or start.

### Faster CI (#382)

- The browser tests run in 10 parallel jobs with cached dependencies, so the browser stage takes about 2.5 minutes instead of 18.

## 0.0.84

### Orbit about the hovered polyline point (#377, #378)

- A left press on a hovered line or tube now pivots on the interpolated spine point the hover marker shows, instead of the bead surface or floor behind it. The camera does not move at the press. Component, grid and bounds pivots are unchanged elsewhere, and pan-only navigation still never moves the pivot.
- New `viewer.setOrbitPivot(point)` moves the pivot without moving the camera, as a click-to-pivot does. It takes `[x, y, z]` or any `{x, y, z}`, and returns `false` without changing anything for invalid input or while rotation is off. The next left press without Shift, Ctrl or Cmd picks its own pivot and replaces it. `hasFeature('orbit_pivot')` marks it.

### Standalone viewer.html works offline (#375, #379)

- `viewer.html` no longer loads three.js from unpkg. The three.js 0.183.2 modules the viewer uses are vendored under `viewer/static/three/` (refreshed with `tools/vendor_three.py`) and inlined into the page, so it opens from `file://` with no network. The file grows from 1.9 MB to 2.4 MB.
- Pages that host `viewer.html` (an iframe, the VS Code preview) see the viewer created after `load`. `window.threejsViewerReady` resolves to it, and rejects when the viewer cannot start (no WebGL, a module that fails to load). The VS Code preview awaits it and reports a failed start.
- Embedders that import `viewer/viewer.js` with their own import map are unaffected. They can point that map at the shipped `viewer/static/three/build/three.module.min.js` and `viewer/static/three/examples/jsm/`.

## 0.0.83

### Volume-preserving bead ends, now the default (#374)

- **Default change.** Round tube ends no longer add material. With the new `bead_ends="volume"` default, the strip stops short of each end point and the rounded end holds exactly the material of the strip it replaces, so a bead's volume is its path length times its section. A long bead five times as wide as high ends about 0.15 of its width past its end point instead of half its width. A bead shorter than about 0.7 of its width becomes an ellipse shorter than its width. Tapered beads keep their material too.
- `bead_ends="nozzle"` gives the previous shape: a half disc reaching half the bead width past the end point.
- The rule covers the tube's start and end, and with `joins="round"` both sides of every travel break. The progressive reveal follows the same rule using only the deposited path, so the revealed part of a bead has the shape of a bead that long, from the first frame on. Explicit section orientations are kept at the ends.
- `bead_ends` is the last parameter of `add_parametric_tube` (and is forwarded by `add_toolpath`), so existing positional calls are unaffected.

### Round caps at travel breaks (#373)

- With `joins="round"`, both bead ends at a `break_before` get the same round cap as the tube's own start and end. With `joins="miter"`, breaks keep their flat caps at the spine points.
- LOD simplification keeps both spine points around every break, on the main thread and in the LOD worker, so playback passes a travel move at every LOD level instead of freezing on the simplified span.

## 0.0.82

### Round tube joins (#367)

- With `joins="round"`, a joined corner is a fan of rings that turns the section about the vertex, and the strip stays the only surface; the two revolved joint bodies per corner are gone. Stacked corners no longer flicker on their top face or show dashes along the join, and equal corners get equal joins.
- Ring vertices that fold inside another piece of the same pass are moved to where the strip's own edge enters that piece, so each pass is one closed surface. A travel break ends that search.
- `join_budget` counts fan ring pairs. Past the budget the tolerance is raised for the whole tube instead of joints being dropped. The default is now 1.0 (was 0.15).
- Geometry layout: `tubeJointStart` (cumulative fan ring pairs) replaces `tubeJointRings` and `tubeJointIndexCount` in `userData`.
- `joins="miter"`, the default, is unchanged. With every corner joined, a round-join tube has about 25% fewer triangles than in 0.0.81 and takes about twice as long to build.

### Native line reveal (#368)

- A draw range on a native (non-fat) connected line ends at the exact point inside a segment instead of at the last whole point, as on fat lines and tubes. `hasFeature('native_line_draw_frontier')` marks it. Disjoint segments still cut at whole vertices.
- `query_scene` reports the draw-range fraction that was set for connected native and fat lines.

### Tube ribbons across a travel break (#369)

- Each ribbon between two breaks gets its own ring frames, so the travel move no longer tilts the rings at either side of a break. Ribbon ends at a break are square instead of tapering towards the next ribbon, a vertical ribbon after a horizontal one keeps its section, and a reversing raster's return ribbon no longer crosses itself.

## 0.0.81

- Rail dropdowns open above embedding-page overlays and support native dismissal. Persistent rail panels stay open across outside clicks (#363).
- Stationary scenes skip GPU draws. Camera or scene changes and playback redraw the view. Live mesh access, embedder overlays and streamed point clouds retain continuous drawing (#364).

## 0.0.78

### Touch: pinch zoom and two-finger pan (#348)

- Two fingers on the canvas zoom about their midpoint by the change in their distance, in perspective and orthographic views, and pan as the midpoint moves. Lifting one finger hands the gesture back to a one-finger rotate from where that finger is, so the view does not jump. Mouse and pen input are unchanged.
- A pinch never counts as an object click, also when one finger stays still and lifts first, so `onObjectClick` hooks and `object_clicked` messages only see single-pointer clicks.

### Off-screen rendering, UI text size and WebGL context loss (#347, issues #340, #341, #342)

- While the viewer is scrolled out of view, rendering stops (`content-visibility: auto` plus an IntersectionObserver), and playback holds with it: the playhead and `onAnimationTime` stop and continue without a jump once the viewer is visible again. `isPaused()` stays false, and scrolling never resumes an explicit `pause()`. An embedder that drives its own timeline from playback sees it hold while the viewer is off-screen.
- UI font sizes are in rem, so text follows the user's font-size setting; at the default 16 px root every size is unchanged. Every size goes through the new `--tjsv-rem` custom property (default `1rem`): an embedding page whose root font size is not the browser default, for example `html { font-size: 62.5% }`, sets `--tjsv-rem: 16px` on the viewer container to keep the previous sizes. The round view-button labels, dimension labels and canvas text stay in px.
- After a lost and restored WebGL context the render loop resumes, the environment map is rebuilt from the kept cubemap and the shadows are redrawn.

### Pointer input and accessibility (#344, issues #336, #337, #338)

- The timeline scrubber uses pointer events with pointer capture, so touch and pen can scrub and a drag keeps following outside the bar. Pressing a marker still lands on its time. The scrubber is a focusable `role="slider"` with `aria-valuenow` and `aria-valuetext`, operated by the existing arrow, Home and End keys.
- An orbit or pan drag ends on `pointercancel`, so a touch gesture the browser takes over no longer leaves the camera controls stuck.
- Accessible names and states changed. Panel inputs and selects have an `aria-label`. The switch checkboxes have `role="switch"`, and the clipping on/off button is now `role="switch"` with `aria-checked` instead of `aria-pressed`. The clip axis, clip mode, Loop and menu `segmented` buttons carry `aria-pressed`. Menu `toggle` items are `role="switch"` with `aria-checked`, `eye` items carry `aria-pressed`, and menu `select` and `segmented` controls are named after the item label. Embedder code or tests that query these attributes may need updating.

### Repository (#348)

- `.gitignore` ignores `node_modules` as a directory or a link.

## 0.0.77

### Vector entities: DXF-style curves (#333)

- New object kind `vector`: points, lines, polylines with DXF bulges, circles, arcs, ellipses and NURBS splines (rational, clamped or closed). Entities keep their definitions and re-tessellate as the camera moves, to a chord error of about half a pixel, so curves stay smooth at any zoom. A curve piece is drawn with at most 8192 segments.
- `add_vector_entities(id, entities, ...)` adds any number of entities as one object, batched into one draw call per layer, linetype and width. `add_line`, `add_circle`, `add_arc`, `add_ellipse` and `add_spline` add a single entity. `threejs_viewer.vector` holds the entity builders (`point`, `points`, `line`, `polyline`, `circle`, `arc`, `ellipse`, `spline`, `insert`), which validate their input in Python.
- Layers and linetypes work as in DXF. `set_layer(name, color=, linetype=, line_width=, visible=, reset=)` and `set_linetype(name, pattern)` are viewer-wide settings shared by every vector object; they survive `clear()` and a reconnect. Built-in linetypes: `CONTINUOUS`, `DASHED`, `HIDDEN`, `CENTER`, `PHANTOM`, `DOT`, `DASHDOT`, `BORDER`, `DIVIDE`. Hiding a layer does not tessellate anything again.
- Blocks and inserts: `vector.insert` places a block at one or many positions or on a rows by columns grid, with rotation, scale and an optional normal. Block entities on layer `0` or without a layer take the insert's layer, and BYBLOCK colour and linetype take the insert's. Blocks may nest.
- glTF and GLB files can carry the same entities in root `extras.TJSV_vector_entities`, which survives glTF-Transform and Draco. `add_model` and `add_model_binary` draw them with the model, merge the file's layers and linetypes (tables set from Python win) and hide line primitives flagged as fallback. The format is described in `plans/gltf-vector-entities.md`.
- Invalid entities are skipped with a console warning; the rest draw. `set_highlight` draws nothing on vector objects.
- New example `examples/42_vector_entities.py`.

### Draw layers for coplanar glTF meshes (#332)

- A glTF node's integer `extras.draw_layer` (0 to 15; in Blender, an object custom property exported with "Include > Custom Properties") orders surfaces that share a plane in one model, such as a floor, a path painted on it and borders on the path. A higher layer always draws over a lower one, for opaque and transparent materials, while depth testing against the rest of the scene stays on. Nodes inherit the layer of their nearest ancestor that sets one.
- Layer 0, a missing property or an invalid value (one warning per model) draw as before. The order holds in clay and the debug views.

## 0.0.76

### Tool panels on a left rail (#324, issue #323)

- The Clipping and Lighting controls are tool panels on a new left-edge rail, enabled from the View menu's Tools section ("Clipping panel" `C`, "Lighting panel" `E`). Enabled panels appear folded; with none enabled there is no left rail. The choice persists in localStorage.
- `C` turns the cut on and unfolds the Clipping panel, or turns it off and folds it. `E` unfolds and folds Lighting. Both work with the toolbar hidden. `set_clipping_plane` / `set_clipping_slab` unfold the panel only when the cut goes from off to on, so streaming a plane never reopens a folded panel.
- The panels use the menu styling: segmented buttons, toggle switches, uppercase key chips and numeric fields without spinners. The View menu is regrouped into Tools, Camera and Display sections.
- `MenuController` menus take `side: 'left'|'right'`. Each side keeps one open body, and closed tabs move aside so they never cover it.
- `clip` and `lighting` are reserved menu ids, like `viewer` (#329).
- Space and Enter on a focused button in a rail body, and keys in a focused select, no longer reach the viewer shortcuts. Changing the wireframe mode refreshes shadows.

### Section caps on meshes and models (#321, #331)

- With caps on, `add_mesh` meshes and the meshes of loaded models (GLB/glTF and the other formats on the same path) get section caps. Each connected part is judged on its own: a part that is closed or has only small holes is capped, while sheets and short open pipes are not. A long open single-wall tube passes the rule and is capped like a solid rod.
- Interpenetrating bodies merged into one mesh give one solid cap when the winding is consistent; otherwise the fill is even-odd by nesting.
- On textured meshes the cap colour is the colour map averaged along each cut loop, read through the map's own uv channel and each material's own map, with transparent texels ignored.
- Skinned, instanced and morph-target meshes are not capped.
- Caps of separate meshes that meet on the clip plane no longer flicker: overlapping coplanar caps get a small, bounded depth priority in a stable id order (#331).
- Caps rebuild when a geometry's position, index or colour attribute, its interleaved buffer, or its material groups are replaced, without moving the plane. The M wireframe modes include the cap triangulation. Worker slicing failures are reported in the console (#331).

### Grazing-angle opacity (#326)

- `add_mesh` takes `grazing_opacity` (0..1) and `grazing_power` (default 2). A translucent surface keeps its alpha head-on and moves toward `grazing_opacity` where it is seen edge-on, so a translucent solid reads as a body instead of a flat tint. It survives `set_opacity`.

### View tab (#327)

- The View tab is a settings cog with the connection dot as a corner badge, replacing the dot and the vertical "View" label.

## 0.0.75

### Menus (#319)

- New `radio` menu item: the same `options` and `value` as `select` and `segmented`, but it always lists one row per option, with a dot marking the selected one under an optional caption. The selection animates with the eye glyph's timing and honours `prefers-reduced-motion`. Space, Enter and the arrow keys select within the group without reaching the playback keys, and the group is one tab stop.
- A shortcut on a `select`, `segmented` or `radio` item steps to the next option; before, it reported no value. `setItem` with new `options` and no `value` falls back to the first option when the current value is no longer offered.

### README gallery (#310)

- The README gallery is re-recorded from the current examples by a new script, `tools/record_readme_media.py`, which writes palette-reduced PNGs and GIFs (the gallery shrank from 14.1 MB to 11.7 MB). A failing example is reported at once instead of hanging the recorder, and shots whose optional dependency is missing are skipped.
- The materials sampler glTF (`examples/tools/materials/`) now stands its bodies on the floor at z=0.

### Repository (#320)

- Agent guidance moved from the long `CLAUDE.md` to a short `AGENTS.md`; `CLAUDE.md` imports it.

## 0.0.74

### Clip tool (#313, #314)

- The clip panel has a **Show plane** checkbox: it hides the plane disc and both gizmos while the cut stays active, so a section can be set up and then viewed clean. `show_helper=` on `set_clipping_plane` / `set_clipping_slab` drives the same state. Space on a focused checkbox toggles it instead of starting playback.
- The rotate rings and the normal-slide arrow no longer respond to one press together: dragging changes either the orientation or the offset, never both.

### Gizmos (#314)

- One press drives one gizmo. Every gizmo used to hit-test the pointer on its own, so overlapping handles (two pinned gizmos on coincident objects, or the two clip gizmos) moved together; now the nearest handle under the pointer takes the press.
- The clip gizmos use the same fat-line handles, palette and hover highlighting as the move gizmo, and draw in the overlay pass. A hovered or dragged handle is drawn in a lighter colour with a wider line (3 to 5 px).

### Polyline and tube picking (#316, issue #311)

- Picking prefers the visible surface: on a closed wall or a U-turn seen at an angle, the near wall wins instead of whichever spine is nearest on screen. Occlusion is computed from each tube segment's bead box (width and height), not by raycasting the mesh. `enable_polyline_picking(occlusion=False)` restores plain screen-nearest picking.
- Undrawn parts (past a draw range, including the undrawn part of a tube's frontier segment), objects under a hidden or `pickable=False` parent, and points on the clipped side of the clip plane are no longer picked.
- The cursor no longer flickers between crosshair and arrow while hovering a pickable line or bead (#317).

### Polyline colours (#315, issue #312)

- Two `update_polyline_colors` calls in quick succession always end on the newer colours; an older colour fetch that finishes late is discarded.

### Examples (#302-#309)

- Examples are renumbered without gaps, with helpers moved to `examples/tools/`, and polished. New: a robot cell on kinematic chains (`14_robot_cell.py`), section caps (`16_section_caps.py`), CAD click-to-inspect (`39_cad_inspection.py`) and a million-point toolpath showcase (`40_million_point_toolpath.py`).

## 0.0.73

### Joint-driven animation (#293, issue #292)

- `set_kinematic_chain(id, description, object_ids, object_scale=None)` declares a kinematic chain in the viewer's own format, `threejs_viewer.kinematic_chain` version 1 (axes, solved values and parent-first links with revolute, prismatic, solved and aim joints). The viewer runs the forward kinematics, so an animation needs one row of axis values per keyframe on the new `joints` channel (`Animation.set_joint_data`) instead of a 4x4 per link, and the links stay connected between keyframes where per-link matrix interpolation cuts chords. `set_joints` poses a chain without an animation and is the pose `unload_animation` returns to. `object_ids` is required and its keys must be link names.
- The new module `threejs_viewer.kinematics` is the format spec, with `validate()` and a float64 reference `compose()`. The JS FK is exported from `viewer.js` (`compileKinematicChain`, `composeKinematicChainInto`, `composeKinematicChain`) and held to the reference at 1e-9 on a pinned chain and seeded random chains. `query_kinematic_chain` returns what the viewer computes, so a producer can check it against its own FK.

### Section caps on clipped solids (#298, issue #259)

- `set_clipping_caps(True)` (also the `clipCaps` option, `clip_caps` URL param, and a checkbox in the clip panel) closes the cut faces of primitives, parametric tubes, toolpaths and swept tools with flat caps in the object's colour, interpolating per-vertex colours along the cut. Off by default; `clip_cap=` per object overrides it. Caps follow plane moves, slab mode, draw range, breaks, LOD and round joins. Tubes over 20k drawn triangles are sliced on the LOD worker, so the main thread spends under 2 ms per plane move on a 2.4M-triangle tube. Meshes and loaded models stay open.

### Framing (#295, issue #287)

- Framing fills a fraction of the view (`fill`, default 0.9) that means the same in perspective and ortho, fitting the corners of each visible part's box instead of one world box, so diagonal content is framed tightly. New `framePoints(points, {fill, animate})` and `frameBoxes(boxes, opts)`; `frameObject(id, {fill})`, `frameBox(min, max, {fill})` (a bare number is still the old margin), and Python `frame_object(id, fill=None)` and `frame_points(points, fill=None)`. Every framing call keeps the view direction except Home, which still turns to iso.
- Double-click framing, object clicks and the orbit pivot skip geometry under a hidden ancestor and objects added with `pickable=False`, so a hidden volume around a part no longer frames the whole group. `add_polyline(segments=True)` now honours `pickable`.

### Polyline exact colours (#294, issue #291)

- `add_polyline(..., exact_colors=True)` and `update_polyline_colors(..., exact_colors=)` render vertex colours as the sRGB bytes sent, not tone-mapped and not treated as linear, so categorical colours match their legend swatches. Under eye-dome lighting the composer still tone-maps the line colours; this is documented.

### Axis-control picking (#296, issue #284)

- Axis-control handles are hit-tested in screen pixels (11 px for a mouse, 20 px for touch, `pick_radius_px` to override) instead of a fixed 0.1 m sphere, so they no longer steal clicks from the move gizmo on small parts. Where a handle and the gizmo overlap, the gizmo wins.

### Menus (#297, #300, issue #236)

- A menu `label` with `collapsible: true` is a focusable section header that folds the rows under it; `collapsed` sets the initial state, which persists under the menu's `storageKey`. The menu body no longer chains touch scrolling to the page.
- The toggle switch thumb is centred in both states and slightly larger than the pill.

### Repository

- Names of downstream projects were removed from the code, docs, tests, issues and pull requests (#299).

## 0.0.72

### USD BRep geometry (#285)

- `add_usda(source, id=None, ...)` shows exact CAD geometry as shaded faces plus BRep edges. `source` is a `.usda`/`.usdc`/`.usd` path, a `usd_brep.Brep`/`PolyBrep`, or a list of those; a file contributes every BrepArray prim, or its Mesh prims when it has no BReps. Tessellation uses the optional `usd_brep` package, imported on first use, with `surface_angle`, `curve_angle` and `chord_height` as knobs. Each body is an unwelded `add_mesh` with the source surfaces' corner normals, so sharp edges stay sharp, and the edges are one `segments=True` polyline, under the group `id` as `{id}/body{i}` and `{id}/body{i}/edges`. Calling it again with the same id replaces the bodies in place and deletes the ones that vanished. Geometry is taken as Z-up unless `y_up=True`. Python only; example `39_usd_connecting_rod.py`.

### Skinned mesh highlight follows the pose (#289, issue #288)

- `set_highlight` on a skinned mesh draws the silhouette in its posed shape. The hull is a `SkinnedMesh` bound to the source's skeleton, bind matrix and bind mode, so it follows the bones and any clip or `bind_clip` driving them. Before, skinned meshes fell back to the `edges` outline, which is not skinned and was drawn in the bind pose (a drag chain's cables highlighted as a straight line metres behind the folded chain).
- A skinned mesh that would get `edges` (asked for, translucent, or without normals) now gets no outline instead of a bind-pose one, and gains the silhouette once it turns opaque.
- CI: the browser job runs on `ubuntu-24.04`, since Playwright cannot install browsers on `ubuntu-latest` (26.04).

## 0.0.71

### Bead texture handedness after reversals

- A textured tube keeps one texture handedness across a reversal: on rings whose cross-section U axis the hairpin sweep left flipped, `v` is mirrored so the tile's sides stay on the same world side and the normal map's relief keeps one orientation. Before, every layer after a retrace (layers 48 and 52 of the boat hull) showed the other side of the tile with a mirrored relief and read as a differently shaded band. Applies to the main-thread build, the LOD worker, the draw-range frontier and the end cap.

## 0.0.70

### Round tube joins (issues #277, #278, supersedes PRs #280, #281, #282)

- `add_parametric_tube(joins="round")` renders every corner as the union of the two straight bead segments and the bead section revolved about the corner, the shape a nozzle leaves when it turns on the spot. The viewer keeps the shared mitered ring through gentle turns and adds a revolved joint body only where the miter would deviate from that union by more than `join_tolerance` (default 1.5% of the bead half-extent), so smooth paths cost nothing extra and S-jogs, hairpins, sub-bead excursions and 3D elbows render without folds, fins or miter spikes. Drawn as closed opaque solids, the depth test resolves the union exactly, with no boolean operations, no second index buffer and no per-frame remeshing, so draw-range playback, textures, breaks, anchors, per-ring colours and LOD all keep working; under LOD the tolerance is raised to the LOD epsilon, so corners too small to see cost no triangles.
- The default stays `joins="miter"`, the mitered strip of earlier versions, byte-identical on the wire and in the geometry, so existing scenes do not change; a producer opts in per tube. On the hull programs round joins add about 10% triangles; on panel-slicer junction data with width-modulated shallow crossings they would add 2 to 4x, which is why they are not the default.
- `join_budget` (default 0.15, `None` for no cap) bounds the joint triangles to that fraction of the strip's, spent on the sharpest corners first, with a floor of 64 joints per tube so a short path is never starved. It keeps a noisy path where every vertex turns sharply near 1.15x the strip instead of 11x.
- A joined vertex carries an incoming-frame ring and an outgoing-frame ring, so the pairs on either side are exact prism ends and the two half bodies close them; a shared bisector ring let the inside of a body show through the top of the bead at a retrace.
- `strand_collapse` applies to the mitered strip only and raises with `joins="round"`.
- Tube LOD rebuilds now follow programmatic camera moves (`set_camera`, framing, view tweens), not only orbit drags.
- The tube geometry build is one shared function on both the main thread and the LOD worker. `bench/tube_lab/join_scale.py` measures build, rebuild and frame times of a million-point serpentine with round and miter joins.

## 0.0.69

### Tube S-jog fins and hairpin winding (#279, issues #277, #278)

- Tube strand collapse keeps each vertex's height along its ring's up axis and skips folds whose spine stays within half a bead width of their entry ring, so a narrow S-jog no longer tapers to a knife-edge fin (#277). Real corners still collapse to a crease, now a vertical edge of bead height instead of a point.
- Tube triangles keep outward winding after hairpin frame flips, in the main-thread build, the LOD worker, the caps and the animated draw frontier, so `DoubleSide` shading no longer inverts on the layers after a reversal (#278). Browser regressions cover both reported spines, rotated up vectors, retraces, double hairpins, vertical risers and forward and backward draw-range scrubs.

## 0.0.68

### Annotation surface picking and cursor descriptions (#276)

- `startDimensionTool`, `startPointTool` and `startPolylineTool` accept `pick: true` to use the viewer's surface picker, or a custom picker. Created points carry `hit`; dimensions and polylines carry `hits`, with `null` for off-surface points.
- `planeNormal` fixes the fallback plane through `planeOrigin`; edge-on views fall back to a camera-facing plane. Off-surface axis snapping stays in the fixed plane. Surface-picked dimension labels use a plane through the measured points' midpoint.
- `describe({point, hit, state})` supplies the cursor-card text, including dimension label placement. Surface-picking pointer moves are coalesced to one update per frame, and the card follows a scrolled viewer element.
- New `--tjsv-button-*`, `--tjsv-input-*` and `--tjsv-on-primary` tokens let embedders theme controls separately.
- Vendored static assets retain their original bytes on Windows, preventing Git line-ending conversion from corrupting HDR cubemaps or changing generated assets.

## 0.0.66–0.0.67

### Handshake cutoff option and reconnect backoff (#274, #275, issue #273)

- **`handshakeTimeoutMs`** (default 65000, raised to 5000 when lower, `Infinity` for no cutoff) replaces the fixed 5 s CONNECTING cutoff from #272, which closed sockets Firefox holds back on purpose for up to 60 s after failed handshakes (`network.websocket.delay-failed-reconnects`). The standalone viewer.html reads `handshake_timeout_ms`.
- Failed attempts are retried after 500 ms, doubling to 10 s. The delay resets once an open socket gets its first message or stays open 5 s, so a server that accepts and closes at once keeps backing off, and a tab shown again retries at once. **`viewer.lastConnectError()`** reports the phase, the close code and the probe's HTTP status (readable for a same-origin `wsUrl`), and `onConnectionChange` passes it as a second argument on `false`.

## 0.0.65

### Embedder socket API (#271, issue #253)

- **`viewer.send(message)`, `viewer.isConnected()` and `viewer.onConnectionChange(cb)`.** `send` JSON-encodes a message and sends it when the socket is open, returning whether it was sent; every internal sender (query replies, gizmo and axis-control reports, picks, object clicks, menu actions, `assets_loaded`) goes through it. `onConnectionChange` fires `true` at the end of each `onopen`, after the scene and animation generations are bumped and `hello` is sent, so a `handleMessage()` call from the callback is not discarded as stale; `false` fires on each close of a socket that had opened. Nothing fires after `destroy()`, and a `destroy()` during the reachability probe no longer opens a socket.
- Python `disconnect()` closes the live connection and clears its connected state synchronously, so `disconnect(); connect()` waits for a new browser instead of returning on the old connection, and the browser sees the close at once.

### Overlays mounted under a tracked object (#269, issue #254)

- **`viewer.addOverlay(object3D, {id, parentId, includeInBounds})`.** With `parentId` the overlay is a child of that tracked object and follows its transform and visibility. A missing parent leaves it waiting; `_registerObject` mounts it when the parent lands. Deleting, clearing or re-adding the parent detaches the overlay before disposal and remounts it on the next object under that id, with its local transform kept. Parented overlays are skipped by `pick()`, object click, double-click framing, `set_color`, `set_opacity`, highlight, the colour animation channels and the `M`/`N` swaps, stay out of framing unless `includeInBounds`, and receive the current clipping state on every mount.

### Canvas, pixel-raycast and move-gizmo state API (#270, issue #255)

- **`getCanvas()`, `raycasterAt(clientX, clientY)`, `getRenderStats()`, `isGizmoHandleActive()`, `getMoveGizmo()` and `setGizmoSpace(space)`.** `raycasterAt` shares its pixel-to-ray mapping with `pick()` and the object-click hit test under both cameras. `getRenderStats()` reports the scene pass only (triangles and draw calls), not the overlay passes. `getMoveGizmo()` returns `{id, object3D, mode, space, dragging}` for the interactive gizmo; `mode` is the live mode, so it reads `rotate` while the platform's rotate modifier is held. `setGizmoSpace` holds across attaches. `isGizmoHandleActive()` replaces the private `_gizmoHandleHovered()`.

### Follow path survives a same-id re-add (#268, issue #257)

- A mesh or model whose follow path landed first no longer loses it: the replace step of an add keeps the id's track and leaves a still-running follow-path fetch alone in either completion order, and the new object is pinned and posed as soon as it registers. An explicit `delete` or `clear` still drops the track and cancels its fetch.

### Parametric tube colour reset (#265, issue #256)

- **`update_parametric_tube_colors(id, None, base_color=None)`** (wire: `blob_url: null`) returns a tube from per-point colours to its plain material colour synchronously, with no fetch: the `color` attribute is removed, `vertexColors` goes off and `material.color` is set to `base_color` (default `0x7ab8cc`, white for a textured tube). An active frontier morph is left in place. With LOD the cached ring colours are cleared on both threads, so later rebuilds stay plain. Every colour message supersedes the previous colour fetch, so a stale fetch never repaints.

### Tube colour swap under same-frame draw-range writes (#266, issue #264)

- A full colour upload requested while an animation plays is no longer downgraded to a partial upload by a second `setDrawRange` in the same frame. The pending-full-upload flag now suppresses partial update ranges and is cleared from the mesh's `onBeforeRender`, after the renderer has uploaded the attribute, so the already-drawn part of the bead recolours too.

### `ViewerClient(port=0)` and a stable browser test fixture (#267, #272, issue #263)

- `port=0` lets the OS pick one free port for the WebSocket and the sidecar on every address of `host`; a collision on a secondary address (the `::1` flake in CI) re-picks up to `PORT_PICK_ATTEMPTS` times and `self.port` reports the chosen port. The test fixtures use it instead of probing a port on IPv4 only.
- The viewer's `connect()` runs one retry loop per instance, allows the reachability probe 2 s, and closes and retries a WebSocket that stays in CONNECTING for 5 s after a successful probe. The browser test fixture reports page errors, failed requests and the socket state when a connection does not arrive in time.

## 0.0.64

### Bead textures on parametric tubes (#252)

- **`add_parametric_tube(..., texture=, normal_map=, roughness_map=, texture_length=25.0)`**, forwarded by `add_toolpath`: a colour, normal and roughness map wrapped around the bead and repeated along the path. `u` is the arc length of the full-resolution spine, so the image follows every curve and corner and does not swim between LOD levels; `v` runs across the bead with the bottom half mirroring the top, so there is no seam. A `draw_range` reveal uncovers the image in place.
- Arc lengths are kept in float64 and `u` is stored wrapped in two phases, so the texture stays sharp on toolpaths hundreds of metres long.
- Textures are shared: Python stores each image under a content-hash blob key and the viewer caches by url with a per-tube refcount, so a travel-split toolpath loads its image once. Deleting a tube while its image loads aborts the fetch. A textured tube defaults to a white base colour on both sides.
- New examples: `38_bead_texture.py` (a 14-layer printed part), `bead_texture_maker.py` (generates a tiling extruded-plastic texture set with numpy only), `bead_uv_template.py` (OBJ export with the viewer's UV layout for painting in Blender). `11_toolpath.py` wears a generated set tinted by its colormap.

### Animation toolbar in a downstream app's slider and step-button look (#260, issue #258)

- Transport, speed and Loop buttons are 20 px step buttons with stroked SVG arrow icons; the scrubber keeps its markers but draws a 4 px track, a tinted played portion and an 11 px round thumb. The clip and lighting panel sliders share the same style. New `--tjsv-border-strong` token.

### README gallery (#261)

- The README opens with the textured bead print and carries a gallery of 26 screenshots and GIFs captured from the examples, grouped by topic.

## 0.0.63

### Dimension, point and polyline annotations (#250)

- **Linear dimensions, labelled points and polylines as a scene layer.** Python: `add_dimension`, `add_point_annotation`, `add_polyline_annotation`, `remove_dimension`, `clear_dimensions`, `set_dimension_display` (all / in view / none) and `set_dimension_format` (text size). A dimension measures along `X`, `Y`, `Z`, a pair, `XYZ` or a vector; extension lines, arrowheads and the label sit on the plane through `draw_origin`, and labels are world-sized text on a plate in the background colour.
- Annotations survive `clear_scene` and a reconnect, and interactive drawing in the browser round-trips through the same WS messages.
- Annotation colours ignore tone mapping and exposure, so they stay legible when the lighting settings change.

## 0.0.62

### Orbit about the floor grid under the cursor (#247)

- **A click that hits no component but crosses a visible `add_grid` plane pivots on that floor point.** Click-to-pivot now has three stages: the nearest visible pickable component, then the nearest visible `add_grid` plane along the click ray, then the centre of the visible content as before. Grid planes are still passthrough for `viewer.pick`, click-select and object click.
- The plane is finite and follows the grid's transform, so a click past its edge, on a hidden grid, or on a grid added with `pickable=False` falls through to the content centre. The far-off pivots of the old infinite z=0 plane do not return.
- JS: the `ViewerControls.setFallbackPivot` getter now receives the click ray; callers without one keep the old behaviour.

## 0.0.61

### Soft sun shadows without surface stippling (#245)

- **Sun shadows no longer stipple thin, sloping panels.** Strong sunlight on a panel that shadowed itself produced a speckled surface; on a synthetic reproduction 79% of panel samples were falsely dark, now 0% across 30 sun directions. The soft edge is 1.9x wider than the interim hard fix and about half the width of the old noisy filter.
- The filter is a fixed 5x5 tent evaluated with 9 hardware comparison reads plus receiver-plane depth correction, so a sloping surface is compared against its own depth at each sample. Map size, bias and the dirty-only refresh are unchanged; measured GPU cost is about 0.035 ms per render on a small scene.
- The patch is applied to the viewer's receiver materials through chained `onBeforeCompile` hooks, never to global Three.js shader chunks, so another renderer on the page keeps its own shadow filtering. Existing material hooks and program cache keys are preserved, clones are covered, and point/spot lights and non-PCF shadow types keep Three's stock reads.
- `bench/shadow_lab/` reproduces the artifact and records the quality and GPU comparisons.

## 0.0.60

### Environment cubemap, sun and display quality (#240)

- **HDR environment cubemap** (`paul-lobe-haus`) replaces the old JPEG faces. It is decoded by an in-file Radiance HDR decoder, so `viewer.js` imports no HDR loader from `three/addons`. `set_environment_background(True)` (option `environmentBackground`, URL `env_background`) shows it as the scene background; `set_cubemap(name)` picks a set when more than one is built in.
- **Sun**: one shadow-casting directional light, on by default, with soft shadows fitted to the content. Set it with `ViewerClient(sun=, sun_intensity=, sun_azimuth=, sun_elevation=)`, `set_sun(...)`, JS `viewer.setSun()` / `getSun()`, or the Lighting panel. The shadow map is re-rendered only when the scene changes, so orbiting a static scene costs no extra depth pass; `viewer.requestShadowUpdate()` covers an embedder that moves objects itself. Translucent meshes and billboards do not cast.
- **`set_display_quality("low")`** (option `displayQuality`, URL `display_quality`) swaps opaque lit meshes onto one shared clay material and turns off the sun and image-based lighting for a cheaper render. `"high"` restores everything. It composes with the `M` wireframe cycle and distance fog.
- **`set_background(color)` / `set_grid_color(...)`** (JS `setBackground` / `setGridColor`) recolour the canvas and grid for a themed embedder.
- `set_sun`, `set_display_quality`, `set_environment_background` and `set_cubemap` may be called before a viewer connects and are replayed on reconnect.

### Solid menu background (#241)

- **Rail tabs and slide-out menus are opaque** instead of translucent with a backdrop blur. Their colour is the `--tjsv-menu-bg` token, which follows `setBackground()` unless an embedder sets it: `.threejs-viewer { --tjsv-menu-bg: ... }` in a stylesheet now survives later `setBackground()` calls.

### Render loop pauses while hidden; pixel-ratio cap (#237, #242)

- **A hidden viewer (`display: none`, zero size) no longer renders.** It used to keep rendering every frame, and the queued GPU work played out as a long stall when it was shown again. Rendering, the animation clock, LOD work and bindings all stop, and playback resumes where it froze instead of jumping.
- **`viewer.pause()` / `resume()` / `isPaused()`** (JS only) do the same on request, for an embedder that hides the viewer some other way. This is not `setAnimationPlaying(false)`: `getAnimationState().playing` keeps the user's play state, and messages are still handled while paused.
- **`maxPixelRatio`** (option, URL `max_pixel_ratio`, `ViewerClient(max_pixel_ratio=)`) caps the renderer's pixel ratio at `min(devicePixelRatio, maxPixelRatio)`. The default is no cap. On a 3x phone screen, a cap of 1 renders 9x fewer pixels. The ratio is also re-applied when a window moves to a monitor with a different `devicePixelRatio`.

## 0.0.59

### Axis-control range widgets (#230)

- **`add_axis_control` / `update_axis_control` / `remove_axis_control` / `on_axis_control_change`** (JS `addAxisControl` / `updateAxisControl` / `removeAxisControl` / `onAxisControlChange`): a fat guide line shows an axis's range of motion and a short, thicker section marks the value. Kinds `rotary` (arc `min`..`max` radians), `rotary_unlimited` (full circle, the value accumulates past ±180°), `linear` (`min`..`max` along the axis) and `linear_unlimited` (`value ± window`, re-centred on every change). A rotary range of a full turn or more draws one circle.
- A control is anchored every frame at its target's live world pivot and local axis, so a moving target carries it. Dragging the handle reports `{id, value, phase}` (`move` at up to 30 Hz, then `end`); the viewer applies the value immediately and `update_axis_control` can correct it. `bbox_source_id` without `radius` derives a rotary radius from that object's bounding box once it is in the scene.
- Controls draw over the scene, stay out of framing bounds and the clipping planes, and are hidden while their target does not exist. A press on a handle does not move the orbit pivot, select an object, fire `object_clicked` or trigger dblclick framing. See `examples/36_axis_control.py`.

### Move gizmo restyled (#230, #238)

- **Fat-line handles in the axis-control style**: one line per translate axis, flat translucent plane chips, half-circle rotate arcs, with invisible hitboxes hugging each. Hovering a plane highlights the two axes that span it.
- **New palette** (`0xAE4346` / `0x5D9C74` / `0x4369A2`), shared with the axis controls and the corner view gimbal, which is recoloured to match. `color=` / `hover_color=` on `add_gizmo` and `enable_move_gizmo` override it.
- The gizmo keeps its constant on-screen size; `scale=` on `add_gizmo` and `enable_move_gizmo` multiplies it.
- Gizmo helpers render in an overlay pass after the scene (and after eye-dome lighting), so handles are never hidden behind geometry.
- **On Windows, Shift rotates and Ctrl snaps**, because a bare Alt press there moves focus to the browser menu bar. macOS and Linux keep Alt / Shift. `viewer.gizmoModifierKeys()` returns the key names.

### Declarative clip binding (#225, #238)

- **`bind_clip(id, source_id, channel, from_value, to_value)` / `unbind_clip(id)`** (JS `viewer.bindClip` / `unbindClip`): `id`'s embedded clip tracks one local transform channel of `source_id`, mapped `from_value..to_value` onto clip progress 0..1 and re-read every rendered frame. A fast drag or jog no longer skips clip poses the way a per-tick `set_clip_time` push can. Either object may arrive after the binding; bindings survive a re-add of either id, are replayed on reconnect and dropped by `clear()`.
- **Fix:** re-adding an animated model under the same id no longer drops its new animation mixer.

### Rail menus open upward (#238)

- An open panel on a low tab lifts to use the rail space above it instead of running off the bottom, is capped to the rail height (scrolling past that), and never covers another menu's tab.

### Floor grid centre lines (#238)

- **`add_grid` draws the origin lines only when `center_color` is given**, at the normal line width. Without it they are ordinary grid lines that fade with the rest; before, they were always drawn wider and exempt from the fade.

## 0.0.58

### Configurable view gimbal size, compact on phones (#233)

- **The corner view gimbal is sized in CSS px** instead of three's fixed 128 px square: `new ThreeJSViewer(container, {viewHelperSize})`, `viewer.setViewHelperSize(px | null)` / `getViewHelperSize()`, and `ViewerClient(view_helper_size=)` (a URL param like `fov`; URL > option > auto, clamped 32-512). Auto is 128 px, or 80 px when the canvas' shorter side is under 500 px, re-evaluated on resize, so a phone pane keeps most of its area.
- Bubble hover, click and tooltip follow the size, and the orbit / P / Home buttons scale with it and stay centred beside the gimbal. At 128 px the layout is unchanged.
- **Fix:** on HiDPI screens with the animation toolbar open, the gimbal was drawn twice as high as its click area, because the toolbar lift was multiplied by the device pixel ratio that `setViewport` already applies.

### Session cache of parsed models (#221)

- **A model URL parsed once in the page session is not fetched or decoded again.** Each add of the same URL gets a clone that shares vertex data and textures but owns its geometry wrappers, materials and animation mixer, so `set_draw_range`, `set_color`, `set_opacity`, highlight and clip driving stay per object. Deleting a clone never disposes geometry another clone uses; the last delete frees the GPU side and keeps the parse, so a later add is still a hit.
- LRU over settled entries, capped at 64 entries and 256 MB. Concurrent adds of one URL share one fetch. Skinned models are not cached.
- `add_model(url)` is cached, so a changed file needs a new URL (e.g. `?v=<hash>`). Python's `add_model_binary` sends `cache: false`, since its blob URLs are fresh per push.
- JS: a `modelCache` option (`false` or `{maxEntries, maxBytes}`), `viewer.clearModelCache()` and `viewer.getModelCacheStats()`.

### Public getter for the gizmo's axis masks (#223)

- **`viewer.getGizmoAxes()`** returns the interactive gizmo's applied masks as `{translate: {x, y, z}, rotate: {x, y, z}}`, a copy, so an embedder can diff before calling `setGizmoAxes` instead of reading private state.

## 0.0.57

### Depth settings on meshes, and depth precision inside the scene (#227)

- **`add_mesh` / `add_mesh_binary` honour `depthWrite` and `polygonOffset*`** through the same helper as primitives (#208). `add_mesh` takes `depth_write=`, `polygon_offset=` and `polygon_offset_units=`; an explicit `depth_write` survives `set_opacity`/`set_color`.
- **The perspective near plane no longer drops to 1 mm with the camera inside the scene.** Near is at least the fitted far / 1000, capped at half the distance to the orbit target so the target never clips. In a 20 m scene this moves near from 1 mm to about 3 cm and depth resolution at 15 m from about 13 mm to under 1 mm.
- Per-vertex alpha has one spelling: interleaved RGBA with `vertexColorComponents: 4`. A header with `hasVertexAlpha` but no 4-component colours logs a one-time warning.

## 0.0.56

### Separate translate and rotate axis masks on the move gizmo (#220)

- **`set_gizmo_axes` and `add_gizmo` take `translate=` and `rotate=` masks.** TransformControls has one `showX/showY/showZ` set shared by the translate arrows and the rotate rings, so the old single mask could not hide one ring while keeping every arrow, which a driven angle needs (the operator moves the TCP in X/Y/Z but must not drag the derived C ring). A per-mode mask replaces the top-level `x`/`y`/`z` for its mode only, e.g. `set_gizmo_axes(rotate={"z": False})`; a mask is a dict of x/y/z flags (an omitted key shows that axis) or a 3-sequence of bools. In JS the same shape is `viewer.setGizmoAxes({rotate: {z: false}})` and the `axes` option of `viewer.addGizmo`.
- The mask follows the live mode, so it also holds while Alt switches a translate gizmo to rotate. A payload without per-mode masks is unchanged on the wire.

## 0.0.55

### Click-to-pivot ignores hidden and unpickable objects (#215, #218)

- **A click no longer pivots on a mesh under a hidden group or on an object sent with `pickable=False`.** three's raycaster does not check visibility, so a mesh registered under its own id but parented to a hidden group (a workzone fill) was still the nearest pivot hit, and `pickable` was only honoured by arc-length picking. `_tryPickPivot` now takes the nearest hit whose whole ancestor chain is visible and carries no `pickable=False`, so the pivot lands on what is actually seen, or falls back to the visible content centre. Follow-up to #166, which fixed the fallback path.
- `add_mesh` and `add_group` take `pickable=`; meshes, groups, polylines and parametric tubes record the opt-out for the pivot raycast.

### Animated eye glyphs on menu toggles (#216)

- **Eye items on the rail menus animate between open and closed** instead of swapping two static icons: one SVG whose diagonal cut and slash are SMIL animations fired on each toggle. An eye that starts hidden rests closed without playing, and each glyph carries its own mask id so several eyes on screen do not share one mask. Contributed by DAlexanderr.

## 0.0.54

### `segments` is honoured on the fat polyline path (#212, #213)

- **`add_polyline(segments=True, fat=True)` draws disjoint edges instead of one connected strip.** The binary handler's fat branch built a `Line2` from the whole position buffer and never looked at `segments`, so a caller sending point pairs got a false connector between every pair: a work-zone box sent as 12 edges rendered with a diagonal across each face. The fat branch now builds a `LineSegments2` when `segments` is set, so a segment soup keeps its line width. Python no longer forces `fat=False` to work around it, and a segments object stays unpickable on both paths.
- `update_polyline_colors` validates against the object's own point count rather than deriving it from the strip's instance count, which was wrong for pairs, and the toolpath draw-range reveal drives the instance count on a fat segments line.

## 0.0.53

### Primitive material flags (#207, #208)

- **`add_object` honours `wireframe`, `depthWrite` and `polygonOffset` on the primitive path.** `_createMaterial` read only `color`/`materialType`/`opacity`/`roughness`/`metalness`, so a caller asking for a translucent wireframe cage silently got a solid box. Python exposes them as `wireframe=`, `depth_write=`, `polygon_offset=` / `polygon_offset_units=` on box, sphere, cylinder and capsule; a payload that sets none of them is unchanged on the wire.
- **`depthWrite` agrees across the add and the recolour path.** It now defaults to `opacity >= 1` in `_createMaterial`, the rule `applyOpacity` already applied, so a primitive added translucent sorts like one turned translucent later by `set_color`/`set_opacity`. Previously the add path left three's default `true` and the first recolour flipped it to `false` for good, so an object that had been recoloured blended differently from an identical neighbour that had not. An explicit `depth_write=` outranks the rule and survives later opacity changes.
- **Translucent primitives are drawn double-sided**, so a transparent body shows its far walls instead of reading as a flat silhouette in one shade. Opaque bodies and wireframe cages stay front-only, where back faces are invisible or absent; `side="front"|"back"|"double"` overrides. A wireframe or `depth_write=False` primitive no longer primes the depth buffer, so `set_highlight` uses its `edges` style on one, as it already did for a translucent mesh.

### Outline accents and mesh render ordering (#210)

- **`add_box`/`add_sphere` take `outline=True`**, a crisper line accent over the fill (`outline_opacity=`, default 0.9): feature edges for a box, a ring for a sphere kept camera-facing by the billboard system. An outlined primitive becomes a `Group`; un-outlined ones stay a single `Mesh`. `set_color` recolours the accent and `set_visibility` hides it, while `set_opacity` leaves it alone, since an accent that follows the fill's opacity dissolves.
- **`add_mesh` takes `transparent=` and `render_order=`.** three renders the opaque pass to completion before the transparent one and `renderOrder` only sorts within a pass, so a coplanar analysis-layer stack that wants paint order rather than depth separation needs both.

## 0.0.52

### Client-defined menus and the viewer's own options menu (#204, #205)

- **One menu mechanism for the viewer and its embedders.** `viewer.addMenu(spec)` in JS and `ViewerClient.add_menu(id, items, ...)` in Python add a menu whose items and callbacks the caller owns while the viewer owns DOM, styling, placement, open/close, persistence, eye visibility and shortcut display. Item types: `button`, `toggle`, `eye`, `select`, `segmented`, `label`, `divider` and (JS only) `custom`; `state`/`active`/`checked`/`value`/`hidden`/`disabled` may be functions, re-evaluated by `refresh()`. Interactions come back to Python as `menu_action` messages to `on_menu_action` callbacks; `update_menu_item` patches an item in place; `remove_menu` drops a menu. Stored menus are replayed on reconnect. Decision record in `plans/client-menus.md`, example in `examples/35_client_menu.py`.
- **The look is an embedding app's N-panel rail.** Every menu is a vertical tab folded against the viewer's right edge whose body slides out on click; tabs stack top to bottom, one open at a time, an outside click or `Escape` folds a dropdown, and `mode: 'panel'` starts open and survives outside clicks (a legend). The colours and metrics are exposed as `--tjsv-*` custom properties on the container so an embedder can restyle. There is no top bar and no top-left button cluster any more.
- **Eyes** own every tracked object whose id is listed, starts with a prefix, or passes a `match` function; they flip `.visible` (or run a custom `apply`, which may veto the flip), persist under `storageKey`, and are re-applied from `_registerObject` so a hidden layer stays hidden when objects are re-pushed or stream in later.
- **User-defined keyboard shortcuts.** An item's `shortcut` (`"G"`, `"Shift+G"`) is shown as a key chip and, on a client menu, bound unless `bindKey: false`; keys the viewer's own handler consumes are refused with one console warning. Chips show `Shift+` as the shift glyph so a long label still fits the rail body.
- **The viewer's own options are a menu too**, the top tab, labelled only by the connection-status dot: Clipping plane `C`, Lighting `E`, Orbit mode `R`, Camera tracking `T`, Projection `O`, Wireframe `M`, Shading debug `N`, Distance fog `D`, Eye-dome lighting `Shift+D`, Frame all `F`, each showing its current state. It is **hidden by default** (URL `toolbar=true` > `ThreeJSViewer({toolbar: true})` > hidden); `ViewerClient(toolbar=True)` rides the viewer URL and `set_toolbar_visible(bool)` is replayed on reconnect. Keyboard shortcuts work either way.

### Gimbal, orbit and zoom (#196, #197, #199, #203, #200)

- **View-button stack left of the gimbal: orbit mode, projection, Home** (#196, #190). The Home button used to sit in the centre of the six axis bubbles. It is now the bottom item of a column left of the gimbal, under an orbit-mode toggle (turntable or free, synced with the `R` key) and the P/O projection toggle. The ISO button is gone; `set_view("iso")` still works programmatically.
- **Zoom about the mouse cursor** (#197, #192). The world point under the pointer keeps its screen position during a wheel zoom, under both cameras. Camera and orbit target move together, so the distance clamps and a later orbit behave exactly as before; a programmatic zoom with no cursor still zooms about the target.
- **Turntable orbit escapes the pole after a top or bottom view** (#203, #202). The pole guard now compares the pitch direction: a pitch away from the pole is always applied, even from exactly the pole, while arriving at the pole is still clamped and never flips through. Once forward leaves the pole cone, `camera.up` is re-levelled to world +Z, and the persp/ortho switch hands `camera.up` over so a snapped view survives a projection change.
- **A pan after a gimbal snap keeps auto-ortho** (#199, #193). Only an orbit drag (`ViewerControls.isOrbiting()`) clears the axis snap and returns to perspective; a pan, a wheel zoom or a click-to-pivot keeps the orthographic plan view, so a re-click of the same bubble still flips to the opposite side.
- **The transform and clip gizmos use the gimbal's axis colours** (#200, #191), so the handles, the clip plane gizmos and the corner bubbles agree on what each axis looks like.

### Native object click (#198)

- **`on_object_click(callback)`** in Python and `viewer.onObjectClick(cb)` in JS report a single click on a tracked object as `{id, point, button, modifiers}`, resolved to the top-level tracked id (a GLTF sub-mesh reports its model) and skipping objects under a hidden ancestor. An empty-space click is reported with `id: null` so a consumer can deselect. The viewer owns drag suppression, so an orbit never counts as a click; the enable state is replayed on reconnect. `ThreeJSViewer({dblclickFrame: false})` turns off the double-click framing for embedders that own the double click.

### Transforms on polylines and point clouds (#195)

- **`add_polyline` and `add_points` accept `position`/`rotation`/`scale`/`matrix`** like `add_mesh`, and the viewer applies the header transform in the polyline, flat point-cloud and octree-LOD add handlers, which previously ignored it. The header construction is one shared helper on the Python side; the wire format is unchanged and an untransformed add still omits the key.

### Servers bind on every address the host resolves to (#201)

- **The WebSocket server and the blob sidecar bind one listener per address `localhost` resolves to** (`127.0.0.1` and `::1`), so a browser that resolves `localhost` to IPv6 no longer fails every binary fetch, and the advertised URLs carry `host` verbatim, which keeps a `file://` viewer page same-origin in Firefox. Bind errors surface in `connect()`, a half-started client cleans up its listeners, and `http_port=0` still picks a free port.

## 0.0.51

### Orient to viewer: billboards as a per-object property (#185, #186, #188)

- **`set_billboard(id, ...)` makes any tracked object face the camera** — a primitive, mesh, model or group, not a special kind of object. `add_billboard(...)` is sugar for a plane that comes with the property switched on. Every mode is one composition applied per rendered frame, `R_final = R_aim · R_own`: the object's own rotation acts **first, in its local frame**, which is what lets a wheel keep spinning about its axle while the axle points at the camera (a spin about an axis leaves that axis fixed, so it never fights the aim).
- **The modes differ only in how many degrees of freedom the viewer claims**: `camera` (3, copies the camera's orientation so the object stays parallel to the view plane), `world_up` (3, aims at the camera's actual position with roll from a world reference), `aim` (2, own rotation kept as the roll — the wheel), `hinge` (1, spins about one axis). `aim` is the only mode that always preserves the own rotation: with `hinge_world` set, aligning the hinge and then solving the spin fixes every degree of freedom, so the own rotation is absorbed exactly and the pose is a function of `hinge_world`/`face`/camera alone.
- **All axes are read in the object's own frame.** `face` is whichever axis of *your* geometry should point at the viewer; `pivot` is a local point held fixed while the object re-orients. The exception is `hinge_world`, since a hinge needs both which local axis it is and which way it points in the world. Orientation is computed in world space and converted back into the parent's frame, so a billboard under a rotating group faces the camera instead of tumbling with it, and `enabled=False` restores the producer's pose exactly.
- **An animated billboard now actually billboards.** A `transforms` channel, a JSON `Frame.transforms`, or a follow path pins `matrixAutoUpdate` off and never calls `updateMatrix()`, so writing `obj.quaternion` was dead code — the write goes into `obj.matrix` on that path. Relatedly, the producer's pose is captured by every transform writer rather than read back off the object: `_updateBillboards` runs every frame while `_applyFrame` runs only while an animation is *playing*, so a paused-then-orbited animation would otherwise compose each frame on its own output and drift without bound.
- Billboards are iterated parents-first, so a nested billboard is not a frame behind its billboard parent (an angular lag alone, but a positional one once a pivot is in play). A degenerate frame re-applies the last good aim rather than leaving an un-aimed pose on screen, and a degenerate axis arriving through the public `handleMessage` surface degrades to the documented default with one console.warn. New examples: `examples/32_billboard.py` and `examples/34_billboard_modes.py`.

### Per-vertex mesh alpha and `visible=` on every `add_*` (#185)

- **`add_mesh(colors=...)` accepts `(N, 4)` RGBA**, not just `(N, 3)`. The component count travels in the binary header and becomes the color attribute's `itemSize`, so per-vertex alpha needs no separate message; any RGBA mesh is forced `transparent` with `depthWrite` off, since a vertex alpha below 1 is invisible in an opaque material. RGB meshes keep the old `opacity < 1` rule and are byte-identical on the wire. New example: `examples/33_mesh_vertex_alpha.py`.
- **Every `add_*` method takes `visible=True`**, so an object can be created hidden. The alternative — add, then immediately `set_visible(False)` — renders one frame of the object first. The viewer applies it through a single choke point that runs *before* `_deleteObject`, which prunes the id's baseline-visibility entry: a `set_scene_visibility` that arrived while a binary load was still in flight still wins, which is the exact race that map exists for.

### The package version comes from the git tag (#184)

- **`pyproject.toml` declares `dynamic = ["version"]` with hatch-vcs**, so a tagged build is `0.0.51` and an untagged checkout reports e.g. `0.0.51.dev3+g<sha>`. An editable install finally has a meaningful `importlib.metadata.version("threejs-viewer")` instead of `0.0.0.dev0`, which downstream floors like `threejs-viewer>=0.0.26` could never satisfy. Anything checking out the repo to build it needs the tags (`fetch-depth: 0`).
- **The JS bundle keeps its `0.0.0-dev` placeholder** — `viewer.html` is generated and committed, so it cannot read git at import time; CI substitutes the version at tag time and rebuilds. The two sides therefore legitimately disagree in a dev checkout, so the `hello` version-mismatch warning is skipped whenever *either* side looks like a dev build. Two released versions that differ still warn exactly as before.
- Only `v*` tags are matched: the repo has carried `pr-<N>-images` tags for screenshot hosting since long before this change, and hatch-vcs picking one up failed with "Can't parse version from tag" before any test could run.

## 0.0.50

### Anti-aliasing under eye-dome lighting (#179)

- **The EDL composer now ends with an SMAA pass**, so line and mesh edges under `Shift+D` / `set_edl(True)` are anti-aliased again. The direct render gets hardware MSAA, but composer targets are single-sampled and a multisampled target cannot expose the depth texture the EDL pass reads, so EDL-on rendering had jagged edges. `SMAAPass` runs after `OutputPass` (its luma edge detection wants display-referred colour) with its blend material set to `NoBlending`, for the same transparent-background reason as `OutputPass`. Fixed cost: ~1 ms at 1080p, ~4 ms at 4K, independent of scene size.
- The composer normalises its buffer parity after each render and `dispose()` clears the SMAA pass reference alongside the others.

### GLTF watcher example and material sampler asset (#180, #181)

- **`examples/31_watch_gltf.py`** (contributed by DAlexanderr): live-reload one or more `.gltf` files while editing them in Blender or a text editor. Each argument is a `.gltf` path or a directory `name` meaning `name/name.gltf`; each source is polled for mtime changes, converted to `.glb` with `gltf-transform` (global install or `npx @gltf-transform/cli`), stage-loaded under a fresh revision id, and only after `wait_for_assets` lands is that source's previous revision deleted — the scene never goes blank and unrelated objects are left alone. A failed conversion is retried on the next poll.
- **`examples/materials/materials.gltf`** is the demo input: a Blender PBR material sampler (24 materials: clearcoat / sheen / anisotropy / specular / IOR) whose geometry is generated by `examples/materials/make_materials_gltf.py`. One upright "pac-man" cylinder per material, flat on the floor in the file's Z-up frame, a 90° wedge removed, the top rim filleted on one half and 45°-chamfered on the other so both edge treatments show on each material, at the original export's grid positions. Each body's **material name lies on the floor in front of it** in a built-in 5x7 block font (glyph meshes instanced per letter, so the 30 bodies share one body geometry and the `.bin` is ~115 KB). Deterministic output; the material definitions are carried over from the export unchanged.

### Browser tests: explicit synchronization (#176)

- **Fixed sleeps in the Playwright suite are replaced by two barriers**: `settle(client)` — a `query_scene` round-trip on the ordered WebSocket (proving every earlier message was handled) followed by draining `pending_fetches` (proving binary payloads have landed in the scene graph) — and `frames(page)` for anything driven by the render loop. A `page.evaluate` travels over CDP, which has no ordering against the WebSocket, so a sleep could only make that race less likely, never impossible; two such flakes cost the 0.0.49 release a re-run. 30 sites converted; the sleeps that remain are genuinely wall-clock waits (octree-LOD node streaming, the 2 Hz tube-LOD throttle, rAF-coalesced resize/hover, the superseded-fetch grace). The fixture's WS-connect budget goes 30 s → 120 s.

## 0.0.49

### Draco-compressed GLB, decoder bundled (#167)

- **`KHR_draco_mesh_compression` glTF/GLB now loads through the normal `add_model` / `add_model_binary` path.** Both `GLTFLoader`s share one `DRACOLoader` (a single worker pool). Assets declaring the extension in `extensionsRequired` previously failed hard with no decoder attached.
- **The decoder ships inside the bundle — there is no CDN fallback at any level.** `build.py` gzips the vendored `draco_decoder.wasm` + `draco_wasm_wrapper.js` (deterministically, `mtime=0`) and base64s them into a constructor option alongside the existing cubemap inlining, so a `file://` viewer page decodes with no network at all. `createDracoLoader` resolves in precedence order: inlined data → an embedder-served `dracoDecoderPath` → nothing.

### Selection highlight: silhouette contour by default (#165, #158)

- **`set_highlight` draws a true contour instead of an X-ray wireframe.** The #147 highlight used `EdgesGeometry` at THREE's own 1° threshold, which on a dense CAD mesh (robot links) or any curved analytic surface kept nearly every interior edge. The new default `style="silhouette"` redraws the same geometry `BackSide` with each vertex pushed out along its projected normal by `width_px` **screen pixels** in clip space — constant rim width at any zoom, under both cameras, and it *shares* the mesh's geometry so there are no duplicate buffers. A `width_px` change is a uniform write, not a shader recompile.
- **`style="edges"` keeps the old always-on-top feature-edge outline**, now with a tunable `threshold_deg` (default **30°**, was THREE's 1°). Both styles are needed: a smooth sphere has no crease above 30° to draw at all, which is exactly why the hull is the default.
- **Translucent objects fall back to `"edges"`.** The hull is culled by the object's own depth, and a translucent mesh cannot supply it — three.js draws the whole opaque pass before the transparent one, so the opaque hull is drawn first against an empty depth buffer and covers the object in a solid shell of the selection colour (measured 97% of the object's footprint). The fallback tests `transparent` **and** `depthWrite`: a primitive added with `opacity < 1` sets the former but leaves the latter true, so checking `depthWrite` alone missed the add-time case. The style is re-resolved when `set_opacity` flips those flags under an already-highlighted mesh, so `set_highlight` → `set_opacity` and the reverse order agree. Skinned meshes and geometry without normals fall back as before.
- **Known limitation:** a *smooth translucent* body (a sphere, a fillet) therefore highlights as nothing at all — the fallback draws feature edges and the surface has no crease above `threshold_deg`. Nothing is more honest than a shell that hides the object; lower `threshold_deg` or make the object opaque while selected. Prismatic translucent parts are unaffected.
- Idempotent and fully reversible as before: re-enabling rebuilds only what changed (threshold swaps the geometry, width writes the uniform, style disposes and rebuilds), and off restores the original appearance exactly.

### Live point streaming: `append_points`

- **`append_points(id, positions, colors=None)` grows a flat `add_points` cloud in place**, O(new points) on both sides. Only the new points cross the binary channel, and the viewer writes them into spare capacity at the tail of the existing GPU buffers (`addUpdateRange` → a `bufferSubData` of the appended slice), doubling capacity into a fresh geometry when it runs out (the old one disposed, so no GL buffer leaks; the bounding box/sphere are carried across, so growth never re-scans the cloud). This is what a live producer needs — a laser tracker at 1 kHz flushed a few times a second and grown toward ~10M points over an hours-long run — where re-sending the whole cloud with `add_points` is O(total) per update and stalls the browser around 1e5 points.
- **Buffer order is preserved**: appends are serialized per id (their blob fetches otherwise complete out of order), so `set_draw_range`'s prefix reveal keeps meaning "the points sent first". A partial reveal is left where it is; a fully-revealed cloud grows its draw range with the append.
- **Bounds are expanded, not recomputed** — `computeBoundingSphere` would be O(total) per append. The box is exact, the sphere is its circumsphere (a safe over-estimate for culling and framing).
- **The colormap range is fixed at `add_points` time.** Scalar `colors` on an append map through the `colormap`/`cmin`/`cmax` the cloud was created with and clamp at the ramp ends; rescaling would mean re-colouring — and re-uploading — every point already in the cloud, which is the cost this method exists to avoid. Pass explicit `cmin`/`cmax` when the range is known up front.
- **Unknown ids raise, they never vanish**: appending to an id the client never created — or to an octree-LOD cloud, or one with `birth_times`/`removal_times` — raises `ValueError` rather than dropping stream data. The viewer warns per append for a cloud it does not have, which is also the browser-reload-mid-stream case: point clouds are not replayed on reconnect, so re-seed with `add_points`.
- Append blobs are evicted after 256 chunks, and a cloud's remaining chunks are dropped on `delete`/`clear` — the cap bounds a *running* stream, but a cloud that stopped under it would otherwise keep its chunks for the life of the process. New example: `examples/30_live_points_stream.py`.

### Embedder load-progress hooks (#163)

- **`viewer.getLoadState()` / `onLoadProgress(cb)` / `onAssetsLoaded(cb)`** replace polling the private `_pendingFetches` counter (which a downstream calibration page did, with a deadline fallback for when the private name changed). Progress fires on every asset-fetch start and end with `{loaded, total, pending, assetsComplete}`; completion fires when the batch drains *and* the producer has sent `mark_assets_complete`. Both return an unsubscribe fn, per the house hook idiom.
- **Completion now reaches no-WebSocket embedders.** `_maybeNotifyAssetsLoaded` was gated on an open socket, so a page feeding `handleMessage()` directly could never learn it was done. The hooks fire regardless; the WS `assets_loaded` message is still sent only when a socket is open, and is deliberately **not** deduplicated — it is a reply that `wait_for_assets()` blocks on, so suppressing a repeat would hang a script that stages its scene in two passes.

### Non-finite matrices hold the last good pose (#162)

- **A single NaN/Inf in a 4×4 no longer makes an object vanish for the rest of playback.** It poisons `matrixWorld` for the whole subtree, so every vertex lands at NaN clip space and three.js drops the object with no diagnostic. Every matrix write off the wire is now checked — the binary `transforms` channel (both the step and interpolated paths, checked on the composed result so a bad keyframe on either side is caught), the JSON `Frame.transforms` paths, and `update_transform`/`set_matrix`/`batch_update` including its loose `position`/`rotation`/`quaternion`/`scale` form. A rejected update holds the previous pose instead.

### Orbit pivot ignores invisible objects (#166)

- **A click that hits nothing pivots on the visible content**, not on hidden geometry far from the model. The fallback took the centre of the scene-bounds sphere, which deliberately does *not* filter on visibility (a hidden object may be shown later and must not fall outside the fitted near/far planes), so any hidden mesh dragged the orbit centre off-screen. It now reads the same frameable AABB that Home/F use, which skips invisible subtrees. Near/far fitting is untouched.

### Blob delete-then-fetch race is quiet (#157)

- **Re-pushing an object (`delete` + `add_*` of the same id) no longer logs a fully-attributed error for a 404 that was expected.** The producer drops the old blob as it sends the delete while the viewer still has a fetch open for it; the existing staleness checks all sat *after* the `await`, i.e. after a fetch had succeeded, so a failure on a superseded load reported exactly like a failure on a live one. In-flight fetches are now aborted on delete/re-push, and a fetch-stage failure on a load that still looks live is re-checked after a short grace before being reported loudly — covering the genuine cross-transport race where the 404 (HTTP) beats the `delete` (WebSocket) that explains it.

## 0.0.48

### Gizmo plane chips win their own hover area (#160)

- **Hovering a translate plane chip no longer grabs an axis arrow instead.** Hover resolves closest-intersection-wins across all pickers, and the stock arrow pickers are fat cone volumes hugging each axis (radius 0.2, vs 0.04 for the visible cone) — from any 3/4 view they bulged in front of the flat plane chips and stole roughly half of each chip's visible parallelogram, so careful mousing on the blue XY chip attached an X-arrow drag. The one-time `refineGizmoHandles` pass (shared with the clip gizmos) now slims each arrow picker's two radial dims by `GIZMO_ARROW_PICKER_SLIM` (0.4 → radius 0.08, still ~2× the visible cone's hit slop) and the centre free-move `XYZ` octahedron by `GIZMO_CENTER_PICKER_SCALE` (0.6). Chip pickers stay enlarged (`GIZMO_PLANE_SCALE`); arrows remain hittable along their shafts and tips. Regression-tested with a pointermove grid scan asserting the chip wins its own footprint.

## 0.0.47

### Selection highlight: `set_highlight` (#147)

- **New wire verb + Python sender for a persistent selection outline** — `set_highlight(id, enabled=True, color=None)` / `{type:'set_highlight', id, enabled, color?}` toggles an always-on-top edge outline on an object, including **every descendant mesh of a GLB/model group** (the CSD robot-link case: selection finally has a uniform 3-D mark for placeable and non-placeable components alike). `color` is a hex int or CSS string; omitted → selection orange.
- **Fully reversible by construction**: the outline is a separate `EdgesGeometry` + `LineSegments` child per mesh — the mesh's own materials are never touched, and off disposes the outline geometry/material and clears the guard flags, restoring the original appearance exactly. Idempotent (a re-enable re-tints in place, never stacks). Outlines ride their parent mesh, so FK re-posing carries them for free; they are excluded from `viewer.pick`/gizmo click-select raycasts (no-op `raycast`), skipped by the `M`/`N` debug cycles, and `set_color`/`set_opacity` leave them alone (the verbs compose). Transient like `set_color` (not replayed on reconnect).

### Binary fetches guard HTTP status; load errors carry context (#142, #146)

- **A 404/expired sidecar blob no longer feeds an error body into a binary parser or model loader.** Every viewer-owned blob fetch (12 sites: models, meshes, polylines, points, points-LOD, tubes, swept tools, color updates, animations, follow-path) routes through a shared `fetchArrayBuffer(url, what)` that throws a descriptive error on non-2xx — one clear `console.error` naming the message type, object id, HTTP status, and URL, then a clean skip. Previously `add_model_binary` died deep in the GLTF loader with an uncaught `RangeError: Invalid typed array length` and a silently missing mesh (#142), and `add_mesh_binary` either logged an opaque `Error creating mesh` (#146 — the same defect, caught) or **silently built a garbage mesh from the HTML error body**. The Python sidecar's 404 now carries the CORS header so `file://` viewer pages see the real status instead of an opaque failure.
- **Load-path catches are diagnosable** (#146): the `add_mesh_binary` catch reports the object id plus how many bytes were actually served (distinguishing a short-but-200 blob from a fetch-stage failure), and the sibling binary-load catches all name the failing object id. The upstream trigger (a downstream blob-store LRU evicting live cell meshes) is fixed on the producer side; this is the defense-in-depth half.

### Clip seeks clamp at the clip end instead of wrapping (#143)

- **`set_clip_time(duration)` lands on the end pose instead of flipping to t=0.** `LoopRepeat` actions wrap time modulo the clip duration, so a 0..1 dress-up clip driven to exactly 100% snapped back to its start pose. All clip drive paths (`set_clip_time`, the binary `clip_times` channel, `set_clip_progress`) now funnel through one per-action clamp to `[0, duration·(1−1e-6)]` — per action, because clips in one model can have different durations and each wraps independently. Past-the-end seeks saturate at the end pose; negative seeks hold the start pose; a `clip_times` channel that wants looping emits modulo-D times. (`LoopOnce`+`clampWhenFinished` was rejected: a finished action pins `paused=true` and backward scrubs would stick.) a downstream app can drop its `min(t01, 1−1e-4)` workaround.

### frameAll excludes attached move-gizmo helpers (#144)

- **Fit/`frameAll()` with a gizmo attached no longer flies the camera hundreds of km out.** The `TransformControls` helper subtree contains a ~±50k drag plane (visible object, invisible material), which the whole-scene framing traversal unioned into the frame box — measured ~250 km camera distance in a real cell scene. Every gizmo helper (the primary and each pinned `add_gizmo` extra) is now tagged `isGizmoHelper` at construction and skipped by `_collectFrameableBounds` alongside the grid/clip/pivot exclusions. Clip gizmos were already excluded; near/far fitting only walks tracked objects and never had the gap. a downstream app can drop its hide-gizmo-around-frameAll workaround.

### `viewer.onUnknownMessage` hook (#145)

- **Embedders can claim application-defined message types on the viewer's WebSocket** — `viewer.onUnknownMessage(cb)` fires from `handleMessage`'s default branch with the parsed message (both the WS transport and direct `handleMessage()` calls), returns an unsubscribe function, and suppresses the `Unknown message type` console warning while at least one callback is registered. Known viewer types never fire it. Replaces a downstream sim page's `_ws.onmessage` monkey-patch, which was brittle against reconnects and missed the direct-dispatch path.

### Move/rotate gizmo at half size (#155)

- The transform gizmo's screen-size factor is halved (`GIZMO_SIZE = 0.5`, applied to the primary and every pinned gizmo) — the stock size obscured small objects. Purely visual; drag/rotate/snap behavior unchanged. Clip gizmos keep stock size.

## 0.0.46

### View gimbal: ortho plan-view snaps with auto-projection (#137)

- **The gimbal's axis bubbles now snap into orthographic plan views** straight down the clicked axis, CAD-viewcube style — the user's orbit target, distance, **and zoom are all kept** (a bubble click never resets the viewing distance; the persp→ortho switch matches scale and there is deliberately no frustum re-fit). **Re-clicking the same bubble flips** to the opposite side (top↔bottom, front↔back, left↔right).
- **Auto-projection** (Blender-style "auto perspective"): view *direction* is the only control users think about, projection follows. Ortho entered by a snap is marked auto-entered; orbiting/panning away from the snapped view automatically returns to perspective — the confusing ortho-free-orbit state can't be entered by accident. A **manual ortho (P/O button or `O` key) is never auto-exited**.
- **ISO is a true isometric** — orthographic by definition — implemented as a seventh snap through the same path (no flip), so ISO auto-enters ortho and orbiting away returns to perspective exactly like the bubbles.
- **New P/O projection indicator-toggle** stacked with ISO just left of the gimbal (~15px off the bubble cluster): always shows the current projection (`P`, or an accented `O` under ortho, synced on every switch, auto or manual); clicking it is a manual projection choice. The `⬚ O` toolbar chip is **removed** (the `O` keyboard shortcut remains). **Hover help**: hovering a bubble shows a tooltip saying what a click does right now (snap, or flip when already snapped).
- **Orbit-pivot fallback**: a click that hits no visible component pivots on the **scene content center** (grid-excluded) instead of the old z=0 floor-plane intersection, which shot the pivot far off-model on near-parallel clicks; with no content the pivot is left unchanged.

### Animated GLBs: hold bind pose until driven; `set_clip_progress` (#135)

- **A freshly-loaded animated model no longer deforms to its t=0 keyframe.** The old eager `play()` + `setTime(0)` statically pinned every node to the first keyframe (a track-bellows clip's t=0 is maximally compressed, so undriven dress-up GLBs looked "scaled"); the mixer's actions are now created but not played, holding the authored bind pose until the first clip-drive message. All drive paths (`set_clip_time`, the binary `clip_times` channel, JSON `Frame.clip_times`, and the new message) funnel through shared activate-once helpers — behavior after the first drive is identical to before.
- **`set_clip_progress(id, t)`** — normalized `t` clamped to [0, 1], mapped to `t × duration` **per clip**, so a caller drives a baked 0..1 clip straight from an axis fraction without knowing seconds. Seeking to exactly `duration` would loop-wrap to the t=0 pose, so progress 1.0 backs off by an epsilon to land on the end pose. One-time console warn on objects without clips.
- Discovery: `query_scene` entries additively carry `clipDurations` (seconds, per clip) for objects with a mixer.

### Deferred re-parenting for out-of-order loads (#138)

- **A child added with a `parent=` id that doesn't exist yet is no longer stranded at the scene root forever.** It still mounts at the root (renders rather than vanishes), records its intended parent, and the moment any object registers under that id it is adopted — via a new single `_registerObject` choke point used by every add path (groups, primitives, models, polylines, points, tubes, toolpath groups, grids). Re-parenting uses `add` (not `attach`): the child's transform was authored parent-local, so `add` reproduces the intended pose. Deleting a waiting child prunes its pending entry (a later id reuse can't be mis-parented); a re-added parent id still adopts its waiters; `clear` drops all pending state; scene bounds are refreshed on adoption.

### Framing excludes shader floor grids (#140)

- `_collectFrameableBounds` (F/Home whole-scene framing) now skips `excludeFromBounds` objects — previously an `add_grid` floor inflated the framing AABB so F/Home over-zoomed to fit the whole plane (v0.0.45's exclusion only covered the scene-sphere path).

## 0.0.45

### Shader floor grid: `add_grid` (#126)

- **New first-class grid primitive** — `add_grid(id, cell_size=1.0, extent=100.0, line_width=1.5, color=..., center_color=..., background_color=..., background_opacity=0.0, fade_start=0.5)` renders an anti-aliased, distance-faded floor grid as a single `PlaneGeometry` + `ShaderMaterial` (the look of a downstream `geometry-loader.js` prototype, upgraded where it was fixed-function). Line distances are measured in screen pixels via `fwidth`, so `line_width` (px) is screen-space stable at any zoom and grazing angle with a 1 px smoothstep AA edge; where a cell shrinks below ~4 px the grid thins out instead of collapsing into a solid sheet; the two axis lines through the local origin draw in a distinct `center_color`; a radial alpha fade from `fade_start`×half-extent dissolves the plane edge so the finite plane reads as an infinite floor; optional translucent fill between the lines. Unlike `show_grid` (the fixed `THREE.GridHelper` toggle, unchanged), grids are tracked objects: id, `delete`, `set_visibility`, transform, `parent`, dropped by `clear`, multiple grids coexist.
- Grids are **excluded from framing bounds** (double-click/F ignores the floor) while the auto-fitted **near/far planes still reach them** — `updateSceneBounds` keeps a second near/far sphere = content ∪ bounds-excluded furniture, so a grid larger than the content no longer hard-clips at the content-fitted far plane; hidden grids are skipped so toggling one off restores full depth-buffer precision. Grids are never raycast (picks pass through to geometry behind) and are skipped by the `M`/`N` debug material cycles. New demo `examples/29_floor_grid.py`.

### View gimbal: pre-defined views + `set_view` (#116, #102)

- **The corner gimbal's axis bubbles now snap to the six orthogonal views CAD-viewcube style, plus a new round ISO corner button.** Clicks no longer route through the stock `ViewHelper.handleClick`, whose tween targets hardcoded Y-up quaternions (in this Z-up scene, top/bottom landed with unpredictable roll) and re-framed around `ViewHelper.center` — they map to the new `viewer.setView(name)` (`top`/`bottom`/`front`/`back`/`left`/`right`/`iso`, or `home` = full reset). `setView` **keeps the current orbit target and distance** (reorient only, no framing): a 450 ms smoothstep-eased slerp of the target→camera direction plus a lerped, axis-appropriate up vector (top/bottom get `+Y` up so floor plans don't roll — a downstream request). Works under both perspective and ortho cameras; any orbit/wheel input cancels the tween, and `setView` cancels residual drag inertia (`ViewerControls.cancelInertia()`) so a snap right after a flick-drag can't drift off the preset.
- Python: **`set_view(name, animate=True)`** (validated eagerly; `animate=False` jumps instantly) → new `set_view` WS message. Transient like `set_camera` (not replayed on reconnect).

### draw_range on loaded models (#104)

- **`set_draw_range` and the `draw_ranges` animation channel now work on models loaded via `add_model`/`add_model_binary`** (previously a silent no-op — only `add_mesh_binary` stamped the required metadata). After any model load, every descendant mesh is stamped with `isMesh`/`totalIndexCount`; a non-mesh root (the GLTF/GLB group wrapper) is marked `isModelGroup` and both draw-range dispatchers apply the fraction per child mesh — intended for assets authored with primitives ordered along the reveal axis (the rail-bellows/drag-chain dress-up case). STL/PLY roots are meshes and route through the existing branch unchanged; `query_scene` reports the group's fraction from its first stamped child; `unload_animation` restores all children. The absolute start/count window form from the issue is deferred.

### Resize coalescing (#128)

- **Fast splitter/window drags no longer flood the GPU with framebuffer reallocs** (640% GPU-process CPU and multi-minute SwiftShader hangs in embedders). The container `ResizeObserver` is rAF-coalesced — a burst of resize events records only the latest size and applies at most one `resize()` per animation frame, with the final size always landing — and `resize()` itself no-ops when width/height equal the last applied size, which also guards embedders that call `viewer.resize()` directly on every mousemove (downstream panels). Zero-size (hidden container) rects still early-return without recording a last-applied size.

### `add_toolpath`: single-point extrusion runs (#103)

- **A single-point extrusion run (travel in → one deposit → travel out) no longer raises `ValueError`** — such runs have no drawable bead (a parametric tube needs ≥ 2 spine points) and are skipped during segmentation. Both edges flanking an isolated extruding point are already travel edges, so with `travel="line"` the skipped point stays covered by the travel line, and `segmentRanges`/`travelEndFracs`/the deposition-bias ramp keep global spine indices so reveals stay monotonic. A toolpath whose runs are *all* single points degrades gracefully: a travel-only group with `travel="line"`, otherwise a clean no-op.

### Dev-debug window handle (#124)

- **`window.tjsv`** — the last-constructed viewer exposes `{THREE, viewer, scene, camera, renderer}` for console lighting/material experiments. Not a public API; `destroy()` clears the handle if it still points at that instance so it can't pin a disposed scene past GC.

## 0.0.44

### Parametric tube: frame tangents, LOD zoom gate, strand-collapse over-reach (#117, #118, #119)

- **Zero-length spine segments no longer snap the frame tangent to +X (#117).** `computeMiterFrames` seeds from the first non-degenerate segment and carries the previous direction through a degenerate (exactly-coincident) one, instead of falling back to a hardcoded `(1,0,0)`. A duplicate vertex at a bend — e.g. a sharp width-step twin ring — now renders as a clean step rather than a fold-fan shard. Shared by the main-thread build and the LOD worker.
- **The LOD-dispatch skip gate uses camera distance, not model size (#118).** The gate now references the camera's actual distance to the tube's bounding-sphere **surface** (radius scaled by the object's max world-axis scale; floored at 1% of the radius, capped by the old 2×radius proxy; no per-frame allocation). Close-in zooming moves the camera a few cm while the LOD epsilon (∝ camera distance) shrinks an order of magnitude — the old model-size gate never re-fired there, so a stale coarse tube rendered up close with visible RDP faceting; the surface-distance gate re-triggers the worker on small close-in moves while behaving as before far away.
- **`strand_collapse`: large-segment exemption + lower default snap factor (#119).** A ring whose shorter adjacent spine segment is ≥ `large_seg_factor` bead-widths (default 1.0, `0` = off, tunable via the `strand_collapse` dict) is treated as an open straight and never snapped — confining collapse to genuinely dense wipe-loop regions and removing false snaps triggered by degenerate tangents at nearby micro-segments; the exemption is inert on genuine dense folds and only ever *skips* a snap. **Default `max_snap_factor` drops 1.0 → 0.5**: the full-bead reach over-snaps tight/messy folds (spiky-cusp fin + z-fighting seam, over-snap spikes along the adjacent straight on jittered reversals), while 0.25 under-shoots real wide-bead corners (strands stop short of the apex → protruding wedge); 0.5 reaches the apex identically to 1.0 on real corners (0.00% pixel diff vs the tuned #50 bulb baseline) and measures at its quality plateau (identical to 1.0 on the bench's messy-zigzag scene: intersecting-edge pixels cut to 76% of collapse-off at footprint IoU 0.998, unchanged triangles). Also fixes a latent bug where the non-LOD tube path dropped `largeSegFactor` from the reconstructed collapse config, so the knob never reached the pass.

### Parametric tube: split huge tubes across the WebGL per-draw index cap (#113, #114)

- **A tube whose index buffer exceeds the WebGL per-draw limit no longer silently loses its tail.** Past `webgl.max-vert-ids-per-draw` (30M on Firefox/ANGLE; driver-dependent, not reliably queryable) the GPU truncates the draw with only a console warning — a 1.24M-point spine is 44.6M indices, and `lod=true` only masked the zoomed-out view (a close zoom refined back over the cap, #114). `applyTubeDrawCap` splits any tube over a conservative `MAX_TUBE_INDICES_PER_DRAW = 24M` into `geometry.addGroup` chunks (whole-triangle-aligned, each ≤ cap) plus a 1-element material array, so three.js issues one `drawElements` per group. Groups partition the index buffer positionally and the renderer intersects `geometry.drawRange` with each group, so the single `setDrawRange(0, N)` reveal and the endCap relocation span chunks with no special handling; the M/N debug material swap is group-aware. Applied on both the non-LOD build and every LOD-worker geometry swap. Tubes under the cap keep a single material and no groups — byte-identical to before. Test seam: `window.__tubeDrawCapOverride`.

### Tube-corner quality bench (`bench/tube_lab/`) (#122)

- **Dev tooling** (not shipped, not in CI): the tube-corner investigation harness is now committed so its numbers stay reproducible bit-for-bit. Scores spine transforms × `strand_collapse` settings on three WebGL-readback measures — intersecting-line dark pixels in the wireframe overlay, solid-footprint IoU vs the collapse-off baseline, triangle count — across corner-archetype scenes (messy decimated+jittered zigzag / 90° sharpV guard / tight hairpin / mixed sharp-corner-plus-dense-curve), ending in a strict per-scene success gate (`IoU ≥ 0.99 ∧ tris ≤ off ∧ darkPx ≤ off`) that a candidate approach must clear on every scene before promotion to `viewer.js` is worth discussing. Includes the curvature-adaptive resampler prototype `adaptive(step, pin_deg, dense_factor)` (pins sharp vertices, rounds only dense spans; passes 3/4 scenes, byte-identical to off on sharpV) and `FINDINGS.md`, the consolidated investigation history (verified detector constants, tuning chronology, rejected approaches). Run: `uv run python bench/tube_lab/zr_metric.py`.

## 0.0.43

### Exact reference colormaps (#106)

- **Scalar colouring (`viridis`/`plasma`/`turbo`) now matches the true matplotlib/Google reference ramps exactly**, instead of a sparse ~8–11-stop hand-picked approximation. Measured against 1000 samples along each ramp, the old approximation was visibly wrong for plasma and turbo (mean ΔRGB 25.5 and 30.7 out of 255, ~98–99% of the ramp off by more than a just-noticeable difference) — viridis's near-linear shape happened to survive it, but plasma and turbo cut the corners off their non-linear features. `_colormap_data.py` embeds the exact 256-entry tables (viridis/plasma CC0, turbo Apache-2.0) as float32 arrays; `ViewerClient._apply_colormap` and `Toolpath._apply_colormap` (bead colouring) both now interpolate from the same 256-entry tables, so scalar colouring and toolpath bead colouring can no longer drift apart. Same interpolation code, no API change.
- Redistributing the Apache-2.0-licensed turbo table adds `THIRD_PARTY_NOTICES.md` (full license text + attribution), shipped in both the sdist and the wheel.

### Accelerated polyline/tube picking on huge spines (#112)

- **Hover-picking a polyline or parametric tube no longer tanks the frame rate on multi-million-point toolpaths.** The per-`pointermove` pick scan projected every spine node to screen space — O(N) per mouse move, independent of render LOD — which dominated the frame budget on a ~5M-point toolpath (~63% of frame time in a profile) even though the render itself is one cheap draw call.
  - Hover picks are now **coalesced to one scan per animation frame**: a fast mouse move fires many `pointermove` events, but only the latest cursor position matters, so the scan is deferred to `requestAnimationFrame` and collapses to at most one run per frame. Always on.
  - New opt-in **`enable_polyline_picking(..., max_pick_points=N)`** (JS: `enablePolylinePicking({maxPickPoints})`) decimates the coarse per-hover scan: a spine with more than `N` nodes is visited with a stride so only ~`N` chord-segments are screen-tested, then the winning coarse hit is refined at full resolution in a local index window — hover cost drops from O(N_spine) to O(N_pick). The resolved `segment`/`fraction`/`point` stay exact; only nearest-segment *selection* is approximate on sub-stride wiggles. `0` (default) / values below 2 disable decimation (exact full scan).
  - The per-segment hot path now compares squared pixel distances instead of taking a `Math.sqrt` per segment.

## 0.0.42

### Bead tube break mask (#107)

- **`add_parametric_tube(..., break_before=mask)` — an optional `(N,)` bool/uint8 mask that splits the ribbon at genuine interior discontinuities.** A non-zero entry at index `i` breaks the ribbon before spine point `i` (the ring pair `(i-1, i)` is not stitched), so a rapid/travel hop between two separate parts — or an end-wipe across empty space — renders as two disconnected strips instead of a stray cone bridging the gap. Each break's two open ends get a **flat axial-normal fan cap**, emitted **inside the broken pair's own fixed 36-index slot**, so `draw_range`/animation pacing and the whole ring-pair→index layout stay **byte-for-byte identical** to the un-broken tube. A `None`/all-zero mask sends no trailing bytes and is byte-identical on the wire (a `hasBreakMask` header flag signals its presence, with a leftover-bytes auto-detect fallback for producers that append the block without the flag). Breaks **survive LOD**: the mask is remapped onto the RDP-reduced spine (a reduced pair breaks if any original break falls in its spanned range) through both the main-thread sync fallback and the worker rebuild. `break_before[0]` (no pair before it) is ignored. New demo `examples/28_tube_breaks.py` and `update_parametric_tube_colors` still applies.

### Lighting panel: environment-map on/off toggle (#109)

- **A Lighting-panel checkbox (press `E`) that toggles the IBL environment map — an uglier-but-faster perf knob.** Off nulls `scene.environment`, dropping the per-pixel PBR reflection lookups for a flatter but faster render; on restores the retained PMREM texture (`_envMap`, kept off the scene while disabled so there's no rebuild). The env-intensity slider disables while the map is off. Persists in `localStorage` as `tjsv.environmentMap` (`"true"`/`"false"`); Reset clears it and restores the page-load baseline. Resolution follows the existing lighting precedence — URL `environment_map` param > `ThreeJSViewer` option > localStorage > hard default (on) — with a `parseBool` that accepts `true/false/1/0/on/off/yes/no`. Python parity: **`ViewerClient(environment_map=True|False)`** forwards `environment_map=true|false` as an authoritative query param (validated as a real bool; a non-bool raises `ValueError`).

### Animation transport: NaN-time guard + narrow-viewport wrap (#105)

- **The transport time readout no longer renders `"NaN"`** — a new `_formatTime()` clamps non-finite seconds (from an empty/malformed keyframe stream) to `0` before `.toFixed(2)`, applied to both current and total time, and the progress-bar width is guarded the same way.
- **The `.timeline-row` wraps on narrow viewports** — the scrubber (`.tjsv-timeline-container`) gets a `min-width` and drops to its own second row instead of shrinking to nothing or overflowing horizontally (verified 360–1400 px).

## 0.0.41

### Float64 time/fraction precision on long toolpaths (#100)

- **Follow-path key times are now float64 on the wire.** `set_follow_path` packs `(K,)` float64 seconds followed by `(K,6)` float32 `[px,py,pz,ax,ay,az]` (was float32 rows of 7); the viewer binary-searches the f64 times against the f64 playhead. Float32's time resolution degrades with absolute magnitude — ~1 ms ulp at t=10,000 s, ~4 ms at 40,000 s, ~15.6 ms at 160,000 s — which wobbled the tool's per-segment velocity (up to ~0.8 mm position error at 50 mm/s late in an hours-long timeline) and collapsed keys spaced closer than the ulp to `dt=0` (hold-then-jump stutter). Positions/axes stay float32: mm-scale geometry has ~1e-5 mm resolution there and was never the problem.
- **`draw_ranges`, `clip_times`, and `point_times` channels pack float64** (and `add_channel` accepts `dtype="float64"` generally). A draw-range value is a fraction of *total* arc length, so one float32 ulp near 1.0 (~6e-8) is ~0.5 mm of frontier position on a multi-km spine — keyframe knots visibly wobbled the frontier against a follow-path-driven tool; clip/point times are absolute seconds with the same magnitude collapse. `transforms` and camera channels stay float32 (mm-scale values; doubling would be real memory at 16 floats/object/frame). The payload packer sorts channels by element size descending so the float64 block leads the blob and every channel's byte offset is aligned to its element size; the viewer copies misaligned hand-packed `handleMessage` payloads instead of throwing.
- **The uniform-dt fast-path gate now bounds *cumulative* deviation** (`|t_i − (t0 + i·dt0)| ≤ dt0·1e-3`), not the interval-to-interval delta. The fast path derives the frame index from `dt0` alone, so the old per-interval tolerance let error accumulate linearly along the timeline — a "nearly uniform" cumsum timeline could drift tens of frames near its end, desyncing keyframed channels from follow-path tracks (which binary-search their true key times). Timelines outside the tightened gate fall back to the exact binary search (16 comparisons on a 40k-frame timeline — not a real cost).
- **The 0.0.40 EMA pace smoothing (#97) is removed.** It papered over playhead jitter whose actual source was the float32 quantization above, and it added its own artefact: the playhead lags/leads wall time while the average catches up. Playback now advances by the raw per-rAF wall-clock delta — real time is the pacing reference — with a single-delta cap (`PLAYBACK_MAX_FRAME_DELTA = 0.25 s`) so a backgrounded tab or GC stall still can't teleport the playhead by minutes × speed.

## 0.0.40

### Point clouds: per-point time windows (#79)

- **`add_points(..., birth_times=, removal_times=)` — per-point `[birth, removal)` lifetimes filtered in the vertex shader against a scrubbable per-cloud time.** A point is visible while `birth_time <= t < removal_time`; culled points get `gl_Position` shoved outside the clip volume (clipped pre-raster, zero fragment cost — Potree's GPS-time-filter trick, patched into the stock `PointsMaterial` via `onBeforeCompile` + a `customProgramCacheKey` per attribute combination). This expresses **out-of-order** appearance/removal that the `draw_range` buffer-prefix reveal cannot (material removal is not a prefix). NaN/±inf ends mean unbounded (NaN birth = always existed, NaN removal = never removed; mapped to ±FLT_MAX Python-side because GLSL NaN compares are undefined). The scrub time starts at 0 and is driven by `set_points_time(id, t)` (streaming; validates finite) or the new **`point_times` binary animation channel** (`Animation.set_point_time_data`, `Frame(point_times=...)` on the JSON path) so the standard animation slider scrubs points in and out; the uniform object is shared by reference into every program compiled from the material (including the EDL depth pre-pass), so scrubbing touches no material state. The `add_points_binary` loader validates the full expected payload size before parsing (a truncated payload previously zero-padded the trailing time blocks silently).

### Point clouds: streamed octree LOD (#79)

- **`add_points(..., lod=True | {node_capacity, point_budget, refine_pixels, max_depth, seed, size_boost_max, grid})` — opt-in Potree-style octree LOD for clouds beyond one draw call (design + prior-art rationale in `plans/points-octree-lod.md`).** Python builds an **additive sampled octree** (`points_lod.py`): every node owns a seeded pseudo-random sample of its cube, **time-stratified** over birth/removal times so the time filter thins every LOD level uniformly instead of punching patchy holes; children add detail, no point is stored twice, and every rendered point at every LOD is a real point carrying its true attributes (sampled real points beat aggregated rollups precisely because a merged voxel would fabricate a lifetime belonging to no real point). Per-node vertex order is Morton-sorted then shuffled in 128-point batches (Schütz 2021, up to ~4× raw GL_POINTS throughput). Transport is **pull-based**: one WS header + a 40 B/node binary hierarchy blob (bounds, count, `[min birth, max removal)` time bounds, BFS `first_child`/`child_mask` topology), then the viewer fetches node payloads on demand (`GET <sidecar>/points_lod_<uuid>/<i>`) from **lazy callable blob-store providers** that quantize + pack a numpy slice per request — nothing is materialized up front, and the Python process must stay alive to serve refinement. Node payloads are normalized **int16 xyz** over the node cube (dequantized free via normalized attributes + the node's center/scale transform; ints stay GPU-resident) + u8 rgb + f32 times. The viewer runs a per-frame priority traversal (max-heap on projected node size): refine while ≥ `refine_pixels` (default 12 px), stop adding at `point_budget` (default 1.5M; an over-budget node skips its subtree but smaller branches keep filling), ≤6 concurrent fetches, LRU eviction past ~3× budget, per-node frustum culling via explicit bounds, and **per-node time culling** (a node whose window misses the scrub time is neither drawn nor fetched). Coarse nodes draw slightly fatter points (√2/level, capped `size_boost_max`, default 2×). `set_points_time`/`point_times` drive LOD clouds identically to flat ones; `set_draw_range` is a documented no-op on LOD clouds (buffer order is per-node Morton — the viewer warns once and points at the time window); `frame_object`, `F`/Home framing and near/far fitting honour the cloud's full root-cube extent before any node has streamed. `lod={}` means all-defaults (explicit None/False check, not truthiness). Octree build: one global time-sorted candidate order + boolean-mask partitioning (~1.2–1.7M pts/s).
- **Grid fast-path for lattice-aligned clouds** — `lod={"grid": {"spacing": pitch}}` builds the same octree from one global uint64 Morton code + one sort (`build_points_octree_grid`): every octree cell at every level is a contiguous range of the sorted array, octants split by `searchsorted`, no per-node re-partition or sort — ~4× faster than the float builder at 8M lattice points (1.1 s vs 4.4 s) and flat as N grows, with identical node structure. Sampling on this path is spatial (strided over Morton order); `strat_times` is accepted but ignored — carve removal times are spatially correlated, and skipping the time sort keeps the build bit-reproducible. An **external producer** (e.g. a Rust kernel) can pre-supply `"codes"`/`"order"`/`"n_bits"` (global Morton codes + their ascending sort permutation) and the builder skips its two super-linear stages; the bit-exact contract is `docs/points-lod-grid-api.md` with `grid_morton_codes()` as the Python reference, and tests assert byte-identical octrees between the internal and producer-supplied paths. Gated on the caller's grid promise (the bit-slice octant test only matches the float `pos > centre` test for cell-centred points).
- New demo `examples/27_points_octree_lod.py` — point count tunable from the command line (default 2M): a wavy sheet streams node detail on demand under the budget while a diagonal build front adds points and a trailing erosion front removes them out of buffer order via the animation slider; a NaN-removal "bedrock" band persists. The script stays running to serve nodes (Ctrl+C to quit).

- **`set_points_lod_options(id, point_budget=, refine_pixels=, size_boost_max=)` — retune a streamed cloud's traversal at runtime, no re-upload (#87).** The three knobs were only settable at `add_points(lod=...)` time, so densifying a 27M-point carve view meant minutes of re-upload + octree rebuild to change two scalars the traversal reads fresh every frame anyway. The new message lands on the live runtime state (budget and refine threshold apply on the next traversal frame; the eviction limit follows the budget), and a `size_boost_max` change also re-derives the point size on every already-streamed node material. Fields left `None` are unchanged; values are transient viewer state (a browser refresh reverts to the add-time options).

### Eye-dome lighting

- **EDL auto-enables the first time a point cloud (flat or LOD) is added** — unlit point quads read as a washed-out sheet without a depth cue. The auto-enable is suppressed once the user *pins* the EDL state (`Shift+D`, `set_depth_cue(edl=...)`, or the new `set_edl(...)`) — **including an explicit OFF**, so `set_edl(False)` sticks even for point clouds. `set_depth_cue` grows `edl_strength` / `edl_radius` (live shader re-tuning without toggling), and the focused **`set_edl(enabled=True, strength=None, radius=None)`** covers the common "switch on depth shading for a cloud" case; tuning values survive composer rebuilds and can be set before the composer exists. Mild behavior change: existing point-cloud scripts now open with EDL on unless they pin it off.

### Camera

- **`get_camera()` / `set_camera(position=, target=, up=, fov=, zoom=)` — read/write the live camera pose over the socket.** `get_camera()` round-trips `{position, target, up, fov, zoom}` (requestId mechanism like `query_scene`; `fov` is `None` while ortho is active, `zoom` is the ortho framing control so round-trips are faithful under both cameras). `set_camera` applies only the provided fields, clamps `fov` to `[1, 179]`, validates eagerly Python-side (3-vectors, finite, `zoom > 0`), and **explicitly re-orients via `camera.lookAt(target)`** — `ViewerControls.update()` deliberately never calls lookAt, so without it the camera moved while still facing its old direction. Intended workflow: orbit to a view by hand, `get_camera()`, paste into `set_camera(...)` to pin a scripted default. Pose is transient (not replayed on reconnect).
- **`frame_object(id)`** — fit the camera to one object's bounding box (the programmatic double-click), LOD-root-box aware.

### Follow-path track

- **`set_follow_path(id, times, positions, axes)` — object rides a timed 5-axis path with its pose computed per render tick from the real path.** Animation `transforms` frames may sample a long timeline coarsely (e.g. 10 Hz), which aliases a fast tool on a detailed toolpath; a follow-path track instead binary-searches the full-resolution path at the current animation clock every rendered frame — tip position lerped, tool axis nlerped, minimal rotation of the object's local `+z` onto the axis, the object's own scale preserved. Payload is binary float32 `[t,px,py,pz,ax,ay,az]` rows (K≥2, non-decreasing times, validated Python-side) over the blob sidecar. Tracks are per-id (re-send replaces), dropped on `delete`/`clear`, and a follow-path object is the **preferred `T`-key camera-tracking target** (picked before the transform-channel name hints).
### Move/rotate gizmo

- **Gizmo reports now carry the *effective* drag mode** (`mode: "translate" | "rotate" | "scale"`, Python: `move["mode"]`), read off the live `TransformControls` — so an **Alt** momentary rotate override is observable: the report says `"rotate"` even though the gizmo's base mode is still translate. Previously the payload had no mode field at all, so an embedder whose handler must interpret the drag per mode (position-only vs orientation) could only branch on the base mode, ran the translate branch on an Alt rotate-drag (position unchanged → no-op), and the rotation was silently wiped on drag-end (#84). Branch on the payload's `mode`, not the mode you configured.

### Playback & frontier sync

- **Nozzle-vs-frontier desync on travel-split toolpaths — fixed (the real-file bug behind the #97 report's screenshot).** Producers send `draw_range` values in the convention `value = fractional_point_index / (n-1)`, but `register_toolpath_group` built its per-segment ranges with `/n` — recovering the frontier's local index as `value·n − s` instead of `value·(n−1) − s`, a systematic lead of exactly `value` points. One point is one G-code segment, so the error was invisible in dense clusters but **hundreds of mm on long raster moves** near the end of a path. Measured on the reporting 497,818-point NC program at the reported playhead: worst frontier-vs-true-tip error **531 mm → 3.8 mm** (residual = float32 channel quantization, sub-bead-width). `travelEndFracs` (travel-line reveal) switched to the same `/(n−1)` convention. Only group (travel-split) toolpaths were affected — single-tube paths always used `value·(n−1)` directly.
- **Tube-LOD frontier placement under RDP collapse — fixed.** `remapDrawRangeToReducedPairs` interpolated across a kept span **by index**; RDP collapses collinear runs regardless of point spacing, so one long segment followed by a dense flatten-tolerance cluster put the frontier almost anywhere on the span (measured 98 mm error on a 106 mm run). The remap now takes the true frontier position from the retained original spine at the fractional index and projects it onto the reduced chord — placement error is bounded by the same epsilon the reduced geometry is drawn at.

- **Pace smoothing (#97): the playhead advances by a short EMA of the wall-clock frame delta instead of the raw delta.** Advancing by raw `deltaTime * speed` passed every render-cost fluctuation straight into playback velocity — on heavy scenes (tube frontier morph, LOD churn, growing geometry) the frame cost varies continuously, so playback visibly accelerated/decelerated in proportion, amplified by the speed multiplier (a single 4x-slow frame teleported the playhead 4x further). The delta is now clamped (3x the running average, so a stalled frame or a background tab can't teleport the playhead or poison the average) and EMA-smoothed (~10-frame window) before the speed multiplier applies: velocity stays visually constant while still tracking real time on average. Position mapping was always exact — only the advance *rate* was noisy.
- **Uniform-dt fast path honours a nonzero start time (#96).** `_getFrameAtTime`'s uniformly-spaced fast path computed the frame index as `time / uniformDt`, which is only right when the timeline starts at 0 — a uniform timeline starting at e.g. `t=100000` clamped every lookup to the last frame (seeking anywhere showed the end state). Now `(time - frames[0].time) / uniformDt`. The non-uniform binary-search path was unaffected.

### Toolpaths

- **Travel-move rendering (#88): `add_toolpath(..., travel="line", travel_color=...)` + a line-segments polyline primitive.** A real G-code path has many disjoint travel episodes (thousands in large-format files); the old options were one object per episode or a whole-path line hidden inside the opaque bead — occlusion as a side effect, broken by `opacity < 1` and LOD thinning. Now: `add_polyline(..., segments=True)` renders disjoint edges (`THREE.LineSegments`, consecutive point pairs, one draw call, no false connectors; even point count required, native path implied, never pickable), and `add_toolpath(travel="line")` builds the travel line from the zero-width stretches it already computes — every spine edge not interior to an extrusion run, so each hop meets the bead ends — and wires it into the group's draw-range distribution by contract (`travelId` + ascending per-edge end fractions in `register_toolpath_group`; the group reveal binary-searches them), so `set_draw_range` and the `draw_ranges` channel advance beads and travel hops in exact lockstep. Also documented: one `draw_ranges` channel can drive multiple objects of different types in lockstep (`set_draw_range_data([tube_id, line_id], data)`). `examples/15_toolpath_interrupted.py` now shows the travel line.

### Embedding

- **JS camera / pick / controls surface for embedders (#77)** — no more reaching into `viewer._camera` / `_controls` / `_renderer`: `viewer.getCameraPose()` → `{position, target, up, fov, zoom}`; `viewer.setCameraPose({...})` (partial, vectors as `{x,y,z}` or `[x,y,z]`, explicitly re-orients at the target; now also the implementation behind the `set_camera` WS case so the two can't drift); `viewer.frameBox(min, max, margin=1.5)` fits the camera to a world AABB; `viewer.pick(clientX, clientY, {pointsThreshold, ids})` raycasts meshes + point clouds from viewport coordinates, skips hidden subtrees, resolves the top-level tracked id by walking ancestors, and returns `{point, objectId, distance, object3D}` of the nearest hit or `null` (lines stay on the dedicated arc-length `enablePolylinePicking` path); `viewer.setControlsEnabled(bool)` suppresses orbiting while an embedder drags its own handle.
- **Animation transport, object handles, overlays, and the status chip for embedders (#74, #75, #76, #78).** `viewer.seekAnimationTime(s)` / `getAnimationState()` / `setAnimationPlaying(bool)` / `setAnimationSpeed(mult)` / `onAnimationTime(cb)` expose the viewer's one animation clock (the same one driving `draw_range` reveals, follow-path tracks, and the native transport UI) — the hook fires with the full state on every applied frame and on play/pause flips, so a docked scrubber/graph needs no rAF poll. `viewer.getObject(id)` hands out the loaded `THREE.Object3D` as a documented styling/raycast escape hatch, and `handleMessage()` now **returns** the reply payload for query messages (`list_objects`/`query_scene`/`get_camera`) so no-WebSocket embeds get answers without a socket. `viewer.addOverlay(object3D, {id, includeInBounds})` / `removeOverlay(idOrObject)` mount embedder-owned live content (an animated cutter, a selection box, transient highlights) with defined semantics: excluded from framing/scene bounds by default (opt-in `includeInBounds`), untouched by scene `clear`, never disposed by the viewer. `viewer.setStatus(text, state)` drives the header chip (new `neutral` style), and `autoConnect: false` now defaults it to "Local data" instead of a forever-misleading "Waiting for Python...".

## 0.0.39

### Point clouds

- **`add_points(id, positions, colors=..., colormap=..., color=0xFFFFFF, size=2.0, size_attenuation=True, parent=None)` — GPU point cloud rendered as a single `THREE.Points` draw call.** For massive unconnected clouds (voxel fields, metrology/deviation clouds, LiDAR scans) where `add_polyline` would wrongly connect the points and one primitive per point is far too heavy. Positions (+ optional colors) ship over the binary HTTP channel like `add_polyline`, and per-point colours run through the same `_apply_colormap` path: a scalar `(N,)` array mapped via `colormap`/`cmin`/`cmax` (e.g. a signed-deviation heatmap), an `(N, 3)` RGB float array, or the flat `color` fallback when `colors=None` — a `colors` length that doesn't match the point count raises `ValueError` Python-side instead of shipping a misaligned blob (which rendered as NaN vertex colours with no error). The viewer builds a native `THREE.PointsMaterial` (chosen over a custom shader for its viewport-aware size attenuation, and because it composes with the existing `set_color` / disposal / fog-scoping paths for free): `size` is the base point size in px, `size_attenuation=True` (default) shrinks points with distance, `False` draws a constant pixel size — and falsy values are honoured (`color=0x000000` renders black, `size=0` stays 0; the option plumbing uses `??`, not `||`). Supports `set_draw_range` and the binary `draw_ranges` animation channel (reveals the leading `frac*N` points of the buffer — order the points along a toolpath for a cheap material-removal animation), and point clouds join the EDL line layer so eye-dome lighting sculpts them too. Flat `THREE.Points` covers ≤~10M points comfortably; octree/Potree LOD for larger clouds is a separate later tier, and picking is not wired for points (the arc-length `PolylinePickController` is spine-based). New demo `examples/25_point_cloud.py` — a dense (~160k-point) machined "cut surface" sampled along a serpentine raster, coloured by signed deviation (turbo), revealed by a `draw_ranges` sweep like a material-removal pass. Regression covered by `tests/test_protocol.py` (header type, parent, vertex-colour flag, scalar→colormap, RGB payload, size/attenuation, bad-shape and length-mismatch `ValueError`) and `tests/test_browser.py` (cloud lands as `type: "Points"`, `set_draw_range` applies end-to-end, flat black honoured).

### Swept tool body (5-axis)

- **`add_swept_tool(id, positions, axes, profile, colors=..., sections=16, color=..., opacity=1.0, metalness=..., roughness=...)` — swept *oriented* tool-body tube for 5-axis toolpaths.** The crux vs `add_parametric_tube`: it **decouples the extrusion axis from the path tangent**. At each station `k` the `(height_along_axis, radius)` `profile` (M×2, revolved into rings of `sections` verts) is lofted about the **tool axis** `axes[k]` (unit, tip→holder — generally *not* the path tangent), centred at `positions[k]`, and consecutive stations are connected into a swept surface — the swept shank/holder of a tilting tool, which reveals reorientation-rate "wrist speed" and tool-body collisions the cutting-tip envelope can't. Geometry is built client-side by the in-file free function `buildSweptToolGeometry`: per densified profile level a ring is lofted along the path (per-level swept tube), straight profile runs are densified in height so a sparse profile still sweeps a continuous wall, revolution end caps close the first/last station, and a per-station constant-up frame (V anchored to +Z, +X fallback near-vertical) keeps rings from twisting. The start cap is emitted **before** the side loft so the origin end is closed from the very first `draw_range` frame (only the far/frontier cap appears last), and the end-cap fan allocates exactly `(sections−2)*3` indices so `totalIndexCount` is exact with no trailing zero-index degenerate triangles. Per-station `colors` are packed `uint32 0x00RRGGBB` (like the tube), linearly interpolated along the path; `MeshStandardMaterial` (DoubleSide, `opacity<1` → translucent so the part shows through for collision reads), with a flat `color=0x000000` honoured. Index order is station-major so `set_draw_range`/`draw_ranges` reveals the body along the path — and the binary `draw_ranges` animation-channel apply (a *separate* code path from the `set_draw_range` message, which had silently drifted out of sync) now handles swept tools and point clouds, with a regression test seeking mid-animation and asserting both draw ranges advance. The linear loft can pinch/self-intersect on the inside of a sharp axis swing — accepted (faithful surface, not a boolean solid); tool-body picking and LOD are not wired for this primitive. New demo `examples/26_swept_tool.py` — a tilting ball+shank tool lofted along a contact path, coloured by reorientation rate (blue calm → red fast wrist motion), with a `draw_ranges` animation advancing the tool along the path.

### Clipping tool

- **Refined gizmos + a drag-the-plane-along-its-normal handle.** The clipping tool now wears the same refined gizmo styling as the move/rotate gizmo, via a pair of in-file free functions extracted from `TransformGizmoController`: `refineGizmoHandles(control)` (one-time: strip the bulky `E`/`XYZE`/`AXIS` rotate handles, swap translate cones to a lit `MeshStandardMaterial`) and `restyleGizmoHelper(helper, sizedPlanes)` (per-frame palette re-theme). `_refineHandles`/`_restyleGizmo` are now thin wrappers over these, so the move gizmo and the clip gizmos share one implementation and can't drift. The clip **rotate** gizmo (`_clipGizmo`) is slimmed to just the three coloured axis rings, and a new **normal-slide** gizmo (`_clipMoveGizmo` — a local-space, Z-only/`showX=showY=false` translate handle with a shaded cone whose arrow follows the current plane normal) lets you drag the plane along its normal; previously plane movement was slider / arrow-keys only (both still work, as does the V-key normal-snap). Both gizmos ride the same `_clipAnchor`, report through one `_syncClipFromGizmo` handler (normal from the anchor orientation, distance from `position·normal`), enable/hide together with the panel, are restyled each frame from `_animate`, and follow the camera across persp↔ortho switches. Also in this batch: the clipping-panel slider range is bounded to user content. Regression covered by `tests/test_browser.py::test_clip_tool_has_refined_rotate_and_slide_gizmos` (both gizmos come up with the panel and go away with it).

### Embedding

- **`viewer.handleMessage(data)` — public, WS-decoupled control-message entry point.** The viewer already rendered fine with no WebSocket (`autoConnect: false`), but the control-message dispatch was an inline `onmessage` closure inside `connect()`, bound to a live socket — so driving the viewer from local/static data required monkeypatching `window.WebSocket`. The entire control-message switch moved verbatim into a public async `handleMessage(data)` method; `connect()`'s `onmessage` now only parses the WS frame (plus the large-frame warning) and delegates. An embedder can construct `new ThreeJSViewer(container, { autoConnect: false })` and feed messages straight in (`viewer.handleMessage({ type: 'add_points_binary', id, blob_url, ... })`) with no `websockets` server — binary payloads still load over HTTP (static files or in-page `Blob` object URLs) exactly as under the socket transport; only the dispatch is decoupled. The two query handlers that answer back (`list_objects`, `query_scene`) route through a guarded `_reply(payload)` that no-ops when no socket is connected, so query messages are safe to dispatch in static mode. The wire protocol, the Python client, and connected-socket behaviour are unchanged. Regression covered by `tests/test_browser.py::test_handle_message_dispatches_without_websocket`.

## 0.0.38

### Move / rotate gizmo: multiple pinned gizmos

- **`add_gizmo(id, x=True, y=True, z=True, mode="translate", space="world", snap_default=False)` / `clear_gizmos()` (Python), `viewer.addGizmo(objectOrId, {axes, mode, id, space, snapDefault})` / `viewer.clearGizmos()` (JS) — pin any number of *persistent* gizmos, one per call, so several objects can each carry their own manipulator at once.** The controller now manages the `_primary` interactive gizmo (the click-select / `enable({id})` target; the legacy single-gizmo surface `control`/`helper`/`object`/`objectId` stays as getters) plus any number of pinned `_extra` gizmos, each its own `TransformControls` with its own axis constraint and base mode, all sharing the controller's modifier handling, snap settings, drag ghost, and report/change hooks — per-target state lives on a small in-file `Gizmo` record. The axis flags are the `setGizmoAxes` semantics, so `x=False, y=False, z=True` is a 1-DOF rail, `x=True, y=True, z=False` a 2-DOF in-plane slider (two arrows + the XY plane chip), and all-true the full 3-DOF gizmo. `space` (validated against `_ALLOWED_GIZMO_SPACES` in Python) drives `TransformControls.setSpace`: `"world"` (default) keeps the handles world-axis-aligned, `"local"` orients them to the object's own rotation so the gizmo turns with a tilted object. Pinned gizmos report through the same `on_object_move` callback, are re-pinned on reconnect (each `add_gizmo` message re-`_activate()`s the subsystem, so no separate enable is needed), and are dropped by `clear_gizmos`, `disable_move_gizmo`, or a scene `clear` (the per-frame `update()` also prunes any whose target object left the scene); `on_object_move` only auto-enables the click-select interactive gizmo when **no** gizmo is configured (neither the interactive one nor any pinned one), so pinning then registering a callback doesn't draw an extra one.
- **`snap_default=True` — snap as the resting state, Shift for free placement.** Shift toggles snap *relative to the gizmo's resting state*: a normal gizmo is free at rest so Shift enables snap, whereas a `snapDefault` gizmo snaps at rest and Shift releases it for free placement (same key, inverted; Shift dodges the macOS Ctrl-click-is-right-click trap). `_syncModifiers` computes `g.snapDefault ? !shiftKey : shiftKey` per gizmo and `_onDragChange` re-applies the resting snap at drag-start from the live step + last-seen Shift state (`this._shiftHeld`), so a `snapDefault` gizmo snaps from the first drag even with no key pressed and even if the snap step was set after the gizmo was pinned. The snap *step* still comes from the interactive gizmo's `translate_snap`/`rotate_snap_deg`; `snap_default` is also accepted on `enable_move_gizmo`.
- **Drag ghost.** On `dragging-changed` the controller drops a translucent clone (`__gizmoGhost`, opacity `GIZMO_GHOST_OPACITY`) of the dragged object at its grab-time world pose, parented to the scene root so it stays put while the object moves, and removes + disposes it on release — the clone shares the source geometry but gets its own faint, depth-write-free materials and never raycasts.
- **Visual refinements: flat margined plane chips, shaded cones, slim rotate rings.** Each translate plane chip — a thin `BoxGeometry` slab in stock `TransformControls`, which read as a 3D slab whose edge outline drew a back rectangle too — is flattened to a quad (its thinnest bbox axis collapsed to zero; detected, not hardcoded, because the box is pre-rotated/baked) and pushed outward by `GIZMO_PLANE_MARGIN` along its offset direction so the three chips leave a gap around the gizmo centre instead of crowding the origin — applied to the visible chip *and* its invisible picker so the hit area tracks the visual. Translate arrow cones swap their flat unlit `MeshBasicMaterial` for a lit `MeshStandardMaterial` (axis colour, small emissive floor, `depthTest/Write:false`, `toneMapped:false`) so scene lighting/environment give them real depth, and the rotate gizmo is slimmed to just the three coloured axis rings (the bulky outer screen-space `E` ring, the gray `XYZE` full-circle backdrop, and the gray `AXIS` helper line removed) — all in a one-time `_refineHandles` structural pass, distinct from the per-frame restyle.
- **Fix: plane-chip dragging was silently broken by outlines leaking onto picker chips.** The bright edge outline added to each chip discriminated pickers by `material.visible === false`, but `matInvisible` is opacity-based (`visible: true`) — so outlines landed on picker chips too, and a raycastable outline on a picker was hit before the chip and reported an empty `axis`. Pickers are now discriminated by the parent group's visibility (`o.parent.visible === false`), and the outline is added as a child of the visible chip only.
- New demo `examples/24_gizmo_dimensions.py` — six gizmos pinned at once in a 2×3 grid: columns are 1-DOF / 2-DOF / 3-DOF (a blue Z-only rail, a green XY-plane slider, an orange free cube), rows are orientation space — a back row of upright blocks with `space="world"` and a front row of *rotated* blocks with `space="local"` (the gizmo turns with the tilted object), all `snap_default=True`, releases reporting through one shared `on_object_move`. Regression covered by `tests/test_client.py` (`add_gizmo` payload / `space` validation / `clear_gizmos`) and `tests/test_browser.py` (multi-DOF constraints, arrow + plane drags from both sides, drag ghost, local space + refined handles).

## 0.0.37

### Move / rotate gizmo: relative snap + per-frame change hook

- **Relative translation snap — quantise the drag *delta* from the grab-time position instead of an absolute world grid.** The stock three.js `TransformControls.setTranslationSnap(step)` snaps to absolute world lines: an object at `x = 347 mm` nudged `60 mm` lands on `400 mm` (the nearest grid line), not `447 mm` (one step from where it was picked up) — which silently breaks "nudge by 100 mm" workflows. Opt in via `ViewerClient.enable_move_gizmo(..., translate_snap_relative=True)` / `viewer.enableMoveGizmo({translateSnapRelative: true})`, or change it at runtime with the new `viewer.setGizmoTranslateSnap(step, {relative})` (pass `null` to disable snap entirely, `{relative: false}` to restore absolute-grid snap). In relative mode the gizmo captures the object's position on `dragging-changed` (drag-start) as the snap origin, suppresses the native absolute `translationSnap`, and quantises `position − snapOrigin` by hand inside the `objectChange` handler — **on every drag frame and only in translate mode** (so it isn't Shift-gated like the absolute path; rotation snap stays Shift-gated and drag-relative as before). Wired through the `set_move_gizmo` WebSocket message (`translateSnapRelative`) and re-sent on reconnect.
- **`viewer.onObjectChange(cb)` — a per-frame hook that fires on every `objectChange`, synchronously, before the throttled `onObjectMove` report.** The existing `onObjectMove` / `transform_gizmo {phase:"move"}` report is throttled to 30 Hz, which is visibly jittery for a live numeric readout that must track the handle at monitor refresh. The new hook fires once per rendered drag frame with `{object3D, id}` and **may mutate `object3D.position` / `.quaternion`** — the mutation is reflected in the subsequent report. The handler's ordering contract is **relative-snap → change hooks → report**, so a hook (and the report) always observe the already-snapped pose. Returns an unsubscribe function; JS-only (no WS round-trip by design, since a consumer's per-frame decompose typically needs client-only state like a grab-time parent-world matrix).
- **Grab-time pose now carried in the move report.** Every `transform_gizmo` payload (both `"move"` and `"end"`) and every `on_object_move` callback dict now include `positionStart` / `quaternionStart` (Python: `position_start` / `quaternion_start`) — the object's position/rotation captured at drag-start — so a consumer can reconstruct the original world matrix from the report instead of snapshotting it client-side.
- Regression covered by `tests/test_client.py` (relative-snap flag in the payload; start-pose surfaced in dispatch) and `tests/test_browser.py::test_move_gizmo_relative_snap_steps_from_grab` (an off-grid box lands on `start + k·step`, proving relative — not absolute — snapping) and `::test_move_gizmo_object_change_hook_runs_before_report` (the hook fires per-frame and a mutation it makes lands in the report, with `positionStart` / `quaternionStart` present).

## 0.0.36

### Move / rotate gizmo: embedder API

- **`viewer.attachMoveGizmo(object3D, id=null)` — attach the move gizmo to *any* `Object3D`, including bare sentinel handles never registered in `_objects`** (which `enableMoveGizmo({id})` can't reach). The internal `attach()` ensures-enabled via a shared `_activate()`, so a programmatic attach gets the modifier keys, the per-frame `update()` loop (camera tracking, stale-object auto-detach), and move reporting live — exactly like an interactive attach. JS-only by design: an embedder driving bare `Object3D`s does so from the browser, and Python has no handle to them.
- **Per-axis constraint: `set_gizmo_axes(x=True, y=True, z=True)` (Python) / `viewer.setGizmoAxes({x,y,z}|null)` (JS).** Hides individual translate arrows / rotate rings by driving `TransformControls.showX/Y/Z` — e.g. `{x:false, y:false, z:true}` for a Z-only rail or placement floor-mode masking. An axis is shown unless its key is explicitly `false` (omitted/`null` → all shown), so the JS surface matches the `x=True` Python defaults. It's additive (the per-frame restyle never touches `showX/Y/Z`), and `detach()` resets to all-axes so a constraint set for one target doesn't silently leak to the next attach — the Python state is re-sent on reconnect *after* the enable, and cleared on `disable_move_gizmo`.
- **Alt-held rotate is now a true momentary override.** Holding Alt switches the live control to rotate; releasing it falls back to the *caller-set base* `mode` instead of hard-resetting to `'translate'` — so an Alt tap can't clobber a `setGizmoMode('rotate')`, while the default translate↔rotate toggle still works.
- Test hardening: the gizmo browser tests flaked ~25% when run together (asserting immediately after fixed `time.sleep`s on async WS round-trips); replaced with deterministic condition-polling (`_wait_for` via Playwright `wait_for_function`, `_wait_until` for receive-thread state). Regression covered by `tests/test_client.py` (`set_gizmo_axes` payload/defaults + disable-clears-constraint) and `tests/test_browser.py` (untracked-`Object3D` attach, Alt momentary override, axes constrain + reset-on-detach).

## 0.0.35

### Move / rotate gizmo

- **Interactive transform gizmo — drag objects in the browser, get the new transform back in Python.** A new in-file `TransformGizmoController` wraps three.js `TransformControls` (so the drag / rotate / snap math is the library's, battle-tested) and adds the integration the viewer needs. Enable from Python with `ViewerClient.enable_move_gizmo(id=None, mode="translate", translate_snap=1.0, rotate_snap_deg=15.0, click_select=True)` or `on_object_move(callback)` (the latter also enables it); from JS via `viewer.enableMoveGizmo(opts)` / `viewer.onObjectMove(cb)` / `viewer.setGizmoMode(mode)` / `viewer.disableMoveGizmo()`. **Held modifiers:** Alt switches to rotate while held (translate otherwise; the mode is locked at drag-start so releasing mid-drag won't flip it), Shift snaps — translations to the `translate_snap` grid, rotations to `rotate_snap_deg` increments — sampled live, so Shift can be toggled mid-drag. **Selection (both modes):** pass `id=` to attach immediately, and/or leave `click_select` on (default) to attach by clicking any object in the viewer (a whole-object raycast against the scene; a drag is treated as an orbit, not a select). **Round-trip:** as the user drags, the moved object's transform is sent back to every `on_object_move` callback — throttled `"move"` reports mid-drag (≤30 Hz) plus a final `"end"` report on release — each carrying `{id, position, quaternion, scale, matrix, phase}`; the enabled state replays on browser reconnect. Orbit is suppressed during a handle drag (the gizmo toggles `ViewerControls.enabled` via `dragging-changed`, matching the clipping gizmo), and the gizmo lives in the scene like the pivot / pick markers — never in `_objects`, so it can't be picked or cleared and a deleted target auto-detaches.
- **Restyled for a cleaner look than stock `TransformControls`.** `TransformControls` re-themes its handles every frame from a cached `material._color` / `_opacity`, so the controller overwrites that cache each frame to apply a refined palette (softer coral / green / blue axes, neutral center + screen-space rings instead of the harsh pure-RGB and the jarring yellow rotate ring). Geometry tweaks persist because the library only re-*transforms* its handles, never rebuilding their geometry or pruning children: the translate plane chips are **enlarged in place** (scaled about each handle's own centroid, so the corner offset is preserved) with both the visible chip and its invisible picker resized so the hit area matches, and each chip gets a **bright edge outline** added as a child. Reuses three's interaction wholesale — no fork, no vendored copy.
- New demo `examples/23_move_gizmo.py` drops three distinctly-coloured objects and enables the gizmo with a `0.5`-unit / `15°` snap; click one to attach, drag to move, Alt-drag to rotate, Shift to snap, and watch each release logged back in the terminal. Regression covered by `tests/test_client.py` (payload + degrees→radians + validation + dispatch) and `tests/test_browser.py::test_move_gizmo_attaches_and_reports` (a real handle drag moves the object in +X and reports back), `::test_move_gizmo_mode_switch_and_disable`, and `::test_move_gizmo_click_to_select`.
### Camera

- **Perspective camera default FOV narrowed 75° → 40°, and now configurable.** The hard-coded 75° vertical field-of-view read wide and "gamey" — it exaggerated near/far size falloff, which looks wrong for the CAD-ish robot-cell / toolpath scenes this viewer is built for. The default is now **40°**, which reads flat and natural while still giving honest depth. The value is exposed as a setting at three layers, mirroring the lighting overrides: a `fov` option on `ThreeJSViewer(container, {fov})` for browser embedders, a `fov` URL query param that wins over the option (so a single page can be re-pointed without rebuilding), and a `ViewerClient(fov=…)` Python kwarg that forwards as that query param. Precedence is **URL param > option > 40° default** (no localStorage / panel layer — FOV has no in-viewer control). Browser-side values are clamped to `[1, 179]°` (a stray URL value degrades, never throws); the Python kwarg validates eagerly and raises `ValueError` for non-finite or out-of-`(0, 180)` values so a bad FOV never reaches the URL. The world↔pixel math (depth cues, picking gates, framing) already reads `camera.fov` live, so it follows the configured value automatically. Regression covered by `tests/test_client.py` (URL round-trip + validation) and `tests/test_browser.py::test_fov_defaults_to_40` / `::test_fov_url_param_overrides_default` / `::test_fov_url_param_clamped_to_range`.

## 0.0.34

### Parametric tubes: sharp corners, layer-up reversals, exact retraces

- **Miter stretch now follows the actual turn plane (directional miter).** The per-corner miter used to scale only the cross-section's U (width) axis — exact for horizontal turns under the constant-up frame, but actively wrong for turns in a *vertical* plane: every layer-change elbow inflated the bead **sideways** by 1/cos(half-turn) (measured 1.40× lateral "wings"/barbs at the ends of an 8-layer wall — the "torn cardboard" look). `computeMiterFrames` now emits stride-3 miter data `[scale, mu, mv]` per spine point: the world-space turn direction `m = outDir − inDir` (exactly perpendicular to the bisector tangent, so it lies in the section plane) projected onto the section's U/V axes. The ring writers stretch the *anchored* section offset (height-anchor `vOff` included) by `scale` along `(mu, mv)` about the spine point — exactly the projection of each leg's ring onto the joint's bisector plane whenever the turn plane contains the up vector or is perpendicular to it (horizontal turns and vertical elbows — every turn a layer-by-layer toolpath makes; for a *skew* turn plane the constant-up frame carries a twist relative to the hinge frame and the stretched ring approximates the leg projections, still strictly closer than the old u-axis-only scale, and the mesh stays watertight either way). Horizontal turns reduce bit-for-bit to the old u-scale behaviour (`mu=±1, mv=0`); vertical elbows now stretch along V instead of flaring sideways. The hairpin U-flip sweep negates the stored `mu` when it flips a ring's U so every later consumer (draw_range frontier morph, end-cap rewrite) keeps the world-space miter direction; the frontier morph lerps the scale and blends the direction sign-aligned (axes, not vectors), treating a straight ring's placeholder direction as "use the other endpoint's".
- **Frames freeze across near-vertical riser runs (no more crumple knots).** A tangent within ~8° of vertical (`|T·up| > 0.99`) used to switch the V seed to the fallback axis ring-by-ring, planting frames ~90–135° away from their neighbours — on a densely-sampled layer riser every interior sample tripped it and the bead crumpled into a knot at every layer change. `computeMiterFrames` now records the in-cone runs and, in a post-pass, copies the nearest out-of-cone neighbour's frame across each run (entry frame for the first half, exit frame for the second half; lead-in/lead-out runs take the one available side). The hand-off mid-run where entry and exit U are anti-parallel is reconciled by the existing hairpin U-flip sweep — that covers the same-heading and exact-reversal hops that dominate real toolpaths; a *non-zero-width* riser whose plan heading changes across the hop keeps one twisted quad band at the mid-run hand-off (known residual, still far better than the per-ring crumple it replaces; zero-width travel risers are unaffected — their rings are degenerate points). Frozen rings keep their own bisector tangent (caps and morph read `tangents`) and get miter scale 1 — their section plane is already skewed by design, so a miter on top would be incoherent. A spine that is vertical end-to-end keeps the plain fallback frames (consistent, no jump within the run).
- **Bead miter limit lowered 4 → 2 (`TUBE_MITER_LIMIT`): turns sharper than 120° now bevel instead of spiking.** 4 is the SVG default for thin strokes; for squat bead solids a 150° turn produced a 3.86× flat blade with screen area comparable to both legs combined (and a width-peak at the corner multiplied it to ~7× leg width). At the limit of 2, ≤90° corners are untouched (1.41×), turns up to (just under) 120° keep their miter, and anything sharper drops to a compact bevel — strictly no worse than an unmitered joint at corners where the bisector frame is ill-defined anyway. An *exactly*-120° corner sits on the gate boundary (`cosHalf < 1/2`, strict): float rounding of the spine decides miter-or-bevel per corner, so don't rely on the boundary angle itself (the regression test probes 119°/150°, well clear of it).
- **Exact retraces (A→B→A) no longer z-fight: deposition-order bias + a tighter near-plane fit.** A retrace builds two *coincident* surfaces whose depth ties broke per-pixel, per-frame — violent shimmer under camera motion (measured 3.1%/step interior pixel flips under a 5° sweep, ~10× baseline) and a static forward-colour sawtooth breaking through the return leg. Two composed fixes: (1) `TUBE_DEPOSITION_BIAS = 1e-3` — each ring's cross-section is scaled up by `1 + 1e-3·idx/(total−1)`, applied to the decoded width/height arrays before the build, the LOD worker init, and the collapse offload. The scaling is about each ring's *anchored section centre*: the per-ring anchor offset (`vOffs`) is captured from the heights **before** the bias and plumbed through both threads — recomputing it from the biased heights would cancel the bias exactly on the anchored face, leaving an `anchor="top"` retrace still z-fighting on its top surface (the face seen from above, in the nozzle-tip-toolpath mode; covered by a dedicated regression test). The ramp index runs over the **whole toolpath**: `add_toolpath` splits at travel moves into segment tubes and threads the global ramp through `bias_index_offset`/`bias_index_total` on `add_parametric_tube`, so the realistic deposit→travel→retrace case nests across the split too. The later-deposited leg nests *outside* the earlier one — exactly so at full resolution and at every LOD-kept ring (between kept rings, LOD's chordal error can locally exceed the ≤0.1% bias for curved or varying-width retraces) — and the visible surface is deterministically the last bead laid (multiplicative, so zero-width travel segments stay exactly zero; ≤0.1% size error is far below visibility and the 4% strand-collapse tolerance). (2) The perspective near-plane fit no longer collapses to its 0.001 floor whenever the camera is within 1.5 bounding-sphere radii of the scene — `updateNearFar` now fits `near = max(0.001, (dist − radius)·0.5)` (nothing can sit closer than the sphere surface; the 0.5 keeps 2× clearance for bounds-recompute lag), which in a typical content-filling framing buys ~3 orders of magnitude of depth precision — the bias separation went from 0.1–0.3 depth quanta (invisible to the z-buffer) to >100. Because the tighter fit trusts the cached scene sphere, transform streaming (`set_matrix`/`batch_update`) and animation playback now mark the bounds dirty so the sphere refits on the next frame — a fast mover can no longer outrun a stale sphere into the near plane (the 30-frame cadence remains as fallback). Result: the static sawtooth is gone (solid return-leg surface) and sweep shimmer drops to near-baseline with residual flips confined to grazing silhouette edges.
- **`strand_collapse` engagement gaps at these sites diagnosed — left as is.** Gate-level tracing (verbatim-extracted production functions) shows each worst site dies at a *different* gate: ≥150° corners on the fold-separation cap (`FOLD_SEP_FACTOR = 0.5`; the chamfer-strand fold separation saturates at 0.625·max(W,H), so ~0.65 would admit them — but 0.5 was deliberately chosen to kill bulb cross-link membranes, so it is not a free knob); layer hops structurally (the genuine fold crossing sits ~H/2 from the corner — an index gap of 1–2 on realistic sampling, inside the `MIN_GAP = 4` dead zone at any setting); retraces structurally (coincident legs form a distance *plateau* with exact ties, so a strict local minimum never exists — and a point-snap is the wrong repair for a continuous coincidence; the deposition bias above is the intended fix there). The corner fixes in this release remove the artifacts at exactly the sites collapse could not reach; `strand_collapse` keeps its default-off, 90–120° fold-removal role unchanged.
- Internal: the LOD worker's three hand-mirrored ring-writing loops (build, hairpin sweep, caps) are replaced by the shared `writeRingVerts` / `writeCapRingVerts`, injected via `Function.prototype.toString()` like `computeMiterFrames` — the stride-3 miter layout therefore has a single source of truth on both threads.

## 0.0.33

### Viewer display and controls

- **Eye-dome lighting (`Shift+D`) no longer shifts the background colour.** The EDL render routes through an `EffectComposer` whose `OutputPass` tone-maps *everything* it draws, including the solid scene background — so under ACES the `#222222` clear was crushed to `#101010` and the viewport visibly darkened the moment EDL turned on, while the direct (EDL-off) render leaves the background clear untone-mapped. `renderComposer()` now renders the background **transparent** through the composer (`scene.background = null` for the whole pass — wrapping the line-only depth pre-pass too, since a `Color` background's `setClear(color, 1)` GL state persists and would otherwise leave `RenderPass` clearing to an opaque, then tone-mapped, `#222222`) and the renderer is created with `alpha: true`; the canvas CSS `background-color` is set to the same `#222222`, so the untone-mapped clear shows through the transparent pixels and matches the direct path exactly. The composer's final `OutputPass` is set to `NoBlending` so its fullscreen quad *replaces* every canvas pixel each frame — writing `(0,0,0,0)` for background pixels rather than alpha-blending a tone-mapped colour over them (which would leave trails where moving geometry vacates a pixel). Regression covered by `tests/test_browser.py::test_depth_cue_edl_preserves_background` (asserts the alpha context, the `#222222` canvas background, and the `NoBlending` output pass while EDL is active).

- **Depth cues (`D` distance fog, `Shift+D` eye-dome lighting) are now scoped to polyline geometry only — meshes render exactly as with the cues off.** A "Line" view typically draws the toolpath as a thin native line (`add_polyline(fat=False)`) while keeping the robot cell + fixtures visible as spatial reference; previously both cues also dimmed/darkened that reference geometry, so the depth effect bled onto everything. The cues now sculpt only the line. **Fog:** `scene.fog` is global and every material defaults to `fog:true`, so `DepthCueController._applyFogScope()` enables fog on polyline materials and force-disables it on every non-polyline material, saving the prior value on `material.userData._fogScopeSaved` (so toggle-off restores it exactly, GC'd with the material — no controller-side map pinning disposed materials). It handles array / multi-materials and nested model children via `Object3D.traverse`, and re-runs from the per-frame `update()` whenever `_objGeneration` changes — so meshes/tubes/models added **while fog is active**, including async GLTF loads that create their materials at load-completion time, are scoped without a per-loader creation hook. It *also* re-scopes when the `M`/`N` shading-debug toggles change mode (tracked via `_lastFogScopeWireframeMode` / `_lastFogScopeShadingMode`): those swap a mesh's material in (a shared `MeshNormalMaterial` / UV-checker) or add a wireframe-overlay child mesh — both default to `fog:true` and do **not** bump `_objGeneration` — so without the re-scope they would dim under active fog and break the polyline-only promise. **EDL:** polylines are assigned to a dedicated camera layer (`EDL_LINE_LAYER = 1`, *in addition* to layer 0 so the normal colour render is unchanged — the file's first use of THREE layers), and `renderComposer()` runs a **line-only depth pre-pass** (`camera.layers.set(EDL_LINE_LAYER)` → render into a standalone `_lineDepthTarget`, then restore the camera mask) whose depth texture feeds the EDL pass's `tDepth`. The shader early-outs on every pixel where line-only depth sits at the far plane (i.e. no line there — meshes and background pass straight through), so EDL **and its re-applied fog** touch only line pixels. An added **occlusion guard** samples full-scene depth (`tSceneDepth`, the composer's `renderTarget2.depthTexture`) and skips any pixel where the scene has something ≥2% nearer than the line — so a toolpath line passing *behind* the cell/fixtures leaves those mesh pixels untouched instead of tinting them by the occluded line's depth (stronger than rendering line-only depth alone). No public API change: same `D` / `Shift+D` keys and `set_depth_cue(fog, edl)`; `client.py` and callers unchanged. Regression covered by `tests/test_browser.py::test_depth_cue_fog_scoped_to_polylines` (asserts a mesh material's `.fog` is forced off while fog is active with the line's on, then restored to its original value on fog-off) , `::test_depth_cue_edl_depth_is_line_only` (asserts the polyline carries the EDL layer, the mesh does not, and the EDL pass samples the line-only depth target with full-scene depth bound for the guard), and `::test_depth_cue_fog_rescopes_on_shading_toggle` (asserts a swapped shading-debug material and an added wireframe overlay both end up fog-disabled while fog is active). The `examples/20_line_depth_cues.py` demo now adds a brushed-steel build platform + four corner clamps (meshes) under the rainbow toolpath, so toggling the cues visibly shows only the line changing while the fixtures and background stay put.

## 0.0.32

### Picking

- **Interactive picking of a point *along* any polyline or parametric tube, reported back to Python and/or client-side JS.** Enable from Python with `ViewerClient.enable_polyline_picking(marker_color=..., threshold_px=...)` or `on_polyline_pick(callback)` (the latter also enables it); both replay automatically on browser reconnect. Once on, hovering near a pickable object glides a screen-constant marker to the closest point on its spine and shows a cursor readout of the arc-length fraction; a left click that isn't a drag dispatches `{id, kind, fraction, point, local_point, segment, t}` to every registered callback, where `kind` is `"line"` or `"tube"` and `fraction` is the headline value (position in `[0, 1]` along total arc length). **Movement is continuous — the marker never snaps to vertices.** Picking is a two-stage hit test, applied identically to fat `Line2`, native `THREE.Line`, and parametric-tube geometry, owned by the in-file `PolylinePickController` (alongside the other viewer-global controllers): **(1) select** the nearest spine segment by 2D screen distance — every node is projected to pixels and the cursor's closest segment wins, so at a shared node segment *i* ends (t→1) exactly where *i+1* begins (t→0) and the hand-off is seamless instead of clamping to vertices the way a per-segment 3D closest-point does; **(2) place** the point on that segment via the 3D ray↔segment closest-point (`THREE.Ray.distanceSqToSegment`), because a screen-space parameter foreshortens under perspective (equal pixel spacing ≠ equal world spacing) and would quantize the marker toward the nearer endpoint — the world-space parameter keeps it exactly under the cursor and the arc-length fraction metrically honest. The fraction is read off a retained CPU copy of the local spine points (`userData.pickPoints`) plus a lazily-built cumulative arc-length table, so it is exact regardless of sampling density and regardless of the raycaster's reported hit. The per-object gate (how close the cursor must be) is `threshold_px + halfLineWidth` for a line; for a tube it is `threshold_px + beadHalfExtentPx`, where the bead's half cross-section (`max(width, height)/2`, plus any `anchor`/`height_offset`) is projected to pixels **per node** from that node's view-space depth — so a click anywhere on the bead *body*, not just its centre-line, registers, while the resolved point still sits on the spine. **For a tube, `pickPoints` is the full-resolution spine (1:1 with the per-spine-point arrays passed to `add_parametric_tube`, independent of LOD simplification), so `segment` is a direct index into the caller's per-point data dimensions** — the basis for looking up other dimensions (width, feed rate, curvature, …) at the picked point without shipping them to the browser. Picking is **opt-out per object**: `add_polyline` and `add_parametric_tube` take `pickable=True` by default; pass `pickable=False` to exclude that one object from hit-testing — it is then simply absent from the pick loop (still rendered, just never a pick target), so a busy scene can keep picking confined to the objects that matter. **Adding objects costs nothing when picking is never used**: a never-enabled picker never reads `pickPoints`, the loaders only stash references to arrays already held (the polyline's point buffer; a tube's full-resolution spine + the width/height arrays — no copy, no loop), and a tube's per-node bead half-extents are built lazily on the *first* pick rather than at load time. Picking is otherwise inert (zero per-hover raycast cost) until enabled. The marker lives in the scene like the pivot marker (not in `_objects`) so it can't be picked and survives `clear`. The trade-off of screen-space selection is no depth ordering between overlapping objects (screen-nearest wins) — picking already ignored mesh occlusion, so this only affects the rare overlap case. `disable_polyline_picking()` turns it off; callbacks run on the WebSocket receive thread and may re-enter the client (e.g. `add_sphere` from inside a pick callback). New demo `examples/22_polyline_picking.py` puts five distinctly-coloured objects in a grid — a 4-corner **square** (the clearest proof of continuous, snap-free motion; corners at 0.25 / 0.50 / 0.75 / 1.0), a **mixed-detail** line (sparse straight runs + dense coils + a ripple), a dense self-overlapping **spiral vase** (the ball-of-yarn toolpath from example 20), a parametric-tube **bead**, and a grey **circle** added with `pickable=False` to show the opt-out — the four pickable at once, with a callback that logs each pick (INFO summary + DEBUG raw payload) and drops a sphere coloured to match the picked item on the spine (browser → Python → browser round trip). Regression covered by `tests/test_browser.py::test_polyline_pick_roundtrip`, `::test_polyline_pick_disabled_by_default`, `::test_polyline_pick_between_nodes_no_snapping` (asserts a ~30%-along click resolves to an interior fraction, not a snapped vertex), `::test_parametric_tube_pick`, `::test_polyline_pick_pickable_false`, and `::test_parametric_tube_pickable_false` (each asserts a `pickable=False` object yields no pick yet stays in the scene).

- **Client-side picking API — drive picking and react to picks/hovers entirely in the browser, no Python round-trip.** A browser embedder can call `viewer.enablePolylinePicking({markerColor, thresholdPx})` / `viewer.disablePolylinePicking()` and subscribe with `viewer.onPolylinePick(cb)` (fires on each click) / `viewer.onPolylineHover(cb)` (fires on every hover move, receiving the payload or `null` when the cursor leaves a pickable object). Registering a hook auto-enables picking, and each `on*` call returns an unsubscribe function. The hook payload is a plain, framework-free object `{id, kind, fraction, segment, t, point:{x,y,z}, localPoint:{x,y,z}}` — `onPolylineHover` is the path for a live tooltip/readout rendered in the viewport, since it carries the full `segment`/`t` every frame without a server hop. When a WebSocket is connected, a click still both fires the JS hooks and sends the pick to Python, so the two consumers coexist; hooks are invoked inside a `try/catch` so one throwing callback can't break the others or the WebSocket send. Regression covered by `tests/test_browser.py::test_polyline_pick_js_hook` (registers JS pick + hover hooks with no Python enable, asserts both fire with `kind == "line"`).

### Viewer display and controls

- **Distance fog (`D`) now fits its near/far to the visible toolpath instead of the whole-scene bounding sphere, preserving dynamic range when the drawing is far away or thin in depth.** The 0.0.31 cue set `THREE.Fog` near/far from the scene bounding sphere and camera distance (`dist ± radius` — a *radial* measure) while fog is actually applied in view-Z; so whenever the visible lines occupied only a thin slice of that sphere (a tall spiral viewed end-on, or the whole path pushed far from the camera) every line collapsed into a narrow band of the smoothstep ramp and the drawing washed out to a near-uniform dim. `DepthCueController._updateFogRange()` now aggregates the per-polyline geometry bounding-box corners in **view-Z** (`-mvPosition.z`, matching both `material.fog` and the EDL shader's re-applied fog), anchoring `near` to the closest visible line and pushing `far` *past* the furthest by a `FOG_DEPTH_COVERAGE` factor (0.4) so the content maps into the **toe** of the smoothstep — the bulk of the lines stay near the light end (~70% of the depth renders under ~0.2 fog) and the darkening concentrates on the farthest stretch (furthest ≈0.35) rather than crushing the whole drawing to fog colour. The camera's world matrix is refreshed up-front because the fit runs before the frame's render (otherwise the range would lag camera rotation by a frame). Falls back to the previous scene-sphere proxy when no line geometry is visible. (Shipped folded into the picking commit above; documented here.)

## 0.0.31

### Viewer display and controls

- **Press `D` (distance fog) and `Shift+D` (eye-dome lighting) for depth perception on flat line drawings.** When a toolpath is too complex to extrude as a shaded bead the caller falls back to `add_polyline`, which loses all shading — a single line through a dense, self-overlapping path reads as a flat ball of yarn with no depth ordering. A new viewer-global `DepthCueController` (in-file, alongside `ShadingDebugController`) restores depth on otherwise-flat polylines via two composable cues. `D` toggles **distance fog** — classic CAD depth cueing, distant lines dim toward near-black via `THREE.Fog` whose per-frame near/far track the scene bounding sphere and camera distance (`LineMaterial.fog` is flipped on for fat polylines since it defaults off; `LineBasicMaterial` defaults on). `Shift+D` toggles **eye-dome lighting** — a screen-space EDL post-process (Potree / CloudCompare style) that darkens each fragment in proportion to how much farther it sits than its four screen-space neighbours in log-depth, sculpting line bundles into legible 3D while passing background fragments through untouched. The two **compose**: fog dims globally, EDL adds local crossing contrast. A bottom-centre toast names the active state for ~1.4 s. Both are also reachable from Python via `ViewerClient.set_depth_cue(fog=None, edl=None)` — each bool toggles its cue, `None` leaves it unchanged — so a script can open straight into fog + EDL without the user touching the keyboard. EDL lazily builds an `EffectComposer` (`RenderPass` → EDL `ShaderPass` → `OutputPass`); the shared `DepthTexture` is attached to `renderTarget2` **only** — because `RenderPass` always renders into the composer's read buffer (`renderTarget2`, stable since the three-pass pipeline makes an even number of swaps per frame) and attaching the same depth texture to `renderTarget1` as well would form a GL feedback loop when the EDL pass writes `renderTarget1` while sampling it. `OutputPass` re-applies tone mapping + sRGB (the scene renders linear into the half-float target, and the renderer forces `NoToneMapping` for off-screen targets), so the runtime-configurable tone-mapping (`E` panel) still applies under EDL. **Fog composes with EDL via the EDL fragment shader itself, not the scene render:** `scene.fog` does *not* reach line fragments through the composer's `RenderPass` (it dims them in the direct render but is lost once the scene routes through `EffectComposer`), which would otherwise wash fog out entirely under the overlay. The EDL pass therefore re-applies linear fog from the depth it already samples — `mix(edlShade(color), fogColor, smoothstep(fogNear, fogFar, viewZ))`, matching three.js's linear-fog math — with `fogMode`/`fogColor`/`fogNear`/`fogFar` uniforms driven each frame from the active `scene.fog`. The render loop routes through the composer only while EDL is active and otherwise renders directly; the fog-range and toast updates run from a per-frame `DepthCueController.update()`, and the composer is resized from `DepthCueController.onResize`. New demo `examples/20_line_depth_cues.py` draws a ripply spiral-vase toolpath as one rainbow (`turbo`-colormapped) native polyline (`fat=False`, see below) and opens straight into fog + EDL via `set_depth_cue(fog=True, edl=True)`.

- **`add_polyline(..., fat=False)` renders a native `THREE.Line` instead of a fat `Line2`, for million-point toolpaths.** The default fat path (`Line2` + `LineGeometry` + `LineMaterial`) makes every segment an *instanced quad* — at multi-million-point counts that is ~6 vertex-shader invocations per segment plus real fill area, and it becomes the frame-time bottleneck for the worst-case "ball of yarn" toolpaths that fall back to flat line drawing. `fat=False` builds a plain `THREE.BufferGeometry` (`position` + optional `color` attribute) rendered as a native GL line: **one vertex per point, one draw call, ~1px wide** — dramatically lighter (1M points stays interactive). The trade-off is that WebGL clamps native line width to 1px, so `line_width` is ignored; fog and EDL need no width, so both depth cues still apply. Per-vertex `colors` / colormaps work identically on both paths — native lines store a `color` `BufferAttribute` and the GPU interpolates it along each segment. `set_draw_range`, the `draw_ranges` animation channel, `update_polyline_colors`, and `query_scene` all handle native lines via a `totalPointCount` + `geometry.setDrawRange` mechanism (vs the fat path's `instanceCount`), checked ahead of the generic `isPolyline` branch since native lines carry both `userData` flags.

## 0.0.30

### Parametric tube

- **`strand_collapse` now rejects fold snaps whose target lands more than `max_snap_factor · max(W, H)` from a ring's mitered baseline (default factor 1.0).** The 0.0.29 cross-link guard caps the *spine-endpoint* separation (`‖spine[j] − spine[i]‖ < 0.5 · min(max(W,H))`) but the *snap target* — the seg-seg midpoint between offset strand polylines — is unbounded by that test. On densely-packed real-world prints (a downstream `tube_c34f9e39`: 6698 spine points, W ≈ 20 mm) two neighbouring toolpath passes can lay offset strands ≤ 0.3·W apart in 3D, so their spines pass the endpoint guard while the strand midpoint lands tens of bead-widths away. Phase 2's union-find + 2c cross-section neighbour expansion then propagates that bad apex across an entire cluster, yanking 16–26% of mesh vertices sideways with peaks at 138 mm — visible as long lateral spike triangles fanning between unrelated toolpath features. The new guard runs at two granularities inside `collapseTubeStrandFolds`: a **cluster fast-reject** rejects the whole cluster up-front if the apex sits further than `2 · max_snap_factor · max(W_rMid, H_rMid)` from the cluster's mid-spine vertex (cheap, single distance² per cluster, short-circuits the pathological cross-toolpath clusters before the per-ring loop); a **per-ring guard** then rejects individual ring snaps whose displacement from `positions[r,k]` (the mitered + height-anchored vertex, i.e. the *visually* baseline) exceeds `max_snap_factor · max(W_r, H_r)`, so partial folds where some rings near the apex would snap cleanly but range-edge rings would not are preserved. Measuring against the rendered position (not `spine[r]`) is what the user means by "ring moved one bead-width" on `anchor="top"` tall beads. Configurable per call via `strand_collapse={"max_snap_factor": N}`; `strand_collapse=True` keeps the 1.0 default. Threaded through the worker plumbing (`init`, `collapseOnly`, and the LOD-rebuild collapse pass) and through Python via `_serialize_strand_collapse` (which also rejects unknown keys, non-positive factors, and non-numeric values with `ValueError`). The bulb canary at `tests/test_parametric_tube.py::test_parametric_tube_strand_collapse_repro_renders_clean` is extended to assert at least one ring moved by > 0.1·minW so the guard does not over-reject genuine folds; a new synthetic regression at `::test_parametric_tube_strand_collapse_snap_distance_guarded` builds a U-shaped two-leg spine at 0.3·W separation and asserts `max(|pos − uncollapsed|) ≤ max(W, H)` under the default factor.
- **Press `S` to toggle `strand_collapse` on/off live for every parametric tube in the scene.** Tubes created with `strand_collapse=True` (or a dict) now keep both the pre-collapse mitered position buffer (`userData.uncollapsedPositions`) and the post-collapse buffer (`userData.collapsedPositions`) alive in main-thread memory; toggling is then an O(N) copy from the right buffer into the geometry's `position` attribute followed by `needsUpdate = true` and `computeBoundingSphere()` — no worker round-trip, no re-upload. The key is gated on the clipping panel being closed so the existing clip-S slab-mode shortcut still works. The flip targets the more-common current state and applies to every eligible tube globally — useful for comparing the algorithmic crease against the raw mitered offset on real-world toolpaths to judge whether the guard kept the right folds. Memory cost is ~480 KB per 40k-vert tube. Per-tube programmatic control via `ViewerClient.set_strand_collapse_enabled(id, enabled)` (no-ops silently on tubes without `strand_collapse` or whose `collapseOnly` worker pass has not yet completed). LOD-rebuild interaction: when distance-weighted RDP simplification re-runs the collapse pass on the reduced spine, both buffers are re-stashed and the current toggle state is re-applied so the rendered display stays consistent. Regression covered by `tests/test_parametric_tube.py::test_parametric_tube_set_strand_collapse_enabled_round_trips`.

## 0.0.29

### Fixes

- **`strand_collapse=True` no longer paints a flat triangulated "diamond" across multi-corner spans on real-world toolpaths.** The seg-seg distance² grid that drives fold-target detection (introduced in 0.0.25) finds strict local minima below `(0.04·max(W,H))²` and snaps rings `(i+1..j)` to the closest-pair midpoint — on a constant-width sharp inside corner that's exactly the V-crease it was built for. On a real-world print path the inside-bend strands at two *different* corners — e.g. the two ends of a small star-shaped infill stitch, or either side of a bead width-bulb feature — can coincidentally land within tol of each other in 3D and produce additional spurious local minima at spine-spans of 7–41 segments. Snapping every ring in that long range to a single midpoint zips a flat triangulated membrane across entire toolpath features instead of folding a single crease — the "polygon-closing" diamond reported on a downstream `tube_8f5bba97` bead. Two guards now run on every detected fold target before the snap fires. **Spine-endpoint separation cap** — reject if `‖spine[j] − spine[i]‖ > 0.5 · min(max(W_i,H_i), max(W_j,H_j))`. A genuine fold has the spine bending back near itself even when arc-length between i and j is large (a tight hairpin returns to its entry); a cross-link spans multiple corners and the spine ends up far from where it started. Scaling by the *narrower* endpoint's bead dim — not the global `maxDim` — pins the cap to the bead's nominal half-width on width-varying paths so the cross-link cannot slip through when one endpoint sits at a width peak. **Peak vertex-turn cap** — reject if the maximum per-vertex turn inside `(i+1..j)` is below 8°. Catches a separate class of false positives where the strand polyline self-intersects from width swelling alone (the offset frame rotates as the bead widens) with no actual sharp corner on the spine — snapping in that case yields a coincident-vertex cluster with no geometric meaning. Per-vertex turn is precomputed once per `collapseTubeStrandFolds` call into a `vertTurn` array so each fold-candidate test is a plain O(span) range scan. Both guards also run inside the LOD worker on every reduced-spine rebuild, so creases stay correct at every camera distance. Documented in `repro_min.py` at the repo root — a self-contained 100-spine-point bead sliced from the original 13165-point downstream dump that triggers the diamond when `strand_collapse=True` and renders cleanly with the guards in place. Behaviour on existing examples and on constant-width sharp corners (the regression case the original 0.0.25 pass was built for) is unchanged.
- **`strand_collapse=True` on wide beads at sharp inside corners no longer renders a "cube + spokes" cluster of distinct vertices at the V-crease apex.** The diamond/cross-link guards above protect against false-positive folds across multi-corner spans, but the per-fold-target snap still leaves the inside-bend cross-section vertices at slightly different 3D points per strand — strand k's seg-seg midpoint is computed from k's own offset polyline, and on wide beads (W/H ≈ 7+) the chamfered-hex cross-section's three inside-bend strands stack vertically by ≈ H/2 at the snap target. The result is a small cube of coincident-but-not-identical apex points connected to the surrounding mesh by a fan of "spoke" triangles — visible on a downstream `tube_8f5bba97` at the bulb feature where the spine completes a 90° turn over six spine vertices. The collapse pass now runs in four phases: **(1)** detection unchanged (per-strand seg-seg local minima with the cross-link and peak-turn caps from the prior bullet) but each surviving fold target is buffered, not snapped immediately; **(2)** union-find clustering across cross-strand fold targets whose `(i,j)` ranges overlap (same-strand local minima are *not* merged — they correspond to genuinely separate bends and would zip up the spine between two corners); **(2b)** range-adjacency merge across clusters whose ring ranges begin within 2 rings of each other — a continuous bend distributed over many spine points splits across multiple clusters because the seg-seg stencil produces separate local minima per sub-region of the bend, and a strand whose polyline self-intersects *twice* through the bend would otherwise orphan its second half into a single-strand cluster; **(2b')** range extension outward while the adjacent ring's per-vertex turn exceeds `MIN_FOLD_PEAK_TURN/2` (capped at 5 rings per side) — picks up trailing high-turn rings the seg-seg stencil missed because it pinned the local min to one part of a continuous bend, so the boundary fan triangle at `iLo`/`jHi` lands on a low-curvature ring instead of bridging the bend's sharpest curvature; **(2c)** cross-section neighbour expansion — for each surviving cluster, add cross-section neighbours of already-clustered strands whose un-mitered offset has a positive dot product with the `spine→apex` direction (the dot-product formulation is independent of bend magnitude, unlike a distance-based test, so it works equally on sharp 90° corners and gentler bends). Phase 3 snaps every clustered strand across the union ring range to the cluster's averaged apex; a 2-strand wedge guard rejects any cluster that survives the merge with only one strand left (a single-strand collapse always produces an overlapping wedge cross-section — leaving the strand at its natural mitered position is the lesser visual evil). Both the main-thread call and the LOD worker's reduced-spine rebuild use the four-phase pass, so creases stay correct at every camera distance.

## 0.0.28

### Fixes

- **Read-side messages arriving during a binary load are no longer silently dropped.** The eight handlers that look up `this._objects.get(id)` — `set_color`, `set_opacity`, `set_visibility`, `update_transform`, `set_draw_range`, `set_clip_time`, `update_polyline_colors`, `update_parametric_tube_colors` — used to silently no-op when their target was still loading because the four binary loaders (`add_model_binary`, `add_polyline_binary`, `add_mesh_binary`, `add_parametric_tube_binary`) spawn a fire-and-forget `(async () => {...})()` IIFE that does `fetch` + geometry build + `_objects.set(id, obj)`. The WebSocket dispatcher falls through the case's `break` immediately, so any subsequent message targeting the same id is processed *before* the IIFE registers the object. The result was undefined behaviour: cold HTTP roundtrips lost the race (silent drop), warm caches or pre-existing objects won it (applied). The race masqueraded as "GLB native materials" in cold-load paths because `set_color` traversal over a missing target is unobservable. Fix: per-id in-flight deferred tracking (`this._inflightLoads`). Each binary-loader case branch synchronously installs a `_makeDeferred()` keyed by id before spawning its IIFE; the IIFE resolves on successful registration and rejects on error, stale token (load superseded by a newer add with the same id), or mid-load `_deleteObject`. `_addObject` returns the registered object (instead of `void`) so `add_model_binary` can verify *its own* load did the registration before stamping `blobUrl` and resolving queued ops — under a delete-and-re-add race, reading `_objects.get(id)` after `await _addObject(...)` could otherwise return a newer same-id object that won the await race, and queued ops would replay onto a load they didn't target. The new `_withObject(id, opName, fn)` helper applies `fn` synchronously if the object is registered, defers onto the in-flight promise otherwise, or silently no-ops if neither (matches today's behaviour for genuinely missing ids). Handler exceptions are caught at this dispatch boundary in both paths and surface as a single `console.error` — an uncaught throw in the deferred path would otherwise become an unhandled promise rejection. On load failure / cancellation, queued ops drop with a single `console.warn` naming the op and id. The eight cases route through `_withObject` at the case-branch level only — the private helpers (`_setOpacity`, `_setVisibility`, `_setDrawRange`, `_updateTransform`, `_setClipTime`) keep their "obj exists or skip" semantics so animation appliers and `_batchUpdate` aren't impacted. Parallel binary fetches are preserved (no IIFE-level `await` in the dispatcher). Ordering between queued ops is FIFO via microtask scheduling — two `set_color` calls during a load apply in the order they arrived. `_deleteObject` rejects any in-flight load for the id so queued ops on a deleted target drop cleanly; binary loaders pass `preserveInflight: true` through `_addObject` → `_deleteObject` so their own pre-registration cleanup doesn't reject the deferred they just installed. Regression covered by `tests/test_browser.py::test_set_color_during_binary_load_is_honoured`, `::test_set_visibility_during_binary_load_is_honoured`, `::test_set_opacity_during_binary_load_is_honoured`, `::test_update_transform_during_binary_load_is_honoured`, `::test_set_draw_range_during_binary_load_is_honoured`, `::test_two_queued_set_colors_apply_in_order`, and `::test_delete_during_binary_load_drops_queued_ops`. `set_clip_time` shares the same `_withObject` dispatch path; it is not given a dedicated regression test because the in-tree fixtures don't include an animated GLB.

## 0.0.27

### Fixes

- **`set_scene_visibility` arriving during an async model load is no longer silently dropped.** `_setSceneVisibility` previously gated *both* the `obj.visible = visible` apply *and* the `_baselineVisibility.set(id, visible)` record on `_objects.has(id)` — so a visibility flip that landed while a GLB was still being fetched had no object to apply to and left no record. The loaded object then honoured only the original `add_object`'s `visible` field, staying at whatever its initial display state was until a page reload. Surfaced in a downstream app as a cell-switch bug: switching cells while on the Simulate step hid the larger fixtures (cabinets, consoles, big tables) until a reload, because their GLB fetches took longer than the visibility flip and the flip ran against an empty `_objects` map. Fix: `_setSceneVisibility` always records the desired baseline regardless of load state, and `_addObject` consults `_baselineVisibility` after the async load resolves and applies it *after* the message's `visible` field — so a `set_scene_visibility({id: true})` that arrived during the load now sticks once the GLB lands. `_deleteObject` prunes the entry for the deleted id so baselines don't accumulate for never-loaded or explicitly-deleted ids and don't shadow re-adds; the prune is safe relative to the async-load fix because `_addObject` reads the baseline into a local before its own internal `_deleteObject` call. Regression covered by `tests/test_browser.py::test_set_scene_visibility_before_add_is_honoured` and `::test_baseline_visibility_pruned_on_delete`.

## 0.0.26

### Viewer display and controls

- **`resetView()` and `frameAll()` skip objects with `.visible === false`.** Home / F-key framing previously expanded the bbox over every geometry-bearing object in the scene regardless of display state, so a hidden-but-still-large object (e.g. a build-cell stage hidden while the user inspects a small panel offset from the cell center) would dwarf the visible content and home would drop the camera way too far back. Framing now walks the scene tree manually, bails on invisible subtrees, and only expands the bbox over visible leaves — the same content the user is actually looking at. `updateSceneBounds()` (perspective near/far) and `_updateClipSliderRange()` (clipping-panel slider) intentionally still cover hidden objects too, since both need bounds that stay valid when something becomes visible again. Regression covered by `tests/test_browser.py::test_reset_view_skips_invisible_objects`.

### Polyline

- **`update_polyline_colors(id, colors)` swaps per-vertex colors on an existing polyline without rebuilding it.** Mirrors `update_parametric_tube_colors` for the polyline case — the typical use is keeping a diagnostic-coloured spine line in sync with the parametric tube's bead colours when the colour mode changes (layer → feed-rate → curvature → ...). Accepts the same `colors` shapes as `add_polyline(colors=...)`: a scalar `(N,)` array (mapped via `colormap` / `cmin` / `cmax`) or an `(N, 3)` RGB float array in 0..1; any other shape raises `ValueError` Python-side rather than shipping a misaligned uint8 blob. Internally fetches the new colours via the HTTP blob channel and calls `LineGeometry.setColors`, which rebuilds only the `instanceColorStart` / `instanceColorEnd` instanced attributes — positions, indices, and line distances are untouched. If the polyline was created without per-vertex colours (flat-colour `LineMaterial`), the update flips `material.vertexColors = true` *and resets the material's base colour to white*, so the new vertex colours aren't tinted/zeroed by the prior flat colour (e.g. a red base × green vertex would otherwise render black). Length is validated against the polyline's stored vertex count (`maxInstanceCount + 1`) before `setColors` runs; mismatches log a warning and bail rather than desync the new colour attributes from the existing positions. Regression covered by `tests/test_browser.py::test_update_polyline_colors_swaps_colors` (round-trip on a coloured polyline) and `::test_update_polyline_colors_flips_material_when_no_initial_colors` (uses a `0xFF0000` base to actually exercise the white-tint reset).

## 0.0.25

### Parametric tube

- **`strand_collapse=True` flag on `add_parametric_tube` removes self-intersecting strand folds at tight inside corners.** Miter framing fixes the *outside* of a sharp corner but not the inside: when local curvature κ exceeds 1/half-width, the inner offset surface self-intersects geometrically and the renderer paints overlapping triangles that no frame trick can repair. The fix runs a per-strand fold detector + snap pass — independently per cross-section vertex k (six per ring on the chamfered hex). For each strand it builds the un-mitered polyline `strand[i] = spine[i] + u·U[i] + v·V[i]`, walks every segment pair `(i, j)` with `j − i ∈ [4, 50]`, and computes the 3D segment-segment shortest-line distance². A *fold target* is a cell `(i, j)` that is a strict local minimum of that distance² grid (vs. its 8 in-window neighbours) AND below `(0.04 · max(W, H))²`. For each fold target, the rings `(i+1..j)` of strand k snap to the closest-pair midpoint of the actual *mitered* mesh segments — geometric truth lives in the un-mitered strand (where miter inflation can't synthesise spurious local minima), but the snap target lands inside the real mesh. Coincident strand vertices give zero-area triangles in the two columns adjacent to k; the GPU culls them in hardware, so no re-triangulation is needed and the index buffer / normals / colors stay intact. **Coverage preservation is structural:** on the inside of any bend only the inside-side strands fold (that's the whole point of the local-min test), and the outside tip strand defines the top-view silhouette — it's never moved, so the bead footprint never shrinks. Endpoints are clamped to `[1, nSpine-2]` so revolution caps stay anchored. The work runs on the LOD worker via a `'collapseOnly'` postMessage after `buildParametricTubeGeometry` returns — the main thread never blocks on the O(nCs · nSpine · WIN) scan, and tube creation is non-blocking even at 130k samples (≈ 1.3 s of background work). For tubes that engage LOD reduction, the same collapse runs again inline on every reduced-spine rebuild, so creases stay crisp at every camera distance. A spine-distance pre-filter (kMax) shaves another ~10–12% off realistic-density bench cases by skipping segment pairs whose endpoints are already too far apart in 3D to fold. Off by default — opt in per call: `v.add_parametric_tube("bead", spine, widths, heights, strand_collapse=True)`. Showcased in `examples/21_tube_corner_zfight.py` (three-tube oracle: baseline + sphere markers, client `strand_collapse=True`, Python-built reference mesh — middle and right should match at every collapsed corner). Microbenchmark with kMax + streaming variants in `bench/strand_collapse_bench.mjs`.

## 0.0.24

### Parametric tube

- **Miter-joined cross-section frames at interior spine points.** Previously the ring at each spine point was placed perpendicular to the central-difference tangent with uniform cross-section dimensions, which collapsed two failure modes onto wide beads around sharp corners: (a) a fan of triangles exploding off the outside of the corner as adjacent frames rotated through large angles between closely-spaced samples, and (b) an inside crease where the rings' inner edges penetrated each other. The frame derivation now matches what 2D stroke rendering does at a miter join — tangent is the unit bisector of the incoming/outgoing segment directions (not the central-difference average, which diverges for unequal-length neighboring segments), and the cross-section's width axis is scaled by `1 / cos(half_turn_angle)` so the outer surface stays at constant half-width from each adjacent segment's centerline. Past a miter limit of 4 (SVG default), corners fall back to scale = 1 — strictly no worse than the pre-miter build at near-hairpins where the bisector is anyway ill-defined. The miter scale is applied only to position writes; normals continue to use the orthonormal `U, V` frame, so shading of the miter patch is correctly the bisector of the two adjacent-segment surface normals without any extra work. Build overhead on a 1M-point tube is ~16% (48 ms → off the main thread via the LOD worker for any tube ≥ 25k points, so not a UI hit in practice). `add_parametric_tube(orientations=...)` overrides bypass miter entirely — explicit per-point quaternion frames are used as-is and miter scale is pinned to 1.
- **Twisted tube at 180° tangent reversals fixed.** Spines that hairpin back on themselves (retrace, zigzag infill) produced a self-intersecting figure-8 twist across the reversal. Constant-up frames derive `U = V × T`, so when `T` flips sign `U` flips too and adjacent rings indexed their cross-section vertices at opposite physical points. The frame-build now sweeps `localFrames` after the main loop and — where `U_i · U_{i-1} < -0.95` — negates `U` on that ring and rewrites its vertices. `V` is untouched (even in `T`), so no cascading changes; the sweep is sticky, so the whole return leg stays aligned with the forward leg. Mirrored in the LOD worker so reduced and full-resolution geometries agree at reversals. Threshold `-0.95` restricts the flip to true hairpins — gradual curves and non-reversal sharp corners stay untouched. Skipped when the caller supplies explicit `orientations`. Revolution caps and the animated end cap now read tangent from the precomputed central-difference array instead of deriving `T = U × V`, so caps on retraces no longer extrude backward into the tube body. `examples/20_toolpath_zigzag.py` covers the regression — a C-shape retrace and a six-pass zigzag infill.

### Fixes

- **Gizmo + Home button no longer overlap the animation toolbar after a viewport resize.** The cached `_animLiftCss` (used by the `ViewHelper` render shim, gizmo hit-test, and the Home button via `--tjsv-anim-lift`) was only written on animation load/unload. But the toolbar's height also depends on viewport width — the timeline-row wraps when controls don't fit — so resizing after load left the cache stale and the gizmo/Home button lifted by the old, smaller height, overlapping the toolbar and making gizmo clicks land in the wrong place. A `ResizeObserver` on `.tjsv-animation-controls` now pushes the current height into the cache and the CSS variable on every wrap/unwrap/show/hide, using the observer's own `borderBoxSize` to avoid a second synchronous layout read. Load/unload still prime synchronously so the first frame after a show already has the correct lift. Regression covered by `tests/test_browser.py::test_anim_lift_tracks_toolbar_reflow_on_resize`.

## 0.0.23

### Animation lifecycle

- **`load_animation` accepts `initial_time` to land the playhead at a chosen time on first load / restart.** Pass a number (seconds, clamped to `[0, duration]`) or the string `"end"` to seek to `duration`. The seek runs through the normal `_seekToTime` path after camera-tracking is installed, so the correct frame is painted on the first tick — no `t=0` flash. Combines cleanly with `autoplay=False` for "paused at completion", which is what callers need for simulated-toolpath previews where the user lands on the finished print and then scrubs backward. Ignored on a swap (a load while an animation is already loaded, without `restart=True`) — swaps continue to preserve the existing playhead. Invalid values (non-finite numbers, wrong types) raise `ValueError` client-side; the browser silently falls through to the default `t=0` on any unexpected wire value.
- **`load_animation(loop=True|False)` — documented host-side override of the animation's baked `loop` flag.** The plumbing already existed (the `loop` field on the WS message has always been forwarded to `_animationLoop`); it's now an explicit kwarg with a docstring instead of relying on undocumented `animation.loop` mutation at the call site. Omit (or pass `None`) to use `animation.loop`.

### Parametric tube LOD

- **Per-tube LOD configuration via `lod=` kwarg on `add_parametric_tube`** (and passthrough on `add_toolpath(**kwargs)`). Previously LOD was governed by two hardcoded globals — `epsilon = camera_distance / 2500` and a magic-number `n >= 25000` spine-length gate — with no way to override per tube. `lod=False` disables LOD entirely (use for inspection beads where every original spine point matters); `lod={"epsilon_divisor": N, "threshold": M}` tunes detail retention and the activation gate (`threshold=0` forces LOD on for short spines). Invalid shapes (`lod=True`, unknown keys, non-positive `epsilon_divisor`, negative `threshold`) raise `ValueError` client-side before the message is sent. Defaults are unchanged — omitting `lod` preserves the prior 2500/25000 behavior, so no existing caller needs updating. The wire format carries the per-tube config through to the worker, so ongoing 2 Hz LOD updates honor the override too (not just the initial synchronous reduction).

### Viewer display and controls

- **Corner gizmo: hover feedback, bigger hit targets, near-miss suppression.** Axis sprites enlarged 1.4× and a hover raycast lights the sprite under the cursor (scale + opacity) with `cursor: pointer`, so users see when a click will actually land. A capture-phase pointerdown handler suppresses the click-to-pivot behavior inside the 128×128 gizmo rect — previously, missing an axis sprite by a few pixels would silently relocate the orbit pivot instead of doing nothing. The gizmo's `handleClick` event shim is also adjusted so axis clicks land correctly when the animation toolbar lifts the gizmo above the bottom edge (a pre-existing bug surfaced by the larger hit targets).
- **Home button + canonical `resetView()`.** A new Home button sits in the empty middle of the gizmo ring (also bound to `F` / Home key) and re-frames the scene. `resetView()` now enforces a canonical orientation — world-Z up, isometric-ish `(+X, -Y, +Z)` direction from the scene-bbox center — and frames all objects, so it's predictable on scenes centered off-origin instead of just snapping the orbit controls back. Tab-reachable with `aria-label="Reset view"` and a `:focus-visible` outline; mouse focus stays outline-free. Lifts above the animation toolbar via a `--tjsv-anim-lift` CSS variable (cached to avoid per-pointermove `offsetHeight` reads).

### Fixes

- **`camera_lookat` tracking no longer no-ops.** The custom `ViewerControls` introduced in 0.0.20 deliberately never calls `camera.lookAt` inside `update()` to preserve its click-to-pivot guarantee — but stock `OrbitControls` used to do that re-orient implicitly, so the lookat branch in `_applyCameraTracking` had been silently relying on it. The orbit target was being moved to the tracked object each frame, but the camera was never re-oriented, so the view stayed pointed wherever it was before playback started. Now re-orients explicitly in the lookat branch, matching the precedent already in `CameraController`. `camera_follow` is unaffected — it translates camera and target by the same delta and preserves the view offset without needing a re-orient.

## 0.0.22

### Viewer display and controls

- **Default tone-mapping exposure lowered `1.5` → `1.0`.** Fixes highlight clipping / red-bleaching on saturated toolpath colors under the default ACES pipeline. **Visible behavior change**: scenes rendered before this version will look slightly darker after upgrading. Pass `ViewerClient(tone_mapping_exposure=1.5)` to restore the previous look.
- **Runtime lighting panel (`E` key or `☼ E` toolbar button).** Four live controls — tone-mapping mode (`none` / `linear` / `reinhard` / `cineon` / `aces` (default) / `agx` / `neutral`), tone-mapping exposure, environment intensity, ambient intensity. Values are applied live and persist across reloads in `localStorage` under the `tjsv.` namespace. A Reset button restores the page-load baseline (URL param > options > hard default, skipping localStorage) and clears the four persisted keys. Changing the tone-mapping mode flushes every material's shader (`material.needsUpdate = true`) because three.js bakes the tone-mapping constant into the compiled program — expect a one-frame recompile stutter on very large scenes.
- **`ViewerClient` accepts four lighting kwargs**: `tone_mapping`, `tone_mapping_exposure`, `environment_intensity`, `ambient_intensity`. When supplied, they're appended as snake-case query params on the viewer URL and act as authoritative initial values — they win over `localStorage` on reload. `tone_mapping` is validated case-insensitively against the seven modes and raises `ValueError` on anything else; the three float kwargs reject NaN/Inf so they never leak into the query string. Precedence for initial values: **URL param > `ThreeJSViewer` option > `localStorage` > hard default.**

### Parametric tube LOD

- **Attribute-aware RDP simplification.** Parametric-tube LOD previously measured perpendicular distance in 3D only, so attribute variation on a geometrically straight segment (a colormap gradient, a width bump on a flat line) was invisible to RDP and would collapse — `LOD_MAX_SKIP=100` was a blunt safety valve that inserted a midpoint every 100 collapsed points to hide the worst banding, without knowing how variable the attribute actually was. The worker now projects into an augmented space (xyz + weighted width, height, r, g, b) so a single camera-scaled epsilon bounds geometric *and* attribute error together: colormap gradients and width ramps survive simplification at the same sub-pixel threshold as geometric detail. Internal weights: width/height contribute 0.5 world units per unit of delta; a full per-channel color swing costs 5% of the tube's bounding radius (which now includes the max cross-section half-extent, so thick tubes with a compact spine don't under-weight color). `LOD_MAX_SKIP` is kept as a safety valve but should rarely fire. The sync fallback (used for the first render before the worker is ready) mirrors the worker's logic so the initial LOD matches subsequent worker-produced levels.
- **`update_parametric_tube_colors` invalidates the LOD chunk cache.** Chunk splits depend on color deltas under augmented-space RDP, so a color swap mid-animation now rebuilds affected chunks instead of reusing stale simplifications.

### Docs

- **Embedding contract documented.** The viewer issues a no-cors HTTP GET against `wsUrl` (scheme swapped to http/https, path+query preserved) before each WebSocket attempt to suppress the browser's unsilenceable "WebSocket failed" console warning. Embedders pointing at a non-`websockets` server need the host (or its proxy) to answer *something* on that GET (200/400/404/426 all count) or the probe never resolves and the WebSocket is never attempted. Previously only explained by a one-line code comment; now covered in `ThreeJSViewer` JSDoc, the probe-site comment, and a new "Embedding the Viewer" section in `DESIGN.md`.

### Internal

- Viewer JSDoc types tightened: typedefs for `ThreeJSViewerOptions`, `BinaryChannel`, `AnimationFrame`, `AnimationData`; binary-channel apply helpers and ring/color free functions fully annotated; `@type {any}` casts replaced with concrete types where practical. No runtime behavior change. Run `npx tsc --noEmit -p jsconfig.json` to type-check.

## 0.0.21

### Fixes

- **Camera-tracking no longer drifts across `load_animation` swaps.** The swap path (added in 0.0.20) preserved `_trackHasLastPos` across loads, causing the next tracking tick to compute a delta between the old trajectory's last position and the new trajectory's first-frame position — producing a small camera slide on every swap, which accumulated into visible framing drift when a caller swapped repeatedly (e.g. a downstream app nudging a spline-smoothness slider and rebuilding the tracked bead each time). The post-swap tick now snaps the orbit target and keeps the camera offset, as a fresh load does. Playhead, play state, track mode, target id, and interactive override are still preserved.

## 0.0.20

### Animation lifecycle

- **`load_animation` preserves playback state on subsequent loads.** The first call to `load_animation` (when no animation is loaded) still starts at t=0, with playback controlled by `autoplay` (default `True`; pass `autoplay=False` to load paused). But a *subsequent* call (one already loaded) now preserves the current playhead time (clamped to the new duration), play state, and camera-tracking — only the underlying frame data is swapped. This makes the "swap mid-playback" pattern (reconcilers, tab switches between related animations) flicker-free without any caller bookkeeping. Pass `load_animation(anim, restart=True)` to force the old "snap to t=0" behavior on a swap.
- **`load_animation(autoplay=False)`** — load the animation paused on first-load (or on a restart) instead of starting playback immediately. No effect on a swap without `restart`, where the prior play state is preserved.
- **`pause_animation()` / `resume_animation()`** — new Python API for pause/resume from a script. Previously pause/resume was browser-only (spacebar / play button).
- **Renamed `stop_animation()` / `clear_animation()` → `unload_animation(restore_visibility=True)`.** The old name implied "pause," but the method actually exits animation mode entirely (re-enables `matrixAutoUpdate`, resets draw ranges, optionally restores baseline visibility, hides controls). The rename makes the contract honest, and the two old methods collapse into one with a parameter (`restore_visibility=False` matches the old `clear_animation` semantic). **Breaking**: external callers of `stop_animation()` / `clear_animation()` must rename. No shim.

### Parametric tube improvements

- **Analytic normals** for tube body and caps — replaces computed-from-geometry normals, eliminates shading artifacts at the frontier ring during `draw_range` animation.
- **`anchor` parameter** — `"center"` (default) or `"top"` controls whether the bead is centered on the spine or extends downward from the top surface (useful when the spine is a nozzle-tip toolpath).
- **Smoother end caps** — `N_CAP_RINGS` 3 → 8 for a better top-down look on revolution caps.
- **Buffer-upload optimization** — `addUpdateRange()` on position/normal/color/index buffers instead of `needsUpdate = true`; ~1500× smaller per-frame GPU upload bandwidth.
- **LOD fixes** — preserve color resolution on straight segments via `LOD_MAX_SKIP`; color version tracking eliminates a race between color updates and worker geometry rebuilds; frontier-ring restore no longer overwrites a color swap mid-animation.

### Viewer display and controls

- **Replaced `OrbitControls` with a custom `ViewerControls`** — middle-click re-pivots without a camera jump (a long-standing `OrbitControls` annoyance). Press `R` to toggle turntable ⇄ free orbit mode.
- **Global wireframe cycle (`M` key)** — cycle scene display: normal → wireframe-only → combined (solid + black wireframe overlay) → normal. Removed the per-tube `wireframe_color` API in favor of this scene-wide toggle.
- **Shading debug cycle (`N` key)** — cycle off → normals-as-color → UV checker → vertex-normals helper. Independent of `M` — they compose. Vertex-normals helper size is camera-relative (~30 px regardless of zoom).
- **Stack-overflow fix in the `ViewHelper` `setViewport` shim** — a pre-existing bug re-wrapped the already-wrapped `setViewport` every frame, deepening the call chain by one level per frame until the stack blew. The shim now caches the true original once and restores inside `try/finally`.

### Internal

- Decompose `viewer.js` god-class into in-file controller classes (`ParametricTube`, `CameraController`, `ShadingDebugController`) plus shared ring/color helpers as free functions. Viewer now type-checked via JSDoc + `// @ts-check` (run `npx tsc --noEmit -p jsconfig.json`). No behavior change.

## 0.0.19

### New features

- **Animation interpolation** — animation playback now lerps/slerps between keyframes by default, so producers can sample at the signal's bandwidth (e.g. 10 Hz) and still get smooth 60 fps playback. Translations lerp, rotations slerp, float channels (`draw_ranges`, `opacity`, `clip_times`, scripted `camera_target`/`camera_position`) lerp element-wise, and the `colors` channel lerps hex values in 8-bit RGB space (works for direct hex and colormap-indexed `uint8`). Per-channel opt-out via `add_channel(interpolation="hold")` or the convenience setters (`set_transform_data`, `set_draw_range_data`, `set_clip_time_data`, `set_camera_target`, `set_camera_position`) for frame-accurate scientific/simulation replay where intermediate values would be meaningless. The `visibility` channel is boolean and always left-holds the floor keyframe regardless of the setting — a "linear bool" has no meaningful interpretation. JSON `Frame` objects don't carry per-field interpolation and always interpolate linearly; use a binary channel when you need hold behavior. See `examples/17_animation_interpolation.py` for a HOLD ⇄ LINEAR comparison on the same tumbling capsules.
- **Behavior change**: animations relying on exact frame-accurate playback (where each frame's transforms/colors/etc. were previously pinned to the nearest keyframe) must now pass `interpolation="hold"` explicitly to the relevant `add_channel` / `set_*_data` call. Examples 03/04/05 were downsampled to 10 Hz to demonstrate the smaller payloads.
- **`parametric_tube` primitive** — variable-cross-section extruded tube built on the client from per-spine-point parameter arrays (spine + widths + heights + optional colors). Chamfered hexagonal cross-section (6 vertices/ring). Supports `draw_range` with smooth frontier-ring morphing and the `draw_ranges` animation channel. Wire transfer is O(N) instead of O(N × nCs), ~6× smaller than a baked mesh. See `examples/18_parametric_tube.py`.
- **`update_parametric_tube_colors(id, colors)`** — replace a tube's per-ring color attribute without rebuilding geometry. Intended for interactive color-mode switching (layer → feed rate → curvature → …) in toolpath previews.
- **Automatic LOD for parametric tubes** — tubes with ≥25k spine points get distance-weighted RDP simplification running in a Web Worker. The full geometry build (tangents, frames, vertices, indices) also runs off the main thread, so the render loop is never blocked. Per-chunk results are cached and reused when the camera distance changes less than 50%. Handles 1M+ point toolpaths at 60 fps. See `examples/11_toolpath.py`.
- **`set_scene_visibility({id: bool, ...})`** — batch visibility updates that always persist to the animation baseline, so visibility set before `load_animation` is preserved across animation teardown.
- **`add_toolpath()` / `Toolpath` convenience wrapper** — builds a parametric tube from a `Toolpath` with optional `colorize()` (viridis/plasma/turbo/hex/RGB/per-point scalar). Zero-width segments collapse for natural taper transitions on travel moves.
- **Custom triangle meshes** — `add_mesh()` example with a procedural terrain heightmap, vertex colors, analytical normals, and draw_range row-by-row reveal. See `examples/19_custom_mesh.py`.

### Other

- Unknown WebSocket message types now log a warning instead of being silently ignored.
- Viewer source files excluded from the wheel (only the built `viewer.html` ships).

## 0.0.18

### New features

- **Grid API** — `show_grid(visible, size, divisions)` to toggle/resize the ground grid (hidden by default)
- **`add_mesh` transform** — `position`, `rotation`, `scale`, and `matrix` parameters for placing meshes directly
- **`query_scene` restructured** — returns `{"objects": {...}, "meta": {...}}` with per-object `drawRange` and viewer metadata (`animation.playing`, `grid.visible`, `pending_fetches`). **Breaking**: replaces flat dict.

### Bug fixes

- **Faster, quieter connect on FastAPI/non-HTTP WS routes** — fixes ~30s initial connection delay and 404 spam in the browser console when the viewer is served behind a FastAPI app or any route that doesn't answer plain HTTP GETs
- **`stop_animation()` fully resets mesh/polyline draw ranges** — previously a partial `draw_range` applied during playback could linger on screen after stopping
- **`clear()` wipes animation state** — previously a loaded animation could keep advancing (or reappear on replay) after `clear()`
- **No more ghost transforms after `clear_scene` / `load_animation` / reconnect** — in-flight binary fetches from a previous scene, animation, or connection used to land after the teardown and overwrite the current scene; they're now dropped
- **No more ghost updates after `delete_object` or ID reuse** — an animation channel could still apply its last-known transform/color to an object with a recycled ID; the channel now notices and re-resolves its targets
- **Pending-fetch counter no longer drifts negative after reconnect**

## 0.0.17

### New features

- **Camera tracking** — three modes for automatic camera control during animation playback:
  - `camera_follow="nozzle"` — orbit target pans with the object, user can rotate/zoom freely
  - `camera_lookat="nozzle"` — camera stays put but always points at the object
  - `set_camera_target()` / `set_camera_position()` — fully scripted per-frame camera via binary channels
- **Interactive tracking toggle** — `T` key cycles tracking modes; toolbar button shows current state
- **Shortcut labels in toolbar** — clip (✂ C) and track (⊚ T) buttons show their keyboard shortcut inline

### Bug fixes

- Fixed cubemap orientation for Z-up to Y-up conversion

## 0.0.16

### New features

- **`resize(width, height)`** — public method to force viewer resize (e.g. after container show/hide)
- **`frameAll()`** — resets orbit controls and positions camera to frame all scene objects
- **Dynamic near/far planes** — perspective camera near/far recomputed from scene bounding sphere, preventing geometry clipping on zoom-in
- **Version placeholder** — source uses `0.0.0-dev`, CI substitutes real version at build time

### Bug fixes

- Fixed `__version__` out of sync with package version (was stuck at 0.0.13)

## 0.0.15

Embeddable viewer: extract monolithic viewer.html into modular ES module.

### New features

- **Embeddable `ThreeJSViewer` class** — ES module in `viewer/viewer.js` that mounts into any container div with `new ThreeJSViewer(container, options)`. Supports `wsUrl`, `wsPort`, `htmlTemplate`, and `cubemapData` options.
- **`destroy()` method** — full cleanup of WebSocket, RAF, ResizeObserver, and event listeners
- **Scoped events** — keyboard shortcuts scoped to container (`tabindex`), resize via `ResizeObserver` instead of `window`
- **Build pipeline** — `viewer/build.py` regenerates the self-contained `viewer.html` from source files; CI verifies freshness
- **Source file separation** — CSS, HTML template, and cubemap images extracted into `viewer/` subfolder

### Bug fixes

- Multi-material meshes now correctly apply color changes (previously crashed on array materials)
- `destroy()` prevents reconnect attempts after teardown

## 0.0.14

Embedded cubemap environment and Three.js upgrade.

- **Embedded cubemap** — replaces external CDN dependency (polyhaven) with a 64x64 JPEG cubemap (~12KB) embedded as base64 data URIs for offline-capable PBR reflections
- **Three.js 0.170.0 → 0.183.2** upgrade
- **ACES filmic tone mapping** — replaces default tone mapping for better HDR rendering
- **Simplified lighting** — ambient + environment only (removed directional lights)
- **sRGB color space** on cubemap for correct PMREM filtering
- **Error handling** on cubemap face loading to prevent resource leaks

## 0.0.13

Auto-open the viewer in the default browser when no existing tab connects.

### New features

- **Auto-open browser** — `connect()` now waits 2.5 seconds for an existing browser tab to reconnect; if none does, it automatically opens the viewer in the default browser via `webbrowser.open()`. Controlled by the new `open_browser` parameter on `ViewerClient` constructor (default `True`). Set `open_browser=False` to disable (e.g. headless CI, remote servers). Also available via the `viewer()` convenience function. Gracefully falls back to printing the full viewer URL if the browser cannot be opened.

## 0.0.12

Interactive clipping plane with slab mode, orthographic camera, and slice view for inspecting toolpath layers.

### New features

- **Clipping plane panel** — press C to toggle an interactive cross-section plane with axis selection, position slider, and rotation gizmo
- **Slab mode** — dual-plane clipping shows a thin slice of geometry; toggle with S key or panel button
- **Orthographic camera** — O key toggles between perspective and orthographic projection
- **Slice view (V key)** — snaps the ortho camera to look along the clipping plane normal, ideal for layer-by-layer toolpath inspection
- **Normal XYZ inputs** — type an exact clipping plane normal in the panel; axis buttons, gizmo, and programmatic changes stay in sync
- **Auto-fit slider range** — position and thickness sliders derive their min/max from the scene bounding box projected onto the clip normal
- **Arrow key priority** — when clipping is active, arrow keys always control the clip plane, even with an animation loaded
- **`set_clipping_plane(normal, distance, show_helper)`** — programmatic single clipping plane
- **`set_clipping_slab(normal, center, thickness, show_helper)`** — programmatic dual-plane slab
- **`disable_clipping_plane()`** — remove clipping
- **`set_clipping_defaults(normal, distance)`** — pre-configure the default clip axis/position for when the user first opens the panel (C key); useful for toolpath workflows where the slice plane is known

### Keyboard shortcuts (clipping)

| Key | Action |
|-----|--------|
| C | Toggle clipping on/off |
| S | Toggle single/slab mode |
| V | Snap ortho view along clip normal |
| H | Toggle helper + panel visibility |
| O | Toggle ortho/perspective |
| ←→ | Nudge position |
| ↑↓ | Nudge thickness (slab mode) |

### New example

- `16_clipping_plane.py` — nested spheres + tilted toolpath with clipping along the slice plane normal, programmatic single/slab modes

## 0.0.11

Adds binary channel support for `clip_times`, enabling efficient transfer of embedded GLTF animation times alongside other binary channels.

### New features

- **`clip_times` binary channel** — `clip_times` can now be sent as a binary channel via `set_clip_time_data()` or `add_channel("clip_times", ...)`, avoiding per-frame JSON metadata for animations with many frames
- **`Animation.set_clip_time_data()`** — convenience method for creating a `clip_times` binary channel, matching `set_draw_range_data()` and `set_transform_data()`

## 0.0.10

Adds opacity support to `add_mesh()` and a `plane_normal` parameter to `Toolpath.to_mesh()` for non-horizontal layer planes.

### New features

- **`opacity` parameter on `add_mesh()`** — set initial material opacity (0.0–1.0) at mesh creation time, consistent with `add_primitive()` and `set_opacity()`
- **`plane_normal` parameter on `Toolpath.to_mesh()`** — the "up" direction for the bead cross-section. Defaults to `[0, 0, 1]` (world Z-up). Pass a transformed normal when slicing on a tilted plane so bead height is perpendicular to the layer surface rather than world-vertical.

## 0.0.9

Reverts the 0.0.8 Z-up primitive orientation change and makes GLB/GLTF Y-up correction opt-in.

### Breaking changes

- **Cylinder, cone, capsule are Y-aligned again** — the 0.0.8 change that baked `rotateX(90°)` into these geometries has been reverted. They now use the Three.js default (Y-axis aligned). Any code that added a rotation to compensate for the 0.0.8 Z-up change must remove that compensation. Code that relied on the old Y-up convention (pre-0.0.8) needs no changes.
- **GLB/GLTF Y-up correction is now opt-in** — `add_model()` and `add_model_binary()` no longer auto-apply `Rx(+90°)` to GLB/GLTF models. Pass `y_up=True` to enable correction for standard Blender/Sketchfab exports. Z-up CAD exports load correctly without this flag.

### New features

- **`y_up=True` on `add_model()` / `add_model_binary()`** — opt-in Y-up→Z-up correction for GLB/GLTF models that follow the glTF spec (Blender, Sketchfab). Default is `False`.

## 0.0.8

Refactors toolpath coloring and geometry into the `Toolpath` class, adds `wait_for_assets()` for clean script exit, auto-starts animation playback, and fixes Z-up orientation for all built-in primitives and GLTF models.

### Breaking changes

- **`add_bead()` removed** — use `v.add_mesh("id", **tp.to_mesh())` instead (build the mesh via `Toolpath.to_mesh()`)
- **Cylinder, cone, capsule are now Z-aligned** — previously these primitives used Three.js defaults (Y-up), so they appeared on their sides in the Z-up viewer. They are now upright. Any code that manually rotated these primitives to compensate must remove that rotation.
- **GLTF/GLB models are now auto-corrected to Z-up** — a `+90° X` rotation is baked in on load. Any code that manually applied a rotation matrix to a GLTF model to make it upright (e.g. a custom `matrix=` on `add_model_binary`) must remove that correction.
- **`wait_for_assets()` now raises `TimeoutError`** on timeout instead of silently disconnecting.
- **Animation auto-starts on `load_animation()`** — previously the animation started paused; it now begins playing immediately. Call `v.stop_animation()` before `v.load_animation()` if you want it to start paused.

### New features

- **`Toolpath.colorize()`** — colors stored on the toolpath directly; accepts a colormap name (`"viridis"`), hex int, RGB tuple, per-point scalar array (mapped through a colormap), or `(N,3)` RGB array; `travel_color` parameter grays out zero-width travel moves
- **`Toolpath.to_mesh()`** — builds bead mesh geometry (`positions`, `indices`, `normals`, `colors`) as a dict, usable with `v.add_mesh("id", **tp.to_mesh())`; supersedes `add_bead()` which has been removed from `ViewerClient`
- **`Toolpath.colors` property** — get/set vertex colors on a toolpath directly
- **`wait_for_assets()`** — blocks until the browser signals all HTTP binary assets have loaded, then disconnects; lets scripts exit cleanly instead of `while True: pass`
- **Auto-start animation** — `load_animation()` now starts playback immediately in the browser without a separate play call

### Bug fixes

- `from_gcode`: zero-length connectors within an extrusion segment no longer get `w=0` (were incorrectly treated as travel)
- `from_gcode` / `from_points`: raise `ValueError` with a clear message for bad input shape or fewer than 2 points
- `merge_animation_points`: fixed right-anchored interpolation at duplicate timestamps
- `Toolpath.merge()`: color interpolation now deduplicates timestamps before `np.interp`, matching geometry behavior at extrusion→travel transitions
- `_apply_colormap`: `frac==1.0` now maps exactly to the last colormap entry (was slightly short due to float clipping)
- `Toolpath.colors` setter: validates array shape `(N, 3)` matching `len(self)`, raises `ValueError` on mismatch
- `wait_for_assets()`: fixed race where early fetches could fire `assets_loaded` before later asset messages arrived; Python now sends an explicit `mark_assets_complete` message that the browser uses to gate its reply
- `wait_for_assets(disconnect=False)`: new parameter keeps the server alive after assets load, allowing subsequent streaming updates (`batch_update`) — fixes crash in example 07
- Cylinder, cone, and capsule geometry now baked with `rotateX(90°)` so they stand upright in the Z-up viewer without manual rotation workarounds
- GLTF/GLB models wrapped in a `+90° X` correction group on load, converting Y-up (glTF standard) to Z-up; set_matrix/animation targets the outer wrapper and the correction is permanent
- `14_grouping.py` robot arm: fixed joints to bend around Y-axis and arm segments to extend upward in Z

### New example

- `15_toolpath_interrupted.py` — G-code-derived pill/racetrack path with travel moves, per-point width array (`0` = travel), `merge_animation_points` for segment-aligned `draw_range` animation, and plasma colormap

### Updated examples

- `11_toolpath.py` — uses `tp.colorize("viridis")` + `v.add_mesh("path_tube", **tp.to_mesh())`; point count halved for faster loading
- All animation examples now call `v.wait_for_assets()` instead of blocking indefinitely
- `04_flying_teapots.py` — replaced with a teapot carousel: synchronized ring orbiting a golden sphere, ring breathes and tilts over time
- `07_stress_test.py` — calls `wait_for_assets(disconnect=False)` before streaming loop so assets finish loading before animation starts

### Other

- `run_examples.sh` — shell script that runs all examples sequentially

## 0.0.7

Adds object grouping (parent-child hierarchies) and version negotiation between Python client and browser viewer.

### New features

- **Object grouping** — `add_group(id, parent=...)` creates empty transform nodes; all `add_*` methods accept an optional `parent` parameter. Children inherit parent transforms automatically via Three.js scene graph. Deleting a group removes all children.
- **Version handshake** — viewer and Python client exchange versions on connect. Mismatches print a warning on both sides, catching stale browser cache issues immediately.

### New example

- `14_grouping.py` — animated robot arm with nested groups (base → shoulder → elbow → wrist), demonstrating how only joint transforms need animation while visual meshes follow automatically

### Updated examples

- `01_primitives.py` — pillars grouped under a common parent
- `03_animation_basics.py` — moon parented to earth_system group, uses local orbit offset instead of recomputing world position
- `04_flying_teapots.py` — reference pillars grouped

## 0.0.6

Enables environment map reflections on primitives and meshes, rebalances scene lighting.

### Changes

- **Environment reflections on primitives and meshes** — built-in shapes and `add_mesh()` objects now pick up the same cubemap reflections as GLB models; previously only GLB materials reflected the environment
- **Rebalanced environment intensity** — scene environment intensity halved to compensate for the new reflections on all objects
- Examples updated to use `roughness`/`metalness` material properties
- Fixed incorrect API references in README (`set_position` → `set_matrix`, `set_transforms` → `batch_update`)

## 0.0.5

Adds PBR material control (`roughness`/`metalness`) to primitive methods, matching the existing `add_mesh()` API.

### Changes

- **`roughness` and `metalness` on primitives** — `add_box()`, `add_sphere()`, `add_cylinder()`, `add_capsule()` accept optional `roughness` and `metalness` parameters (0.0–1.0); defaults unchanged when not specified
- Fixed `__version__` out of sync with package version (was stuck at 0.0.1)

### New example

- `13_material_properties.py` — 5×5 sphere grid varying roughness (columns) and metalness (rows), plus a metallic box and a rough cylinder

## 0.0.4

Adds transparency/opacity support across the entire API — primitives, runtime changes, batch updates, and binary animation channels. Also fixes a race condition with transforms on async-loaded models.

### New features

- **`opacity` parameter on primitives** — `add_box()`, `add_sphere()`, `add_cylinder()`, `add_capsule()` accept `opacity=0.0–1.0`
- **`set_opacity(id, opacity)`** — one-shot opacity change for any object
- **`set_color()` extended** — optional `opacity` argument: `set_color(id, color, opacity=0.5)`
- **Opacity in `batch_update()`** — include `"opacity": 0.5` in transform dicts for high-frequency updates
- **Binary `opacity` animation channel** — smooth opacity pulsing via `animation.add_channel("opacity", ...)`
- **Transform on `add_model_binary()`** — `position`, `rotation`, `scale`, and `matrix` parameters applied after async model load completes (fixes race condition)

- **Correct transparency rendering across all object types** — opacity now plays well with depth sorting on primitives, meshes, and GLB models (including GLBs with multi-material arrays, which previously crashed on material updates). Default `opacity=1.0` — no impact on existing code that doesn't use transparency.

### New example

- `12_transparency.py` — GLB helmet + primitives with pulsing opacity animation channel

## 0.0.3

Refactors animation to use generic binary channels, replacing the hardcoded transform/draw_range system with an extensible channel-based architecture. Any per-object-per-frame data can now be sent as a typed binary channel.

### Changes

- **Generic binary animation channels** — `animation.add_channel(name, object_ids, data, dtype, stride)` can carry any per-object-per-frame data as a typed binary channel. `set_transform_data()` / `set_draw_range_data()` are kept as convenience wrappers.
- **New channel types** — `colors` (uint32), `visibility` (uint8), and `opacity` (float32) channels join the existing `transforms` and `draw_ranges`
- **Clearer errors on bad channel data** — `add_channel()` raises on an unsupported dtype (allowed: float32, uint32, uint8) instead of letting it reach the browser; the viewer logs and skips unknown dtypes instead of crashing playback

### Updated examples

- Existing examples updated to use the new `add_channel()` API where appropriate

## 0.0.2

Adds GLB model support with PBR materials, a bead extrusion primitive for toolpath visualization, and binary animation channels for handling large animations efficiently. Binary data now transfers over a dedicated HTTP sidecar for better performance.

### New features

- **GLB/GLTF models with PBR** — load models with physically-based materials and play back embedded animations via `clip_times`
- **Bead extrusion** — `add_bead()` creates toolpath meshes with a bevelled rectangle cross-section, vectorized with numpy, and per-layer vertex colors
- **Pre-built meshes** — `add_mesh()` for custom triangle meshes with optional vertex colors and normals
- **Draw range** — `set_draw_range(id, 0.0–1.0)` controls the visible fraction of polylines and meshes, with a matching `draw_ranges` animation channel
- **Binary animation channels** — `set_frame_times()`, `set_transform_data()`, and `set_draw_range_data()` replace Python loops with numpy arrays for animations with 100k+ frames
- **HTTP binary transfer** — large data (models, polylines, animations) is served via an HTTP sidecar on port 5667 instead of over WebSocket

### Improvements

- Lighting overhaul for GLB/PBR materials
- Improved animation playback UI controls
- Animation now correctly applies to async-loaded models
- `disconnect()` properly shuts down the HTTP sidecar

### New examples

- `08_glb_models.py` — DamagedHelmet and Avocado with PBR materials
- `09_animated_glb.py` — embedded GLTF morph animation with orbiting model
- `10_animation_stress_test.py` — 520 objects, 2499 frames, vectorized numpy
- `11_toolpath.py` — spiral vase with bead mesh, draw_range animation, and binary channels (800k points)

## 0.0.1

Initial release of threejs-viewer — a lightweight Three.js viewer controlled from Python via WebSocket.

### Features

- **Python WebSocket server** — browser connects to Python on port 5666, survives script restarts with auto-reconnect
- **Primitives** — `add_box()`, `add_sphere()`, `add_cylinder()`, `add_capsule()`, `add_cone()`, `add_torus()`, `add_plane()` with color and transform
- **Polylines** — gradient-colored lines with built-in colormaps (viridis, plasma, turbo)
- **3D models** — load GLTF/GLB, STL, OBJ, FBX, DAE, PLY, 3DS from URL
- **Real-time streaming** — `batch_update()` and `set_matrix()` for 60fps transform updates
- **Looping animation** — `Animation` / `Frame` classes with interactive playback, timeline scrubbing, speed control, and frame stepping
- **Scene control** — `set_color()`, `set_visible()`, `delete()`, `clear()`

### Examples

- `01_primitives.py` — basic shapes with colors and positions
- `02_polylines.py` — gradient lines with different colormaps
- `03_animation_basics.py` — solar system with looping animation
- `04_flying_teapots.py` — Utah teapots with model loading + animation
- `05_lissajous_curves.py` — mathematical curves with tracer animation
- `06_realtime_streaming.py` — real-time bouncing spheres
- `07_stress_test.py` — torus knot tube with hundreds of followers
