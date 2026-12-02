"""Integration tests using Playwright — verify browser-side behavior end-to-end."""

import base64
import json
import math
import struct
import time
import urllib.parse

import numpy as np
import pytest

from conftest import frames, settle
from threejs_viewer import Animation, Frame, ViewerClient
from threejs_viewer.client import _url_host


@pytest.mark.browser
def test_viewer_connects(viewer_client, viewer_page):
    """Viewer opens and WebSocket connects."""
    assert viewer_client._ws is not None


@pytest.mark.browser
def test_add_box_appears_in_scene(viewer_client, viewer_page):
    """Adding a box from Python creates it in the browser scene graph."""
    viewer_client.add_box("mybox")
    settle(viewer_client)
    result = viewer_client.query_scene()
    assert "mybox" in result["objects"]
    assert result["objects"]["mybox"]["type"] == "Mesh"


@pytest.mark.browser
def test_add_grid_appears_and_is_excluded_from_bounds(viewer_client, viewer_page):
    """add_grid creates a tracked mesh that never inflates scene bounds."""
    viewer_client.add_box("ref")
    viewer_client.add_grid("floor", cell_size=10.0, extent=10000.0)
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["floor"]["type"] == "Mesh"
    spheres = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v._camController.updateSceneBounds();"
        " return { content: v._sceneSphere.radius,"
        "          nearFar: v._nearFarSphere.radius }; }"
    )
    # 10000-unit grid plane must not count toward framing bounds...
    assert spheres["content"] < 100
    # ...but the near/far fit must still reach it (no far-plane clip).
    assert spheres["nearFar"] > 4000
    # F/Home framing uses _collectFrameableBounds (an AABB, distinct from
    # the sphere above) — the grid must be excluded there too, or framing
    # over-zooms to fit the whole floor plane.
    frame_extent = viewer_page.evaluate(
        "() => { const b = window.threejsViewer._collectFrameableBounds();"
        " const s = new window.tjsv.THREE.Vector3(); b.getSize(s);"
        " return Math.max(s.x, s.y, s.z); }"
    )
    assert frame_extent < 100
    viewer_client.delete("floor")
    settle(viewer_client)
    assert "floor" not in viewer_client.query_scene()["objects"]


@pytest.mark.browser
def test_set_background_and_grid_color(viewer_client, viewer_page):
    """set_background recolours both render paths and the menu rail (unless
    the embedder set --tjsv-menu-bg itself); set_grid_color outlives a re-add."""
    # The container's own --tjsv-background, unset until the first set_background.
    menu_bg = (
        "() => window.threejsViewer.el.style.getPropertyValue('--tjsv-background')"
    )
    rail_bg = (
        "() => getComputedStyle(document.querySelector("
        "'.tjsv-rail-panel > .tjsv-menu')).backgroundColor"
    )
    assert viewer_page.evaluate(menu_bg) == ""
    viewer_client.add_grid("floor", color=0x555555)
    viewer_client.set_background("#1c2128")
    viewer_client.set_grid_color(0x3B434E)
    settle(viewer_client)
    read = (
        "() => { const v = window.threejsViewer;"
        " return { bg: v._scene.background.getHex(),"
        "          css: v._renderer.domElement.style.backgroundColor,"
        "          grid: v._objects.get('floor').material.uniforms.uColor.value.getHex() }; }"
    )
    state = viewer_page.evaluate(read)
    assert state["bg"] == 0x1C2128
    assert state["css"] == "rgb(28, 33, 40)"
    assert state["grid"] == 0x3B434E
    assert viewer_page.evaluate(menu_bg) == "#1c2128"
    assert viewer_page.evaluate(rail_bg) == "rgb(28, 33, 40)"
    # A producer re-pushing its grid with its own colour keeps the override.
    viewer_client.add_grid("floor", color=0x555555)
    settle(viewer_client)
    assert viewer_page.evaluate(read)["grid"] == 0x3B434E
    viewer_client.set_background(None)
    viewer_client.set_grid_color(None)
    viewer_client.add_grid("floor", color=0x555555)
    settle(viewer_client)
    state = viewer_page.evaluate(read)
    assert state["bg"] == 0x222222
    assert state["grid"] == 0x555555
    assert viewer_page.evaluate(menu_bg) == "#222222"
    assert viewer_page.evaluate(rail_bg) == "rgb(34, 34, 34)"
    # An embedder-set menu colour is not clobbered by a later set_background.
    viewer_page.evaluate(
        "() => window.threejsViewer.el.style.setProperty('--tjsv-menu-bg', '#2a3038')"
    )
    viewer_client.set_background("#1c2128")
    settle(viewer_client)
    assert viewer_page.evaluate(rail_bg) == "rgb(42, 48, 56)"


@pytest.mark.browser
def test_grouping(viewer_client, viewer_page):
    """Parent-child hierarchy works end-to-end."""
    viewer_client.add_group("arm")
    viewer_client.add_box("joint", parent="arm")
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["arm"]["type"] == "Group"
    assert "joint" in objects["arm"]["children"]
    assert objects["joint"]["parent"] == "arm"


def _world_position(page, obj_id):
    """World position of a tracked object by id, or None."""
    return page.evaluate(
        "(id) => {"
        " const o = window.threejsViewer._objects.get(id);"
        " if (!o) return null;"
        " o.updateWorldMatrix(true, false);"
        " const e = o.matrixWorld.elements;"
        " return [e[12], e[13], e[14]]; }",
        obj_id,
    )


@pytest.mark.browser
def test_deferred_reparent_child_before_parent(viewer_client, viewer_page):
    """A child added with parent="P" BEFORE P exists renders at the scene root,
    then re-parents under P when P arrives (issue #138)."""
    viewer_client.add_box("orphan", parent="P", position=[1.0, 0.0, 0.0])
    settle(viewer_client)
    # Renders immediately at the scene root (not dropped).
    objects = viewer_client.query_scene()["objects"]
    assert "orphan" in objects
    assert objects["orphan"]["parent"] is None
    assert _world_position(viewer_page, "orphan") == pytest.approx([1.0, 0.0, 0.0])
    # Parent arrives late with its own transform.
    viewer_client.add_group("P", position=[5.0, 0.0, 0.0])
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["orphan"]["parent"] == "P"
    assert "orphan" in objects["P"]["children"]
    # Local transform was authored parent-local, so world = parent + local.
    assert _world_position(viewer_page, "orphan") == pytest.approx([6.0, 0.0, 0.0])


@pytest.mark.browser
def test_deferred_reparent_follows_parent_transforms(viewer_client, viewer_page):
    """After a deferred re-parent, transform updates to the parent move the child."""
    viewer_client.add_box("child", parent="P", position=[1.0, 0.0, 0.0])
    settle(viewer_client)
    viewer_client.add_group("P", position=[5.0, 0.0, 0.0])
    settle(viewer_client)
    viewer_client.batch_update({"P": {"position": [0.0, 10.0, 0.0]}})
    settle(viewer_client)
    assert _world_position(viewer_page, "child") == pytest.approx([1.0, 10.0, 0.0])


@pytest.mark.browser
def test_deferred_reparent_pruned_on_child_delete(viewer_client, viewer_page):
    """Deleting a waiting child before its parent arrives prunes the pending
    entry, so a later add of the parent doesn't touch anything — and an
    unrelated object reusing the child's id is not mis-parented."""
    viewer_client.add_box("ephemeral", parent="P", position=[1.0, 0.0, 0.0])
    settle(viewer_client)
    viewer_client.delete("ephemeral")
    settle(viewer_client)
    # Reuse the id with NO parent — must stay at the scene root.
    viewer_client.add_box("ephemeral", position=[2.0, 0.0, 0.0])
    settle(viewer_client)
    viewer_client.add_group("P", position=[5.0, 0.0, 0.0])
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["ephemeral"]["parent"] is None
    assert "ephemeral" not in objects["P"]["children"]
    assert _world_position(viewer_page, "ephemeral") == pytest.approx([2.0, 0.0, 0.0])


@pytest.mark.browser
def test_delete_object(viewer_client, viewer_page):
    """Deleting an object removes it from the scene."""
    viewer_client.add_sphere("s1")
    settle(viewer_client)
    viewer_client.delete("s1")
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert "s1" not in objects


@pytest.mark.browser
def test_visibility(viewer_client, viewer_page):
    """set_visible toggles object visibility."""
    viewer_client.add_box("v1")
    settle(viewer_client)
    viewer_client.set_visible("v1", False)
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["v1"]["visible"] is False


@pytest.mark.browser
def test_set_scene_visibility_before_add_is_honoured(viewer_client, viewer_page):
    """set_scene_visibility for an id that doesn't exist yet must apply once the
    object loads. Regression test for the race where a visibility flip arriving
    during a slow GLB fetch was silently dropped, leaving the loaded object
    permanently at its initial `visible` state (PR #47)."""
    viewer_client.set_scene_visibility({"m1": False})
    settle(viewer_client)
    viewer_client.add_box("m1")
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert "m1" in objects
    assert objects["m1"]["visible"] is False


@pytest.mark.browser
def test_baseline_visibility_pruned_on_delete(viewer_client, viewer_page):
    """Deleting an object prunes its baseline so a later re-add isn't shadowed
    by stale visibility from a prior set_scene_visibility."""
    viewer_client.add_box("m1")
    viewer_client.set_scene_visibility({"m1": False})
    settle(viewer_client)
    viewer_client.delete("m1")
    settle(viewer_client)
    viewer_client.add_box("m1")
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert objects["m1"]["visible"] is True


def _highlight_state(page, obj_id):
    """Outline-child count + material identity snapshot for an object's meshes."""
    return page.evaluate(
        "(id) => {"
        " const o = window.threejsViewer._objects.get(id);"
        " if (!o) return null;"
        " const out = { outlines: 0, outlineColors: [], outlineSegs: [],"
        "               outlineThresholds: [], outlineStyles: [],"
        "               outlineSharesGeometry: [], meshes: [] };"
        " o.traverse((child) => {"
        "  if (child.userData.__highlightOutline) {"
        "   out.outlines++;"
        "   out.outlineColors.push(child.material.color.getHex());"
        "   out.outlineSegs.push(child.geometry.attributes.position.count / 2);"
        "   out.outlineThresholds.push(child.userData.__highlightThreshold);"
        "   out.outlineStyles.push(child.userData.__highlightStyle);"
        "   out.outlineSharesGeometry.push("
        "     child.geometry === child.parent.geometry);"
        "   return;"
        "  }"
        "  if (!child.isMesh) return;"
        "  const m = Array.isArray(child.material) ? child.material[0] : child.material;"
        "  out.meshes.push({"
        "   uuid: m.uuid, color: m.color ? m.color.getHex() : null,"
        "   opacity: m.opacity, transparent: m.transparent,"
        "   hasEdgeRef: child.userData.__highlightEdge !== undefined,"
        "  });"
        " });"
        " return out;"
        "}",
        obj_id,
    )


def _wait_highlight_state(page, obj_id, predicate):
    """Poll _highlight_state until predicate(state) holds (fixed sleeps flake
    under machine load — messages apply asynchronously); returns last state."""
    state = None
    for _ in range(80):
        state = _highlight_state(page, obj_id)
        if state and predicate(state):
            break
        time.sleep(0.05)
    return state


@pytest.mark.browser
def test_set_highlight_toggle_is_reversible(viewer_client, viewer_page):
    """set_highlight on adds one outline per mesh (traversing group children),
    is idempotent (no stacking on a second enable), and off removes the
    outlines leaving the meshes' own materials byte-identical (issue #147)."""
    viewer_client.add_group("cell")
    viewer_client.add_box("link1", parent="cell", color=0x4488CC)
    viewer_client.add_box("link2", parent="cell", color=0xCC8844)
    before = _wait_highlight_state(viewer_page, "cell", lambda s: len(s["meshes"]) == 2)
    assert before["outlines"] == 0
    assert len(before["meshes"]) == 2

    viewer_client.set_highlight("cell")
    on = _wait_highlight_state(viewer_page, "cell", lambda s: s["outlines"] == 2)
    assert on["outlines"] == 2  # one per descendant mesh
    assert all(m["hasEdgeRef"] for m in on["meshes"])

    # Idempotent: a second enable re-uses the outlines, never stacks.
    viewer_client.set_highlight("cell", color=0xFF00FF)
    again = _wait_highlight_state(
        viewer_page, "cell", lambda s: s["outlineColors"] == [0xFF00FF, 0xFF00FF]
    )
    assert again["outlines"] == 2
    assert again["outlineColors"] == [0xFF00FF, 0xFF00FF]  # re-tinted in place

    viewer_client.set_highlight("cell", enabled=False)
    after = _wait_highlight_state(viewer_page, "cell", lambda s: s["outlines"] == 0)
    assert after["outlines"] == 0
    assert not any(m["hasEdgeRef"] for m in after["meshes"])
    # Original appearance restored exactly: same material instances, same state.
    assert after["meshes"] == before["meshes"]


@pytest.mark.browser
def test_set_highlight_composes_with_set_color_and_opacity(viewer_client, viewer_page):
    """set_color/set_opacity restyle the mesh but leave the outline's own
    selection colour and opacity alone (guarded on __highlightOutline)."""
    viewer_client.add_box("hbox", color=0x4488CC)
    _wait_highlight_state(viewer_page, "hbox", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("hbox", color=0xFF00FF)
    _wait_highlight_state(viewer_page, "hbox", lambda s: s["outlines"] == 1)
    viewer_client.set_color("hbox", 0x00FF00)
    viewer_client.set_opacity("hbox", 0.5)
    state = _wait_highlight_state(
        viewer_page,
        "hbox",
        lambda s: (
            s["meshes"][0]["color"] == 0x00FF00 and s["meshes"][0]["opacity"] == 0.5
        ),
    )
    assert state["outlines"] == 1
    assert state["outlineColors"] == [0xFF00FF]  # not recoloured by set_color
    assert state["meshes"][0]["color"] == 0x00FF00
    assert state["meshes"][0]["opacity"] == 0.5
    # Turning the mesh translucent re-resolves the style: a transparent mesh
    # renders after the opaque hull, so it cannot prime the depth buffer the
    # hull is culled against, and the silhouette gives way to the edge outline.
    assert state["outlineStyles"] == ["edges"]
    outline_opacity = viewer_page.evaluate(
        "() => {"
        " let op = null;"
        " window.threejsViewer._objects.get('hbox').traverse((c) => {"
        "  if (c.userData.__highlightOutline) op = c.material.opacity;"
        " });"
        " return op;"
        "}"
    )
    # The outline keeps its own styling — 0.95 is the edge outline's baked
    # opacity, not the mesh's 0.5 leaking into the selection indicator.
    assert outline_opacity == 0.95


def _get_material_color(page, obj_id):
    """Read the first material color (hex) for an object by id, or None."""
    return page.evaluate(
        "(id) => {"
        " const o = window.threejsViewer._objects.get(id);"
        " if (!o) return null;"
        " let c = null;"
        " o.traverse((child) => {"
        "  if (c !== null || !child.material) return;"
        "  const m = Array.isArray(child.material) ? child.material[0] : child.material;"
        "  if (m && m.color) c = m.color.getHex();"
        " });"
        " return c;"
        "}",
        obj_id,
    )


@pytest.mark.browser
def test_set_color_during_binary_load_is_honoured(viewer_client, viewer_page):
    """set_color sent immediately after add_mesh races the binary HTTP fetch.
    Before the inflight-load deferral fix, set_color silently no-opped because
    _objects.get(id) was undefined when the message dispatched. Regression test
    for the add_*_binary race."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("rc", positions, indices)
    viewer_client.set_color("rc", 0xFF0000)  # fire immediately, no sleep
    # Poll until the mesh lands and the color stuck. The deferred replay
    # happens in a microtask after the load resolves, so a couple of polls
    # past first registration is enough.
    color = None
    for _ in range(40):
        time.sleep(0.05)
        color = _get_material_color(viewer_page, "rc")
        if color == 0xFF0000:
            break
    assert color == 0xFF0000, f"expected 0xff0000, got {color!r}"


@pytest.mark.browser
def test_set_visibility_during_binary_load_is_honoured(viewer_client, viewer_page):
    """set_visible sent immediately after add_mesh races the binary HTTP fetch
    the same way set_color does. The general per-id deferred queue should
    apply the visibility flip once the mesh registers."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("vc", positions, indices)
    viewer_client.set_visible("vc", False)
    objects = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "vc" in objects:
            break
    assert objects is not None and "vc" in objects
    assert objects["vc"]["visible"] is False


@pytest.mark.browser
def test_delete_during_binary_load_drops_queued_ops(viewer_client, viewer_page):
    """A read-side op queued onto an in-flight load whose target gets deleted
    must drop the op (with a warn) instead of applying to a re-add with the
    same id or raising. The mesh should be absent from the scene at the end."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("dc", positions, indices)
    viewer_client.set_color("dc", 0x00FF00)  # queued on inflight
    viewer_client.delete("dc")  # rejects inflight → set_color drops
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert "dc" not in objects


@pytest.mark.browser
def test_two_queued_set_colors_apply_in_order(viewer_client, viewer_page):
    """Two set_color calls during a single binary load apply in FIFO order;
    the second call wins. Regression for the microtask-FIFO ordering claim —
    the deferred .then() chain must replay queued ops in arrival order."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("fifo", positions, indices)
    viewer_client.set_color("fifo", 0xFF0000)  # red first
    viewer_client.set_color("fifo", 0x0000FF)  # blue second — must win
    color = None
    for _ in range(40):
        time.sleep(0.05)
        color = _get_material_color(viewer_page, "fifo")
        if color == 0x0000FF:
            break
    assert color == 0x0000FF, f"expected 0x0000ff (blue), got {color!r}"


@pytest.mark.browser
def test_binary_fetch_404_logs_and_skips(viewer_client, viewer_page):
    """Issue #142: a 404 blob fetch (missing/expired blob) must log a clear
    console.error with the message type, id, and HTTP status, and skip
    cleanly — not hand the error body to the model loader, which threw an
    uncaught `RangeError: Invalid typed array length`."""
    console_msgs = []
    page_errors = []
    viewer_page.on("console", lambda msg: console_msgs.append((msg.type, msg.text)))
    viewer_page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    url = f"http://{viewer_client.host}:{viewer_client._http_port}/no_such_blob"
    viewer_page.evaluate(
        "(url) => window.threejsViewer.handleMessage({"
        " type: 'add_model_binary', id: 'missing_model',"
        " format: 'glb', blob_url: url })",
        url,
    )

    def _found():
        return any(
            t == "error" and "add_model_binary 'missing_model'" in m and "HTTP 404" in m
            for t, m in console_msgs
        )

    # Poll with wait_for_timeout, not time.sleep: the sync Playwright API only
    # dispatches queued page events (console/pageerror) while the main thread
    # is inside a Playwright call.
    for _ in range(100):
        viewer_page.wait_for_timeout(100)
        if _found():
            break
    assert _found(), f"expected a clear 404 console.error, got: {console_msgs!r}"
    assert "missing_model" not in viewer_client.query_scene()["objects"]
    assert page_errors == [], f"uncaught page errors: {page_errors!r}"


_RACE_SETUP_JS = """
(badUrl) => {
    // A valid add_mesh_binary payload for a single triangle: f32 xyz * 3,
    // then u32 indices * 3 (no normals / no vertex colors).
    const buf = new ArrayBuffer(3 * 3 * 4 + 3 * 4);
    new Float32Array(buf, 0, 9).set([0, 0, 0, 1, 0, 0, 0, 1, 0]);
    new Uint32Array(buf, 36, 3).set([0, 1, 2]);
    window.__raceGoodUrl = URL.createObjectURL(new Blob([buf]));
    window.__raceBadUrl = badUrl;
    window.__raceAdd = (id, url) => window.threejsViewer.handleMessage({
        type: 'add_mesh_binary', id, blob_url: url,
        numVertices: 3, numIndices: 3,
    });
}
"""


@pytest.mark.browser
def test_repush_during_blob_fetch_is_quiet(viewer_client, viewer_page):
    """Issue #157: deleting + re-adding an id while its blob fetch is still in
    flight is expected traffic — the producer drops the old blob, so the fetch
    404s. The re-added object must load and the superseded fetch must NOT log a
    console.error (a 404 for a still-live object still does — issue #142, see
    test_binary_fetch_404_logs_and_skips)."""
    console_msgs = []
    page_errors = []
    viewer_page.on("console", lambda msg: console_msgs.append((msg.type, msg.text)))
    viewer_page.on("pageerror", lambda exc: page_errors.append(str(exc)))

    bad_url = f"http://{viewer_client.host}:{viewer_client._http_port}/no_such_blob"
    viewer_page.evaluate(_RACE_SETUP_JS, bad_url)

    def _errors(needle):
        return [m for t, m in console_msgs if t == "error" and needle in m]

    def _logged(needle):
        return any(needle in m for _, m in console_msgs)

    # --- Ordering A: the delete/re-push reaches the viewer while the fetch is
    # still open. The fetch is aborted, so the dead blob is never even fetched
    # to completion.
    viewer_page.evaluate(
        "() => { window.__raceAdd('race_a', window.__raceBadUrl);"
        " window.threejsViewer.handleMessage({ type: 'delete_object', id: 'race_a' });"
        " window.__raceAdd('race_a', window.__raceGoodUrl); }"
    )
    # --- Ordering B: the 404 wins the race and lands *before* the delete/
    # re-push that explains it (HTTP and WebSocket are separate transports).
    # The grace is stretched past production's 500ms so the delete is certain
    # to land inside the window even on a loaded machine, without the test
    # having to sit out a long fixed sleep (below).
    viewer_page.evaluate("() => { window.__supersededFetchGraceMs = 1000; }")
    viewer_page.evaluate("() => window.__raceAdd('race_b', window.__raceBadUrl)")
    viewer_page.wait_for_timeout(500)  # let the 404 land first
    viewer_page.evaluate(
        "() => { window.threejsViewer.handleMessage({ type: 'delete_object', id: 'race_b' });"
        " window.__raceAdd('race_b', window.__raceGoodUrl); }"
    )
    # The re-check after the grace window always says something — either the
    # superseded discard or a loud error — so wait for whichever lands rather
    # than sleeping out the window blind. Finishes as soon as the decision is
    # made, and still fails correctly if it is the wrong one.
    for _ in range(100):
        if _logged("superseded mesh fetch for 'race_b'") or _errors("race_b"):
            break
        viewer_page.wait_for_timeout(50)

    objects = viewer_client.query_scene()["objects"]
    assert objects.get("race_a", {}).get("type") == "Mesh"
    assert objects.get("race_b", {}).get("type") == "Mesh"
    assert _errors("race_a") == [], f"superseded fetch shouted: {console_msgs!r}"
    assert _errors("race_b") == [], f"superseded fetch shouted: {console_msgs!r}"
    # ...and it was actually classified as superseded (not silently skipped).
    assert _logged("Discarding superseded mesh fetch for 'race_a'"), console_msgs
    assert _logged("Discarding superseded mesh fetch for 'race_b'"), console_msgs
    assert page_errors == [], f"uncaught page errors: {page_errors!r}"


def _get_material_opacity(page, obj_id):
    """Read the first material opacity for an object by id, or None."""
    return page.evaluate(
        "(id) => {"
        " const o = window.threejsViewer._objects.get(id);"
        " if (!o) return null;"
        " let opacity = null;"
        " o.traverse((child) => {"
        "  if (opacity !== null || !child.material) return;"
        "  const m = Array.isArray(child.material) ? child.material[0] : child.material;"
        "  if (m && typeof m.opacity === 'number') opacity = m.opacity;"
        " });"
        " return opacity;"
        "}",
        obj_id,
    )


@pytest.mark.browser
def test_set_opacity_during_binary_load_is_honoured(viewer_client, viewer_page):
    """set_opacity queued onto an in-flight binary load applies once the
    object lands."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("op", positions, indices)
    viewer_client.set_opacity("op", 0.5)
    opacity = None
    for _ in range(40):
        time.sleep(0.05)
        opacity = _get_material_opacity(viewer_page, "op")
        if opacity is not None and abs(opacity - 0.5) < 1e-3:
            break
    assert opacity is not None and abs(opacity - 0.5) < 1e-3, (
        f"expected opacity 0.5, got {opacity!r}"
    )


@pytest.mark.browser
def test_update_transform_during_binary_load_is_honoured(viewer_client, viewer_page):
    """update_transform (set_matrix) queued onto an in-flight binary load
    applies once the object lands."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("tx", positions, indices)
    # 4x4 translation matrix in column-major order: translate (5, 0, 0).
    viewer_client.set_matrix("tx", [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 5, 0, 0, 1])
    px = None
    for _ in range(40):
        time.sleep(0.05)
        px = viewer_page.evaluate(
            "() => {"
            " const o = window.threejsViewer._objects.get('tx');"
            " return o ? o.position.x : null;"
            "}"
        )
        if px is not None and abs(px - 5.0) < 1e-3:
            break
    assert px is not None and abs(px - 5.0) < 1e-3, f"expected position.x=5, got {px!r}"


@pytest.mark.browser
def test_set_draw_range_during_binary_load_is_honoured(viewer_client, viewer_page):
    """set_draw_range queued onto an in-flight binary load applies once the
    mesh lands."""
    # Two triangles (6 indices) so a 0.5 draw range produces a stable half-count.
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.uint32)
    viewer_client.add_mesh("dr", positions, indices)
    viewer_client.set_draw_range("dr", 0.5)
    dr = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "dr" in objects:
            dr = objects["dr"]["drawRange"]
            if abs(dr - 0.5) < 1e-3:
                break
    assert dr is not None and abs(dr - 0.5) < 1e-3, (
        f"expected drawRange 0.5, got {dr!r}"
    )


@pytest.mark.browser
def test_add_mesh_rgba_vertex_colors_browser(viewer_client, viewer_page):
    """add_mesh with (N, 4) colors sets itemSize=4 color attribute and material.transparent=true."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    colors = np.array(
        [[1.0, 0.0, 0.0, 1.0], [0.0, 1.0, 0.0, 0.5], [0.0, 0.0, 1.0, 0.2]],
        dtype=np.float32,
    )
    viewer_client.add_mesh("rgba_mesh", positions, indices, colors=colors)
    settle(viewer_client)
    res = viewer_page.evaluate(
        "() => {"
        " const o = window.threejsViewer._objects.get('rgba_mesh');"
        " if (!o) return null;"
        " const col = o.geometry.getAttribute('color');"
        " return {"
        "   itemSize: col ? col.itemSize : null,"
        "   transparent: o.material.transparent,"
        "   vertexColors: o.material.vertexColors,"
        "   count: col ? col.count : null,"
        "   colors: col ? Array.from(col.array) : null,"
        " };"
        "}"
    )
    assert res is not None, "rgba_mesh never landed in scene"
    assert res["itemSize"] == 4
    assert res["transparent"] is True
    assert res["vertexColors"] is True
    assert res["count"] == 3
    assert np.allclose(
        res["colors"], [1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.5, 0.0, 0.0, 1.0, 0.2]
    )


@pytest.mark.browser
def test_add_invisible_object_browser(viewer_client, viewer_page):
    """Adding an object with visible=False sets its initial visibility to False in the scene."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("inv_mesh", positions, indices, visible=False)
    viewer_client.add_box("inv_box", visible=False)
    settle(viewer_client)
    res = viewer_page.evaluate(
        "() => {"
        " const m = window.threejsViewer._objects.get('inv_mesh');"
        " const b = window.threejsViewer._objects.get('inv_box');"
        " return {"
        "   meshVisible: m ? m.visible : null,"
        "   boxVisible: b ? b.visible : null,"
        " };"
        "}"
    )
    assert res is not None
    assert res["meshVisible"] is False
    assert res["boxVisible"] is False


@pytest.mark.browser
def test_billboard_faces_camera_browser(viewer_client, viewer_page):
    """A full billboard copies the camera orientation; a Z-locked one stays upright.

    Also covers the parented case: the billboard under a rotated group must
    divide the parent's rotation out rather than tumble with it.
    """
    viewer_client.add_billboard("bb_full", position=[0, 0, 0])
    viewer_client.add_billboard(
        "bb_up", mode="hinge", hinge="+y", hinge_world=[0, 0, 1], position=[3, 0, 0]
    )
    # A group rotated 90 deg about Z (column-major 4x4).
    viewer_client.add_group("bb_group")
    viewer_client.set_matrix(
        "bb_group", [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    )
    viewer_client.add_billboard("bb_child", parent="bb_group")
    settle(viewer_client)
    frames(viewer_page)

    res = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const THREE = window.tjsv.THREE;
            const q = new THREE.Quaternion();
            const camQ = v._camera.getWorldQuaternion(new THREE.Quaternion());
            const worldQuat = (id) => {
                const o = v._objects.get(id);
                return o ? o.getWorldQuaternion(q.clone()).toArray() : null;
            };
            const localY = (id) => {
                const o = v._objects.get(id);
                if (!o) return null;
                return new THREE.Vector3(0, 1, 0)
                    .applyQuaternion(o.getWorldQuaternion(q.clone())).toArray();
            };
            return {
                camQuat: camQ.toArray(),
                fullQuat: worldQuat('bb_full'),
                childQuat: worldQuat('bb_child'),
                upY: localY('bb_up'),
            };
        }"""
    )
    assert res["fullQuat"] is not None, "bb_full never landed in scene"
    # A full billboard's world orientation is the camera's, parent or no parent.
    assert np.allclose(res["fullQuat"], res["camQuat"], atol=1e-5)
    assert np.allclose(res["childQuat"], res["camQuat"], atol=1e-5), (
        "billboard under a rotated group tumbled with the parent"
    )
    # A Z-locked billboard's local +Y stays pinned to world +Z.
    assert np.allclose(res["upY"], [0, 0, 1], atol=1e-5)


@pytest.mark.browser
def test_billboard_invalid_axis_degrades_browser(viewer_page):
    """A zero/non-finite axis off handleMessage degrades to the default axis.

    Python validates the axes, but handleMessage is a public embedder surface,
    and a degenerate axis would otherwise reach the aim math as a zero basis on
    every frame.
    """
    viewer_page.evaluate(
        """() => {
            window.threejsViewer.handleMessage(
                {type: 'add_billboard', id: 'bb_zero', width: 1, height: 1,
                 mode: 'hinge', hinge: [0, 0, 0]});
            window.threejsViewer.handleMessage(
                {type: 'add_billboard', id: 'bb_nan', width: 1, height: 1,
                 mode: 'hinge', hinge: [0, 0, null]});
        }"""
    )
    frames(viewer_page)
    res = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const state = (id) => {
                const o = v._objects.get(id);
                if (!o) return null;
                return {
                    hinge: o.userData.__billboardOpts.hinge.toArray(),
                    finite: o.quaternion.toArray().every(Number.isFinite)
                        && o.matrixWorld.elements.every(Number.isFinite),
                };
            };
            return {zero: state('bb_zero'), nan: state('bb_nan')};
        }"""
    )
    for name in ("zero", "nan"):
        assert res[name] is not None, f"bb_{name} never landed in scene"
        # Degenerate hinge falls back to the documented default (+y).
        assert res[name]["hinge"] == pytest.approx([0.0, 1.0, 0.0])
        assert res[name]["finite"] is True, (
            "invalid axis produced a non-finite transform"
        )


_BB_PROBE_JS = """(id) => {
    const v = window.threejsViewer;
    const THREE = window.tjsv.THREE;
    const o = v._objects.get(id);
    if (!o) return null;
    o.updateWorldMatrix(true, false);
    const q = o.getWorldQuaternion(new THREE.Quaternion());
    const camPos = v._camera.getWorldPosition(new THREE.Vector3());
    const objPos = o.getWorldPosition(new THREE.Vector3());
    const opts = o.userData.__billboardOpts;
    const face = opts ? opts.face.clone() : new THREE.Vector3(0, 0, 1);
    return {
        quat: q.toArray(),
        pos: objPos.toArray(),
        // World direction of the object's local `face` axis.
        faceWorld: face.applyQuaternion(q).toArray(),
        // Unit vector from the object toward the camera.
        toCamera: camPos.sub(objPos).normalize().toArray(),
        finite: o.matrixWorld.elements.every(Number.isFinite),
    };
}"""


def _spin_animation(object_id, axis="y", turns=1.0, n=61, duration=6.0):
    """A transforms channel spinning one object about its own local axis.

    Binary channel on purpose: that is the path that pins `matrixAutoUpdate`
    off and writes `obj.matrix` directly.
    """
    from threejs_viewer import Animation

    times = np.linspace(0.0, duration, n)
    data = np.zeros((n, 1, 16), dtype=np.float32)
    for i, t in enumerate(times):
        a = 2 * np.pi * turns * t / duration
        c, s = np.cos(a), np.sin(a)
        m = np.eye(4)
        if axis == "y":
            m[0, 0], m[0, 2], m[2, 0], m[2, 2] = c, s, -s, c
        else:
            m[0, 0], m[0, 1], m[1, 0], m[1, 1] = c, -s, s, c
        data[i, 0] = m.T.flatten()
    anim = Animation(frames=[])
    anim.set_frame_times(times)
    anim.set_transform_data([object_id], data)
    return anim


@pytest.mark.browser
def test_billboard_aim_does_not_drift_browser(viewer_client, viewer_page):
    """`aim` composes on a retained base, never on its own previous output.

    The regression test for the core hazard: if the viewer read the pose back
    as R_own it would compose R_aim into itself every frame and the object
    would spin away on its own.
    """
    viewer_client.add_box("drifter", position=[0, 0, 0])
    viewer_client.set_billboard("drifter", mode="aim", face="+y")
    settle(viewer_client)
    frames(viewer_page, 2)
    early = viewer_page.evaluate(_BB_PROBE_JS, "drifter")
    frames(viewer_page, 30)
    late = viewer_page.evaluate(_BB_PROBE_JS, "drifter")

    assert early is not None and late is not None
    assert np.allclose(early["quat"], late["quat"], atol=1e-6), (
        f"pose drifted over 30 still frames: {early['quat']} -> {late['quat']}"
    )
    # And it is actually aimed: local +y points at the camera.
    assert np.allclose(late["faceWorld"], late["toCamera"], atol=1e-5)


@pytest.mark.browser
def test_billboard_aim_tracks_moving_camera_browser(viewer_client, viewer_page):
    """The aim follows the camera and stays a pure function of it."""
    viewer_client.add_box("tracker", position=[0, 0, 0])
    viewer_client.set_billboard("tracker", mode="aim", face="+y")
    settle(viewer_client)
    frames(viewer_page)

    for position in ([10, 0, 0], [0, 12, 3], [-6, -6, 8]):
        viewer_client.set_camera(position=position, target=[0, 0, 0])
        settle(viewer_client)
        frames(viewer_page)
        res = viewer_page.evaluate(_BB_PROBE_JS, "tracker")
        assert res["finite"] is True
        assert np.allclose(res["faceWorld"], res["toCamera"], atol=1e-5), (
            f"camera at {position}: face {res['faceWorld']} != toCamera {res['toCamera']}"
        )


@pytest.mark.browser
def test_billboard_wheel_keeps_spinning_browser(viewer_client, viewer_page):
    """The headline case: an animated wheel spins while its axle tracks the camera.

    Covers the `matrixAutoUpdate === false` write path — an object driven by a
    binary `transforms` channel. Before this change the viewer wrote
    `obj.quaternion`, which that path ignores, so an animated billboard did not
    billboard at all.
    """
    viewer_client.add_group("wheel")
    # An off-axis marker makes the spin about the axle observable.
    viewer_client.add_box("wheel_marker", width=0.2, position=[1, 0, 0], parent="wheel")
    viewer_client.load_animation(_spin_animation("wheel"), loop=True)
    viewer_client.set_billboard("wheel", mode="aim", face="+y")
    settle(viewer_client)
    frames(viewer_page, 2)

    first = viewer_page.evaluate(_BB_PROBE_JS, "wheel")
    marker_first = viewer_page.evaluate(_BB_PROBE_JS, "wheel_marker")
    time.sleep(0.4)  # let the animation clock advance (wall-clock playback)
    frames(viewer_page, 2)
    second = viewer_page.evaluate(_BB_PROBE_JS, "wheel")
    marker_second = viewer_page.evaluate(_BB_PROBE_JS, "wheel_marker")

    # The axle points at the camera at both instants...
    for probe in (first, second):
        assert probe["finite"] is True
        assert np.allclose(probe["faceWorld"], probe["toCamera"], atol=1e-5), (
            "the wheel's axle is not aimed at the camera"
        )
    # ...while the wheel keeps turning about it (the marker moved).
    assert not np.allclose(marker_first["pos"], marker_second["pos"], atol=1e-3), (
        "the wheel stopped spinning — the billboard overwrote its own rotation"
    )


@pytest.mark.browser
def test_billboard_stable_while_animation_paused_browser(viewer_client, viewer_page):
    """Paused animation + orbit is what makes a read-back implementation blow up.

    `_applyFrame` only runs while playing, so nothing refreshes `obj.matrix`
    between frames; a viewer that recovered R_own from the object would
    integrate a fresh aim every frame into runaway rotation.
    """
    viewer_client.add_group("paused_wheel")
    viewer_client.add_box(
        "paused_marker", width=0.2, position=[1, 0, 0], parent="paused_wheel"
    )
    viewer_client.load_animation(_spin_animation("paused_wheel"), autoplay=False)
    viewer_client.set_billboard("paused_wheel", mode="aim", face="+y")
    viewer_client.set_camera(position=[8, 0, 0], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)
    early = viewer_page.evaluate(_BB_PROBE_JS, "paused_wheel")
    frames(viewer_page, 40)
    late = viewer_page.evaluate(_BB_PROBE_JS, "paused_wheel")

    assert np.allclose(early["quat"], late["quat"], atol=1e-6), (
        f"paused billboard drifted: {early['quat']} -> {late['quat']}"
    )
    assert np.allclose(late["faceWorld"], late["toCamera"], atol=1e-5)


@pytest.mark.browser
def test_billboard_pivot_holds_anchor_point_browser(viewer_client, viewer_page):
    """A pivot keeps that local point fixed while the object swings about it."""
    viewer_client.add_box("post", width=0.4, height=2.0, depth=0.4, position=[0, 0, 1])
    # Pivot at the foot of the box, in its own local coordinates.
    viewer_client.set_billboard("post", mode="aim", face="+z", pivot=[0, -1.0, 0])
    settle(viewer_client)
    frames(viewer_page)

    anchor_js = """() => {
        const v = window.threejsViewer;
        const THREE = window.tjsv.THREE;
        const o = v._objects.get('post');
        o.updateWorldMatrix(true, false);
        return new THREE.Vector3(0, -1, 0).applyMatrix4(o.matrixWorld).toArray();
    }"""
    anchors = []
    for position in ([9, 0, 2], [0, 9, 2], [-7, -7, 5]):
        viewer_client.set_camera(position=position, target=[0, 0, 1])
        settle(viewer_client)
        frames(viewer_page)
        anchors.append(viewer_page.evaluate(anchor_js))

    for later in anchors[1:]:
        assert np.allclose(anchors[0], later, atol=1e-5), (
            f"pivot point moved while re-aiming: {anchors[0]} -> {later}"
        )


@pytest.mark.browser
def test_billboard_disable_restores_pose_browser(viewer_client, viewer_page):
    """enabled=False restores the producer's pose exactly."""
    viewer_client.add_box("revert", position=[1, 2, 3], rotation=[0.3, 0.4, 0.5])
    settle(viewer_client)
    frames(viewer_page)
    before = viewer_page.evaluate(_BB_PROBE_JS, "revert")

    viewer_client.set_billboard("revert", mode="aim", face="+y", pivot=[0, 0.5, 0])
    settle(viewer_client)
    frames(viewer_page, 3)
    during = viewer_page.evaluate(_BB_PROBE_JS, "revert")
    assert not np.allclose(before["quat"], during["quat"], atol=1e-4), (
        "the billboard never changed the pose, so restoring it proves nothing"
    )

    viewer_client.set_billboard("revert", enabled=False)
    settle(viewer_client)
    frames(viewer_page, 3)
    after = viewer_page.evaluate(_BB_PROBE_JS, "revert")
    assert np.allclose(before["quat"], after["quat"], atol=1e-6)
    assert np.allclose(before["pos"], after["pos"], atol=1e-6)


@pytest.mark.browser
def test_billboard_nested_has_no_parent_lag_browser(viewer_client, viewer_page):
    """A billboard under a billboard resolves in one frame, not two.

    The child is registered FIRST on purpose: with plain insertion order it
    would read its parent's previous-frame world quaternion and lag behind
    whenever the camera moves.
    """
    viewer_client.add_group("outer")
    viewer_client.add_billboard("inner", parent="outer", position=[0, 0, 1])
    # Registered after the child, so insertion order is child-then-parent.
    viewer_client.set_billboard("outer", mode="camera")
    settle(viewer_client)
    frames(viewer_page)

    viewer_client.set_camera(position=[7, -5, 4], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 1)  # exactly one frame: a lag would still be visible

    res = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const THREE = window.tjsv.THREE;
            const o = v._objects.get('inner');
            o.updateWorldMatrix(true, false);
            return {
                child: o.getWorldQuaternion(new THREE.Quaternion()).toArray(),
                cam: v._camera.getWorldQuaternion(new THREE.Quaternion()).toArray(),
            };
        }"""
    )
    assert np.allclose(res["child"], res["cam"], atol=1e-5), (
        "nested billboard lagged its billboard parent by a frame"
    )


@pytest.mark.browser
def test_billboard_hinge_holds_axis_browser(viewer_client, viewer_page):
    """A hinge billboard spins about its axis only, keeping it on hinge_world."""
    viewer_client.add_box("hinged", position=[0, 0, 0])
    viewer_client.set_billboard(
        "hinged", mode="hinge", hinge="+y", hinge_world=[0, 0, 1], face="+z"
    )
    settle(viewer_client)

    for position in ([9, 1, 2], [-4, 8, 6]):
        viewer_client.set_camera(position=position, target=[0, 0, 0])
        settle(viewer_client)
        frames(viewer_page)
        res = viewer_page.evaluate(
            """() => {
                const v = window.threejsViewer;
                const THREE = window.tjsv.THREE;
                const o = v._objects.get('hinged');
                o.updateWorldMatrix(true, false);
                const q = o.getWorldQuaternion(new THREE.Quaternion());
                return {
                    hingeWorld: new THREE.Vector3(0, 1, 0).applyQuaternion(q).toArray(),
                    faceWorld: new THREE.Vector3(0, 0, 1).applyQuaternion(q).toArray(),
                    finite: o.matrixWorld.elements.every(Number.isFinite),
                };
            }"""
        )
        assert res["finite"] is True
        # The local hinge stays pinned to the requested world direction...
        assert np.allclose(res["hingeWorld"], [0, 0, 1], atol=1e-5)
        # ...and the face turns toward the camera in the plane perpendicular
        # to it (compare only the in-plane part, which is all 1 DOF can fix).
        face = np.array(res["faceWorld"])[:2]
        to_cam = np.array(position, dtype=float)[:2]
        face /= np.linalg.norm(face)
        to_cam /= np.linalg.norm(to_cam)
        assert np.allclose(face, to_cam, atol=1e-4)


@pytest.mark.browser
def test_billboard_pinned_hinge_absorbs_own_rotation_browser(
    viewer_client, viewer_page
):
    """`hinge` + `hinge_world` leaves the own rotation with nowhere to go.

    Aligning the hinge onto `hinge_world` and then solving the spin to aim
    `face` fixes every degree of freedom, so the pose is a function of
    (hinge_world, face, camera) alone. Two objects with wildly different own
    rotations must land on the same pose — the property the demo's "still"
    donuts are showing.
    """
    for name, rotation in (("pinned_a", [0, 0, 0]), ("pinned_b", [0.9, 0.4, 1.3])):
        viewer_client.add_box(name, position=[0, 0, 0], rotation=rotation)
        viewer_client.set_billboard(
            name, mode="hinge", hinge="+y", hinge_world=[0, 0, 1], face="+z"
        )
    viewer_client.set_camera(position=[6, -5, 3], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)

    a = viewer_page.evaluate(_BB_PROBE_JS, "pinned_a")
    b = viewer_page.evaluate(_BB_PROBE_JS, "pinned_b")
    assert a is not None and b is not None
    assert np.allclose(a["quat"], b["quat"], atol=1e-5), (
        f"pinned hinge should not depend on the object's own rotation: {a['quat']} vs {b['quat']}"
    )


@pytest.mark.browser
def test_billboard_degenerate_hinge_holds_pose_browser(viewer_client, viewer_page):
    """face ∥ hinge cannot be aimed by a spin: hold a finite pose, don't NaN."""
    viewer_client.add_box("degenerate", position=[0, 0, 0])
    viewer_client.set_billboard("degenerate", mode="hinge", hinge="+z", face="+z")
    settle(viewer_client)
    frames(viewer_page, 3)
    res = viewer_page.evaluate(_BB_PROBE_JS, "degenerate")
    assert res["finite"] is True
    assert all(np.isfinite(res["quat"]))


@pytest.mark.browser
def test_add_points_appears_in_scene(viewer_client, viewer_page):
    """add_points creates a THREE.Points cloud in the browser scene graph."""
    pts = np.random.default_rng(0).random((500, 3)).astype(np.float32)
    scalars = pts[:, 2]
    viewer_client.add_points("cloud", pts, colors=scalars, colormap="turbo")
    obj = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "cloud" in objects:
            obj = objects["cloud"]
            break
    assert obj is not None, "point cloud never landed in the scene"
    assert obj["type"] == "Points"


_POINTS_STATE_JS = """
(id) => {
    const o = window.threejsViewer._objects.get(id);
    if (!o) return null;
    const p = o.geometry.getAttribute('position');
    const n = o.userData.totalPointCount;
    return {
        count: n,
        capacity: p.count,
        drawn: o.geometry.drawRange.count,
        colorCapacity: o.geometry.getAttribute('color')?.count ?? 0,
        last: Array.from(p.array.slice((n - 1) * 3, n * 3)),
        radius: o.geometry.boundingSphere ? o.geometry.boundingSphere.radius : null,
    };
}
"""


@pytest.mark.browser
def test_append_points_grows_the_cloud_in_place(viewer_client, viewer_page):
    """append_points grows an existing THREE.Points without re-uploading it:
    the logical count grows, the buffer keeps its geometric spare capacity,
    the full-cloud draw range follows, and the last chunk lands at the tail."""
    rng = np.random.default_rng(2)
    pts = rng.random((100, 3)).astype(np.float32)
    viewer_client.add_points("cloud", pts, colors=pts[:, 2], colormap="turbo")
    for _ in range(40):
        settle(viewer_client)
        if "cloud" in viewer_client.query_scene()["objects"]:
            break
    chunk = None
    for _ in range(3):
        chunk = rng.random((50, 3)).astype(np.float32)
        viewer_client.append_points("cloud", chunk, colors=chunk[:, 2])

    state = None
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(_POINTS_STATE_JS, "cloud")
        if state and state["count"] == 250:
            break
    assert state is not None and state["count"] == 250, f"got {state!r}"
    # One geometric growth to the 1024 floor covered all three appends —
    # the existing points were copied once, not per append.
    assert state["capacity"] == 1024
    assert state["colorCapacity"] == 1024
    assert state["drawn"] == 250
    # Buffer order is send order: the last append sits at the tail.
    assert state["last"] == pytest.approx(chunk[-1].tolist(), abs=1e-6)
    # Bounds were expanded (not left stale) so culling/framing see the growth.
    assert state["radius"] is not None and state["radius"] > 0


@pytest.mark.browser
def test_append_points_bounds_stay_incremental_across_a_capacity_growth(
    viewer_client, viewer_page
):
    """Growing capacity moves the data into a fresh BufferGeometry. If that
    drops the bounds, the next expandPointsBounds() re-seeds its box with an
    O(count) scan of the whole cloud — so the one append that happens to
    trigger a doubling costs a full re-scan, a latency spike on exactly the
    multi-million-point stream this path exists for.

    Only observable by how much work it does, so count Box3.expandByPoint:
    one call per *new* point when the bounds carried over, one per existing
    point on top of that when they did not.
    """
    rng = np.random.default_rng(7)
    pts = rng.random((100, 3)).astype(np.float32)
    viewer_client.add_points("cloud", pts)
    for _ in range(40):
        settle(viewer_client)
        if "cloud" in viewer_client.query_scene()["objects"]:
            break
    # First append: grows 100 -> the 1024 floor, and legitimately seeds the
    # box (there is no prior boundingBox to carry) — not what is measured.
    viewer_client.append_points("cloud", rng.random((50, 3)).astype(np.float32))
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(_POINTS_STATE_JS, "cloud")
        if state and state["count"] == 150:
            break

    # Count expandByPoint from here. Box3 is not exposed globally; reach its
    # prototype through the box the viewer already built.
    viewer_page.evaluate(
        "() => {"
        " const g = window.threejsViewer._objects.get('cloud').geometry;"
        " const proto = Object.getPrototypeOf(g.boundingBox);"
        " if (!proto.__origExpand) proto.__origExpand = proto.expandByPoint;"
        " window.__expandCalls = 0;"
        " proto.expandByPoint = function (p) {"
        "  window.__expandCalls++; return proto.__origExpand.call(this, p);"
        " };"
        "}"
    )
    # 150 + 900 = 1050 > 1024, so this append triggers the second growth.
    viewer_client.append_points("cloud", rng.random((900, 3)).astype(np.float32))
    state = None
    for _ in range(60):
        time.sleep(0.05)
        state = viewer_page.evaluate(_POINTS_STATE_JS, "cloud")
        if state and state["count"] == 1050:
            break
    assert state is not None and state["count"] == 1050, f"got {state!r}"
    assert state["capacity"] == 2048, "this append must have grown the buffer"

    calls = viewer_page.evaluate(
        "() => {"
        " const g = window.threejsViewer._objects.get('cloud').geometry;"
        " const proto = Object.getPrototypeOf(g.boundingBox);"
        " if (proto.__origExpand) proto.expandByPoint = proto.__origExpand;"
        " return window.__expandCalls;"
        "}"
    )
    # 900 (plus a handful from scene-bounds bookkeeping, which expands by a
    # box's 8 corners) with the bounds carried across; 150 + 900 without.
    assert 900 <= calls < 1000, (
        f"bounds were re-seeded across the growth: {calls} expandByPoint calls "
        f"for a 900-point append onto a 150-point cloud"
    )
    assert state["radius"] is not None and state["radius"] > 0


@pytest.mark.browser
def test_append_points_to_unknown_id_warns(viewer_client, viewer_page):
    """An append whose target the viewer does not have warns loudly instead
    of silently dropping stream data (the Python client raises before this
    for ids it never created, so drive handleMessage directly)."""
    warnings = []
    viewer_page.on(
        "console",
        lambda msg: warnings.append(msg.text) if msg.type == "warning" else None,
    )
    viewer_page.evaluate(
        "() => window.threejsViewer.handleMessage("
        "{type: 'append_points_binary', id: 'ghost', numPoints: 1,"
        " hasVertexColors: false, blob_url: 'http://127.0.0.1:1/nope'})"
    )
    for _ in range(40):
        time.sleep(0.05)
        if any("append_points: 'ghost'" in w for w in warnings):
            break
    assert any("append_points: 'ghost'" in w for w in warnings), warnings
    assert "ghost" not in viewer_client.query_scene()["objects"]


@pytest.mark.browser
def test_set_draw_range_on_points(viewer_client, viewer_page):
    """set_draw_range reveals a leading fraction of a point cloud."""
    pts = np.random.default_rng(1).random((1000, 3)).astype(np.float32)
    viewer_client.add_points("cloud", pts)
    viewer_client.set_draw_range("cloud", 0.5)
    dr = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "cloud" in objects:
            dr = objects["cloud"]["drawRange"]
            if abs(dr - 0.5) < 1e-3:
                break
    assert dr is not None and abs(dr - 0.5) < 1e-3, (
        f"expected drawRange 0.5, got {dr!r}"
    )


@pytest.mark.browser
def test_points_time_window_attributes_and_scrub(viewer_client, viewer_page):
    """birth/removal times land as vertex attributes, the patched shader
    compiles cleanly, and set_points_time drives the shared uniform."""
    shader_errors = []
    viewer_page.on(
        "console",
        lambda msg: (
            shader_errors.append(msg.text)
            if "Shader Error" in msg.text or "THREE.WebGLProgram" in msg.text
            else None
        ),
    )
    pts = np.array([[i, 0.0, 0.0] for i in range(4)], dtype=np.float32)
    birth = np.array([0.0, 1.0, 2.0, np.nan])  # NaN = always existed
    removal = np.array([10.0, 10.0, 10.0, 1.5])
    viewer_client.add_points("pc", pts, birth_times=birth, removal_times=removal)
    info = None
    for _ in range(40):
        time.sleep(0.05)
        info = viewer_page.evaluate(
            "() => {"
            " const o = window.threejsViewer._objects.get('pc');"
            " if (!o) return null;"
            " return {"
            "  hasBirth: !!o.geometry.getAttribute('birthTime'),"
            "  hasRemoval: !!o.geometry.getAttribute('removalTime'),"
            "  time: o.userData.timeUniform ? o.userData.timeUniform.value : null,"
            " };"
            "}"
        )
        if info:
            break
    assert info == {"hasBirth": True, "hasRemoval": True, "time": 0}

    viewer_client.set_points_time("pc", 2.5)
    t = None
    for _ in range(40):
        time.sleep(0.05)
        t = viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('pc').userData.timeUniform.value"
        )
        if t == 2.5:
            break
    assert t == 2.5
    # Let a couple of frames render with the patched program before checking
    # for compile errors.
    time.sleep(0.2)
    assert not shader_errors, f"shader errors with time filter: {shader_errors}"


@pytest.mark.browser
def test_point_times_channel_drives_uniform(viewer_client, viewer_page):
    """The point_times binary animation channel scrubs the cloud's time
    uniform from the playhead (lerped between keyframes)."""
    pts = np.zeros((3, 3), dtype=np.float32)
    viewer_client.add_points("pc", pts, removal_times=np.array([1.0, 2.0, 3.0]))
    time.sleep(0.2)

    anim = Animation(loop=False)
    anim.set_frame_times(np.array([0.0, 1.0]))
    anim.set_point_time_data(["pc"], np.array([[0.0], [5.0]], dtype=np.float32))
    viewer_client.load_animation(anim, autoplay=False, initial_time="end")
    t = None
    for _ in range(40):
        time.sleep(0.05)
        t = viewer_page.evaluate(
            "() => {"
            " const o = window.threejsViewer._objects.get('pc');"
            " return o && o.userData.timeUniform ? o.userData.timeUniform.value : null;"
            "}"
        )
        if t == 5.0:
            break
    assert t == 5.0, f"expected playhead at end to scrub uniform to 5.0, got {t!r}"


@pytest.mark.browser
def test_points_lod_streams_nodes_within_budget(viewer_client, viewer_page):
    """add_points(lod=...) creates a streamed octree cloud: the hierarchy
    loads, node payloads stream on demand, the visible set respects the
    point budget, and the scrub-time uniform reaches the shared material."""
    rng = np.random.default_rng(3)
    n = 60_000
    pts = (rng.random((n, 3)) * [8, 3, 1.5]).astype(np.float32)
    birth = pts[:, 0].astype(np.float64)
    viewer_client.add_points(
        "cloud",
        pts,
        colors=pts[:, 2],
        birth_times=birth,
        removal_times=birth + 4.0,
        lod={"node_capacity": 4000, "point_budget": 30_000, "refine_pixels": 2},
    )
    # All births are > 0, so at the default scrub time t=0 every node is
    # time-culled and nothing streams (that per-node culling is itself part
    # of the design). Scrub into the live range to start streaming.
    viewer_client.set_points_time("cloud", 3.5)
    info = None
    for _ in range(100):
        time.sleep(0.1)
        info = viewer_page.evaluate(
            "() => {"
            " const g = window.threejsViewer._objects.get('cloud');"
            " if (!g || !g.userData.pointsLOD) return null;"
            " const lod = g.userData.pointsLOD;"
            " let loaded = 0, visiblePts = 0, visibleNodes = 0;"
            " for (let i = 0; i < lod.nodes.count; i++) {"
            "   const o = lod.objects[i];"
            "   if (!o) continue;"
            "   loaded++;"
            "   if (o.visible) { visibleNodes++; visiblePts += lod.nodes.counts[i]; }"
            " }"
            " return {"
            "  isGroup: g.isGroup === true,"
            "  nodeCount: lod.nodes.count,"
            "  loaded: loaded, visibleNodes: visibleNodes, visiblePts: visiblePts,"
            "  budget: lod.budget,"
            "  time: g.userData.timeUniform ? g.userData.timeUniform.value : null,"
            " };"
            "}"
        )
        # Wait until streaming has materialized more than just the root.
        if info and info["loaded"] >= 2 and info["visibleNodes"] >= 1:
            break
    assert info, "LOD cloud never appeared"
    assert info["isGroup"] and info["nodeCount"] > 8
    assert info["loaded"] >= 2, f"nodes never streamed in: {info}"
    assert 0 < info["visiblePts"] <= info["budget"], (
        f"visible points {info['visiblePts']} exceed budget {info['budget']}"
    )
    assert info["time"] == 3.5  # set_points_time reached the shared uniform

    # Scrub past every removal time: all nodes must time-cull back out.
    viewer_client.set_points_time("cloud", 100.0)
    visible = None
    for _ in range(40):
        time.sleep(0.05)
        visible = viewer_page.evaluate(
            "() => {"
            " const lod = window.threejsViewer._objects.get('cloud').userData.pointsLOD;"
            " let v = 0;"
            " for (const o of lod.objects) if (o && o.visible) v++;"
            " return v;"
            "}"
        )
        if visible == 0:
            break
    assert visible == 0, f"{visible} nodes still visible after all removals"


@pytest.mark.browser
def test_add_swept_tool_appears_in_scene(viewer_client, viewer_page):
    """add_swept_tool lofts an oriented tool-body mesh into the scene."""
    n = 30
    t = np.linspace(0, 1, n)
    positions = np.column_stack([t * 6 - 3, np.sin(t * 6), 0 * t]).astype(np.float32)
    lean = 0.6 * np.sin(t * 6)
    axes = np.column_stack([np.sin(lean), 0 * t, np.cos(lean)]).astype(np.float32)
    profile = np.array([[0, 0.0], [0.5, 0.5], [0.5, 0.4], [4.0, 0.4]], dtype=np.float32)
    viewer_client.add_swept_tool("shank", positions, axes, profile, sections=16)
    obj = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "shank" in objects:
            obj = objects["shank"]
            break
    assert obj is not None, "swept tool never landed in the scene"
    assert obj["type"] == "Mesh"


@pytest.mark.browser
def test_set_draw_range_on_swept_tool(viewer_client, viewer_page):
    """set_draw_range reveals the swept tool body progressively along the path."""
    n = 30
    t = np.linspace(0, 1, n)
    positions = np.column_stack([t * 6 - 3, 0 * t, 0 * t]).astype(np.float32)
    axes = np.tile([0, 0, 1.0], (n, 1)).astype(np.float32)
    profile = np.array([[0, 0.4], [4.0, 0.4]], dtype=np.float32)
    viewer_client.add_swept_tool("shank", positions, axes, profile)
    viewer_client.set_draw_range("shank", 0.5)
    dr = None
    for _ in range(40):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "shank" in objects:
            dr = objects["shank"]["drawRange"]
            if abs(dr - 0.5) < 0.05:
                break
    assert dr is not None and abs(dr - 0.5) < 0.05, (
        f"expected drawRange ~0.5, got {dr!r}"
    )


def _two_triangle_glb() -> bytes:
    """Build a minimal valid GLB in memory: one mesh, one primitive, 4 verts,
    2 indexed triangles (6 indices). No external assets, no materials."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint16)
    bin_chunk = positions.tobytes() + indices.tobytes()
    bin_chunk += b"\x00" * (-len(bin_chunk) % 4)
    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 48, "target": 34962},
            {"buffer": 0, "byteOffset": 48, "byteLength": 12, "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {"bufferView": 1, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode()
    json_chunk += b" " * (-len(json_chunk) % 4)
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    return (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(json_chunk), 0x4E4F534A)
        + json_chunk
        + struct.pack("<II", len(bin_chunk), 0x004E4942)
        + bin_chunk
    )


@pytest.mark.browser
def test_set_draw_range_on_glb_model(viewer_client, viewer_page):
    """set_draw_range applies to GLB meshes loaded via add_model_binary: each
    descendant mesh is stamped isMesh/totalIndexCount after load and the model
    group dispatches the fraction per child (issue #104)."""
    viewer_client.add_model_binary("bellows", _two_triangle_glb(), format="glb")
    objects = {}
    for _ in range(60):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "bellows" in objects:
            break
    assert "bellows" in objects, "GLB model did not load"

    viewer_client.set_draw_range("bellows", 0.5)
    time.sleep(0.2)
    state = viewer_page.evaluate(
        "() => {"
        " const o = window.threejsViewer._objects.get('bellows');"
        " const meshes = o.userData.drawRangeMeshes;"
        " return {"
        "  isModelGroup: o.userData.isModelGroup === true,"
        "  nMeshes: meshes.length,"
        "  total: meshes[0].userData.totalIndexCount,"
        "  count: meshes[0].geometry.drawRange.count,"
        " };"
        "}"
    )
    assert state["isModelGroup"] is True
    assert state["nMeshes"] == 1
    assert state["total"] == 6
    assert state["count"] == 3  # half of the 6-index buffer

    # query_scene reports the fraction from the stamped children (a Group has
    # no geometry of its own).
    assert (
        abs(viewer_client.query_scene()["objects"]["bellows"]["drawRange"] - 0.5) < 0.05
    )

    # Full reveal (the unload_animation reset path uses the same dispatcher).
    viewer_client.set_draw_range("bellows", 1.0)
    time.sleep(0.2)
    count = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('bellows')"
        ".userData.drawRangeMeshes[0].geometry.drawRange.count"
    )
    assert count == 6


@pytest.mark.browser
def test_binary_draw_ranges_channel_on_glb_model(viewer_client, viewer_page):
    """The binary `draw_ranges` animation channel (set_draw_range_data) drives
    the draw range of a GLB model group — a DIFFERENT code path
    (makeChannelApply.draw_ranges) from the `set_draw_range` message
    (_setDrawRange), both wired for isModelGroup in issue #104."""
    viewer_client.add_model_binary("bellows", _two_triangle_glb(), format="glb")
    objects = {}
    for _ in range(60):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "bellows" in objects:
            break
    assert "bellows" in objects, "GLB model did not load"

    n_frames = 11
    anim = Animation(loop=False)
    anim.set_frame_times(np.linspace(0, 1.0, n_frames, dtype=np.float32))
    # Values ramp 0 -> 1 so t=0.5 -> 0.5.
    ramp = np.linspace(0, 1, n_frames, dtype=np.float32).reshape(n_frames, 1)
    anim.set_draw_range_data(["bellows"], ramp)
    viewer_client.load_animation(anim, autoplay=False)
    loaded = False
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._animation != null"):
            loaded = True
            break
    assert loaded, "animation never loaded"

    # Seek to mid-animation; the channel applier must halve the child mesh's
    # 6-index buffer.
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(0.5)")
    count = None
    for _ in range(40):
        time.sleep(0.05)
        count = viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('bellows')"
            ".userData.drawRangeMeshes[0].geometry.drawRange.count"
        )
        if count == 3:
            break
    assert count == 3, f"expected child drawRange.count 3 at t=0.5, got {count!r}"

    # unload restores the full buffer on the stamped child.
    viewer_client.unload_animation()
    time.sleep(0.2)
    count = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('bellows')"
        ".userData.drawRangeMeshes[0].geometry.drawRange.count"
    )
    assert count == 6


def _scale_animated_glb() -> bytes:
    """The `_two_triangle_glb` mesh plus one embedded animation clip: a
    2-second LINEAR scale track on the (named) mesh node, keyframes
    scale=0.059 at t=0 and scale=0.857 at t=2 (mirroring the compressed ->
    extended bellows clips from issue #135). The node itself carries NO
    scale property, so its authored bind pose is scale 1.0 — distinct from
    every keyframe, which lets tests tell "bind pose held" apart from
    "bound to t=0"."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([0, 1, 2, 0, 2, 3], dtype=np.uint16)
    times = np.array([0.0, 2.0], dtype=np.float32)
    scales = np.array([[0.059] * 3, [0.857] * 3], dtype=np.float32)
    bin_chunk = positions.tobytes() + indices.tobytes()
    bin_chunk += b"\x00" * (-len(bin_chunk) % 4)  # 4-align the float views
    times_off = len(bin_chunk)
    bin_chunk += times.tobytes()
    scales_off = len(bin_chunk)
    bin_chunk += scales.tobytes()
    bin_chunk += b"\x00" * (-len(bin_chunk) % 4)
    gltf = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "anode"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "animations": [
            {
                "samplers": [{"input": 2, "output": 3, "interpolation": "LINEAR"}],
                "channels": [{"sampler": 0, "target": {"node": 0, "path": "scale"}}],
            }
        ],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 48, "target": 34962},
            {"buffer": 0, "byteOffset": 48, "byteLength": 12, "target": 34963},
            {"buffer": 0, "byteOffset": times_off, "byteLength": 8},
            {"buffer": 0, "byteOffset": scales_off, "byteLength": 24},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {"bufferView": 1, "componentType": 5123, "count": 6, "type": "SCALAR"},
            {
                "bufferView": 2,
                "componentType": 5126,
                "count": 2,
                "type": "SCALAR",
                "min": [0.0],
                "max": [2.0],
            },
            {"bufferView": 3, "componentType": 5126, "count": 2, "type": "VEC3"},
        ],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode()
    json_chunk += b" " * (-len(json_chunk) % 4)
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    return (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(json_chunk), 0x4E4F534A)
        + json_chunk
        + struct.pack("<II", len(bin_chunk), 0x004E4942)
        + bin_chunk
    )


def _load_animated_glb(viewer_client, obj_id="anim"):
    viewer_client.add_model_binary(obj_id, _scale_animated_glb(), format="glb")
    objects = {}
    for _ in range(60):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if obj_id in objects:
            return objects
    raise AssertionError("animated GLB did not load")


def _node_scale(viewer_page, obj_id="anim"):
    return viewer_page.evaluate(
        f"() => window.threejsViewer._objects.get('{obj_id}').getObjectByName('anode').scale.x"
    )


def _wait_for_scale(viewer_page, expected, obj_id="anim", tol=1e-3):
    scale = None
    for _ in range(40):
        time.sleep(0.05)
        scale = _node_scale(viewer_page, obj_id)
        if abs(scale - expected) < tol:
            return scale
    raise AssertionError(f"expected node scale ~{expected}, got {scale!r}")


@pytest.mark.browser
def test_animated_glb_holds_bind_pose_until_driven(viewer_client, viewer_page):
    """An animated GLB must NOT deform on load (issue #135): the mixer's
    actions are created but not played, so the authored bind pose (scale 1.0,
    no keyframe has that value) holds until the first clip-drive message.
    set_clip_progress then maps 0.0 -> the t=0 keyframe and 1.0 -> the end
    keyframe (not wrapped back to 0 by LoopRepeat)."""
    objects = _load_animated_glb(viewer_client)

    # Bind pose held: 1.0, NOT the t=0 keyframe (0.059) the old eager
    # play()+setTime(0) statically bound.
    assert abs(_node_scale(viewer_page) - 1.0) < 1e-6

    # query_scene reports the clip durations for discovery (additive field).
    assert objects["anim"].get("clipDurations") == [2.0]

    viewer_client.set_clip_progress("anim", 0.0)
    _wait_for_scale(viewer_page, 0.059)
    viewer_client.set_clip_progress("anim", 1.0)
    _wait_for_scale(viewer_page, 0.857)
    # Out-of-range input clamps to [0, 1].
    viewer_client.set_clip_progress("anim", -3.0)
    _wait_for_scale(viewer_page, 0.059)


@pytest.mark.browser
def test_set_clip_progress_maps_to_clip_duration(viewer_client, viewer_page):
    """set_clip_progress(0.5) seeks to 0.5 * the clip's own duration (2 s ->
    t=1 s -> mid pose), i.e. the same pose as set_clip_time(id, 1.0) — and a
    driven model behaves exactly like the pre-#135 eager bind thereafter."""
    _load_animated_glb(viewer_client)

    viewer_client.set_clip_progress("anim", 0.5)
    _wait_for_scale(viewer_page, (0.059 + 0.857) / 2)  # t=1.0 of a 2 s clip

    # Absolute-seconds seek still works identically once driven.
    viewer_client.set_clip_time("anim", 0.0)
    _wait_for_scale(viewer_page, 0.059)
    viewer_client.set_clip_time("anim", 1.0)
    _wait_for_scale(viewer_page, (0.059 + 0.857) / 2)


@pytest.mark.browser
def test_set_clip_time_clamps_at_clip_end(viewer_client, viewer_page):
    """set_clip_time(duration) lands on the END pose (issue #143): the
    LoopRepeat actions used to wrap `time == duration` modulo the clip back
    to the t=0 pose, snapping a fully-driven drag chain to fully-compressed.
    Absolute seeks now clamp per clip to [0, duration): past-the-end holds
    the end pose, negative holds the start pose."""
    _load_animated_glb(viewer_client)

    viewer_client.set_clip_time("anim", 2.0)  # exactly the clip duration
    _wait_for_scale(viewer_page, 0.857)  # end pose, NOT wrapped to 0.059
    viewer_client.set_clip_time("anim", 5.0)  # past the end: still end pose
    _wait_for_scale(viewer_page, 0.857)
    viewer_client.set_clip_time("anim", -1.0)  # before the start: start pose
    _wait_for_scale(viewer_page, 0.059)


@pytest.mark.browser
def test_binary_clip_times_channel_drives_deferred_mixer(viewer_client, viewer_page):
    """The binary clip_times animation channel is a first drive too: applying
    it to a freshly-loaded (bind-pose-held) model activates the deferred
    actions and seeks the clip, exactly as before issue #135."""
    _load_animated_glb(viewer_client)
    assert abs(_node_scale(viewer_page) - 1.0) < 1e-6  # still bind pose

    anim = Animation(loop=False)
    anim.set_frame_times(np.array([0.0, 2.0], dtype=np.float32))
    # Clip time ramps 0 -> 2 s with the playhead.
    anim.set_clip_time_data(["anim"], np.array([[0.0], [2.0]]))
    viewer_client.load_animation(anim, autoplay=False)
    loaded = False
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._animation != null"):
            loaded = True
            break
    assert loaded, "animation never loaded"

    viewer_page.evaluate("() => window.threejsViewer._seekToTime(1.0)")
    _wait_for_scale(viewer_page, (0.059 + 0.857) / 2)  # clip time 1.0 of 2 s

    # Sweeping the channel to exactly the clip duration lands on the end
    # pose instead of wrapping to t=0 (issue #143).
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(2.0)")
    _wait_for_scale(viewer_page, 0.857)


def _set_local_y(viewer_page, obj_id, y):
    """Move an object's own local transform directly, standing in for a drag /
    streamed transform update — bind_clip only cares about the *value*, not how
    it got there."""
    viewer_page.evaluate(
        f"(y) => {{ window.threejsViewer._objects.get('{obj_id}').position.y = y; }}",
        y,
    )


@pytest.mark.browser
def test_bind_clip_tracks_source_transform_live(viewer_client, viewer_page):
    """bind_clip (issue #225): once bound, moving the source object's own local
    transform drives the target's clip every render frame with no further WS
    message — no set_clip_time/set_clip_progress call in this test at all."""
    _load_animated_glb(viewer_client)
    viewer_client.add_box("carriage", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('carriage')")

    viewer_client.bind_clip(
        "anim",
        source_id="carriage",
        channel="translation.y",
        from_value=0.0,
        to_value=2.0,
    )

    _set_local_y(viewer_page, "carriage", 0.0)
    _wait_for_scale(viewer_page, 0.059)  # t=0 keyframe

    _set_local_y(viewer_page, "carriage", 2.0)
    _wait_for_scale(viewer_page, 0.857)  # t=1 keyframe

    _set_local_y(viewer_page, "carriage", 1.0)
    _wait_for_scale(viewer_page, (0.059 + 0.857) / 2)  # midpoint, no message sent

    # Past to_value clamps to the end pose by default.
    _set_local_y(viewer_page, "carriage", 5.0)
    _wait_for_scale(viewer_page, 0.857)


@pytest.mark.browser
def test_unbind_clip_restores_imperative_push(viewer_client, viewer_page):
    """unbind_clip stops the live tracking and restores the plain
    set_clip_time/set_clip_progress push path for the same object."""
    _load_animated_glb(viewer_client)
    viewer_client.add_box("carriage", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('carriage')")

    viewer_client.bind_clip(
        "anim",
        source_id="carriage",
        channel="translation.y",
        from_value=0.0,
        to_value=2.0,
    )
    _set_local_y(viewer_page, "carriage", 2.0)
    _wait_for_scale(viewer_page, 0.857)

    viewer_client.unbind_clip("anim")
    # Moving the (now unbound) source no longer touches the clip.
    _set_local_y(viewer_page, "carriage", 0.0)
    frames(viewer_page, 4)
    assert abs(_node_scale(viewer_page) - 0.857) < 1e-3, (
        "clip kept tracking the source after unbind_clip"
    )

    # The imperative path works again on the same object.
    viewer_client.set_clip_progress("anim", 0.0)
    _wait_for_scale(viewer_page, 0.059)


@pytest.mark.browser
def test_bind_clip_survives_readd_and_reads_matrix_sources(viewer_client, viewer_page):
    """A binding survives a same-id re-add of its target (whose new mixer must
    not be dropped by the re-add), follows a source whose pose is written as a
    matrix (animation channels, follow paths), and is dropped by clear()."""
    _load_animated_glb(viewer_client)
    viewer_client.add_box("carriage", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('carriage')")
    viewer_client.bind_clip(
        "anim",
        source_id="carriage",
        channel="translation.y",
        from_value=0.0,
        to_value=2.0,
    )
    _set_local_y(viewer_page, "carriage", 2.0)
    _wait_for_scale(viewer_page, 0.857)

    # Re-push the target under the same id: the binding keeps driving it.
    _load_animated_glb(viewer_client)
    _wait_for(viewer_page, "() => window.threejsViewer._mixers.has('anim')")
    _set_local_y(viewer_page, "carriage", 0.0)
    _wait_for_scale(viewer_page, 0.059)

    # A matrix-driven source (matrixAutoUpdate off, position left stale).
    viewer_page.evaluate(
        """() => {
            const o = window.threejsViewer._objects.get('carriage');
            o.matrixAutoUpdate = false;
            o.matrix.makeTranslation(0, 1, 0);
        }"""
    )
    _wait_for_scale(viewer_page, (0.059 + 0.857) / 2)

    viewer_client.clear()
    _wait_for(viewer_page, "() => window.threejsViewer._clipBindings.size === 0")


@pytest.mark.browser
def test_clear_scene(viewer_client, viewer_page):
    """clear() removes all objects."""
    viewer_client.add_box("a")
    viewer_client.add_sphere("b")
    settle(viewer_client)
    viewer_client.clear()
    settle(viewer_client)
    objects = viewer_client.query_scene()["objects"]
    assert "a" not in objects
    assert "b" not in objects


@pytest.mark.browser
def test_unload_animation_resets_draw_range(viewer_client, viewer_page):
    """unload_animation() resets draw ranges to full."""
    # Use a real mesh so draw_range metadata (userData.isMesh, totalIndexCount) is set
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([0, 1, 2], dtype=np.uint32)
    viewer_client.add_mesh("m1", positions, indices)
    time.sleep(0.3)  # wait for HTTP fetch of binary mesh data
    anim = Animation(
        frames=[
            Frame(time=0, transforms={}, draw_ranges={"m1": 0.5}),
            Frame(time=1, transforms={}, draw_ranges={"m1": 0.5}),
        ],
        loop=False,
    )
    viewer_client.load_animation(anim)
    # Wait for async HTTP animation load to complete
    for _ in range(20):
        settle(viewer_client)
        result = viewer_client.query_scene()
        if result["meta"]["animation"]["playing"]:
            break
    assert result["meta"]["animation"]["playing"] is True, "Animation did not start"
    viewer_client.unload_animation()
    settle(viewer_client)
    result = viewer_client.query_scene()
    assert result["objects"]["m1"]["drawRange"] == 1.0


def _get_animation_time(page):
    return page.evaluate("() => window.threejsViewer._animationTime")


def _is_playing(page):
    return page.evaluate("() => window.threejsViewer._animationPlaying")


def _has_animation(page):
    return page.evaluate("() => window.threejsViewer._animation != null")


def _get_animation_duration(page):
    return page.evaluate(
        "() => window.threejsViewer._animation ? window.threejsViewer._animation.duration : null"
    )


def _wait_for_animation_loaded(page, timeout_s=10.0):
    """Block until the viewer has an animation attached; raise on timeout.

    Works for both autoplay=True and autoplay=False, since it only checks
    for animation presence — not whether it's playing.
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _has_animation(page):
            return
        time.sleep(0.05)
    raise AssertionError(f"animation did not load within {timeout_s:.2f}s")


def _wait_for_animation_duration(page, expected, timeout_s=10.0):
    """Block until the loaded animation reports the expected duration."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _get_animation_duration(page) == expected:
            return
        time.sleep(0.05)
    raise AssertionError(
        f"animation swap to duration={expected} did not land within "
        f"{timeout_s:.2f}s (saw duration={_get_animation_duration(page)})"
    )


@pytest.mark.browser
def test_swap_preserves_playhead_and_play_state(viewer_client, viewer_page):
    """Swapping animations preserves playhead time and play state."""
    viewer_client.add_box("sbox")
    time.sleep(0.1)
    anim_a = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=5, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim_a)
    _wait_for_animation_loaded(viewer_page)
    # Pause first so the playhead doesn't drift between seek and swap.
    viewer_client.pause_animation()
    time.sleep(0.1)
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(2.5)")
    assert _is_playing(viewer_page) is False
    assert abs(_get_animation_time(viewer_page) - 2.5) < 1e-6

    anim_b = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=10, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim_b)
    _wait_for_animation_duration(viewer_page, 10)
    assert _is_playing(viewer_page) is False, "paused state not preserved on swap"
    assert abs(_get_animation_time(viewer_page) - 2.5) < 1e-6, (
        "playhead not preserved on swap"
    )

    # Resume, swap again, and verify playing state is preserved too.
    viewer_client.resume_animation()
    time.sleep(0.1)
    assert _is_playing(viewer_page) is True
    viewer_client.load_animation(anim_a)
    _wait_for_animation_duration(viewer_page, 5)
    assert _is_playing(viewer_page) is True, "playing state not preserved on swap"


@pytest.mark.browser
def test_restart_resets_to_zero(viewer_client, viewer_page):
    """load_animation(restart=True) resets playhead to 0 on a swap."""
    viewer_client.add_box("rbox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=5, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim)
    _wait_for_animation_loaded(viewer_page)
    # Pause so the playhead doesn't drift between seek and the restart swap.
    viewer_client.pause_animation()
    time.sleep(0.1)
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(3.0)")
    assert abs(_get_animation_time(viewer_page) - 3.0) < 1e-6

    # autoplay=False keeps the restart deterministic — playhead sits at 0.0
    # instead of advancing from 0 the moment the animation reloads.
    viewer_client.load_animation(anim, restart=True, autoplay=False)
    # Wait for the restart to land (playhead snaps back to 0, still paused).
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if (
            _is_playing(viewer_page) is False
            and _get_animation_time(viewer_page) == 0.0
        ):
            break
        time.sleep(0.05)
    assert _is_playing(viewer_page) is False, (
        "autoplay=False should keep restart paused"
    )
    assert _get_animation_time(viewer_page) == 0.0, "restart did not reset playhead"


@pytest.mark.browser
def test_autoplay_false_loads_paused(viewer_client, viewer_page):
    """load_animation(autoplay=False) loads paused on first-load."""
    viewer_client.add_box("abox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=1, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(viewer_page)
    assert _is_playing(viewer_page) is False, "autoplay=False still started playing"


@pytest.mark.browser
def test_initial_time_end_lands_at_duration(viewer_client, viewer_page):
    """load_animation(initial_time='end', autoplay=False) parks playhead at duration."""
    viewer_client.add_box("ebox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=5, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False, initial_time="end")
    _wait_for_animation_loaded(viewer_page)
    # Playhead should snap to duration immediately, no t=0 flash.
    assert _is_playing(viewer_page) is False
    assert abs(_get_animation_time(viewer_page) - 5.0) < 1e-6, (
        f"expected playhead at 5.0, got {_get_animation_time(viewer_page)}"
    )


@pytest.mark.browser
def test_initial_time_numeric_seek(viewer_client, viewer_page):
    """load_animation(initial_time=2.5) lands at 2.5s on first load."""
    viewer_client.add_box("nbox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=5, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False, initial_time=2.5)
    _wait_for_animation_loaded(viewer_page)
    assert abs(_get_animation_time(viewer_page) - 2.5) < 1e-6


@pytest.mark.browser
def test_loop_override_false_holds_at_end(viewer_client, viewer_page):
    """load_animation(loop=False) disables looping even when the Animation is loop=True."""
    viewer_client.add_box("lbox")
    time.sleep(0.1)
    # Animation is baked with loop=True — the kwarg must override.
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=0.5, transforms={})],
        loop=True,
    )
    viewer_client.load_animation(anim, loop=False, initial_time="end")
    _wait_for_animation_loaded(viewer_page)
    # Playhead starts at duration; with loop override=False it should not wrap.
    # Wait past the duration and verify we're still holding at 0.5 (not at 0).
    time.sleep(0.5)
    t = _get_animation_time(viewer_page)
    assert abs(t - 0.5) < 0.1, (
        f"loop=False override failed: playhead at {t} instead of holding at 0.5"
    )


@pytest.mark.browser
def test_nonfinite_matrix_holds_last_good_pose(viewer_client, viewer_page):
    """A NaN keyframe must not make the object vanish (issue #162).

    A single non-finite element poisons matrixWorld for the whole subtree and
    three.js drops the object outright. The guard skips the bad matrix, so the
    object stays visible at its last good pose.
    """
    viewer_client.add_box("nanbox")
    settle(viewer_client)
    eye = np.eye(4, dtype=np.float32).flatten(order="F")
    data = np.tile(eye, (3, 1, 1)).astype(np.float32)  # (3 frames, 1 obj, 16)
    data[1, 0, 12] = 5.0  # x = 5 at t=1 — the last good pose
    data[2, 0, :] = np.nan  # poisoned keyframe at t=2
    anim = Animation(loop=False)
    anim.set_frame_times(np.array([0.0, 1.0, 2.0]))
    anim.set_transform_data(["nanbox"], data)
    viewer_client.load_animation(anim, autoplay=False, initial_time=1.0)
    _wait_for_animation_loaded(viewer_page)
    frames(viewer_page)
    assert _world_position(viewer_page, "nanbox") == pytest.approx(
        [5.0, 0.0, 0.0], abs=1e-4
    ), "setup: object should sit at x=5 on the last good keyframe"

    # Between the good and the NaN keyframe the lerp result is NaN...
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(1.5)")
    frames(viewer_page)
    pos = _world_position(viewer_page, "nanbox")
    assert all(math.isfinite(c) for c in pos), f"NaN leaked into matrixWorld: {pos}"
    assert pos == pytest.approx([5.0, 0.0, 0.0], abs=1e-4)

    # ...and landing exactly on the NaN keyframe holds it too.
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(2.0)")
    frames(viewer_page)
    pos = _world_position(viewer_page, "nanbox")
    assert all(math.isfinite(c) for c in pos), f"NaN leaked into matrixWorld: {pos}"
    assert pos == pytest.approx([5.0, 0.0, 0.0], abs=1e-4)

    # The object is still in the scene and visible (not dropped by three.js).
    state = viewer_page.evaluate(
        "() => { const o = window.threejsViewer._objects.get('nanbox');"
        " return { visible: o.visible,"
        "          finite: o.matrix.elements.every(Number.isFinite),"
        "          warned: !!o.userData.__warnedNonFiniteMatrix }; }"
    )
    assert state["visible"] is True
    assert state["finite"] is True
    assert state["warned"] is True, "expected the one-time non-finite warning"


@pytest.mark.browser
def test_pause_and_resume_animation(viewer_client, viewer_page):
    """pause_animation() / resume_animation() toggle meta.animation.playing."""
    viewer_client.add_box("pbox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=1, transforms={})],
        loop=True,
    )
    viewer_client.load_animation(anim)
    _wait_for_animation_loaded(viewer_page)
    # Autoplay default is True, so the animation should be playing after load.
    deadline = time.time() + 2.0
    while time.time() < deadline and not _is_playing(viewer_page):
        settle(viewer_client)
    assert viewer_client.query_scene()["meta"]["animation"]["playing"] is True

    viewer_client.pause_animation()
    settle(viewer_client)
    assert viewer_client.query_scene()["meta"]["animation"]["playing"] is False

    viewer_client.resume_animation()
    settle(viewer_client)
    assert viewer_client.query_scene()["meta"]["animation"]["playing"] is True


@pytest.mark.browser
def test_clear_resets_animation_state(viewer_client, viewer_page):
    """clear() resets animation state."""
    viewer_client.add_box("obj1")
    time.sleep(0.1)
    anim = Animation(
        frames=[
            Frame(time=0, transforms={}),
            Frame(time=1, transforms={}),
        ],
        loop=True,
    )
    viewer_client.load_animation(anim)
    # Wait for async HTTP animation load to complete
    for _ in range(20):
        settle(viewer_client)
        result = viewer_client.query_scene()
        if result["meta"]["animation"]["playing"]:
            break
    assert result["meta"]["animation"]["playing"] is True, "Animation did not start"
    viewer_client.clear()
    settle(viewer_client)
    result = viewer_client.query_scene()
    assert result["meta"]["animation"]["playing"] is False


@pytest.mark.browser
def test_handle_message_dispatches_without_websocket(viewer_client, viewer_page):
    """`viewer.handleMessage(data)` is the public, WS-decoupled control-message
    entry point (issue #71). Feeding a message straight in — no WebSocket frame —
    must mutate the scene exactly as an `onmessage` would, so an embedder can drive
    the viewer from local/static data with `{ autoConnect: false }`. We call it in
    the browser directly, bypassing the socket, and assert the object appears; a
    delete_object then removes it. Query messages (`list_objects`) must not throw
    when dispatched this way — `_reply()` guards the send."""
    present = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.handleMessage({ type: 'add_group', id: 'hm_group' });
            // A query message must be safe to dispatch directly (routes via _reply).
            v.handleMessage({ type: 'list_objects', requestId: 1 });
            return v._objects.has('hm_group');
        }"""
    )
    assert present is True

    removed = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.handleMessage({ type: 'delete_object', id: 'hm_group' });
            return v._objects.has('hm_group');
        }"""
    )
    assert removed is False


@pytest.mark.browser
def test_load_progress_and_assets_loaded_hooks(viewer_client, viewer_page):
    """Issue #163: `viewer.onLoadProgress(cb)` / `viewer.onAssetsLoaded(cb)` /
    `viewer.getLoadState()` are the public replacement for polling the private
    `_pendingFetches` counter. Progress fires on every fetch start and end with
    the running batch counters; assets-loaded fires when the batch drains AND
    the producer has sent `mark_assets_complete` — and, crucially, it must fire
    on the direct `handleMessage()` path with no WebSocket, which the old
    WS-OPEN gate on `_maybeNotifyAssetsLoaded` blocked. Both return an
    unsubscribe fn. Two 404 blob fetches drive the counters (the fetch is
    balanced in a finally block regardless of the HTTP status)."""
    url = f"http://{viewer_client.host}:{viewer_client._http_port}/no_such_blob"
    started = viewer_page.evaluate(
        """(url) => {
            const v = window.threejsViewer;
            window.__progress = [];
            window.__complete = [];
            window.__offProgress = v.onLoadProgress((s) => window.__progress.push(s));
            window.__offComplete = v.onAssetsLoaded((s) => window.__complete.push(s));
            // Detach the socket: the embedder case is a page with no WS at all.
            window.__ws = v._ws;
            v._ws = null;
            v.handleMessage({ type: 'add_model_binary', id: 'lp_a', format: 'glb', blob_url: url });
            v.handleMessage({ type: 'add_model_binary', id: 'lp_b', format: 'glb', blob_url: url });
            return v.getLoadState();
        }""",
        url,
    )
    # Two fetches registered synchronously: the batch total counts what has
    # been *seen*, and nothing has landed yet.
    assert started == {"loaded": 0, "total": 2, "pending": 2, "assetsComplete": False}

    for _ in range(100):
        viewer_page.wait_for_timeout(100)
        if (
            viewer_page.evaluate("() => window.threejsViewer.getLoadState().pending")
            == 0
        ):
            break

    result = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const drained = v.getLoadState();
            const completeBeforeMark = window.__complete.length;
            // The completion marker, fed straight in with no socket open.
            v.handleMessage({ type: 'mark_assets_complete' });
            const afterMark = window.__complete.slice();
            window.__offProgress();
            window.__offComplete();
            v.handleMessage({ type: 'mark_assets_complete' });
            const progressCount = window.__progress.length;
            v.handleMessage({ type: 'add_model_binary', id: 'lp_c', format: 'glb',
                              blob_url: 'http://127.0.0.1:1/nope' });
            return {
                drained,
                completeBeforeMark,
                afterMark,
                progressCount,
                progressAfterUnsub: window.__progress.length,
                completeAfterUnsub: window.__complete.length,
                progress: window.__progress,
            };
        }"""
    )
    assert result["drained"] == {
        "loaded": 2,
        "total": 2,
        "pending": 0,
        "assetsComplete": False,
    }
    # Four progress events: start, start, end, end.
    assert result["progressCount"] == 4
    assert [
        (p["loaded"], p["total"], p["pending"]) for p in result["progress"][:4]
    ] == [
        (0, 1, 1),
        (0, 2, 2),
        (1, 2, 1),
        (2, 2, 0),
    ]
    # No completion until the producer says the stream is done.
    assert result["completeBeforeMark"] == 0
    assert len(result["afterMark"]) == 1
    assert result["afterMark"][0]["assetsComplete"] is True
    # Unsubscribe stops both hooks.
    assert result["completeAfterUnsub"] == 1
    assert result["progressAfterUnsub"] == 4

    viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v._ws = window.__ws;
            v._assetsComplete = false;
            v.handleMessage({ type: 'delete_object', id: 'lp_a' });
            v.handleMessage({ type: 'delete_object', id: 'lp_b' });
            v.handleMessage({ type: 'delete_object', id: 'lp_c' });
        }"""
    )


@pytest.mark.browser
def test_wait_for_assets_replies_to_every_marker(viewer_client, viewer_page):
    """`assets_loaded` is a reply, not a one-shot event, and must not be
    deduplicated on the "nothing changed since last time" reasoning.

    wait_for_assets() clears its event, sends mark_assets_complete and blocks
    until the viewer answers. A script that stages its scene in two passes
    calls it twice with no new assets in between — suppressing the second
    reply would hang it forever (up to the timeout).
    """
    viewer_client.add_box("wfa", width=1.0, height=1.0, depth=1.0)
    viewer_client.wait_for_assets(timeout=15, disconnect=False)
    # Second pass, deliberately with no new assets: still must be answered.
    viewer_client.wait_for_assets(timeout=15, disconnect=False)
    # And once more after actual new work, the ordinary case.
    viewer_client.add_box("wfa2", width=1.0, height=1.0, depth=1.0)
    viewer_client.wait_for_assets(timeout=15, disconnect=False)
    assert "wfa2" in viewer_client.query_scene()["objects"]
    viewer_client.delete("wfa")
    viewer_client.delete("wfa2")


@pytest.mark.browser
def test_on_unknown_message_hook(viewer_client, viewer_page):
    """`viewer.onUnknownMessage(cb)` (issue #145) is the sanctioned hook for
    application-defined message types: it fires from handleMessage's default
    branch with the parsed message (so it also covers the direct
    `handleMessage()` embedder path), suppresses the "Unknown message type"
    console.warn while registered, returns an unsubscribe function, and never
    fires for known message types."""
    result = viewer_page.evaluate(
        """async () => {
            const v = window.threejsViewer;
            const seen = [];
            const warns = [];
            const origWarn = console.warn;
            console.warn = (...args) => { warns.push(args.join(' ')); };
            try {
                const off = v.onUnknownMessage((data) => seen.push(data));
                // Unknown type: hook fires with the parsed payload, warn suppressed.
                await v.handleMessage({ type: 'totally_custom', payload: 42 });
                // Known type: must NOT fire the hook.
                await v.handleMessage({ type: 'add_group', id: 'unk_group' });
                const seenAfterKnown = seen.length;
                // Unsubscribe: hook stops firing, warn comes back.
                off();
                await v.handleMessage({ type: 'totally_custom_2' });
                return {
                    seen,
                    seenAfterKnown,
                    finalSeen: seen.length,
                    warns: warns.filter((w) => w.includes('Unknown message type')),
                };
            } finally {
                console.warn = origWarn;
                await v.handleMessage({ type: 'delete_object', id: 'unk_group' });
            }
        }"""
    )
    assert result["seen"] == [{"type": "totally_custom", "payload": 42}]
    assert result["seenAfterKnown"] == 1  # known types never fire the hook
    assert result["finalSeen"] == 1  # unsubscribe stops delivery
    # Warn suppressed while registered; restored after unsubscribe.
    assert result["warns"] == ["Unknown message type: 'totally_custom_2'"]


@pytest.mark.browser
def test_show_grid(viewer_client, viewer_page):
    """show_grid() toggles grid visibility."""
    settle(viewer_client)
    meta = viewer_client.query_scene()["meta"]
    # Grid is hidden by default
    assert meta["grid"]["visible"] is False

    viewer_client.show_grid(visible=True)
    settle(viewer_client)
    meta = viewer_client.query_scene()["meta"]
    assert meta["grid"]["visible"] is True

    viewer_client.show_grid(visible=False)
    settle(viewer_client)
    meta = viewer_client.query_scene()["meta"]
    assert meta["grid"]["visible"] is False


# --- Debug display cycles (M / N keys) ---


def _press_key(page, code):
    """Dispatch a keydown event on the viewer container."""
    page.evaluate(
        """(code) => {
            const el = window.threejsViewer.container;
            const evt = new KeyboardEvent('keydown', { code, bubbles: true });
            el.dispatchEvent(evt);
        }""",
        code,
    )


@pytest.mark.browser
def test_m_key_cycles_wireframe_mode(viewer_client, viewer_page):
    """M key cycles wireframe mode 0 → 1 → 2 → 0 across the whole scene."""
    viewer_client.add_box("wbox")
    settle(viewer_client)
    get_mode = "() => window.threejsViewer._shading.wireframeMode"
    assert viewer_page.evaluate(get_mode) == 0

    expected = [1, 2, 0]
    for want in expected:
        _press_key(viewer_page, "KeyM")
        time.sleep(0.05)
        assert viewer_page.evaluate(get_mode) == want

    # In combined mode (2), the box should have a wireframe overlay child.
    _press_key(viewer_page, "KeyM")  # back to 1
    _press_key(viewer_page, "KeyM")  # to 2
    frames(viewer_page)
    has_overlay = viewer_page.evaluate(
        """() => {
            const obj = window.threejsViewer._objects.get('wbox');
            const ov = obj.userData.wireframeOverlay;
            return !!(ov && ov.visible);
        }"""
    )
    assert has_overlay


@pytest.mark.browser
def test_n_key_cycles_shading_mode(viewer_client, viewer_page):
    """N key cycles shading debug mode 0 → 1 → 2 → 3 → 0."""
    viewer_client.add_sphere("sdebug")
    settle(viewer_client)
    get_mode = "() => window.threejsViewer._shading.shadingMode"
    assert viewer_page.evaluate(get_mode) == 0

    for want in [1, 2, 3, 0]:
        _press_key(viewer_page, "KeyN")
        frames(viewer_page)
        assert viewer_page.evaluate(get_mode) == want


@pytest.mark.browser
def test_m_and_n_compose(viewer_client, viewer_page):
    """M and N modes are independent and compose."""
    viewer_client.add_box("compose_box")
    settle(viewer_client)
    _press_key(viewer_page, "KeyM")  # wireframe = 1
    _press_key(viewer_page, "KeyN")  # shading = 1
    frames(viewer_page)
    state = viewer_page.evaluate(
        "() => ({w: window.threejsViewer._shading.wireframeMode, s: window.threejsViewer._shading.shadingMode})"
    )
    assert state == {"w": 1, "s": 1}


# --- ViewerControls ---


@pytest.mark.browser
def test_viewer_controls_installed(viewer_client, viewer_page):
    """ViewerControls is wired up with a writable target Vector3."""
    info = viewer_page.evaluate(
        """() => {
            const c = window.threejsViewer._controls;
            if (!c) return null;
            return {
                hasTarget: c.target && typeof c.target.x === 'number',
                hasUpdate: typeof c.update === 'function',
                mode: c.mode,
            };
        }"""
    )
    assert info is not None, "ViewerControls not installed"
    assert info["hasTarget"]
    assert info["hasUpdate"]
    assert info["mode"] in ("turntable", "free")


@pytest.mark.browser
def test_viewer_controls_target_move_does_not_move_camera(viewer_client, viewer_page):
    """The no-view-shift guarantee: moving target alone leaves the camera pose unchanged."""
    delta = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const c = v._controls;
            const cam = v._camera;
            const p0 = cam.position.clone();
            const q0 = cam.quaternion.clone();
            // Move the pivot target arbitrarily.
            c.target.set(5, -3, 2);
            c.update();
            const dp = cam.position.distanceTo(p0);
            const dq = Math.abs(1 - Math.abs(cam.quaternion.dot(q0)));
            return { dp, dq };
        }"""
    )
    assert delta["dp"] < 1e-6, delta
    assert delta["dq"] < 1e-6, delta


@pytest.mark.browser
def test_viewer_controls_r_key_toggles_orbit_mode(viewer_client, viewer_page):
    """R key toggles orbit mode between turntable and free."""
    start = viewer_page.evaluate("() => window.threejsViewer._controls.mode")
    _press_key(viewer_page, "KeyR")
    frames(viewer_page)
    after = viewer_page.evaluate("() => window.threejsViewer._controls.mode")
    assert after != start
    assert {start, after} == {"turntable", "free"}


# --- Framing honors visibility ---


@pytest.mark.browser
def test_reset_view_skips_invisible_objects(viewer_client, viewer_page):
    """Hidden objects must not pull the framing bbox.

    Setup: a tiny visible box near the origin and a huge hidden box far away.
    If resetView/frameAll honor `.visible`, the orbit target lands on the
    visible box's center, not the midpoint between the two.
    """
    viewer_client.add_box("near", width=0.1, height=0.1, depth=0.1, position=[0, 0, 0])
    viewer_client.add_box("far", width=2, height=2, depth=2, position=[100, 100, 100])
    viewer_client.set_visible("far", False)
    # query_scene round-trips through the WS, which guarantees the queued
    # add/set_visibility messages have been applied before we frame.
    objects = viewer_client.query_scene()["objects"]
    assert objects["far"]["visible"] is False

    # frameAll: target should be at origin (visible box center), not at (~50,50,50).
    target = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.frameAll();
            const t = v._controls.target;
            return { x: t.x, y: t.y, z: t.z };
        }"""
    )
    # Visible box center is the origin; the perspective fit may shift the
    # target sideways within the box (#287), never toward the hidden one.
    assert abs(target["x"]) < 0.02, target
    assert abs(target["y"]) < 0.02, target
    assert abs(target["z"]) < 0.02, target

    # resetView: same expectation — orbit target snaps to the visible content.
    target = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.resetView();
            const t = v._controls.target;
            return { x: t.x, y: t.y, z: t.z };
        }"""
    )
    assert abs(target["x"]) < 0.02, target
    assert abs(target["y"]) < 0.02, target
    assert abs(target["z"]) < 0.02, target

    # Re-show the hidden box: framing should now include it.
    viewer_client.set_visible("far", True)
    # query_scene round-trips through the WS to the browser, which guarantees
    # any preceding messages (the set_visibility above) have been processed.
    objects = viewer_client.query_scene()["objects"]
    assert objects["far"]["visible"] is True
    state = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const far = v._objects.get('far');
            const near = v._objects.get('near');
            v.frameAll();
            const t = v._controls.target;
            return {
                target: { x: t.x, y: t.y, z: t.z },
                farVisible: far ? far.visible : null,
                nearVisible: near ? near.visible : null,
                farPos: far ? { x: far.position.x, y: far.position.y, z: far.position.z } : null,
            };
        }"""
    )
    assert state["farVisible"] is True, state
    assert state["nearVisible"] is True, state
    # With both boxes visible, the bbox is ~([-0.05, 101], [-0.05, 101], [-0.05, 101])
    # so the center sits well above 40 on every axis.
    assert state["target"]["x"] > 40, state
    assert state["target"]["y"] > 40, state
    assert state["target"]["z"] > 40, state

    # Hide everything: empty-bbox path. resetView must fall through to the
    # origin-and-default-distance fallback without crashing.
    viewer_client.set_visible("near", False)
    viewer_client.set_visible("far", False)
    objects = viewer_client.query_scene()["objects"]
    assert objects["near"]["visible"] is False
    assert objects["far"]["visible"] is False
    target = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.resetView();
            const t = v._controls.target;
            return { x: t.x, y: t.y, z: t.z };
        }"""
    )
    assert abs(target["x"]) < 1e-3, target
    assert abs(target["y"]) < 1e-3, target
    assert abs(target["z"]) < 1e-3, target


# --- Framing excludes TransformControls gizmo helpers (issue #144) ---


@pytest.mark.browser
def test_frame_all_excludes_move_gizmo(viewer_client, viewer_page):
    """An attached move gizmo must not inflate frameAll bounds.

    The TransformControls helper carries a ~±50k drag plane whose *material*
    is invisible but whose object is visible, so the frameable-bounds
    traversal used to union it and fly the camera hundreds of km out.
    Covers both the primary interactive gizmo and a pinned add_gizmo extra
    (both live in the overlay `_gizmoScene`, which framing never walks).
    """
    viewer_client.add_box("box", width=1, height=1, depth=1, position=[0, 0, 0])
    viewer_client.enable_move_gizmo("box")
    viewer_client.add_gizmo("box")  # pinned extra gizmo leaks the same way
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.enabled && g.objectId === 'box' && g._extra.length === 1; }",
    )
    state = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v.frameAll();
            const bbox = v._collectFrameableBounds();
            const size = bbox.max.clone().sub(bbox.min);
            return {
                dist: v._camera.position.distanceTo(v._controls.target),
                size: { x: size.x, y: size.y, z: size.z },
                helperVisible: v._transformGizmo.helper.visible,
                primaryInOverlay: v._transformGizmo.helper.parent === v._gizmoScene,
                extraInOverlay: v._transformGizmo._extra[0].helper.parent === v._gizmoScene,
            };
        }"""
    )
    assert state["helperVisible"] is True, state
    assert state["primaryInOverlay"] is True, state
    assert state["extraInOverlay"] is True, state
    # The frameable bbox must span the 1-unit box, not the ~±50k gizmo plane.
    for axis in ("x", "y", "z"):
        assert 0.5 < state["size"][axis] < 2, state
    # Camera stays a few units out, not ~250 km.
    assert state["dist"] < 20, state


# --- update_polyline_colors round-trip ---


def _read_polyline_first_color(page, id_):
    return page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const start = obj.geometry.attributes.instanceColorStart;
            return { r: start.array[0], g: start.array[1], b: start.array[2] };
        }""",
        id_,
    )


@pytest.mark.browser
def test_update_polyline_colors_swaps_colors(viewer_client, viewer_page):
    """update_polyline_colors replaces the per-vertex colors on an existing polyline."""
    pts = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=np.float32)
    rgb_red = np.array([[1, 0, 0]] * 3, dtype=np.float32)
    viewer_client.add_polyline("pl_swap", pts, colors=rgb_red)
    # Polyline create is async (HTTP fetch); poll until the object exists.
    for _ in range(40):
        settle(viewer_client)
        if viewer_client.query_scene()["objects"].get("pl_swap"):
            break
    else:
        pytest.fail("polyline 'pl_swap' did not appear within 2s")
    before = _read_polyline_first_color(viewer_page, "pl_swap")
    assert abs(before["r"] - 1.0) < 1e-3
    assert before["g"] < 0.01

    rgb_blue = np.array([[0, 0, 1]] * 3, dtype=np.float32)
    viewer_client.update_polyline_colors("pl_swap", rgb_blue)
    # Color update is also async; poll for the swap to land.
    for _ in range(40):
        time.sleep(0.05)
        c = _read_polyline_first_color(viewer_page, "pl_swap")
        if c["b"] > 0.99 and c["r"] < 0.01:
            break
    else:
        pytest.fail(f"color swap on 'pl_swap' did not land within 2s; last={c}")
    after = _read_polyline_first_color(viewer_page, "pl_swap")
    assert after["r"] < 0.01, after
    assert abs(after["b"] - 1.0) < 1e-3, after


@pytest.mark.browser
def test_update_polyline_colors_superseded_fetch_does_not_repaint(
    viewer_client, viewer_page
):
    """Two quick recolours whose fetches finish out of order end on the newer
    colours: the older fetch is held back in the page so it would land last,
    and it is discarded quietly instead (issue #312)."""
    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))
    pts = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline(
        "pl_race", pts, colors=np.array([[1, 0, 0]] * 3, dtype=np.float32)
    )
    settle(viewer_client)
    # The first blob fetch waits 800 ms, later ones 50 ms.
    viewer_page.evaluate(
        """() => {
            const orig = window.fetch.bind(window);
            window.__origFetch = orig;
            let n = 0;
            window.fetch = (url, opts) => new Promise((resolve, reject) => {
                const wait = n++ === 0 ? 800 : 50;
                setTimeout(() => orig(url, opts).then(resolve, reject), wait);
            });
        }"""
    )
    try:
        viewer_client.update_polyline_colors(
            "pl_race", np.array([[0, 1, 0]] * 3, dtype=np.float32)
        )
        viewer_client.update_polyline_colors(
            "pl_race", np.array([[0, 0, 1]] * 3, dtype=np.float32)
        )
        settle(viewer_client)
        time.sleep(1.0)  # past the held-back fetch, in case it were still applied
        c = _read_polyline_first_color(viewer_page, "pl_race")
    finally:
        viewer_page.evaluate("() => { window.fetch = window.__origFetch; }")
    assert c["b"] > 0.99 and c["g"] < 0.01 and c["r"] < 0.01, c
    assert [m for m in messages if m[0] == "error"] == [], messages


@pytest.mark.browser
def test_update_polyline_colors_flips_material_when_no_initial_colors(
    viewer_client, viewer_page
):
    """If a polyline was created without per-vertex colors, the update must
    flip the material into vertex-color mode so the new colors are used."""
    pts = np.array([[0, 0, 0], [1, 0, 0]], dtype=np.float32)
    # Use a non-white base color: confirms the white-tint reset on flip.
    # If the base color stayed red, the green vertex colors would render
    # as black (red × green = 0).
    viewer_client.add_polyline("pl_noinit", pts, color=0xFF0000)
    for _ in range(40):
        settle(viewer_client)
        if viewer_client.query_scene()["objects"].get("pl_noinit"):
            break
    else:
        pytest.fail("polyline 'pl_noinit' did not appear within 2s")
    initial_vertex_colors = viewer_page.evaluate(
        "(id) => window.threejsViewer._objects.get(id).material.vertexColors",
        "pl_noinit",
    )
    assert initial_vertex_colors is False

    rgb = np.array([[0, 1, 0], [0, 1, 0]], dtype=np.float32)
    viewer_client.update_polyline_colors("pl_noinit", rgb)
    for _ in range(40):
        time.sleep(0.05)
        flipped = viewer_page.evaluate(
            "(id) => window.threejsViewer._objects.get(id).material.vertexColors",
            "pl_noinit",
        )
        if flipped:
            break
    else:
        pytest.fail("vertexColors flip on 'pl_noinit' did not land within 2s")
    assert flipped is True
    # Material's base color must be white after the flip — otherwise the
    # vertex green would be tinted/zeroed by the prior 0xFF0000 base.
    base_color = viewer_page.evaluate(
        "(id) => window.threejsViewer._objects.get(id).material.color.getHex()",
        "pl_noinit",
    )
    assert base_color == 0xFFFFFF, hex(base_color)
    color = _read_polyline_first_color(viewer_page, "pl_noinit")
    assert color["r"] < 0.01, color
    assert abs(color["g"] - 1.0) < 1e-3, color


# --- Orbit / P / Home button stack (issue #190) ---


@pytest.mark.browser
def test_view_buttons_stack_left_of_gimbal(viewer_client, viewer_page):
    """Orbit mode, P and Home sit in one vertical column left of the axis-bubble
    cluster, top to bottom, all the same size. Home used to be centred in
    the 128x128 ViewHelper square, in the middle of the six axis bubbles.
    The column may overlap the square's outer margin (the bubbles orbit its
    centre), so the guard is the square's left quarter, not its edge."""
    viewer_page.set_viewport_size({"width": 1000, "height": 700})
    frames(viewer_page)
    r = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const rect = (sel) => {
                const b = v.el.querySelector(sel).getBoundingClientRect();
                return {left: b.left, right: b.right, top: b.top,
                        bottom: b.bottom, width: b.width, height: b.height};
            };
            const dom = v._renderer.domElement.getBoundingClientRect();
            const dim = v._gizmoDim;
            return {
                orbit: rect('.tjsv-view-orbit'),
                proj: rect('.tjsv-view-proj'),
                home: rect('.tjsv-view-home'),
                gimbal: {left: dom.right - dim, top: dom.bottom - dim,
                         right: dom.right, bottom: dom.bottom},
            };
        }"""
    )
    orbit, proj, home, gimbal = r["orbit"], r["proj"], r["home"], r["gimbal"]
    for name, b in (("orbit", orbit), ("proj", proj), ("home", home)):
        assert abs(b["width"] - 28) < 1 and abs(b["height"] - 28) < 1, (name, b)
        clear_of_bubbles = gimbal["left"] + (gimbal["right"] - gimbal["left"]) / 4
        assert b["right"] <= clear_of_bubbles, f"{name} reaches the bubbles: {r}"
        assert b["bottom"] <= gimbal["bottom"] + 1, f"{name} below the gimbal: {r}"
    # One column: same left edge, ordered orbit above P above Home, no overlap.
    assert (
        abs(orbit["left"] - proj["left"]) < 1 and abs(proj["left"] - home["left"]) < 1
    ), r
    assert orbit["bottom"] <= proj["top"] + 1, r
    assert proj["bottom"] <= home["top"] + 1, r
    # Vertically centred on the gimbal square, level with the bubble cluster.
    column_mid = (orbit["top"] + home["bottom"]) / 2
    gimbal_mid = (gimbal["top"] + gimbal["bottom"]) / 2
    assert abs(column_mid - gimbal_mid) <= 2, (column_mid, gimbal_mid, r)


@pytest.mark.browser
def test_orbit_button_toggles_mode(viewer_client, viewer_page):
    """The orbit-mode button at the top of the stack flips turntable <-> free
    like the R key, and always shows the current mode (data-mode, `.free`
    accent, tooltip, and which glyph is displayed). The R key drives the same
    indicator, so a keyboard flip updates the button too."""
    frames(viewer_page)

    def snap():
        return viewer_page.evaluate(
            """() => {
                const v = window.threejsViewer;
                const b = v.el.querySelector('.tjsv-view-orbit');
                const shown = (sel) =>
                    getComputedStyle(b.querySelector(sel)).display !== 'none';
                return {
                    mode: v._orbitMode,
                    data: b.dataset.mode,
                    free: b.classList.contains('free'),
                    title: b.title,
                    turntableGlyph: shown('.tjsv-orbit-glyph-turntable'),
                    freeGlyph: shown('.tjsv-orbit-glyph-free'),
                };
            }"""
        )

    start = snap()
    assert start["mode"] == start["data"]
    assert start["free"] == (start["mode"] == "free")
    assert start["turntableGlyph"] != start["freeGlyph"]

    viewer_page.click(".tjsv-view-orbit")
    after_click = snap()
    assert after_click["mode"] != start["mode"]
    assert after_click["data"] == after_click["mode"]
    assert after_click["free"] == (after_click["mode"] == "free")
    assert after_click["turntableGlyph"] == (after_click["mode"] == "turntable")
    assert after_click["freeGlyph"] == (after_click["mode"] == "free")
    assert after_click["title"] != start["title"]
    expected_word = "Free" if after_click["mode"] == "free" else "Turntable"
    assert after_click["title"].startswith(f"Orbit: {expected_word}")

    _press_key(viewer_page, "KeyR")
    after_key = snap()
    assert after_key["mode"] == start["mode"]
    assert after_key["data"] == start["data"]
    assert after_key["free"] == start["free"]
    assert after_key["title"] == start["title"]


@pytest.mark.browser
def test_view_gimbal_arms_and_bubbles_restyled(viewer_client, viewer_page):
    """_configureViewHelper stretches the three arm meshes by _gizmoArmScale,
    moves the six bubble sprites out to the arm tips and shrinks them to
    _gizmoBaseScale. The click hit-test raycasts the live sprites, so a
    synthetic pointer at a bubble's projected screen position must still
    resolve that bubble after the restyle."""
    viewer_page.set_viewport_size({"width": 1000, "height": 700})
    frames(viewer_page)
    r = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const h = v._viewHelper;
            const arms = h.children.filter(
                (c) => c.isMesh && !(c.userData && c.userData.type));
            const sprites = h.userData.interactiveSprites;
            // Project the posX bubble the way ViewHelper.render does: the
            // helper's quaternion is the inverse camera rotation, and the
            // stock ortho camera spans -2..2 over the dim x dim viewport.
            const s = sprites.find((o) => o.userData.type === 'posX');
            const p = s.position.clone().applyQuaternion(h.quaternion);
            const dom = v._renderer.domElement.getBoundingClientRect();
            const dim = v._gizmoDim;
            const lift = v._gizmoLiftCss();
            const clientX = dom.right - dim + ((p.x + 2) / 4) * dim;
            const clientY = dom.bottom - dim - lift + ((2 - p.y) / 4) * dim;
            const hit = v._gizmoHitTest({clientX, clientY});
            return {
                armScales: arms.map((a) => [a.scale.x, a.scale.y, a.scale.z]),
                spriteDist: sprites.map((o) => o.position.length()),
                spriteScale: sprites.map((o) => o.scale.x),
                armScale: v._gizmoArmScale,
                baseScale: v._gizmoBaseScale,
                insideRect: hit.insideRect,
                hitType: hit.hit ? hit.hit.userData.type : null,
                projected: [p.x, p.y],
            };
        }"""
    )
    assert r["armScale"] == pytest.approx(1.0)
    assert r["baseScale"] == pytest.approx(1.12)
    assert len(r["armScales"]) == 3, r
    for sx, sy, sz in r["armScales"]:
        assert (sx, sy, sz) == pytest.approx((1.0, 1.0, 1.0)), r
    assert len(r["spriteDist"]) == 6, r
    assert r["spriteDist"] == pytest.approx([1.0] * 6), r
    assert r["spriteScale"] == pytest.approx([1.12] * 6), r
    # The bubble stays inside the helper's +-2 ortho frustum.
    assert max(abs(c) for c in r["projected"]) + 0.56 < 2, r
    assert r["insideRect"] and r["hitType"] == "posX", r


# --- ViewHelper setViewport shim regression ---


@pytest.mark.browser
def test_view_helper_setviewport_shim_no_stack_overflow(viewer_client, viewer_page):
    """Render many frames with the animation toolbar visible (lift > 0) and a
    non-stock gimbal size, so both the lift and the one-shot size rewrite run.
    The renderer's setViewport must be the untouched original afterwards.

    Regression for a prior bug where the shim re-wrapped the already-wrapped
    setViewport every frame, deepening the call chain by one level per frame
    until the stack blew."""
    result = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const before = v._renderer.setViewport;
            v._animControlsEl.classList.add('visible');
            v._animLiftCss = 40;
            v.setViewHelperSize(96);
            for (let i = 0; i < 200; i++) v._animate();
            return {
                restored: v._renderer.setViewport === before,
                bottom: v._viewHelper.location.bottom,
            };
        }"""
    )
    assert result["restored"], "setViewport was not restored after the gimbal render"
    assert result["bottom"] == 40


# --- View gimbal size (issue #233) ---


def _gimbal_layout(page):
    """Gimbal square, the viewport the helper renders into, the button stack,
    and a synthetic hit-test at the posX bubble's projected screen position."""
    return page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const r = v._renderer;
            // Capture the viewport ViewHelper renders into (CSS px).
            const orig = r.setViewport;
            const calls = [];
            r.setViewport = function (...a) { calls.push(a); return orig.apply(this, a); };
            try { v._renderViewHelper(); } finally { r.setViewport = orig; }
            const h = v._viewHelper;
            const s = h.userData.interactiveSprites.find((o) => o.userData.type === 'posX');
            const p = s.position.clone().applyQuaternion(h.quaternion);
            const dom = r.domElement.getBoundingClientRect();
            const dim = v.getViewHelperSize();
            const lift = v._gizmoLiftCss();
            const clientX = dom.right - dim + ((p.x + 2) / 4) * dim;
            const clientY = dom.bottom - dim - lift + ((2 - p.y) / 4) * dim;
            const hit = v._gizmoHitTest({clientX, clientY});
            const rect = (sel) => {
                const b = v.el.querySelector(sel).getBoundingClientRect();
                return {left: b.left, right: b.right, top: b.top, bottom: b.bottom};
            };
            return {
                dim,
                canvasWidth: r.domElement.offsetWidth,
                viewport: calls[0],
                hitType: hit.hit ? hit.hit.userData.type : null,
                gimbal: {left: dom.right - dim, top: dom.bottom - dim - lift,
                         right: dom.right, bottom: dom.bottom - lift},
                orbit: rect('.tjsv-view-orbit'),
                home: rect('.tjsv-view-home'),
                buttonWidth: v.el.querySelector('.tjsv-view-proj')
                    .getBoundingClientRect().width,
            };
        }"""
    )


@pytest.mark.browser
def test_view_helper_size_explicit(viewer_client, viewer_page):
    """setViewHelperSize(px) resizes the rendered gimbal viewport, the bubble
    hit-test follows it, and the orbit / P / Home stack stays left of the
    bubbles; null returns to the automatic size."""
    viewer_page.set_viewport_size({"width": 1000, "height": 700})
    frames(viewer_page)
    viewer_page.evaluate("() => window.threejsViewer.setViewHelperSize(112)")
    frames(viewer_page)
    r = _gimbal_layout(viewer_page)
    assert r["dim"] == 112
    assert r["viewport"] == [r["canvasWidth"] - 112, 0, 112, 112], r
    assert r["hitType"] == "posX", r
    g = r["gimbal"]
    for name in ("orbit", "home"):
        assert r[name]["right"] <= g["left"] + 112 / 4, (name, r)
    assert abs(r["buttonWidth"] - 28 * 112 / 128) < 0.5, r
    column_mid = (r["orbit"]["top"] + r["home"]["bottom"]) / 2
    assert abs(column_mid - (g["top"] + g["bottom"]) / 2) <= 2, r

    viewer_page.evaluate("() => window.threejsViewer.setViewHelperSize(null)")
    frames(viewer_page)
    r = _gimbal_layout(viewer_page)
    assert r["dim"] == 128
    assert r["viewport"] == [r["canvasWidth"] - 128, 0, 128, 128], r


@pytest.mark.browser
def test_view_helper_size_auto_compact_on_small_canvas(viewer_client, viewer_page):
    """With no explicit size the gimbal is 128 px, and drops to 80 px when the
    canvas' shorter side is under 500 px (a phone pane). The resize path
    re-evaluates it both ways, and the hit-test and stack follow."""
    viewer_page.set_viewport_size({"width": 1000, "height": 700})
    frames(viewer_page)
    assert _gimbal_layout(viewer_page)["dim"] == 128

    viewer_page.set_viewport_size({"width": 412, "height": 800})
    viewer_page.wait_for_function(
        "() => window.threejsViewer.getViewHelperSize() === 80", timeout=2000
    )
    frames(viewer_page)
    r = _gimbal_layout(viewer_page)
    assert r["viewport"] == [r["canvasWidth"] - 80, 0, 80, 80], r
    assert r["hitType"] == "posX", r
    g = r["gimbal"]
    assert r["orbit"]["right"] <= g["left"] + 80 / 4, r
    # The buttons scale with the square and the column stays centred on it.
    assert abs(r["buttonWidth"] - 28 * 80 / 128) < 0.5, r
    column_mid = (r["orbit"]["top"] + r["home"]["bottom"]) / 2
    assert abs(column_mid - (g["top"] + g["bottom"]) / 2) <= 2, r

    viewer_page.set_viewport_size({"width": 1000, "height": 700})
    viewer_page.wait_for_function(
        "() => window.threejsViewer.getViewHelperSize() === 128", timeout=2000
    )


@pytest.mark.browser
def test_anim_lift_tracks_toolbar_reflow_on_resize(viewer_client, viewer_page):
    """Toolbar height depends on viewport width (timeline-row wraps when
    controls don't fit). The render-shim/hit-test cache + --tjsv-anim-lift
    CSS var must follow the toolbar so the gizmo and Home button stay
    clear of the toolbar after a resize.

    Regression: prior behavior only wrote the cache at load/unload, so
    shrinking the viewport left the cache stale and the Home button
    overlapped the now-taller toolbar."""
    viewer_page.set_viewport_size({"width": 1600, "height": 900})
    viewer_client.add_sphere("s")
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    frames = [Frame(time=t / 10, transforms={"s": identity}) for t in range(10)]
    viewer_client.load_animation(Animation(frames=frames))
    viewer_page.wait_for_function(
        "() => window.threejsViewer._animLiftCss > 0", timeout=5000
    )

    def snapshot():
        return viewer_page.evaluate(
            """() => {
                const v = window.threejsViewer;
                const home = v.el.querySelector('.tjsv-view-home');
                const homeRect = home.getBoundingClientRect();
                const tbRect = v._animControlsEl.getBoundingClientRect();
                return {
                    animLiftCss: v._animLiftCss,
                    tbHeight: v._animControlsEl.offsetHeight,
                    cssVar: getComputedStyle(v.el)
                        .getPropertyValue('--tjsv-anim-lift')
                        .trim(),
                    homeBottom: homeRect.bottom,
                    tbTop: tbRect.top,
                };
            }"""
        )

    wide = snapshot()
    assert wide["animLiftCss"] == wide["tbHeight"]
    assert wide["cssVar"] == f"{wide['animLiftCss']}px"

    # Force timeline-row to wrap by narrowing the viewport. The toolbar
    # grows; the ResizeObserver must update the cache + CSS var.
    viewer_page.set_viewport_size({"width": 500, "height": 900})
    viewer_page.wait_for_function(
        f"() => window.threejsViewer._animLiftCss > {wide['animLiftCss']}",
        timeout=2000,
    )
    narrow = snapshot()
    assert narrow["tbHeight"] > wide["tbHeight"], (
        f"toolbar didn't grow on shrink: wide={wide['tbHeight']} narrow={narrow['tbHeight']}"
    )
    assert narrow["animLiftCss"] == narrow["tbHeight"], (
        f"cache stale after shrink: {narrow}"
    )
    assert narrow["cssVar"] == f"{narrow['animLiftCss']}px", (
        f"CSS var stale after shrink: {narrow}"
    )
    # Home button sits above the toolbar (1px tolerance for sub-pixel rounding).
    assert narrow["homeBottom"] <= narrow["tbTop"] + 1, (
        f"Home button overlaps toolbar after shrink: {narrow}"
    )

    # Expand back — cache returns to original.
    viewer_page.set_viewport_size({"width": 1600, "height": 900})
    viewer_page.wait_for_function(
        f"() => window.threejsViewer._animLiftCss === {wide['animLiftCss']}",
        timeout=2000,
    )


# --- Lighting panel: URL → renderer wiring + precedence vs localStorage ---


def _start_client(**kwargs):
    """Start a ViewerClient + its HTTP sidecar without waiting for a browser.

    Mirrors the bare-bones setup the ``viewer_client`` fixture does, but
    accepts arbitrary ``ViewerClient`` kwargs — the fixture doesn't, and the
    lighting tests need to drive the constructor.
    """
    client = ViewerClient(port=0, open_browser=False, **kwargs)
    client._start_servers(http_port=0)
    return client


def _wait_for_viewer(page):
    """Block until window.threejsViewer has finished its constructor."""
    page.wait_for_function(
        "() => window.threejsViewer && window.threejsViewer._renderer",
        timeout=10_000,
    )


@pytest.mark.browser
def test_lighting_url_params_beat_localstorage(page):
    """The PR's central claim: URL-pinned lighting values win over localStorage on reload.

    Flow: visit once with no URL params and seed localStorage with rival
    values; then visit again with the four lighting query params pinned and
    assert the renderer/scene/ambient-light state lands on the URL values,
    not the localStorage ones.
    """
    client = _start_client(
        tone_mapping="neutral",
        tone_mapping_exposure=2.3,
        environment_intensity=0.5,
        ambient_intensity=0.7,
    )
    try:
        # First visit: no lighting query params, just ws_port. Seed localStorage
        # with values that disagree with every URL-pinned value above.
        path_uri = client.viewer_path.resolve().as_uri()
        page.goto(f"{path_uri}?ws_port={client.port}")
        _wait_for_viewer(page)
        page.evaluate(
            """() => {
                localStorage.setItem('tjsv.toneMappingExposure', '0.1');
                localStorage.setItem('tjsv.environmentIntensity', '3.9');
                localStorage.setItem('tjsv.ambientIntensity', '2.9');
                localStorage.setItem('tjsv.toneMapping', 'agx');
            }"""
        )

        # Second visit: URL now pins lighting values. Same origin, so the
        # localStorage seeded above is still present — URL must beat it.
        page.goto(client.viewer_url)
        _wait_for_viewer(page)
        state = page.evaluate(
            """() => {
                const v = window.threejsViewer;
                return {
                    exposure: v._renderer.toneMappingExposure,
                    envIntensity: v._scene.environmentIntensity,
                    ambient: v._ambientLight.intensity,
                    toneMapping: v._lightingDefaults.toneMapping,
                };
            }"""
        )
        assert state["exposure"] == pytest.approx(2.3)
        assert state["envIntensity"] == pytest.approx(0.5)
        assert state["ambient"] == pytest.approx(0.7)
        assert state["toneMapping"] == "neutral"
    finally:
        client.disconnect()


@pytest.mark.browser
def test_lighting_panel_edits_persist_in_localstorage(page):
    """Panel slider writes go to localStorage under the ``tjsv.`` namespace and
    are re-applied on reload when no URL param pins the value."""
    client = _start_client()
    try:
        page.goto(f"{client.viewer_path.resolve().as_uri()}?ws_port={client.port}")
        _wait_for_viewer(page)
        # Start from a clean slate so this test is reentrant across runs.
        page.evaluate(
            """() => {
                localStorage.removeItem('tjsv.toneMappingExposure');
                localStorage.removeItem('tjsv.environmentIntensity');
                localStorage.removeItem('tjsv.ambientIntensity');
                localStorage.removeItem('tjsv.toneMapping');
            }"""
        )
        # Simulate a user dragging the exposure slider.
        page.evaluate(
            """() => {
                const slider = window.threejsViewer._lightingExposureSlider;
                slider.value = '0.25';
                slider.dispatchEvent(new Event('input', { bubbles: true }));
            }"""
        )
        ls_value = page.evaluate(
            "() => localStorage.getItem('tjsv.toneMappingExposure')"
        )
        assert ls_value == "0.25"

        # Reset clears the persisted cubemap pick too, and keeps the loaded
        # set when it is already the one Reset resolves to (no reload).
        page.wait_for_function(
            "() => window.threejsViewer._cubemapName === 'paul-lobe-haus'",
            timeout=10_000,
        )
        reset_state = page.evaluate(
            """() => {
                const v = window.threejsViewer;
                localStorage.setItem('tjsv.cubemap', 'paul-lobe-haus');
                const cube = v._envCube;
                v._resetLightingPanel();
                return [localStorage.getItem('tjsv.cubemap'), v._envCube === cube];
            }"""
        )
        assert reset_state == [None, True]
        page.evaluate(
            """() => {
                const slider = window.threejsViewer._lightingExposureSlider;
                slider.value = '0.25';
                slider.dispatchEvent(new Event('input', { bubbles: true }));
            }"""
        )

        # Reload: with no URL param, localStorage should drive the initial value.
        page.reload()
        _wait_for_viewer(page)
        applied = page.evaluate(
            "() => window.threejsViewer._renderer.toneMappingExposure"
        )
        assert applied == pytest.approx(0.25)
    finally:
        client.disconnect()


@pytest.mark.browser
def test_tone_mapping_change_flushes_materials(page):
    """Switching tone-mapping mode must set ``needsUpdate = true`` on every
    material so three.js recompiles shaders against the new tone-mapping
    constant. Without this flush the renderer value changes but already-
    compiled programs keep the old look."""
    client = _start_client()
    try:
        page.goto(f"{client.viewer_path.resolve().as_uri()}?ws_port={client.port}")
        _wait_for_viewer(page)
        # Wait for the WS handshake so we can push a box into the scene.
        assert client._connected_event.wait(timeout=10)
        client.add_box("flushbox")
        settle(client)
        # Force the box material's `version` to a known state, then swap modes
        # and confirm three.js bumped it (which is how `needsUpdate = true` is
        # observable — it increments `.version`).
        before = page.evaluate(
            """() => {
                const obj = window.threejsViewer._objects.get('flushbox');
                const mat = Array.isArray(obj.material) ? obj.material[0] : obj.material;
                return mat.version;
            }"""
        )
        page.evaluate(
            """() => {
                const sel = window.threejsViewer._lightingToneMappingSelect;
                sel.value = 'agx';
                sel.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        after = page.evaluate(
            """() => {
                const obj = window.threejsViewer._objects.get('flushbox');
                const mat = Array.isArray(obj.material) ? obj.material[0] : obj.material;
                return mat.version;
            }"""
        )
        assert after > before, (
            f"material.version did not increment after tone-mapping swap "
            f"(before={before}, after={after}) — materials were not flushed"
        )
        # Renderer constant must have moved away from the default (ACESFilmic).
        initial_tm = page.evaluate(
            "() => window.threejsViewer._lightingDefaults.reset.toneMapping"
        )
        current_tm = page.evaluate(
            "() => window.threejsViewer._lightingToneMappingSelect.value"
        )
        assert initial_tm == "aces"
        assert current_tm == "agx"
    finally:
        client.disconnect()


@pytest.mark.browser
def test_environment_map_toggle_drops_and_restores(page):
    """The lighting panel's Environment map checkbox nulls scene.environment
    (uglier-but-faster) and restores the retained PMREM map when re-checked."""
    client = _start_client()
    try:
        # Pin environment_map=true in the URL so a persisted localStorage
        # `tjsv.environmentMap=false` from another test/run can't make the
        # "starts enabled" assertion flaky.
        page.goto(
            f"{client.viewer_path.resolve().as_uri()}?ws_port={client.port}&environment_map=true"
        )
        _wait_for_viewer(page)
        # Wait for the cubemap PMREM env map to finish loading (async images).
        page.wait_for_function(
            "() => window.threejsViewer._envMap != null", timeout=10_000
        )
        assert page.evaluate("() => window.threejsViewer._scene.environment != null")
        # Uncheck -> scene.environment nulled, retained map preserved.
        page.evaluate(
            """() => {
                const cb = window.threejsViewer._lightingEnvMapCheck;
                cb.checked = false;
                cb.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        assert page.evaluate("() => window.threejsViewer._scene.environment == null")
        assert page.evaluate("() => window.threejsViewer._envMap != null")
        # Re-check -> restored from the retained map.
        page.evaluate(
            """() => {
                const cb = window.threejsViewer._lightingEnvMapCheck;
                cb.checked = true;
                cb.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        assert page.evaluate("() => window.threejsViewer._scene.environment != null")
    finally:
        client.disconnect()


@pytest.mark.browser
def test_environment_map_url_param_starts_disabled(page):
    """environment_map=false in the URL starts with the env map off."""
    client = _start_client()
    try:
        page.goto(
            f"{client.viewer_path.resolve().as_uri()}?ws_port={client.port}&environment_map=false"
        )
        _wait_for_viewer(page)
        page.wait_for_function(
            "() => window.threejsViewer._envMap != null", timeout=10_000
        )
        # Map loaded but not attached; checkbox reflects the off state.
        assert page.evaluate("() => window.threejsViewer._scene.environment == null")
        assert page.evaluate(
            "() => window.threejsViewer._lightingEnvMapCheck.checked === false"
        )
    finally:
        client.disconnect()


@pytest.mark.browser
def test_environment_map_falls_back_to_module_static_dir(page, tmp_path):
    """An embedder serving the viewer/ source dir that passes
    cubemapData in a non-HDR shape (base64 of the retired static/*.jpg, now a
    404 body) still gets the env map: the viewer loads the default
    static/cubemaps/ set next to viewer.js instead, and offers every set listed
    in static/cubemaps/index.json."""
    import functools
    import threading
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path

    viewer_dir = Path(__file__).parent.parent / "src" / "threejs_viewer" / "viewer"
    (tmp_path / "index.html").write_text(
        """<!doctype html><html><head>
<script type="importmap">{"imports": {
  "three": "/viewer/static/three/build/three.module.min.js",
  "three/addons/": "/viewer/static/three/examples/jsm/"}}</script>
</head><body style="margin:0"><div id="c" style="width:400px;height:300px"></div>
<script type="module">
const { ThreeJSViewer } = await import('/viewer/viewer.js');
const htmlTemplate = await (await fetch('/viewer/template.html')).text();
const junk = btoa('Not Found');
const cubemapData = Object.fromEntries(
  ['px','nx','py','ny','pz','nz'].map(f => [f, junk]));
window.v = new ThreeJSViewer(document.getElementById('c'),
  { htmlTemplate, cubemapData, autoConnect: false });
</script></body></html>"""
    )

    class Handler(SimpleHTTPRequestHandler):
        def translate_path(self, path):
            if path.startswith("/viewer/"):
                return str(viewer_dir / path[len("/viewer/") :].split("?")[0])
            return str(tmp_path / path.lstrip("/").split("?")[0])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        page.goto(f"http://127.0.0.1:{server.server_address[1]}/index.html")
        page.wait_for_function(
            "() => window.v?._envMap != null && window.v._envCube?.isCubeTexture",
            timeout=20_000,
        )
        assert page.evaluate("() => window.v._scene.environment != null")
        # The named sets come from static/cubemaps/index.json (written by
        # build.py) and switching fetches that set's faces as static files.
        names = page.evaluate("() => window.v.getCubemapNames()")
        assert names[0] == "paul-lobe-haus"
        options = page.evaluate(
            "() => [...document.querySelectorAll('.tjsv-lighting-cubemap option')]"
            ".map(o => o.value)"
        )
        assert options == names
        for name in names[1:]:
            page.evaluate(f"() => window.v.setCubemap('{name}')")
            page.wait_for_function(
                f"() => window.v._cubemapName === '{name}'", timeout=20_000
            )
        assert page.evaluate("() => window.v._scene.environment === window.v._envMap")
    finally:
        server.shutdown()


@pytest.mark.browser
def test_environment_background_toggle(page):
    """env_background=true shows the HDR cubemap as the background once it
    loads; setEnvironmentBackground(false) restores the flat colour."""
    client = _start_client()
    try:
        page.goto(
            f"{client.viewer_path.resolve().as_uri()}?ws_port={client.port}&env_background=true"
        )
        _wait_for_viewer(page)
        page.wait_for_function(
            "() => window.threejsViewer._scene.background?.isCubeTexture === true",
            timeout=10_000,
        )
        page.evaluate("() => window.threejsViewer.setEnvironmentBackground(false)")
        assert page.evaluate(
            "() => window.threejsViewer._scene.background.getHex() === 0x222222"
        )
    finally:
        client.disconnect()


@pytest.mark.browser
def test_set_environment_background_and_cubemap_messages(viewer_client, viewer_page):
    """The Python runtime setters reach the JS setters: the cube becomes the
    background and back, a known set name reloads, an unknown one warns and
    keeps the current set."""
    warnings = []
    viewer_page.on(
        "console", lambda m: warnings.append(m.text) if m.type == "warning" else None
    )
    viewer_page.wait_for_function(
        "() => window.threejsViewer._envCube?.isCubeTexture === true", timeout=10_000
    )
    viewer_client.set_environment_background(True)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._scene.background?.isCubeTexture === true"
    )
    viewer_client.set_environment_background(False)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._scene.background.getHex() === 0x222222"
    )
    viewer_client.set_cubemap("paul-lobe-haus")
    settle(viewer_client)
    viewer_page.wait_for_function(
        "() => window.threejsViewer._cubemapName === 'paul-lobe-haus'", timeout=10_000
    )
    viewer_client.set_cubemap("no-such-set")
    settle(viewer_client)
    assert viewer_page.evaluate("() => window.threejsViewer._cubemapName") == (
        "paul-lobe-haus"
    )
    assert any("no-such-set" in w for w in warnings), warnings
    viewer_page.evaluate("() => localStorage.removeItem('tjsv.cubemap')")


_CUBE_FACES = ("px", "nx", "py", "ny", "pz", "nz")


def _hdr_face(w, h, pixels, rle):
    """A Radiance .hdr byte string of ``(r, g, b, e)`` quads, top-down rows.

    ``rle`` writes new-style RLE scanlines, one run per plane: a repeat run
    when the plane is constant, else a literal run (``w`` must be <= 128).
    """
    out = bytearray(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n")
    out += f"-Y {h} +X {w}\n".encode()
    if not rle:
        for px in pixels:
            out += bytes(px)
        return bytes(out)
    for y in range(h):
        row = pixels[y * w : (y + 1) * w]
        out += bytes((2, 2, w >> 8, w & 255))
        for c in range(4):
            plane = [px[c] for px in row]
            if len(set(plane)) == 1:
                out += bytes((128 + w, plane[0]))
            else:
                out += bytes([w] + plane)
    return bytes(out)


_HALF_TO_FLOAT_JS = (
    "const h2f = (h) => { const s = h >> 15 & 1, e = h >> 10 & 0x1f, m = h & 0x3ff;"
    " const v = e === 0 ? m * 2 ** -24 : e === 31 ? (m ? NaN : Infinity)"
    "   : (1 + m / 1024) * 2 ** (e - 15);"
    " return s ? -v : v; };"
)


@pytest.mark.browser
def test_hdr_decoder_pins_pixels_and_texture_settings(viewer_client, viewer_page):
    """The in-file Radiance decoder stands in for three's HDRCubeTextureLoader
    (dropped so an embedder's vendored addons need not ship HDRLoader): RLE
    and flat faces decode to the same known half-float values, top-down, with
    that loader's texture settings. The committed 128x128 set loads first."""
    import gzip

    viewer_page.wait_for_function(
        "() => window.threejsViewer._envCube?.isCubeTexture === true", timeout=10_000
    )
    assert viewer_page.evaluate(
        "() => { const im = window.threejsViewer._envCube.images[0].image;"
        " return [im.width, im.height, im.data.length]; }"
    ) == [128, 128, 128 * 128 * 4]

    w, h = 8, 2
    pixels = [
        (x * 32 % 256, 255 - x * 16, y * 100, 128 + (x % 3) - 1 if y else 128)
        for y in range(h)
        for x in range(w)
    ]
    expected = [c * 2.0 ** (e - 128) / 255 for r, g, b, e in pixels for c in (r, g, b)]

    def gz(b):
        return base64.b64encode(gzip.compress(b, mtime=0)).decode()

    sets = {}
    for name, rle in (("tiny_rle", True), ("tiny_flat", False)):
        face = _hdr_face(w, h, pixels, rle)
        assert (b"\n\n-Y 2 +X 8\n\x02\x02" in face) == rle
        sets[name] = {"format": "hdr", "faces": {f: gz(face) for f in _CUBE_FACES}}
    viewer_page.evaluate(
        "(sets) => Object.assign(window.threejsViewer._cubemapSets, sets)", sets
    )
    read = (
        "() => { const v = window.threejsViewer; const cube = v._envCube;"
        " const face = cube.images[0], im = face.image;"
        + _HALF_TO_FLOAT_JS
        + " const rgb = [];"
        " for (let i = 0; i < im.data.length; i += 4)"
        "   rgb.push(h2f(im.data[i]), h2f(im.data[i + 1]), h2f(im.data[i + 2]));"
        " const alpha = Array.from(im.data).filter((_, i) => i % 4 === 3)"
        "   .every(a => h2f(a) === 1);"
        " return { name: v._cubemapName, width: im.width, height: im.height,"
        "   rgb, alpha, faces: cube.images.length, types: [cube.type, face.type],"
        "   spaces: [cube.colorSpace, face.colorSpace], flipY: face.flipY,"
        "   mipmaps: cube.generateMipmaps || face.generateMipmaps,"
        "   filters: [cube.minFilter, cube.magFilter, face.minFilter, face.magFilter],"
        "   env: !!v._envMap && v._scene.environment === v._envMap }; }"
    )
    try:
        for name in ("tiny_rle", "tiny_flat"):
            viewer_page.evaluate(f"() => window.threejsViewer.setCubemap('{name}')")
            state = viewer_page.evaluate(read)
            assert state["name"] == name
            assert (state["width"], state["height"], state["faces"]) == (w, h, 6)
            assert len(state["rgb"]) == len(expected)
            for got, want in zip(state["rgb"], expected):
                # Half floats carry ~11 bits of mantissa.
                assert abs(got - want) <= 1.5e-3 * max(1.0, abs(want)), (
                    name,
                    got,
                    want,
                )
            assert state["alpha"] is True
            # HalfFloatType, LinearSRGBColorSpace, LinearFilter.
            assert state["types"] == [1016, 1016]
            assert state["spaces"] == ["srgb-linear", "srgb-linear"]
            assert state["flipY"] is False and state["mipmaps"] is False
            assert state["filters"] == [1006] * 4
            assert state["env"] is True
    finally:
        viewer_page.evaluate("() => localStorage.removeItem('tjsv.cubemap')")


@pytest.mark.browser
def test_cubemap_reload_disposes_previous_env(viewer_client, viewer_page):
    """Replacing the cubemap disposes the previous PMREM render target (which
    owns the environment texture and its framebuffer) and the raw cube."""
    viewer_page.wait_for_function(
        "() => window.threejsViewer._envTarget != null", timeout=10_000
    )
    result = viewer_page.evaluate(
        "async () => { const v = window.threejsViewer;"
        " const target = v._envTarget, cube = v._envCube, map = v._envMap;"
        " const calls = { target: 0, cube: 0 };"
        " const t0 = target.dispose.bind(target);"
        " target.dispose = () => { calls.target++; t0(); };"
        " const c0 = cube.dispose.bind(cube);"
        " cube.dispose = () => { calls.cube++; c0(); };"
        " await v._loadCubemap(v._cubemapName);"
        " return { ...calls,"
        "   replaced: v._envTarget !== target && v._envCube !== cube && v._envMap !== map,"
        "   env: v._scene.environment === v._envMap }; }"
    )
    assert result == {"target": 1, "cube": 1, "replaced": True, "env": True}


@pytest.mark.browser
def test_destroy_disposes_env_and_discards_inflight_cubemap(viewer_client, viewer_page):
    """destroy() frees the PMREM target and raw cube, and a cubemap load still
    in flight at destroy() lands nowhere (no environment on a dead scene)."""
    errors = []
    viewer_page.on(
        "console", lambda m: errors.append(m.text) if m.type == "error" else None
    )
    viewer_page.wait_for_function(
        "() => window.threejsViewer._envTarget != null", timeout=10_000
    )
    result = viewer_page.evaluate(
        "async () => { const first = window.threejsViewer;"
        " const make = () => { const el = document.createElement('div');"
        "   el.style.cssText = 'width:200px;height:150px';"
        "   document.body.appendChild(el);"
        "   return new first.constructor(el, { ...first._options, autoConnect: false }); };"
        " const a = make(); await a._cubemapsReady;"
        " const calls = { target: 0, cube: 0 };"
        " const t = a._envTarget, c = a._envCube;"
        " const t0 = t.dispose.bind(t); t.dispose = () => { calls.target++; t0(); };"
        " const c0 = c.dispose.bind(c); c.dispose = () => { calls.cube++; c0(); };"
        " a.destroy();"
        " const b = make(); b.destroy(); await b._cubemapsReady;"
        " const freed = (v) => v._envTarget === null && v._envCube === null"
        "   && v._envMap === null && v._scene.environment === null;"
        " return { ...calls, a: freed(a), b: freed(b) }; }"
    )
    assert result == {"target": 1, "cube": 1, "a": True, "b": True}
    assert not [e for e in errors if "cubemap" in e.lower()], errors


@pytest.mark.browser
def test_polyline_pick_roundtrip(viewer_client, viewer_page):
    """Hovering + clicking a polyline in the browser sends a pick back to
    Python with the right arc-length fraction and on-line coordinate."""
    picks = []

    def on_pick(p):
        picks.append(p)
        # Mirror the example: issue a viewer command from inside the callback.
        # This runs on the WebSocket receive thread, so it also checks that a
        # re-entrant send (recv loop → ws.send) doesn't deadlock.
        viewer_client.add_sphere("hit", radius=0.1, position=p["point"])

    viewer_client.on_polyline_pick(on_pick)

    # A straight 3D segment, symmetric about the origin and evenly sampled, so
    # the geometric midpoint (0,0,0) sits at fraction 0.5. The diagonal keeps it
    # from being edge-on under the default 3/4 view.
    direction = np.array([1.0, 0.6, 0.4], dtype=np.float32)
    pts = np.array([t * direction for t in (-2, -1, 0, 1, 2)], dtype=np.float32)
    viewer_client.add_polyline("pickline", pts, color=0xFF8800, line_width=6)

    # Wait until the browser has fetched + created the polyline.
    deadline = time.time() + 5
    while time.time() < deadline:
        if "pickline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    # Frame the scene so the line is on-screen, then let a frame settle.
    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    # Project the world midpoint (0,0,0) to client pixel coordinates using the
    # live camera matrices (manual mat4*vec4 — THREE isn't a global here).
    cx, cy = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const cam = v._camera;
            cam.updateMatrixWorld();
            cam.matrixWorldInverse.copy(cam.matrixWorld).invert();
            const view = cam.matrixWorldInverse.elements;
            const proj = cam.projectionMatrix.elements;
            const apply = (m, x, y, z, w) => [
                m[0]*x + m[4]*y + m[8]*z  + m[12]*w,
                m[1]*x + m[5]*y + m[9]*z  + m[13]*w,
                m[2]*x + m[6]*y + m[10]*z + m[14]*w,
                m[3]*x + m[7]*y + m[11]*z + m[15]*w,
            ];
            const e = apply(view, 0, 0, 0, 1);
            const c = apply(proj, e[0], e[1], e[2], e[3]);
            const ndcx = c[0] / c[3], ndcy = c[1] / c[3];
            const rect = v._renderer.domElement.getBoundingClientRect();
            return [
                rect.left + (ndcx * 0.5 + 0.5) * rect.width,
                rect.top + (-ndcy * 0.5 + 0.5) * rect.height,
            ];
        }"""
    )

    # Hover (shows the marker), then a stationary click (down+up, no drag).
    viewer_page.mouse.move(cx, cy)
    time.sleep(0.05)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)

    assert picks, "no polyline_pick was received from the browser"
    pick = picks[-1]
    assert pick["id"] == "pickline"
    assert pick["kind"] == "line", pick["kind"]
    assert 0.4 <= pick["fraction"] <= 0.6, pick["fraction"]
    px, py, pz = pick["point"]
    assert abs(px) < 0.25 and abs(py) < 0.25 and abs(pz) < 0.25, pick["point"]

    # The sphere the callback added from the receive thread must have landed.
    deadline = time.time() + 2
    while time.time() < deadline:
        if "hit" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("sphere added from the pick callback never appeared")


@pytest.mark.browser
def test_polyline_pick_disabled_by_default(viewer_client, viewer_page):
    """With picking never enabled, a click on a polyline sends nothing back."""
    picks = []
    # Watch for picks WITHOUT enabling picking in the viewer.
    viewer_client._pick_callbacks.append(lambda p: picks.append(p))

    pts = np.array([[-2, 0, 0], [0, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("noline", pts, color=0x44AAFF, line_width=6)
    deadline = time.time() + 5
    while time.time() < deadline:
        if "noline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)
    cx, cy = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const rect = v._renderer.domElement.getBoundingClientRect();
            return [rect.left + rect.width / 2, rect.top + rect.height / 2];
        }"""
    )
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)
    assert picks == [], "picking should be inert until enabled"


@pytest.mark.browser
def test_polyline_pick_between_nodes_no_snapping(viewer_client, viewer_page):
    """Picking resolves a continuous point BETWEEN vertices — it must not snap
    to the nearest node. A single 2-point segment has no interior nodes, so any
    interior fraction proves sub-segment interpolation."""
    picks = []
    viewer_client.on_polyline_pick(lambda p: picks.append(p))

    a = np.array([-2.0, -1.2, 0.0])
    b = np.array([2.0, 1.2, 0.0])
    pts = np.array([a, b], dtype=np.float32)  # ONE long segment, no middle node
    viewer_client.add_polyline("seg", pts, color=0xFFAA00, line_width=6)
    deadline = time.time() + 5
    while time.time() < deadline:
        if "seg" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created")

    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    # Aim the cursor at the world point 30% of the way along the segment.
    target = (a + 0.30 * (b - a)).tolist()
    cx, cy = viewer_page.evaluate(
        """(target) => {
            const v = window.threejsViewer;
            const cam = v._camera;
            cam.updateMatrixWorld();
            cam.matrixWorldInverse.copy(cam.matrixWorld).invert();
            const view = cam.matrixWorldInverse.elements;
            const proj = cam.projectionMatrix.elements;
            const apply = (m, x, y, z, w) => [
                m[0]*x + m[4]*y + m[8]*z  + m[12]*w,
                m[1]*x + m[5]*y + m[9]*z  + m[13]*w,
                m[2]*x + m[6]*y + m[10]*z + m[14]*w,
                m[3]*x + m[7]*y + m[11]*z + m[15]*w,
            ];
            const e = apply(view, target[0], target[1], target[2], 1);
            const c = apply(proj, e[0], e[1], e[2], e[3]);
            const ndcx = c[0] / c[3], ndcy = c[1] / c[3];
            const rect = v._renderer.domElement.getBoundingClientRect();
            return [
                rect.left + (ndcx * 0.5 + 0.5) * rect.width,
                rect.top + (-ndcy * 0.5 + 0.5) * rect.height,
            ];
        }""",
        target,
    )
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)

    assert picks, "no pick received"
    pick = picks[-1]
    # Interior fraction (not snapped to 0.0 or 1.0), and the on-line point sits
    # at ~30% — i.e. the picker interpolated within the segment.
    assert 0.22 <= pick["fraction"] <= 0.38, pick["fraction"]
    assert pick["segment"] == 0
    px, py, pz = pick["point"]
    assert abs(px - target[0]) < 0.3 and abs(py - target[1]) < 0.3, pick["point"]
    # And it's genuinely between the endpoints, not on either node.
    assert abs(px - a[0]) > 0.3 and abs(px - b[0]) > 0.3, pick["point"]


# Project a world point to client pixel coordinates using the live camera
# matrices (manual mat4*vec4 — THREE isn't a global on the page).
_PROJECT_WORLD_TO_PIXELS = """(target) => {
    const v = window.threejsViewer;
    const cam = v._camera;
    cam.updateMatrixWorld();
    cam.matrixWorldInverse.copy(cam.matrixWorld).invert();
    const view = cam.matrixWorldInverse.elements;
    const proj = cam.projectionMatrix.elements;
    const apply = (m, x, y, z, w) => [
        m[0]*x + m[4]*y + m[8]*z  + m[12]*w,
        m[1]*x + m[5]*y + m[9]*z  + m[13]*w,
        m[2]*x + m[6]*y + m[10]*z + m[14]*w,
        m[3]*x + m[7]*y + m[11]*z + m[15]*w,
    ];
    const e = apply(view, target[0], target[1], target[2], 1);
    const c = apply(proj, e[0], e[1], e[2], e[3]);
    const ndcx = c[0] / c[3], ndcy = c[1] / c[3];
    const rect = v._renderer.domElement.getBoundingClientRect();
    return [
        rect.left + (ndcx * 0.5 + 0.5) * rect.width,
        rect.top + (-ndcy * 0.5 + 0.5) * rect.height,
    ];
}"""


@pytest.mark.browser
def test_parametric_tube_pick(viewer_client, viewer_page):
    """A click on a parametric tube (the bead) reports a pick with
    ``kind == "tube"``, resolved on the tube's full-resolution spine."""
    picks = []
    viewer_client.on_polyline_pick(lambda p: picks.append(p))

    # A straight bead along a diagonal, symmetric about the origin and evenly
    # sampled, so the geometric midpoint (0,0,0) sits at fraction 0.5.
    direction = np.array([1.0, 0.6, 0.4], dtype=np.float32)
    spine = np.array([t * direction for t in (-2, -1, 0, 1, 2)], dtype=np.float32)
    widths = np.full(len(spine), 0.5, dtype=np.float32)
    heights = np.full(len(spine), 0.5, dtype=np.float32)
    viewer_client.add_parametric_tube("bead", spine, widths, heights, color=0x44AAFF)

    deadline = time.time() + 5
    while time.time() < deadline:
        if "bead" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("parametric tube was never created in the browser")

    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    # Aim at the bead's midpoint (0,0,0).
    cx, cy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, 0.0, 0.0])
    viewer_page.mouse.move(cx, cy)
    time.sleep(0.05)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)

    assert picks, "no pick was received from clicking the bead"
    pick = picks[-1]
    assert pick["id"] == "bead"
    assert pick["kind"] == "tube", pick["kind"]
    assert 0.4 <= pick["fraction"] <= 0.6, pick["fraction"]
    # The resolved point sits on the spine at ~the midpoint.
    px, py, pz = pick["point"]
    assert abs(px) < 0.4 and abs(py) < 0.4 and abs(pz) < 0.4, pick["point"]


# Orbit pivot, camera pose and the polyline hover marker (hidden marker -> None).
_PIVOT_STATE_JS = """() => {
    const v = window.threejsViewer;
    const m = v._polylinePick.marker;
    return {
        target: v._controls.target.toArray(),
        position: v._camera.position.toArray(),
        quaternion: v._camera.quaternion.toArray(),
        marker: m.visible ? m.position.toArray() : null,
    };
}"""


def _off_spine(p):
    """Distance from a point to the pivot test spine, the line y = 0, z = 1."""
    return math.hypot(p[1], p[2] - 1.0)


@pytest.mark.browser
@pytest.mark.parametrize("kind", ["line", "tube"])
def test_orbit_pivot_follows_polyline_hover_point(viewer_client, viewer_page, kind):
    """A drag that starts on a hovered line or tube between two far-apart
    vertices orbits about the hover marker's spine point, not the bead surface
    or the floor the raycast hits, and the camera holds still until the drag
    turns it about that point (issue #377). Off the path, or with picking
    off, the old raycast pivot still applies."""
    spine = np.array([[-4.0, 0.0, 1.0], [4.0, 0.0, 1.0]], dtype=np.float32)
    if kind == "line":
        viewer_client.add_polyline("path", spine, color=0xFF8800, line_width=4)
    else:
        w = np.full(2, 0.6, dtype=np.float32)
        viewer_client.add_parametric_tube("path", spine, w, w, color=0x44AAFF)
    viewer_client.add_grid("floor", cell_size=1.0, extent=50.0)
    viewer_client.set_camera(
        position=[2.0, -9.0, 6.0], target=[0.0, 0.0, 1.0], up=[0, 0, 1]
    )
    settle(viewer_client)
    frames(viewer_page)

    cx, cy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [-1.6, 0.0, 1.0])
    if kind == "line":
        cy += 8  # beside the drawn line: the raycast misses it and lands on the floor

    def click(x, y):
        viewer_page.mouse.move(x, y)
        frames(viewer_page, 3)
        viewer_page.mouse.down()
        state = viewer_page.evaluate(_PIVOT_STATE_JS)
        viewer_page.mouse.up()
        return state

    # Picking off: the raycast pivot (bead surface or floor), not the spine.
    assert _off_spine(click(cx, cy)["target"]) > 0.2

    viewer_client.enable_polyline_picking()
    settle(viewer_client)
    # Picking on but the press is far from the path: the floor point under it.
    fx, fy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, 5.0, 0.0])
    floor = click(fx, fy)
    assert floor["marker"] is None
    assert floor["target"] == pytest.approx([0.0, 5.0, 0.0], abs=0.1)

    viewer_page.mouse.move(cx, cy)
    frames(viewer_page, 3)
    hover = viewer_page.evaluate(_PIVOT_STATE_JS)
    assert hover["marker"] is not None, "no hover marker on the path"
    viewer_page.mouse.down()
    down = viewer_page.evaluate(_PIVOT_STATE_JS)
    pivot = down["target"]
    assert pivot == pytest.approx(hover["marker"], abs=1e-6)
    assert _off_spine(pivot) < 1e-6 and -3.0 < pivot[0] < 0.0, pivot
    # Moving the pivot leaves the camera, so the image, where it was.
    assert down["position"] == pytest.approx(hover["position"], abs=1e-12)
    assert down["quaternion"] == pytest.approx(hover["quaternion"], abs=1e-12)

    on_screen = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, pivot)
    viewer_page.mouse.move(cx + 6, cy)
    frames(viewer_page, 3)
    moved = viewer_page.evaluate(_PIVOT_STATE_JS)
    viewer_page.mouse.up()
    assert math.dist(moved["position"], hover["position"]) > 1e-4, "no orbit"
    assert moved["target"] == pytest.approx(pivot, abs=1e-9)
    # The orbit turns about the pivot, so the pivot keeps its pixel.
    assert viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, pivot) == pytest.approx(
        on_screen, abs=0.5
    )


@pytest.mark.browser
def test_set_orbit_pivot(viewer_client, viewer_page):
    """setOrbitPivot moves the pivot as a click does: the camera holds still,
    camera-change listeners fire and the next orbit turns about the point.
    Non-finite input and pan-only navigation leave the pivot alone."""
    viewer_client.add_box("b")
    viewer_client.set_camera(
        position=[6.0, -8.0, 5.0], target=[0.0, 0.0, 0.0], up=[0, 0, 1]
    )
    settle(viewer_client)
    frames(viewer_page)
    assert viewer_page.evaluate("() => window.threejsViewer.hasFeature('orbit_pivot')")
    viewer_page.evaluate(
        "() => { window.__cam = [];"
        " window.threejsViewer.onCameraChange(c => window.__cam.push(c.target)); }"
    )
    frames(viewer_page)
    before = viewer_page.evaluate(_PIVOT_STATE_JS)
    assert viewer_page.evaluate("() => window.threejsViewer.setOrbitPivot([1, 2, 0.5])")
    frames(viewer_page)
    after = viewer_page.evaluate(_PIVOT_STATE_JS)
    assert after["target"] == pytest.approx([1.0, 2.0, 0.5])
    assert after["position"] == pytest.approx(before["position"], abs=1e-12)
    assert after["quaternion"] == pytest.approx(before["quaternion"], abs=1e-12)
    last = viewer_page.evaluate("() => window.__cam.at(-1)")
    assert last == {"x": 1, "y": 2, "z": 0.5}
    assert viewer_page.evaluate("() => window.threejsViewer._pivotMarker.visible")

    # An {x, y, z} object, a THREE.Vector3 included, works too.
    assert viewer_page.evaluate(
        "() => window.threejsViewer.setOrbitPivot({x: -1, y: 0, z: 0})"
    )
    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return v.setOrbitPivot(v._camera.position.clone().set(0.5, 0.25, 0)); }"
    )
    pivot = viewer_page.evaluate(_PIVOT_STATE_JS)["target"]
    assert pivot == pytest.approx([0.5, 0.25, 0.0])

    bad_points = (
        "[NaN, 0, 0]",
        "[1, 2]",
        "Array(3)",
        "[1, 2, undefined]",
        "{x: 1, y: Infinity, z: 0}",
        "null",
    )
    for bad in bad_points:
        js = f"() => window.threejsViewer.setOrbitPivot({bad})"
        assert viewer_page.evaluate(js) is False, bad
        assert viewer_page.evaluate(_PIVOT_STATE_JS)["target"] == pivot, bad

    # The press itself moves the pivot to the box centre, so set it again before dragging.
    on_screen = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, pivot)
    box = viewer_page.locator("canvas").first.bounding_box()
    x, y = box["x"] + box["width"] * 0.1, box["y"] + box["height"] * 0.1
    viewer_page.mouse.move(x, y)
    viewer_page.mouse.down()
    viewer_page.evaluate("() => window.threejsViewer.setOrbitPivot([0.5, 0.25, 0])")
    viewer_page.mouse.move(x + 30, y + 10, steps=3)
    viewer_page.mouse.up()
    frames(viewer_page, 5)
    state = viewer_page.evaluate(_PIVOT_STATE_JS)
    assert math.dist(state["position"], before["position"]) > 1e-3
    assert viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, pivot) == pytest.approx(
        on_screen, abs=0.5
    )

    # Pan-only navigation keeps the pivot, as a click does there.
    viewer_client.set_navigation(rotate=False, left_button="pan")
    settle(viewer_client)
    held = viewer_page.evaluate(_PIVOT_STATE_JS)["target"]
    assert not viewer_page.evaluate(
        "() => window.threejsViewer.setOrbitPivot([3, 3, 3])"
    )
    assert viewer_page.evaluate(_PIVOT_STATE_JS)["target"] == held


# Sweeps a pixel column through PolylinePickController._pickAt with occlusion on
# and off, next to viewer.pick() (a mesh raycast) as the ground truth for which
# wall is visible at each pixel.
_PICK_COLUMN_JS = """([x, y0, y1]) => {
  const v = window.threejsViewer;
  const pc = v._polylinePick;
  const out = [];
  const step = y1 > y0 ? 1 : -1;
  for (let y = y0; step > 0 ? y <= y1 : y >= y1; y += step) {
    const truth = v.pick(x, y);
    pc.occlusion = true;
    const on = pc._pickAt(x, y);
    pc.occlusion = false;
    const off = pc._pickAt(x, y);
    pc.occlusion = true;
    out.push({
      truthY: truth ? truth.point.y : null,
      onY: on ? on.point.y : null,
      offY: off ? off.point.y : null,
    });
  }
  return out;
}"""


@pytest.mark.browser
def test_tube_pick_prefers_visible_wall(viewer_client, viewer_page):
    """On a closed square wall seen at a low angle the near and far walls
    overlap on screen. Wherever the near wall is the visible surface, the pick
    lands on it, while the old screen-nearest rule picks the far wall at some
    of those pixels (issue #311)."""
    viewer_client.enable_polyline_picking()
    r = 2.0
    corners = [(-r, -r), (r, -r), (r, r), (-r, r), (-r, -r)]
    spine = []
    for (x0, y0), (x1, y1) in zip(corners, corners[1:]):
        for t in np.linspace(0, 1, 20, endpoint=False):
            spine.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, 0.0))
    spine.append(corners[-1] + (0.0,))
    spine = np.array(spine, dtype=np.float32)
    w = np.full(len(spine), 0.8, dtype=np.float32)
    viewer_client.add_parametric_tube("wall", spine, w, w * 1.5, color=0x44AAFF)
    viewer_client.set_camera(position=[0, -14, 2.2], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)

    near_x, near_y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, -r, 0.0])
    _, far_y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, r, 0.0])
    rows = viewer_page.evaluate(_PICK_COLUMN_JS, [near_x, int(near_y), int(far_y) - 1])
    near_rows = [row for row in rows if row["truthY"] is not None and row["truthY"] < 0]
    assert near_rows, rows
    assert all(row["onY"] is not None and row["onY"] < 0 for row in near_rows), (
        near_rows
    )
    # The scene does exercise the overlap: without occlusion the far wall wins somewhere.
    assert any(row["offY"] is not None and row["offY"] > 0 for row in near_rows), (
        near_rows
    )


@pytest.mark.browser
def test_polyline_pick_skips_undrawn_hidden_and_clipped(viewer_client, viewer_page):
    """Picks ignore the undrawn part of a line or tube, lines under a hidden
    parent, and points on the clipped side of the clipping plane (issue #311)."""
    viewer_client.enable_polyline_picking()
    xs = np.linspace(-2, 2, 41, dtype=np.float32)
    line = np.stack([xs, np.zeros_like(xs), np.zeros_like(xs)], axis=1)
    viewer_client.add_polyline("ln", line, color=0xFF8800, line_width=3)
    tube_spine = line + np.array([0, 0, 1.5], dtype=np.float32)
    w = np.full(len(xs), 0.3, dtype=np.float32)
    viewer_client.add_parametric_tube("tb", tube_spine, w, w, color=0x44AAFF)
    viewer_client.add_group("hidden_grp", visible=False)
    viewer_client.add_polyline(
        "under_hidden",
        line + np.array([0, 0, -1.5], dtype=np.float32),
        parent="hidden_grp",
    )
    viewer_client.set_camera(position=[0, -10, 0.5], target=[0, 0, 0.5])
    settle(viewer_client)
    frames(viewer_page, 2)

    def pick_at(world):
        x, y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, world)
        return viewer_page.evaluate(
            "([x, y]) => { const p = window.threejsViewer._polylinePick._pickAt(x, y);"
            " return p && {id: p.id, fraction: p.fraction}; }",
            [x, y],
        )

    assert pick_at([1.5, 0, 0])["id"] == "ln"
    assert pick_at([1.5, 0, 1.5])["id"] == "tb"
    assert pick_at([1.5, 0, -1.5]) is None

    viewer_client.set_draw_range("ln", 0.5)
    viewer_client.set_draw_range("tb", 0.5)
    settle(viewer_client)
    assert pick_at([1.5, 0, 0]) is None
    assert pick_at([1.5, 0, 1.5]) is None
    drawn = pick_at([-1.0, 0, 0])
    assert drawn["id"] == "ln" and drawn["fraction"] <= 0.5
    assert pick_at([-1.0, 0, 1.5])["fraction"] <= 0.5

    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=-1.5, show_helper=False)
    settle(viewer_client)
    # Normal +x keeps x >= -1.5; the line left of it is clipped away.
    assert pick_at([-1.8, 0, 0]) is None
    assert pick_at([-1.0, 0, 0])["id"] == "ln"


@pytest.mark.browser
def test_tube_pick_flat_bead_occludes_only_where_crossed(viewer_client, viewer_page):
    """A wide, flat bead in front does not hide a bead the ray reaches above
    it: occlusion follows the bead box, not a circle of the bead's largest
    half-extent around its spine."""
    viewer_client.enable_polyline_picking()
    xs = np.linspace(-2, 2, 21, dtype=np.float32)
    front = np.stack([xs, np.full_like(xs, -1.0), np.zeros_like(xs)], axis=1)
    back = np.stack([xs, np.full_like(xs, 1.0), np.full_like(xs, 0.5)], axis=1)
    viewer_client.add_parametric_tube(
        "flat", front, np.full(21, 3.0, np.float32), np.full(21, 0.1, np.float32)
    )
    viewer_client.add_parametric_tube(
        "back", back, np.full(21, 0.3, np.float32), np.full(21, 0.3, np.float32)
    )
    viewer_client.set_camera(position=[0, -10, 3], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)

    x, y_back = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.5, 1.0, 0.5])
    _, y_front = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.5, -1.0, 0.0])
    rows = viewer_page.evaluate(_PICK_COLUMN_JS, [x, int(y_back) - 15, int(y_front)])
    # The flat bead spans y -2.5..0.5, the back bead y 0.85..1.15.
    back_rows = [r for r in rows if r["truthY"] is not None and r["truthY"] > 0.7]
    front_rows = [r for r in rows if r["truthY"] is not None and r["truthY"] < 0.7]
    assert back_rows and front_rows, rows
    assert all(r["onY"] == pytest.approx(1.0) for r in back_rows), back_rows
    assert all(r["onY"] == pytest.approx(-1.0) for r in front_rows), front_rows


@pytest.mark.browser
def test_tube_pick_connected_walls_keep_near_wall(viewer_client, viewer_page):
    """Near and far wall of a U-shaped tube stay separate candidates next to
    the turn that joins them on screen, so the visible near wall wins."""
    viewer_client.enable_polyline_picking()
    leg = np.linspace(-2, 2, 21, dtype=np.float32)
    turn = np.linspace(-np.pi / 2, np.pi / 2, 9, dtype=np.float32)[1:-1]
    spine = np.concatenate(
        [
            np.stack([leg, np.full_like(leg, -1.0), np.zeros_like(leg)], axis=1),
            np.stack([2 + np.cos(turn), np.sin(turn), np.zeros_like(turn)], axis=1),
            np.stack([leg[::-1], np.full_like(leg, 1.0), np.zeros_like(leg)], axis=1),
        ]
    ).astype(np.float32)
    w = np.full(len(spine), 0.8, dtype=np.float32)
    viewer_client.add_parametric_tube("u", spine, w, w * 1.5, color=0x44AAFF)
    viewer_client.set_camera(position=[0, -14, 2.2], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)

    for wx in (1.6, 2.0, 2.4):
        x, near_y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [wx, -1.0, 0.0])
        _, far_y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [wx, 1.0, 0.0])
        rows = viewer_page.evaluate(_PICK_COLUMN_JS, [x, int(near_y), int(far_y) - 1])
        near = [r for r in rows if r["truthY"] is not None and r["truthY"] < -0.5]
        assert near, rows
        assert all(r["onY"] is not None and r["onY"] < -0.5 for r in near), (wx, near)


@pytest.mark.browser
def test_tube_pick_ignores_undrawn_part_of_frontier_segment(viewer_client, viewer_page):
    """The frontier segment of a partly drawn tube is hit-tested only up to
    the frontier, so empty space past it picks nothing."""
    viewer_client.enable_polyline_picking()
    spine = np.array([[-2, 0, 0], [2, 0, 0]], dtype=np.float32)
    w = np.full(2, 0.3, dtype=np.float32)
    viewer_client.add_parametric_tube("two", spine, w, w)
    viewer_client.set_camera(position=[0, -10, 0], target=[0, 0, 0])
    viewer_client.set_draw_range("two", 0.25)
    settle(viewer_client)
    frames(viewer_page, 2)

    def pick_at(world):
        x, y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, world)
        return viewer_page.evaluate(
            "([x, y]) => { const p = window.threejsViewer._polylinePick._pickAt(x, y);"
            " return p && {x: p.point.x, fraction: p.fraction}; }",
            [x, y],
        )

    assert pick_at([1.5, 0, 0]) is None
    hit = pick_at([-1.5, 0, 0])
    assert hit is not None and hit["x"] == pytest.approx(-1.5, abs=0.05)


@pytest.mark.browser
def test_polyline_picking_occlusion_can_be_turned_back_on(viewer_client, viewer_page):
    """``occlusion=True`` after ``occlusion=False`` restores occlusion, although
    Python leaves the default off the wire."""
    occlusion = "() => window.threejsViewer._polylinePick.occlusion"
    viewer_client.enable_polyline_picking(occlusion=False)
    settle(viewer_client)
    assert viewer_page.evaluate(occlusion) is False
    viewer_client.enable_polyline_picking(occlusion=True)
    settle(viewer_client)
    assert viewer_page.evaluate(occlusion) is True


@pytest.mark.browser
def test_polyline_hover_cursor_does_not_flicker(viewer_client, viewer_page):
    """Hovering along a pickable line keeps the crosshair: the view gimbal's
    per-move hover handler used to reset the cursor on every pointer move,
    which alternated with picking's crosshair at frame rate."""
    viewer_client.enable_polyline_picking()
    pts = np.array([[-2, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("ln", pts, line_width=6)
    viewer_client.set_camera(position=[0, -8, 0], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)

    x0, y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [-1.0, 0.0, 0.0])
    x1, _ = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [1.0, 0.0, 0.0])
    viewer_page.mouse.move(x0, y)
    frames(viewer_page, 3)
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getCanvas().style.cursor")
        == "crosshair"
    )
    viewer_page.evaluate(
        """() => {
          const c = window.threejsViewer.getCanvas();
          window.__cursors = [];
          new MutationObserver(() => window.__cursors.push(c.style.cursor))
            .observe(c, {attributes: true, attributeFilter: ['style']});
        }"""
    )
    viewer_page.mouse.move(x1, y, steps=30)
    frames(viewer_page, 3)
    cursors = viewer_page.evaluate("() => window.__cursors")
    assert "" not in cursors, cursors


@pytest.mark.browser
def test_polyline_hover_follows_a_zoom_under_a_resting_pointer(
    viewer_client, viewer_page
):
    """A zoom or pan with the pointer at rest picks again under it: the hover
    reports the point now under the cursor, and clears once the line has left it."""
    viewer_client.enable_polyline_picking()
    pts = np.array([[-2, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("ln", pts, line_width=6)
    viewer_client.set_camera(position=[0, -8, 0], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 2)
    viewer_page.evaluate(
        "() => { window.__hov = []; window.threejsViewer.onPolylineHover(p => window.__hov.push(p ? (p.point.x ?? p.point[0]) : null)); }"
    )
    x, y = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [1.0, 0.0, 0.0])
    viewer_page.mouse.move(x, y)
    frames(viewer_page, 3)
    assert abs(viewer_page.evaluate("() => window.__hov.at(-1)") - 1.0) < 0.1
    # Pan sideways without moving the pointer: the point under it shifts by the pan.
    viewer_client.set_camera(position=[0.5, -8, 0], target=[0.5, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 4)
    assert abs(viewer_page.evaluate("() => window.__hov.at(-1)") - 1.5) < 0.1
    # Pan the line out from under the pointer: the hover clears.
    viewer_client.set_camera(position=[0.5, -8, 3], target=[0.5, 0, 3])
    settle(viewer_client)
    frames(viewer_page, 4)
    assert viewer_page.evaluate("() => window.__hov.at(-1)") is None


@pytest.mark.browser
def test_polyline_pick_js_hook(viewer_client, viewer_page):
    """A client-side JS hook (``viewer.onPolylinePick`` / ``onPolylineHover``)
    receives picks directly in the browser — no Python round-trip — and
    auto-enables picking."""
    pts = np.array([[-2, 0, 0], [0, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("jsline", pts, color=0x44AAFF, line_width=6)
    deadline = time.time() + 5
    while time.time() < deadline:
        if "jsline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    # Register hooks purely in the browser; this also enables picking (no
    # enable_polyline_picking() call from Python).
    viewer_page.evaluate(
        """() => {
            window.__jsPicks = [];
            window.__jsHovers = 0;
            window.threejsViewer.onPolylinePick(p => window.__jsPicks.push(p));
            window.threejsViewer.onPolylineHover(p => { if (p) window.__jsHovers++; });
        }"""
    )

    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    cx, cy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, 0.0, 0.0])
    viewer_page.mouse.move(cx, cy)
    time.sleep(0.05)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.2)

    js_picks = viewer_page.evaluate("() => window.__jsPicks")
    js_hovers = viewer_page.evaluate("() => window.__jsHovers")
    assert js_picks, "JS pick hook never fired"
    pick = js_picks[-1]
    assert pick["id"] == "jsline"
    assert pick["kind"] == "line", pick["kind"]
    assert 0.4 <= pick["fraction"] <= 0.6, pick["fraction"]
    # Payload point is a plain {x, y, z} object for JS consumers.
    assert abs(pick["point"]["x"]) < 0.25, pick["point"]
    assert js_hovers > 0, "JS hover hook never fired on pointer move"


@pytest.mark.browser
def test_polyline_pick_pickable_false(viewer_client, viewer_page):
    """A polyline added with ``pickable=False`` is excluded from picking even
    when picking is enabled — a click on it sends nothing back, yet the object
    is still present and rendered (only its hit-testing is opted out)."""
    picks = []
    viewer_client.on_polyline_pick(lambda p: picks.append(p))

    pts = np.array([[-2, 0, 0], [0, 0, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline(
        "optout", pts, color=0x44AAFF, line_width=6, pickable=False
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        if "optout" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    cx, cy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, 0.0, 0.0])
    viewer_page.mouse.move(cx, cy)
    time.sleep(0.05)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)

    assert picks == [], "pickable=False object must be excluded from picking"
    assert "optout" in viewer_client.query_scene()["objects"]


@pytest.mark.browser
def test_parametric_tube_pickable_false(viewer_client, viewer_page):
    """A parametric tube added with ``pickable=False`` is likewise excluded —
    a click on the bead body sends nothing back."""
    picks = []
    viewer_client.on_polyline_pick(lambda p: picks.append(p))

    direction = np.array([1.0, 0.6, 0.4], dtype=np.float32)
    spine = np.array([t * direction for t in (-2, -1, 0, 1, 2)], dtype=np.float32)
    widths = np.full(len(spine), 0.5, dtype=np.float32)
    heights = np.full(len(spine), 0.5, dtype=np.float32)
    viewer_client.add_parametric_tube(
        "optoutbead", spine, widths, heights, color=0x44AAFF, pickable=False
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        if "optoutbead" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("parametric tube was never created in the browser")

    viewer_page.evaluate("() => window.threejsViewer.resetView()")
    time.sleep(0.4)

    cx, cy = viewer_page.evaluate(_PROJECT_WORLD_TO_PIXELS, [0.0, 0.0, 0.0])
    viewer_page.mouse.move(cx, cy)
    time.sleep(0.05)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    time.sleep(0.25)

    assert picks == [], "pickable=False tube must be excluded from picking"
    assert "optoutbead" in viewer_client.query_scene()["objects"]


def _get_material_fog(page, obj_id):
    """Read the first material's `.fog` flag for an object by id, or None."""
    return page.evaluate(
        "(id) => {"
        " const o = window.threejsViewer._objects.get(id);"
        " if (!o) return null;"
        " let fog = null;"
        " o.traverse((c) => {"
        "  if (fog !== null || !c.material) return;"
        "  const m = Array.isArray(c.material) ? c.material[0] : c.material;"
        "  if (m) fog = m.fog;"
        " });"
        " return fog;"
        "}",
        obj_id,
    )


@pytest.mark.browser
def test_depth_cue_fog_scoped_to_polylines(viewer_client, viewer_page):
    """Distance fog must darken only polylines. `scene.fog` is global and every
    material defaults to `fog:true`, so without scoping the mesh would dim too.
    Assert the mesh material's `.fog` is forced off while fog is active (line
    on), then restored to its original value when fog is turned off."""
    viewer_client.add_box("fogbox")
    pts = np.array([[-2, 0, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("fogline", pts, color=0x44AAFF, line_width=4)

    # Wait for the (binary-loaded) polyline to register.
    deadline = time.time() + 5
    while time.time() < deadline:
        if "fogline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    # Mesh materials default to fog enabled.
    assert _get_material_fog(viewer_page, "fogbox") is True

    viewer_client.set_depth_cue(fog=True)
    box_fog = line_fog = None
    for _ in range(40):
        time.sleep(0.05)
        box_fog = _get_material_fog(viewer_page, "fogbox")
        line_fog = _get_material_fog(viewer_page, "fogline")
        if box_fog is False and line_fog is True:
            break
    assert box_fog is False, (
        f"mesh fog should be forced off while fog active, got {box_fog!r}"
    )
    assert line_fog is True, (
        f"polyline fog should be on while fog active, got {line_fog!r}"
    )

    # Turning fog off restores the mesh material to its original fog value.
    viewer_client.set_depth_cue(fog=False)
    box_fog = None
    for _ in range(40):
        time.sleep(0.05)
        box_fog = _get_material_fog(viewer_page, "fogbox")
        if box_fog is True:
            break
    assert box_fog is True, (
        f"mesh fog should be restored after fog off, got {box_fog!r}"
    )


@pytest.mark.browser
def test_depth_cue_edl_depth_is_line_only(viewer_client, viewer_page):
    """Eye-dome lighting must sculpt only polylines. The EDL pass is fed a
    line-only depth texture (polylines are placed on a dedicated camera layer
    rendered alone in a depth pre-pass), with full-scene depth bound separately
    only for the occlusion guard. Assert the polyline carries the EDL layer, the
    mesh does not, and the EDL pass samples the line-only depth target."""
    viewer_client.add_box("edlbox")
    pts = np.array([[-2, 0, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("edlline", pts, color=0x44AAFF, line_width=4)

    deadline = time.time() + 5
    while time.time() < deadline:
        if "edlline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    viewer_client.set_depth_cue(edl=True)

    state = None
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(
            "() => {"
            " const dc = window.threejsViewer._depthCue;"
            " const line = window.threejsViewer._objects.get('edlline');"
            " const box = window.threejsViewer._objects.get('edlbox');"
            " const LINE_BIT = 1 << 1;"  # EDL_LINE_LAYER = 1
            " return {"
            "  edlActive: dc.edlActive,"
            "  hasComposer: !!dc._edlPass,"
            "  lineOnEdlLayer: line ? ((line.layers.mask & LINE_BIT) !== 0) : null,"
            "  boxOnEdlLayer: box ? ((box.layers.mask & LINE_BIT) !== 0) : null,"
            "  tDepthIsLineOnly: (dc._edlPass && dc._lineDepthTarget)"
            "   ? (dc._edlPass.uniforms.tDepth.value === dc._lineDepthTarget.depthTexture) : null,"
            "  tSceneDepthBound: dc._edlPass ? (dc._edlPass.uniforms.tSceneDepth.value !== null) : null,"
            " };"
            "}"
        )
        if state and state["hasComposer"]:
            break
    assert state and state["edlActive"] is True
    assert state["lineOnEdlLayer"] is True, (
        "polyline must be on the EDL line-only layer"
    )
    assert state["boxOnEdlLayer"] is False, (
        "mesh must NOT be on the EDL line-only layer"
    )
    assert state["tDepthIsLineOnly"] is True, (
        "EDL pass must sample the line-only depth target"
    )
    assert state["tSceneDepthBound"] is True, (
        "EDL pass must bind full-scene depth for the occlusion guard"
    )


@pytest.mark.browser
def test_depth_cue_edl_preserves_background(viewer_client, viewer_page):
    """Enabling EDL must not change the background colour. The EffectComposer's
    OutputPass tone-maps everything it renders, which would darken a solid
    background (ACES toe: #222 -> #101). The fix renders the background
    transparent through the composer (NoBlending output pass over an alpha
    canvas) so the untone-mapped canvas CSS background-color shows instead,
    matching the direct render path. Assert the structural guarantees: the GL
    context has alpha, the canvas CSS background is the #222222 clear colour, and
    the composer's final pass replaces pixels (NoBlending) rather than blending
    a tone-mapped background over them."""
    pts = np.array([[-2, 0, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("bgline", pts, color=0x44AAFF, line_width=4)

    deadline = time.time() + 5
    while time.time() < deadline:
        if "bgline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    viewer_client.set_depth_cue(edl=True)

    state = None
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " const dc = v._depthCue;"
            " const gl = v._renderer.getContext();"
            " const passes = (dc._composer && dc._composer.passes) || [];"
            " const smaa = passes[passes.length - 1];"
            " const out = passes[passes.length - 2];"
            " const NO_BLENDING = 0;"  # THREE.NoBlending
            " return {"
            "  hasComposer: !!dc._composer,"
            "  ctxAlpha: gl.getContextAttributes().alpha,"
            "  canvasBg: v._renderer.domElement.style.backgroundColor,"
            "  outNoBlend: out && out.material"
            "   ? (out.material.blending === NO_BLENDING) : null,"
            "  smaaLast: !!(smaa && smaa === dc._smaaPass),"
            "  parityStable: dc._composer"
            "   ? (dc._composer.readBuffer === dc._composer.renderTarget2"
            "      && dc._composer.renderTarget2.depthTexture === dc._depthTexture) : null,"
            "  smaaNoBlend: smaa && smaa._materialBlend"
            "   ? (smaa._materialBlend.blending === NO_BLENDING) : null,"
            " };"
            "}"
        )
        if state and state["hasComposer"]:
            break
    assert state and state["hasComposer"], "composer never built after EDL on"
    assert state["ctxAlpha"] is True, (
        "renderer must use an alpha context so the canvas can be transparent"
    )
    assert state["canvasBg"] == "rgb(34, 34, 34)", (
        f"canvas CSS background must be the #222222 clear colour, got {state['canvasBg']!r}"
    )
    assert state["outNoBlend"] is True, (
        "composer output pass must use NoBlending so background pixels are "
        "replaced (transparent) rather than blended as a tone-mapped colour"
    )
    assert state["smaaLast"] is True, (
        "SMAA anti-aliasing pass must be the final composer pass (after OutputPass, "
        "so its luma edge detection sees display-referred colour)"
    )
    assert state["parityStable"] is True, (
        "composer read buffer must be renderTarget2 (the one carrying the EDL "
        "depth texture) between frames; an odd swap count per frame would flip "
        "it every other frame and render blank"
    )
    assert state["smaaNoBlend"] is True, (
        "SMAA blend quad must use NoBlending (writes to screen) so transparent "
        "background pixels are replaced, not blended over the prior frame"
    )


@pytest.mark.browser
def test_depth_cue_fog_rescopes_on_shading_toggle(viewer_client, viewer_page):
    """The `M`/`N` shading-debug toggles swap a mesh's material (a shared
    MeshNormalMaterial) or add a wireframe-overlay child mesh — both default to
    `fog:true` and do NOT bump `_objGeneration`. With fog active the per-frame
    `update()` must re-scope on a wireframe/shading mode change, or those newly
    assigned/created materials dim under the global `scene.fog`, breaking the
    polyline-only promise. Assert the swapped debug material and the added
    wireframe overlay both end up fog-disabled while fog is active."""
    viewer_client.add_box("fognbox")
    pts = np.array([[-2, 0, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("fognline", pts, color=0x44AAFF, line_width=4)

    deadline = time.time() + 5
    while time.time() < deadline:
        if "fognline" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("polyline was never created in the browser")

    viewer_client.set_depth_cue(fog=True)
    for _ in range(40):
        time.sleep(0.05)
        if _get_material_fog(viewer_page, "fognbox") is False:
            break

    # N -> shading mode 1 swaps in a shared MeshNormalMaterial (fog:true default).
    cur_mat_fog = (
        "() => {"
        " const o = window.threejsViewer._objects.get('fognbox');"
        " const m = Array.isArray(o.material) ? o.material[0] : o.material;"
        " return m ? m.fog : null;"
        "}"
    )
    _press_key(viewer_page, "KeyN")
    swapped_fog = None
    for _ in range(40):
        time.sleep(0.05)
        swapped_fog = viewer_page.evaluate(cur_mat_fog)
        if swapped_fog is False:
            break
    assert swapped_fog is False, (
        f"swapped shading-debug material must be fog-scoped off, got {swapped_fog!r}"
    )

    # Cycle N back to mode 0 (restore original), then M twice -> combined overlay.
    for _ in range(3):
        _press_key(viewer_page, "KeyN")
    _press_key(viewer_page, "KeyM")
    _press_key(viewer_page, "KeyM")
    overlay_fog = None
    for _ in range(40):
        time.sleep(0.05)
        overlay_fog = viewer_page.evaluate(
            "() => {"
            " const o = window.threejsViewer._objects.get('fognbox');"
            " const ov = o.userData.wireframeOverlay;"
            " return ov && ov.material ? ov.material.fog : null;"
            "}"
        )
        if overlay_fog is False:
            break
    assert overlay_fog is False, (
        f"wireframe overlay material must be fog-scoped off, got {overlay_fog!r}"
    )


_FOG_STATE_JS = (
    "() => { const v = window.threejsViewer; const box = v._objects.get('fogqbox');"
    " const worn = Array.isArray(box.material) ? box.material[0] : box.material;"
    " const own = box.userData.originalMaterial ?? box.material;"
    " const line = v._objects.get('fogqline');"
    " const lm = Array.isArray(line.material) ? line.material[0] : line.material;"
    " return { worn: worn.fog, own: own.fog, clay: v._shading._clayMat?.fog ?? null,"
    "   line: lm.fog, isClay: worn === v._shading._clayMat }; }"
)


def _wait_fog_state(page, want):
    """Poll the fog flags until every key in ``want`` matches (the scope pass
    runs from the render loop, one frame after the switch)."""
    state = None
    for _ in range(40):
        state = page.evaluate(_FOG_STATE_JS)
        if all(state[k] == v for k, v in want.items()):
            return state
        time.sleep(0.05)
    pytest.fail(f"fog scope never reached {want!r}, last {state!r}")


@pytest.mark.browser
@pytest.mark.parametrize("fog_first", [True, False])
def test_depth_cue_fog_rescopes_on_display_quality(
    viewer_client, viewer_page, fog_first
):
    """Low quality swaps in a shared MeshLambertMaterial clay (fog:true by
    default) without bumping _objGeneration, and high restores the parked
    originals. Fog must stay off both the worn and the own material in either
    order (fog then low, or low then fog), and come back on both when fog is
    switched off."""
    viewer_client.add_box("fogqbox")
    pts = np.array([[-2, 0, 0], [0, 1, 0], [2, 0, 0]], dtype=np.float32)
    viewer_client.add_polyline("fogqline", pts, color=0x44AAFF, line_width=4)
    settle(viewer_client)
    if fog_first:
        viewer_client.set_depth_cue(fog=True)
        _wait_fog_state(viewer_page, {"worn": False, "line": True})
        viewer_client.set_display_quality("low")
    else:
        viewer_client.set_display_quality("low")
        settle(viewer_client)
        frames(viewer_page)
        assert viewer_page.evaluate(_FOG_STATE_JS)["isClay"] is True
        viewer_client.set_depth_cue(fog=True)
    state = _wait_fog_state(viewer_page, {"worn": False, "own": False, "line": True})
    assert state["isClay"] is True and state["clay"] is False
    viewer_client.set_display_quality("high")
    state = _wait_fog_state(viewer_page, {"worn": False, "own": False, "line": True})
    assert state["isClay"] is False
    viewer_client.set_depth_cue(fog=False)
    state = _wait_fog_state(viewer_page, {"worn": True, "own": True})
    assert state["clay"] is True


_WIRE_STATE_JS = (
    "() => { const v = window.threejsViewer;"
    " const mat = (id) => { const o = v._objects.get(id);"
    "   return Array.isArray(o.material) ? o.material[0] : o.material; };"
    " const own = (id) => v._objects.get(id).userData.originalMaterial ?? mat(id);"
    " return { worn: mat('wqbox').wireframe, own: own('wqbox').wireframe,"
    "   cage: mat('wqcage').wireframe, cageOwn: own('wqcage').wireframe,"
    "   clay: v._shading._clayMat?.wireframe ?? null,"
    "   isClay: mat('wqbox') === v._shading._clayMat, mode: v._shading.wireframeMode }; }"
)


@pytest.mark.browser
def test_wireframe_composes_with_display_quality(viewer_client, viewer_page):
    """M mode 1 survives a low/high switch (the swapped-in clay and the
    restored original both carry it), cycling M back to 0 clears it from both,
    and a cage added with wireframe=True keeps its own flag throughout."""
    viewer_client.add_box("wqbox", color=0x3366CC)
    viewer_client.add_box("wqcage", color=0xCC3333, wireframe=True, position=[2, 0, 0])
    settle(viewer_client)
    _press_key(viewer_page, "KeyM")
    frames(viewer_page)
    state = viewer_page.evaluate(_WIRE_STATE_JS)
    assert (state["mode"], state["worn"], state["cage"]) == (1, True, True)

    viewer_client.set_display_quality("low")
    settle(viewer_client)
    frames(viewer_page)
    state = viewer_page.evaluate(_WIRE_STATE_JS)
    assert state["isClay"] is True
    assert (state["worn"], state["clay"], state["own"], state["cage"]) == (True,) * 4

    viewer_client.set_display_quality("high")
    settle(viewer_client)
    frames(viewer_page)
    state = viewer_page.evaluate(_WIRE_STATE_JS)
    assert state["isClay"] is False
    assert (state["worn"], state["cage"]) == (True, True)

    _press_key(viewer_page, "KeyM")  # 2: overlay
    _press_key(viewer_page, "KeyM")  # 0
    frames(viewer_page)
    state = viewer_page.evaluate(_WIRE_STATE_JS)
    assert (state["mode"], state["worn"], state["clay"]) == (0, False, False)
    # The cage's own wireframe=True is restored, not clobbered.
    assert state["cage"] is True

    # And an object added while M is on comes in wireframed too.
    viewer_client.set_display_quality("low")
    _press_key(viewer_page, "KeyM")
    viewer_client.add_box("wqlate", color=0x33CC33, position=[4, 0, 0])
    settle(viewer_client)
    frames(viewer_page)
    assert viewer_page.evaluate(
        "() => { const o = window.threejsViewer._objects.get('wqlate');"
        " return [o.material.wireframe, o.userData.originalMaterial.wireframe]; }"
    ) == [True, True]


# Move/rotate gizmo: top-down camera so a horizontal drag maps to world +X.
_GIZMO_TOPDOWN = """() => {
  const v = window.threejsViewer;
  v._camera.position.set(0,0,8); v._camera.up.set(0,1,0);
  v._controls.target.set(0,0,0); v._camera.lookAt(0,0,0);
  v._controls.update(); v._camera.updateMatrixWorld(true);
}"""

_GIZMO_PROJECT_ORIGIN = """() => {
  const v = window.threejsViewer;
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  const ndc = v._camera.position.clone().set(0,0,0).project(v._camera);
  return { x: (ndc.x*0.5+0.5)*w, y: (-ndc.y*0.5+0.5)*h };
}"""

# Browser viewer state lands asynchronously (WS round-trip from the Python client,
# plus a render-loop tick for things like camera-sync). Poll the actual condition
# instead of sleeping a fixed interval, which races under CPU contention.


def _wait_for(page, js_predicate, timeout=5000):
    """Wait until a JS predicate (an arrow-function string returning truthy)
    holds in the page. A throw inside the predicate (e.g. touching viewer state
    that isn't constructed yet) is treated as "not ready" so the poll keeps
    going, rather than failing the wait. Raises on timeout, so it doubles as an
    assertion."""
    guarded = f"() => {{ try {{ return ({js_predicate})(); }} catch (e) {{ return false; }} }}"
    page.wait_for_function(guarded, timeout=timeout)


def _wait_until(predicate, timeout=5.0, interval=0.02):
    """Poll a Python-side predicate until it returns truthy — for state delivered
    on the client's WS receive thread (e.g. move-callback dispatch). Returns True
    if it became truthy within `timeout`, else False (one last check is made at
    the deadline)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


@pytest.mark.browser
def test_move_gizmo_attaches_and_reports(viewer_client, viewer_page):
    """enable_move_gizmo(id) attaches the gizmo; dragging the X arrow moves the
    object in +X and reports the new transform back to on_object_move."""
    moves = []
    viewer_client.on_object_move(moves.append)
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.objectId === 'box' && g.helper.visible; }",
    )

    state = viewer_page.evaluate(
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return { id: g.objectId, vis: g.helper.visible, mode: g.control.mode }; }"
    )
    assert state == {"id": "box", "vis": True, "mode": "translate"}

    # Re-assert the top-down camera right before dragging (so the projection is
    # current), then grab the centre screen-plane handle, which sits exactly at
    # the projected origin — at this camera it translates in world XY, so a
    # rightward drag is +X. Deterministic regardless of viewport size.
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    cx, cy = proj["x"], proj["y"]
    x0 = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('box').position.x"
    )
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    for i in range(1, 13):
        viewer_page.mouse.move(cx + i * 12, cy)
    viewer_page.mouse.up()
    assert _wait_until(lambda: bool(moves) and moves[-1]["phase"] == "end"), (
        "on_object_move never delivered an 'end' report"
    )
    x1 = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('box').position.x"
    )

    assert x1 > x0 + 0.1, f"box did not move in +X ({x0} -> {x1})"
    assert moves[-1]["id"] == "box"


@pytest.mark.browser
def test_move_gizmo_mode_switch_and_disable(viewer_client, viewer_page):
    """setGizmoMode swaps to rotate; disable_move_gizmo detaches and hides it."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_client.enable_move_gizmo("box", mode="translate")
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.objectId === 'box' && g.helper.visible; }",
    )
    viewer_page.evaluate("() => window.threejsViewer.setGizmoMode('rotate')")
    mode = viewer_page.evaluate(
        "() => window.threejsViewer._transformGizmo.control.mode"
    )
    assert mode == "rotate"

    viewer_client.disable_move_gizmo()
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return !g.object && !g.helper.visible && !g.enabled; }",
    )
    st = viewer_page.evaluate(
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return { hasObj: !!g.object, vis: g.helper.visible, enabled: g.enabled }; }"
    )
    assert st == {"hasObj": False, "vis": False, "enabled": False}


@pytest.mark.browser
def test_move_gizmo_click_to_select(viewer_client, viewer_page):
    """With click-select on, clicking an object attaches the gizmo to it."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo()  # no id → wait for a click
    _wait_for(viewer_page, "() => window.threejsViewer._transformGizmo.enabled")
    assert (
        viewer_page.evaluate("() => window.threejsViewer._transformGizmo.objectId")
        is None
    )

    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    # The gizmo isn't attached yet (no handles drawn), so a click on the box body
    # near screen-centre selects it. Small offset keeps it well within the box.
    viewer_page.mouse.click(proj["x"] - 15, proj["y"] + 15)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo.objectId === 'box'",
    )


@pytest.mark.browser
def test_move_gizmo_tracks_camera_switch(viewer_client, viewer_page):
    """The gizmo follows the active camera when the viewer switches persp↔ortho,
    so hit-testing/projection don't break (TransformControls keeps its own camera
    ref). Regression for the construction-time-camera bug."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo.objectId === 'box'",
    )
    assert viewer_page.evaluate(
        "() => window.threejsViewer._transformGizmo.control.camera.isPerspectiveCamera === true"
    )
    viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")  # → ortho
    # control.camera is synced in the render-loop update(), a frame or two later.
    _wait_for(
        viewer_page,
        "() => { const v = window.threejsViewer;"
        " return v._transformGizmo.control.camera === v._camera"
        " && v._camera.isOrthographicCamera === true; }",
    )


@pytest.mark.browser
def test_attach_move_gizmo_reaches_untracked_object(viewer_client, viewer_page):
    """attachMoveGizmo attaches the gizmo to a bare Object3D the viewer never
    tracked in _objects (the embedder's sentinel case) and auto-enables the
    controller — enableMoveGizmo({id}) can only reach _objects members."""
    state = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const g = v._transformGizmo;
            const wasEnabled = g.enabled;   // never enabled in this test → false
            // Reach the real Object3D class via the scene's prototype chain
            // (THREE is module-scoped, not exposed on window).
            const Object3D = Object.getPrototypeOf(Object.getPrototypeOf(v._scene)).constructor;
            const obj = new Object3D();
            obj.position.set(1, 2, 3);
            v._scene.add(obj);
            v.attachMoveGizmo(obj);
            return {
                wasEnabled,
                enabled: g.enabled,
                vis: g.helper.visible,
                isTarget: g.object === obj,
                objectId: g.objectId,
                tracked: [...v._objects.values()].includes(obj),
            };
        }"""
    )
    assert state == {
        "wasEnabled": False,
        "enabled": True,  # attach auto-activated the controller
        "vis": True,
        "isTarget": True,
        "objectId": None,  # not in _objects → reverse lookup is null
        "tracked": False,
    }


@pytest.mark.browser
def test_move_gizmo_alt_is_momentary(viewer_client, viewer_page):
    """Alt is a momentary rotate override: from a translate base it switches to
    rotate while held and back on release; from a caller-set rotate base an Alt
    tap leaves the base untouched (regression — Alt release used to hard-reset to
    translate, clobbering setGizmoMode('rotate'))."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_client.enable_move_gizmo("box")  # base mode = translate
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.enabled && g.objectId === 'box'; }",
    )

    # Dispatch an Alt keydown/keyup (with altKey set) to the gizmo's window
    # listener and read back the effective control mode + the persistent base.
    alt = """(down) => {
        const el = window.threejsViewer.container;
        el.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', {
            key: 'Alt', code: 'AltLeft', altKey: down, bubbles: true }));
        const g = window.threejsViewer._transformGizmo;
        return { control: g.control.getMode(), base: g.mode };
    }"""

    # Translate base: Alt down → rotate, Alt up → translate (normal toggle intact).
    assert viewer_page.evaluate(alt, True) == {"control": "rotate", "base": "translate"}
    assert viewer_page.evaluate(alt, False) == {
        "control": "translate",
        "base": "translate",
    }

    # Caller sets a rotate base; an Alt tap must not clobber it back to translate.
    viewer_page.evaluate("() => window.threejsViewer.setGizmoMode('rotate')")
    assert viewer_page.evaluate(alt, True) == {"control": "rotate", "base": "rotate"}
    assert viewer_page.evaluate(alt, False) == {"control": "rotate", "base": "rotate"}


_GIZMO_AXES = (
    "() => { const c = window.threejsViewer._transformGizmo.control;"
    " return { x: c.showX, y: c.showY, z: c.showZ }; }"
)


@pytest.mark.browser
def test_set_gizmo_axes_constrains_and_resets_on_detach(viewer_client, viewer_page):
    """set_gizmo_axes drives TransformControls.showX/Y/Z over the wire; detaching
    the gizmo (disable) restores all axes so the next attach isn't constrained."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo.objectId === 'box'",
    )

    viewer_client.set_gizmo_axes(x=False, y=False, z=True)
    _wait_for(
        viewer_page,
        "() => { const c = window.threejsViewer._transformGizmo.control;"
        " return c.showX === false && c.showY === false && c.showZ === true; }",
    )
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": False, "y": False, "z": True}

    viewer_client.disable_move_gizmo()
    _wait_for(
        viewer_page,
        "() => { const c = window.threejsViewer._transformGizmo.control;"
        " return c.showX && c.showY && c.showZ; }",
    )
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": True, "y": True, "z": True}
    all_on = {"x": True, "y": True, "z": True}
    assert viewer_page.evaluate("() => window.threejsViewer.getGizmoAxes()") == {
        "translate": all_on,
        "rotate": all_on,
    }


@pytest.mark.browser
def test_set_gizmo_axes_per_mode_follows_live_mode(viewer_client, viewer_page):
    """A rotate-only mask hides one ring but no arrow (issue #220), and follows
    the live mode through setGizmoMode and the Alt momentary override."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo.objectId === 'box'",
    )
    viewer_client.set_gizmo_axes(rotate={"z": False})
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo._primary.axes.rotate.z === false",
    )
    # Translate base: every arrow stays.
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": True, "y": True, "z": True}

    alt = """(down) => {
        window.threejsViewer.container.dispatchEvent(new KeyboardEvent(
            down ? 'keydown' : 'keyup',
            { key: 'Alt', code: 'AltLeft', altKey: down, bubbles: true }));
    }"""
    viewer_page.evaluate(alt, True)
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": True, "y": True, "z": False}
    viewer_page.evaluate(alt, False)
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": True, "y": True, "z": True}

    viewer_page.evaluate("() => window.threejsViewer.setGizmoMode('rotate')")
    assert viewer_page.evaluate(_GIZMO_AXES) == {"x": True, "y": True, "z": False}

    # Public getter reports the applied masks as a copy (issue #223).
    assert viewer_page.evaluate("() => window.threejsViewer.getGizmoAxes()") == {
        "translate": {"x": True, "y": True, "z": True},
        "rotate": {"x": True, "y": True, "z": False},
    }
    assert (
        viewer_page.evaluate(
            "() => { const v = window.threejsViewer; v.getGizmoAxes().rotate.z = true;"
            " return v.getGizmoAxes().rotate.z; }"
        )
        is False
    )

    # A pinned gizmo carries its own per-mode masks and starts in its base mode.
    viewer_client.add_gizmo(
        "box", mode="rotate", translate={"z": False}, rotate=(0, 0, 1)
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo._extra.length === 1"
    )
    pinned = (
        "() => { const c = window.threejsViewer._transformGizmo._extra[0].control;"
        " return { x: c.showX, y: c.showY, z: c.showZ }; }"
    )
    assert viewer_page.evaluate(pinned) == {"x": False, "y": False, "z": True}
    viewer_page.evaluate(alt, False)  # modifier sync falls back to the rotate base
    assert viewer_page.evaluate(pinned) == {"x": False, "y": False, "z": True}
    viewer_page.evaluate(
        "() => { const t = window.threejsViewer._transformGizmo;"
        " t._setControlMode(t._extra[0], 'translate'); }"
    )
    assert viewer_page.evaluate(pinned) == {"x": True, "y": True, "z": False}


# Project the 'box' object's world position to screen pixels (its gizmo's centre
# handle sits there once attached). Like _GIZMO_PROJECT_ORIGIN but for the object.
_GIZMO_PROJECT_BOX = """() => {
  const v = window.threejsViewer;
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  const o = v._objects.get('box');
  o.updateMatrixWorld(true);
  const ndc = o.position.clone().setFromMatrixPosition(o.matrixWorld).project(v._camera);
  return { x: (ndc.x*0.5+0.5)*w, y: (-ndc.y*0.5+0.5)*h };
}"""


@pytest.mark.browser
def test_move_gizmo_relative_snap_steps_from_grab(viewer_client, viewer_page):
    """translate_snap_relative quantises the drag delta from the grab-time
    position, not an absolute world grid: a box starting at a non-grid x lands on
    start + k*step (preserving its off-grid offset), proving relative snapping."""
    start_x, step = 0.347, 0.1
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo(
        "box", translate_snap=step, translate_snap_relative=True
    )
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.objectId === 'box' && g.helper.visible; }",
    )
    # Park the box at an off-grid x, then grab its (now off-origin) centre handle.
    viewer_page.evaluate(
        f"() => window.threejsViewer._objects.get('box').position.set({start_x}, 0, 0)"
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_BOX)
    cx, cy = proj["x"], proj["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    for i in range(1, 13):
        viewer_page.mouse.move(cx + i * 12, cy)
    viewer_page.mouse.up()
    assert _wait_until(
        lambda: viewer_page.evaluate(
            "() => !window.threejsViewer._transformGizmo.control.dragging"
        )
    )
    x1 = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('box').position.x"
    )
    steps = round((x1 - start_x) / step)
    assert steps >= 1, f"box did not move in +X ({start_x} -> {x1})"
    # Lands exactly on a relative step (offset 0.047 preserved); absolute snapping
    # would instead land on a multiple of 0.1, ~0.047 away from this.
    assert abs(x1 - (start_x + steps * step)) < 1e-6, (
        f"x1={x1} is not start+{steps}*{step}; relative snap not applied"
    )


@pytest.mark.browser
def test_move_gizmo_object_change_hook_runs_before_report(viewer_client, viewer_page):
    """onObjectChange fires per drag-frame before the report is sampled, and a
    mutation it makes is reflected in the onObjectMove payload (ordering: snap →
    change hooks → report). Also asserts positionStart is carried in the report."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.objectId === 'box' && g.helper.visible; }",
    )
    # A change hook that forces y=5 each frame, plus a move-report collector.
    viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            window.__chg = { n: 0, lastId: null };
            window.__moves = [];
            v.onObjectChange(p => { window.__chg.n++; window.__chg.lastId = p.id;
                                    p.object3D.position.y = 5; });
            v.onObjectMove(m => { window.__moves.push(m); });
        }"""
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_BOX)
    cx, cy = proj["x"], proj["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    for i in range(1, 13):
        viewer_page.mouse.move(cx + i * 12, cy)
    viewer_page.mouse.up()
    assert _wait_until(
        lambda: viewer_page.evaluate(
            "() => (window.__moves || []).some(m => m.phase === 'end')"
        )
    )
    state = viewer_page.evaluate(
        """() => {
            const moves = window.__moves.filter(m => m.phase === 'move');
            const end = window.__moves.filter(m => m.phase === 'end').at(-1);
            return {
                n: window.__chg.n,
                lastId: window.__chg.lastId,
                // A 'move' report is sampled inside _onObjectChange, AFTER the hook
                // runs that frame — so it pins the hook-runs-before-report contract
                // (the 'end' report is fired separately and only reads the carried
                // pose). Require at least one and that its y is the hook's mutation.
                moveCount: moves.length,
                moveY: moves.length ? moves.at(-1).position[1] : null,
                endY: end.position[1],
                startLen: (end.positionStart || []).length,
                quatStartLen: (end.quaternionStart || []).length,
            };
        }"""
    )
    assert state["n"] >= 1, "onObjectChange never fired"
    assert state["lastId"] == "box"
    # The hook mutated y before the report sampled it (verified on the move path,
    # which routes through _onObjectChange; end carries the last hooked pose too).
    assert state["moveCount"] >= 1, "no mid-drag 'move' report was sampled"
    assert state["moveY"] == 5
    assert state["endY"] == 5
    assert state["startLen"] == 3 and state["quatStartLen"] == 4


# Locate a pinned (add_gizmo) gizmo handle by name and return its screen-pixel
# centre, so a drag can grab the actual arrow / plane chip (not just the gizmo
# origin). Searches only the *translate* gizmo group (so the huge "infinite axis"
# helper lines and the other-mode handles are out of scope) and picks the
# matching handle whose geometry sits furthest from the gizmo centre — for an
# arrow that's a point on a cone, for a plane chip there's only the one. Reads
# the visible handle; the picker shares its geometry, so the hover hit lands.
_GIZMO_HANDLE_PX = """(args) => {
  const [idx, name] = args;
  const v = window.threejsViewer;
  const g = v._transformGizmo._extra[idx];
  if (!g) return null;
  g.helper.updateMatrixWorld(true);
  const V = v._camera.position.constructor;
  const group = g.control._gizmo.gizmo.translate;
  let best = null, bestLen = -1;
  group.traverse(o => {
    if (o.name !== name || o.tag === 'helper' || !o.geometry
        || !o.material || o.material.visible === false) return;
    o.geometry.computeBoundingBox();
    const c = o.geometry.boundingBox.getCenter(new V());
    const len = c.length();
    if (len > bestLen) { bestLen = len; best = o; }
  });
  if (!best) return null;
  best.geometry.computeBoundingBox();
  const c = best.geometry.boundingBox.getCenter(new V());
  c.applyMatrix4(best.matrixWorld);
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  c.project(v._camera);
  return { x: (c.x * 0.5 + 0.5) * w, y: (-c.y * 0.5 + 0.5) * h };
}"""

# Count / read the drag ghost (the translucent clone left at the start pose).
_GHOST_COUNT = (
    "() => { let n = 0; window.threejsViewer._scene.traverse("
    "o => { if (o.userData && o.userData.__gizmoGhost) n++; }); return n; }"
)
_GHOST_X = (
    "() => { let g = null; window.threejsViewer._scene.traverse("
    "o => { if (o.userData && o.userData.__gizmoGhost) g = o; });"
    " return g ? g.position.x : null; }"
)


def _box_pos(page, axis):
    return page.evaluate(
        f"() => window.threejsViewer._objects.get('box').position.{axis}"
    )


def _drag_handle(page, idx, name, dx, dy, steps=12):
    """Grab pinned-gizmo `idx`'s `name` handle and drag it by `steps` increments
    of (dx, dy) screen pixels, then wait for the drag to finish."""
    page.evaluate(_GIZMO_TOPDOWN)
    p = page.evaluate(_GIZMO_HANDLE_PX, [idx, name])
    assert p is not None, f"could not locate gizmo handle {name!r}"
    cx, cy = p["x"], p["y"]
    page.mouse.move(cx, cy)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(cx + i * dx, cy + i * dy)
    page.mouse.up()
    assert _wait_until(
        lambda: page.evaluate(
            f"() => !window.threejsViewer._transformGizmo._extra[{idx}].control.dragging"
        )
    )


@pytest.mark.browser
def test_add_gizmo_multi_dof_and_plane_margin(viewer_client, viewer_page):
    """add_gizmo pins several gizmos at once, each with its own axis constraint
    (1-DOF rail / 2-DOF plane / 3-DOF free), and the plane chips are pushed out
    from the gizmo centre by the margin."""
    for name in ("rail", "tile", "cube"):
        viewer_client.add_box(name)
    _wait_for(
        viewer_page,
        "() => ['rail','tile','cube'].every(n => window.threejsViewer._objects.has(n))",
    )
    viewer_client.add_gizmo("rail", x=False, y=False, z=True)  # 1D
    viewer_client.add_gizmo("tile", x=True, y=True, z=False)  # 2D
    viewer_client.add_gizmo("cube")  # 3D
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo._extra.length === 3",
    )

    axes = viewer_page.evaluate(
        "() => window.threejsViewer._transformGizmo._extra.map(g => ({"
        " id: g.id, x: g.control.showX, y: g.control.showY, z: g.control.showZ,"
        " vis: g.helper.visible }))"
    )
    assert axes == [
        {"id": "rail", "x": False, "y": False, "z": True, "vis": True},
        {"id": "tile", "x": True, "y": True, "z": False, "vis": True},
        {"id": "cube", "x": True, "y": True, "z": True, "vis": True},
    ]

    # The XY plane chip's geometry centroid: stock sits at ~0.21 from the gizmo
    # centre; the margin pushes it past 0.30 (scale alone keeps the centroid put).
    off = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const g = v._transformGizmo._extra[1];  // 'tile' XY-plane gizmo
            const V = v._camera.position.constructor;
            let chip = null;
            g.control._gizmo.gizmo.translate.traverse(o => {
                if (chip) return;
                if (o.name === 'XY' && o.geometry && o.material
                    && o.material.visible !== false) chip = o;
            });
            chip.geometry.computeBoundingBox();
            return chip.geometry.boundingBox.getCenter(new V()).length();
        }"""
    )
    assert off > 0.30, f"XY plane chip not pushed out by the margin (len={off})"


@pytest.mark.browser
def test_gizmo_arrow_drag_both_directions(viewer_client, viewer_page):
    """A 1-DOF (X-only) pinned gizmo: dragging the X arrow right moves the box in
    +X, dragging it left moves it back in -X (the arrow works from both sides)."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_gizmo("box", x=True, y=False, z=False)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible && g.control.showX"
        " && !g.control.showY && !g.control.showZ; }",
    )

    x0 = _box_pos(viewer_page, "x")
    _drag_handle(viewer_page, 0, "X", +14, 0)
    x1 = _box_pos(viewer_page, "x")
    assert x1 > x0 + 0.15, f"+X arrow drag did not increase x ({x0} -> {x1})"

    _drag_handle(viewer_page, 0, "X", -14, 0)
    x2 = _box_pos(viewer_page, "x")
    assert x2 < x1 - 0.15, f"-X arrow drag did not decrease x ({x1} -> {x2})"
    # Constrained to X: y stays put throughout.
    assert abs(_box_pos(viewer_page, "y")) < 1e-6


@pytest.mark.browser
def test_gizmo_plane_drag_both_directions(viewer_client, viewer_page):
    """A 2-DOF (XY) pinned gizmo: dragging the XY plane chip moves the box in both
    X and Y at once, and reverses cleanly when dragged the other way."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_gizmo("box", x=True, y=True, z=False)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible && g.control.showX"
        " && g.control.showY && !g.control.showZ; }",
    )

    x0, y0 = _box_pos(viewer_page, "x"), _box_pos(viewer_page, "y")
    # Top-down: screen right = +X, screen up (dy<0) = +Y.
    _drag_handle(viewer_page, 0, "XY", +11, -11, steps=10)
    x1, y1 = _box_pos(viewer_page, "x"), _box_pos(viewer_page, "y")
    assert x1 > x0 + 0.15 and y1 > y0 + 0.15, (
        f"plane +drag did not move both axes ({x0},{y0} -> {x1},{y1})"
    )

    _drag_handle(viewer_page, 0, "XY", -11, +11, steps=10)
    x2, y2 = _box_pos(viewer_page, "x"), _box_pos(viewer_page, "y")
    assert x2 < x1 - 0.15 and y2 < y1 - 0.15, (
        f"plane -drag did not reverse both axes ({x1},{y1} -> {x2},{y2})"
    )


# A 3/4 view (the pose where the stock fat arrow pickers bulged in front of the
# flat XY chip and stole its hover — a top-down view faces the chip head-on and
# would not exhibit the shadowing).
_GIZMO_THREEQUARTER = """() => {
  const v = window.threejsViewer;
  v._camera.position.set(2.6, -2.6, 1.9); v._camera.up.set(0, 0, 1);
  v._controls.target.set(0, 0, 0); v._camera.lookAt(0, 0, 0);
  v._controls.update(); v._camera.updateMatrixWorld(true);
}"""

# Dispatch a pointermove at a grid of points inside the visible XY chip face
# and tally which handle wins each (control.axis).
_GIZMO_CHIP_SCAN = """() => {
  const v = window.threejsViewer;
  const g = v._transformGizmo._primary;
  const control = g.control;
  g.helper.updateMatrixWorld(true);
  const canvas = v._renderer.domElement;
  const rect = canvas.getBoundingClientRect();
  const V = v._camera.position.constructor;
  const chip = control._gizmo.gizmo.translate.children.find(o => o.name === 'XY' && o.isMesh);
  if (!chip) return null;
  chip.geometry.computeBoundingBox();
  const bb = chip.geometry.boundingBox;
  const counts = {};
  let total = 0;
  for (let i = 1; i < 10; i++) {
    for (let j = 1; j < 10; j++) {
      const p = new V(bb.min.x + (bb.max.x - bb.min.x) * i / 10,
                      bb.min.y + (bb.max.y - bb.min.y) * j / 10,
                      (bb.min.z + bb.max.z) / 2).applyMatrix4(chip.matrixWorld).project(v._camera);
      canvas.dispatchEvent(new PointerEvent('pointermove', {
        clientX: rect.left + (p.x * 0.5 + 0.5) * rect.width,
        clientY: rect.top + (-p.y * 0.5 + 0.5) * rect.height,
        pointerType: 'mouse', bubbles: true}));
      total++;
      const a = control.axis || 'none';
      counts[a] = (counts[a] || 0) + 1;
    }
  }
  return {counts, total};
}"""

# Dispatch a pointermove near the tip (90% along) of one axis line and
# return what hover resolves to.
_GIZMO_ARROW_PROBE = """(name) => {
  const v = window.threejsViewer;
  const g = v._transformGizmo._primary;
  const control = g.control;
  g.helper.updateMatrixWorld(true);
  const canvas = v._renderer.domElement;
  const rect = canvas.getBoundingClientRect();
  const V = v._camera.position.constructor;
  const line = control._gizmo.gizmo.translate.children.find(o => o.name === name && o.isLine2);
  const p = new V(name === 'X' ? 0.9 : 0, name === 'Y' ? 0.9 : 0, name === 'Z' ? 0.9 : 0)
    .applyMatrix4(line.matrixWorld).project(v._camera);
  canvas.dispatchEvent(new PointerEvent('pointermove', {
    clientX: rect.left + (p.x * 0.5 + 0.5) * rect.width,
    clientY: rect.top + (-p.y * 0.5 + 0.5) * rect.height,
    pointerType: 'mouse', bubbles: true}));
  return control.axis || 'none';
}"""


@pytest.mark.browser
def test_add_gizmo_space_and_refined_handles(viewer_client, viewer_page):
    """space='local' orients the handles to the object, 'world' (default) keeps
    them world-aligned; and the one-time refinement strips the bulky rotate
    handles (E / XYZE / AXIS) and swaps the translate arrows for fat lines."""
    viewer_client.add_box("w")
    viewer_client.add_box("l")
    settle(viewer_client)
    viewer_client.add_gizmo("w")  # default -> world
    viewer_client.add_gizmo("l", space="local")
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo._extra.length === 2",
    )
    spaces = viewer_page.evaluate(
        "() => window.threejsViewer._transformGizmo._extra.map(g => g.control.space)"
    )
    assert spaces == ["world", "local"]

    refined = viewer_page.evaluate(
        """() => {
            const gm = window.threejsViewer._transformGizmo._extra[0].control._gizmo;
            const names = grp => grp.children.map(o => o.name);
            const t = gm.gizmo.translate.children;
            return {
                gizmoRot: names(gm.gizmo.rotate),
                pickerRot: names(gm.picker.rotate),
                helperRot: names(gm.helper.rotate),
                axisLines: t.filter(o => ['X', 'Y', 'Z'].includes(o.name) && o.isLine2).length,
                planes: t.filter(o => ['XY', 'YZ', 'XZ'].includes(o.name) && o.isMesh).length,
            };
        }"""
    )
    assert set(refined["gizmoRot"]) == {"X", "Y", "Z"}
    assert set(refined["pickerRot"]) == {"X", "Y", "Z"}
    assert "AXIS" not in refined["helperRot"]
    assert refined["axisLines"] == 3 and refined["planes"] == 3, refined


@pytest.mark.browser
def test_gizmo_plane_chip_and_axis_hover(viewer_client, viewer_page):
    """From a 3/4 view, hovering the XY chip resolves to the chip (the axis
    pickers do not shadow it) and hovering an axis line resolves to that axis."""
    viewer_client.add_box("box", position=[0, 0, 0])
    settle(viewer_client)
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo.objectId === 'box'"
    )
    viewer_page.evaluate(_GIZMO_THREEQUARTER)
    frames(viewer_page)
    scan = viewer_page.evaluate(_GIZMO_CHIP_SCAN)
    assert scan is not None, "XY chip handle not found"
    counts = scan["counts"]
    # Inside the chip face only plane chips may win (the XZ chip stands in
    # front of part of it from this view); the axis pickers must not.
    axes = counts.get("X", 0) + counts.get("Y", 0) + counts.get("Z", 0)
    assert axes <= 0.05 * scan["total"], counts
    assert counts.get("XY", 0) >= 0.3 * scan["total"], counts
    # Each axis line is hittable near its tip (Y is behind the XZ chip from
    # the 3/4 view, so X and Y are probed top-down).
    assert viewer_page.evaluate(_GIZMO_ARROW_PROBE, "Z") == "Z"
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page)
    for name in ("X", "Y"):
        assert viewer_page.evaluate(_GIZMO_ARROW_PROBE, name) == name


_GIZMO_X_PX_LENGTH = """(idx) => {
  const v = window.threejsViewer;
  const tg = v._transformGizmo;
  const g = idx < 0 ? tg._primary : tg._extra[idx];
  g.helper.updateMatrixWorld(true);
  const line = g.control._gizmo.gizmo.translate.children.find(o => o.name === 'X' && o.isLine2);
  const V = v._camera.position.constructor;
  const a = new V(0, 0, 0).applyMatrix4(line.matrixWorld).project(v._camera);
  const b = new V(1, 0, 0).applyMatrix4(line.matrixWorld).project(v._camera);
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  return Math.hypot((b.x - a.x) * w / 2, (b.y - a.y) * h / 2);
}"""


@pytest.mark.browser
def test_move_gizmo_screen_constant_size_and_scale(viewer_client, viewer_page):
    """The handles keep a constant on-screen size as the camera dollies out,
    and a gizmo's `scale` multiplies that size."""
    viewer_client.add_box("a", position=[0, 0, 0])
    viewer_client.add_box("b", position=[0, 0, 0])
    settle(viewer_client)
    viewer_client.enable_move_gizmo("a")
    viewer_client.add_gizmo("b", scale=2.0)
    _wait_for(
        viewer_page,
        "() => { const t = window.threejsViewer._transformGizmo;"
        " return t.objectId === 'a' && t._extra.length === 1; }",
    )
    near_cam = """() => {
      const v = window.threejsViewer;
      v._camera.position.set(0, -%s, 0.001); v._camera.up.set(0, 0, 1);
      v._controls.target.set(0, 0, 0); v._camera.lookAt(0, 0, 0);
      v._controls.update(); v._camera.updateMatrixWorld(true);
    }"""
    viewer_page.evaluate(near_cam % 5)
    frames(viewer_page)
    near = viewer_page.evaluate(_GIZMO_X_PX_LENGTH, -1)
    doubled = viewer_page.evaluate(_GIZMO_X_PX_LENGTH, 0)
    viewer_page.evaluate(near_cam % 50)
    frames(viewer_page)
    far = viewer_page.evaluate(_GIZMO_X_PX_LENGTH, -1)
    assert near > 20, near
    assert far == pytest.approx(near, rel=0.05), (near, far)
    assert doubled == pytest.approx(2 * near, rel=0.05), (near, doubled)


@pytest.mark.browser
def test_move_gizmo_palette_matches_view_helper(viewer_client, viewer_page):
    """The gizmo axis lines and the corner gimbal's arms and bubbles use one
    palette, so X / Y / Z look the same in both (issue #191)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo.objectId === 'box'"
    )
    frames(viewer_page)
    r = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const lines = v._transformGizmo.control._gizmo.gizmo.translate.children;
            const line = n => lines.find(o => o.name === n && o.isLine2).material.color.getHex();
            const arms = v._viewHelper.children
                .filter(c => c.isMesh && !(c.userData && c.userData.type))
                .map(c => c.material.color.getHex()).sort((a, b) => a - b);
            const bubble = t => {
                const s = v._viewHelper.children.find(c => c.userData && c.userData.type === t);
                const d = s.material.map.image.getContext('2d').getImageData(32, 32, 1, 1).data;
                return (d[0] << 16) | (d[1] << 8) | d[2];
            };
            return {
                lines: [line('X'), line('Y'), line('Z')],
                arms,
                bubbles: [bubble('posX'), bubble('posY'), bubble('posZ')],
            };
        }"""
    )
    palette = [0xAE4346, 0x5D9C74, 0x4369A2]
    assert r["lines"] == palette, r
    assert r["arms"] == sorted(palette), r
    assert r["bubbles"] == palette, r


@pytest.mark.browser
def test_gizmo_drag_ghost_present_until_release(viewer_client, viewer_page):
    """A translucent ghost is dropped at the grab-time pose while dragging and
    removed on release; it stays at the original location as the box moves."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_gizmo("box", x=True, y=False, z=False)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible; }",
    )

    assert viewer_page.evaluate(_GHOST_COUNT) == 0  # none before a drag

    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_GIZMO_HANDLE_PX, [0, "X"])
    cx, cy = p["x"], p["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    viewer_page.mouse.move(cx + 30, cy)
    viewer_page.mouse.move(cx + 60, cy)

    # Mid-drag: exactly one ghost, frozen at the start x≈0 while the box moved off.
    assert viewer_page.evaluate(_GHOST_COUNT) == 1
    assert abs(viewer_page.evaluate(_GHOST_X)) < 1e-3, "ghost drifted from start"
    assert _box_pos(viewer_page, "x") > 0.15, "box did not move during drag"

    viewer_page.mouse.up()
    assert _wait_until(lambda: viewer_page.evaluate(_GHOST_COUNT) == 0), (
        "ghost was not removed on release"
    )


@pytest.mark.browser
def test_gizmo_drag_ghost_survives_circular_userdata(viewer_client, viewer_page):
    """Regression: many objects stash circular / class-instance refs in userData
    (e.g. a tube's userData.parametricTube points back at its mesh). Object3D
    clone() deep-copies userData via JSON.stringify, which would throw on those —
    _spawnGhost blanks userData across the subtree while cloning, so the ghost
    still spawns and the drag isn't broken."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_gizmo("box", x=True, y=False, z=False)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible; }",
    )
    # Plant a circular ref + a fake class-instance back-ref on the box's userData,
    # exactly the shape that makes JSON.stringify(userData) throw.
    viewer_page.evaluate(
        """() => {
            const o = window.threejsViewer._objects.get('box');
            o.userData.self = o;                       // direct cycle
            o.userData.fake = { mesh: o, big: new Float32Array(8) };
        }"""
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_GIZMO_HANDLE_PX, [0, "X"])
    cx, cy = p["x"], p["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    viewer_page.mouse.move(cx + 30, cy)
    viewer_page.mouse.move(cx + 60, cy)
    # Clone didn't throw → a ghost exists; the drag still moved the box; the
    # source userData is restored intact (the cycle survives the round-trip).
    assert viewer_page.evaluate(_GHOST_COUNT) == 1, "ghost did not spawn"
    assert _box_pos(viewer_page, "x") > 0.15, "drag broke (box did not move)"
    assert viewer_page.evaluate(
        "() => { const o = window.threejsViewer._objects.get('box');"
        " return o.userData.self === o && o.userData.fake.mesh === o; }"
    ), "source userData was not restored after cloning"
    viewer_page.mouse.up()
    assert _wait_until(lambda: viewer_page.evaluate(_GHOST_COUNT) == 0)


@pytest.mark.browser
def test_gizmo_snap_default_inverts_shift(viewer_client, viewer_page):
    """snap_default=True makes snap the resting state: a plain drag lands on the
    grid, and holding Shift releases snap for free movement (the inverse of the
    default free / Shift-to-snap)."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo(translate_snap=0.5, click_select=False)
    viewer_client.add_gizmo("box", x=True, y=False, z=False, snap_default=True)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible && g.snapDefault === true; }",
    )

    snap_live = (
        "() => window.threejsViewer._transformGizmo._extra[0].control.translationSnap"
    )

    # Plain drag (no modifier): snap is engaged and the box lands on the 0.5 grid.
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_GIZMO_HANDLE_PX, [0, "X"])
    cx, cy = p["x"], p["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    assert viewer_page.evaluate(snap_live) == 0.5, "snap not engaged by default"
    for i in range(1, 15):
        viewer_page.mouse.move(cx + i * 16, cy)
    viewer_page.mouse.up()
    assert _wait_until(
        lambda: viewer_page.evaluate(
            "() => !window.threejsViewer._transformGizmo._extra[0].control.dragging"
        )
    )
    x = _box_pos(viewer_page, "x")
    assert x > 0.4, f"box did not move ({x})"
    assert abs(round(x / 0.5) * 0.5 - x) < 1e-6, (
        f"default drag not snapped to grid: {x}"
    )

    # Now hold Shift while dragging → snap released → free (snap state is null).
    viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('box').position.set(0, 0, 0)"
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_GIZMO_HANDLE_PX, [0, "X"])
    cx, cy = p["x"], p["y"]
    viewer_page.keyboard.down("Shift")
    try:
        viewer_page.mouse.move(cx, cy)
        viewer_page.mouse.down()
        assert viewer_page.evaluate(snap_live) is None, (
            "Shift did not release snap on a snap_default gizmo"
        )
        for i in range(1, 15):
            viewer_page.mouse.move(cx + i * 16, cy)
        viewer_page.mouse.up()
    finally:
        viewer_page.keyboard.up("Shift")


def _read_persp_fov(page):
    """Read the live perspective camera's vertical FOV (degrees), or None."""
    return page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " return v && v._perspCamera ? v._perspCamera.fov : null;"
        "}"
    )


@pytest.mark.browser
def test_fov_defaults_to_40(viewer_client, page):
    """With no `fov` query param the perspective camera uses the 40° default."""
    viewer_path = viewer_client.viewer_path.resolve()
    page.goto(f"file://{viewer_path}?ws_port={viewer_client.port}")
    page.wait_for_function(
        "() => window.threejsViewer && window.threejsViewer._perspCamera"
    )
    assert _read_persp_fov(page) == 40


@pytest.mark.browser
def test_fov_url_param_overrides_default(viewer_client, page):
    """A `fov` query param sets the perspective camera's FOV at construction."""
    viewer_path = viewer_client.viewer_path.resolve()
    page.goto(f"file://{viewer_path}?ws_port={viewer_client.port}&fov=28")
    page.wait_for_function(
        "() => window.threejsViewer && window.threejsViewer._perspCamera"
    )
    assert _read_persp_fov(page) == 28


@pytest.mark.browser
@pytest.mark.parametrize("raw", ["500", "Infinity", "-5"])
def test_fov_url_param_clamped_to_range(viewer_client, page, raw):
    """Out-of-range `fov` params — including ±Infinity — are clamped (not thrown)."""
    viewer_path = viewer_client.viewer_path.resolve()
    page.goto(f"file://{viewer_path}?ws_port={viewer_client.port}&fov={raw}")
    page.wait_for_function(
        "() => window.threejsViewer && window.threejsViewer._perspCamera"
    )
    assert _read_persp_fov(page) == (1 if raw == "-5" else 179)


@pytest.mark.browser
def test_clip_tool_has_refined_rotate_and_slide_gizmos(viewer_client, viewer_page):
    """Enabling the clip tool brings up both gizmos (rotate + normal-slide), and
    disabling it puts them away."""
    viewer_client.add_sphere("s", radius=1.5)
    time.sleep(0.2)
    viewer_client.set_clipping_plane(
        normal=[0.6, 0.2, 0.78], distance=0.0, show_helper=True
    )
    state = None
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " return {"
            "  rotEnabled: v._clipGizmo.enabled,"
            "  rotMode: v._clipGizmo.getMode(),"
            "  rotVisible: v._clipGizmoHelper.visible,"
            "  moveEnabled: v._clipMoveGizmo.enabled,"
            "  moveMode: v._clipMoveGizmo.getMode(),"
            "  moveVisible: v._clipMoveGizmoHelper.visible,"
            "  moveSpace: v._clipMoveGizmo.space,"
            "  moveShowX: v._clipMoveGizmo.showX,"
            "  moveShowZ: v._clipMoveGizmo.showZ,"
            " };"
            "}"
        )
        if state and state["moveEnabled"]:
            break
    assert state is not None
    assert state["rotEnabled"] and state["rotMode"] == "rotate" and state["rotVisible"]
    # The plane-slide gizmo is a local-space, Z-only (normal) translate handle.
    assert (
        state["moveEnabled"]
        and state["moveMode"] == "translate"
        and state["moveVisible"]
    )
    assert state["moveSpace"] == "local"
    assert state["moveShowX"] is False and state["moveShowZ"] is True

    # Disabling the clip tool puts both gizmos away.
    viewer_client.disable_clipping_plane()
    off = None
    for _ in range(40):
        time.sleep(0.05)
        off = viewer_page.evaluate(
            "() => ({rot: window.threejsViewer._clipGizmo.enabled,"
            " move: window.threejsViewer._clipMoveGizmo.enabled})"
        )
        if off and not off["move"]:
            break
    assert off is not None and not off["rot"] and not off["move"]


# Sweeps a grid of NDC points through the shared gizmo hit test and counts,
# per control, the points where it holds an axis and the points where more than
# one control does.
_GIZMO_HOVER_SCAN_JS = """
(n) => {
  const v = window.threejsViewer;
  const ctls = v._allTransformControls().filter((c) => c.enabled && c.object !== undefined);
  const owned = ctls.map(() => 0);
  let shared = 0;
  for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
    ctls[0].pointerHover({x: -1 + 2 * (i + 0.5) / n, y: -1 + 2 * (j + 0.5) / n, button: 0});
    const holders = ctls.map((c, k) => (c.axis != null ? k : -1)).filter((k) => k >= 0);
    for (const k of holders) owned[k]++;
    if (holders.length > 1) shared++;
  }
  for (const c of ctls) c.axis = null;
  return {owned, shared};
}
"""


@pytest.mark.browser
def test_clip_gizmos_never_share_a_press(viewer_client, viewer_page):
    """The clip slide line and rotate rings never both claim a pointer
    position, so one press tilts or slides the plane, never both."""
    viewer_client.add_sphere("s", radius=1.5)
    viewer_client.set_clipping_plane(normal=[0, 0, 1], distance=0.0, show_helper=True)
    viewer_client.set_camera(position=[4, -5, 3], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 3)
    scan = viewer_page.evaluate(_GIZMO_HOVER_SCAN_JS, 120)
    assert len(scan["owned"]) == 2
    assert all(n > 0 for n in scan["owned"]), scan
    assert scan["shared"] == 0, scan


@pytest.mark.browser
def test_overlapping_pinned_gizmos_never_share_a_press(viewer_client, viewer_page):
    """Two pinned move gizmos on coincident objects: one hit test decides, so
    a press drags exactly one of them."""
    viewer_client.add_box("a", width=1, height=1, depth=1)
    viewer_client.add_box("b", width=1, height=1, depth=1)
    viewer_client.add_gizmo("a")
    viewer_client.add_gizmo("b", mode="rotate")
    viewer_client.set_camera(position=[4, -5, 3], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 3)
    scan = viewer_page.evaluate(_GIZMO_HOVER_SCAN_JS, 120)
    assert sum(1 for n in scan["owned"] if n > 0) >= 2, scan
    assert scan["shared"] == 0, scan


@pytest.mark.browser
def test_clip_show_plane_hides_helper_and_keeps_cut(viewer_client, viewer_page):
    """The panel's Show plane checkbox hides the disc and both gizmos while
    the clip stays active and the panel stays open."""
    viewer_client.add_sphere("s", radius=1.5)
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0, show_helper=True)
    settle(viewer_client)
    state_js = """() => {
      const v = window.threejsViewer;
      return {
        clip: v._clipEnabled,
        cut: v.getObject('s').material.clippingPlanes.length,
        anchor: v._clipAnchor.visible,
        gizmos: v._clipGizmo.enabled || v._clipMoveGizmo.enabled
          || v._clipGizmoHelper.visible || v._clipMoveGizmoHelper.visible,
        checked: v._clipShowPlaneCheck.checked,
        panel: v.getMenu('clip').isOpen(),
      };
    }"""
    on = viewer_page.evaluate(state_js)
    assert on["anchor"] and on["gizmos"] and on["checked"] and on["cut"] == 1

    viewer_page.click(".tjsv-clip-show-plane")
    off = viewer_page.evaluate(state_js)
    assert off["clip"] and off["cut"] == 1 and off["panel"]
    assert not off["anchor"] and not off["gizmos"] and not off["checked"]

    viewer_page.click(".tjsv-clip-show-plane")
    back = viewer_page.evaluate(state_js)
    assert back["anchor"] and back["gizmos"] and back["checked"] and back["panel"]


@pytest.mark.browser
def test_focused_clip_checkbox_keeps_space_and_passes_shortcuts(
    viewer_client, viewer_page
):
    """Space on a focused Show plane checkbox toggles the checkbox instead of
    starting playback, while other shortcuts still reach the viewer."""
    viewer_client.add_box("spinner")
    viewer_client.load_animation(_spin_animation("spinner"), autoplay=False)
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0, show_helper=True)
    settle(viewer_client)
    viewer_page.focus(".tjsv-clip-show-plane")
    state_js = """() => {
      const v = window.threejsViewer;
      return {
        checked: v._clipShowPlaneCheck.checked,
        playing: v.getAnimationState().playing,
        wire: v._shading.wireframeMode,
      };
    }"""
    before = viewer_page.evaluate(state_js)
    assert before["checked"] and not before["playing"]

    viewer_page.keyboard.press("Space")
    after = viewer_page.evaluate(state_js)
    assert not after["checked"] and not after["playing"]

    viewer_page.keyboard.press("KeyM")
    assert viewer_page.evaluate(state_js)["wire"] == (before["wire"] + 1) % 3


@pytest.mark.browser
def test_binary_draw_ranges_channel_on_swept_tool_and_points(
    viewer_client, viewer_page
):
    """The binary `draw_ranges` animation channel (set_draw_range_data) drives
    draw range on a swept tool AND a point cloud. This is a DIFFERENT code path
    (makeChannelApply.draw_ranges) from the `set_draw_range` message
    (_setDrawRange); a regression in the channel applier would otherwise pass
    every other test while breaking the example reveals."""
    n = 30
    t = np.linspace(0, 1, n)
    positions = np.column_stack([t * 6 - 3, 0 * t, 0 * t]).astype(np.float32)
    axes = np.tile([0, 0, 1.0], (n, 1)).astype(np.float32)
    profile = np.array([[0, 0.4], [4.0, 0.4]], dtype=np.float32)
    viewer_client.add_swept_tool("shank", positions, axes, profile)
    pts = np.random.default_rng(0).random((400, 3)).astype(np.float32)
    viewer_client.add_points("cloud", pts)
    time.sleep(0.4)  # let the binary HTTP loads land

    n_frames = 11
    anim = Animation(loop=False)
    anim.set_frame_times(np.linspace(0, 1.0, n_frames, dtype=np.float32))
    # One channel covering both ids; values ramp 0 -> 1 so t=0.5 -> ~0.5.
    ramp = np.tile(
        np.linspace(0, 1, n_frames, dtype=np.float32).reshape(n_frames, 1), (1, 2)
    )
    anim.set_draw_range_data(["shank", "cloud"], ramp)
    viewer_client.load_animation(anim, autoplay=False)
    loaded = False
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._animation != null"):
            loaded = True
            break
    assert loaded, "animation never loaded"
    # Seek to mid-animation; the binary channel applier must set both draw ranges.
    viewer_page.evaluate("() => window.threejsViewer._seekToTime(0.5)")
    got = None
    for _ in range(40):
        settle(viewer_client)
        objs = viewer_client.query_scene()["objects"]
        shank = objs.get("shank", {}).get("drawRange")
        cloud = objs.get("cloud", {}).get("drawRange")
        if shank is not None and cloud is not None:
            got = (shank, cloud)
            if abs(shank - 0.5) < 0.1 and abs(cloud - 0.5) < 0.1:
                break
    assert got is not None, "objects never appeared"
    assert abs(got[0] - 0.5) < 0.1, (
        f"swept tool draw range did not advance via channel: {got[0]}"
    )
    assert abs(got[1] - 0.5) < 0.1, (
        f"point cloud draw range did not advance via channel: {got[1]}"
    )


@pytest.mark.browser
def test_flat_black_color_is_honored_not_falsy_substituted(viewer_client, viewer_page):
    """color=0x000000 (no vertex colors) must render black, not the default —
    guards the `data.color ?? default` (vs `||`) falsy-zero fix on points and
    the swept tool."""
    viewer_client.add_points(
        "blackpts", np.zeros((10, 3), dtype=np.float32), color=0x000000
    )
    n = 6
    positions = np.column_stack(
        [np.linspace(0, 3, n), np.zeros(n), np.zeros(n)]
    ).astype(np.float32)
    axes = np.tile([0, 0, 1.0], (n, 1)).astype(np.float32)
    profile = np.array([[0, 0.3], [2.0, 0.3]], dtype=np.float32)
    viewer_client.add_swept_tool("blacktool", positions, axes, profile, color=0x000000)
    got = None
    for _ in range(40):
        time.sleep(0.05)
        got = viewer_page.evaluate(
            "() => {"
            " const o = window.threejsViewer._objects;"
            " const p = o.get('blackpts'), t = o.get('blacktool');"
            " return p && t ? {pts: p.material.color.getHex(), tool: t.material.color.getHex()} : null;"
            "}"
        )
        if got:
            break
    assert got is not None, "objects never landed"
    assert got["pts"] == 0x000000, f"black point cloud rendered {got['pts']:#08x}"
    assert got["tool"] == 0x000000, f"black swept tool rendered {got['tool']:#08x}"


@pytest.mark.browser
def test_camera_set_get_roundtrip_and_orientation(viewer_client, viewer_page):
    """set_camera moves AND re-orients the camera (ViewerControls never calls
    lookAt itself — regression: position/target changed but the camera kept
    facing its old direction); get_camera reads the same pose back."""
    viewer_client.add_box("b")
    time.sleep(0.1)
    viewer_client.set_camera(position=[5.0, -5.0, 4.0], target=[0.5, 0.25, 0.0], fov=45)
    time.sleep(0.3)

    cam = viewer_client.get_camera()
    assert cam["position"] == pytest.approx([5.0, -5.0, 4.0], abs=1e-6)
    assert cam["target"] == pytest.approx([0.5, 0.25, 0.0], abs=1e-6)
    assert cam["fov"] == pytest.approx(45.0)

    # The view direction must point at the target (dot ~ 1), not wherever
    # the camera happened to face before.
    dot = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v._camera.updateMatrixWorld(true);"
        " const e = v._camera.matrixWorld.elements;"
        " const dir = [-e[8], -e[9], -e[10]];"
        " const p = v._camera.position, t = v._controls.target;"
        " const d = [t.x - p.x, t.y - p.y, t.z - p.z];"
        " const n = Math.hypot(d[0], d[1], d[2]);"
        " return (dir[0]*d[0] + dir[1]*d[1] + dir[2]*d[2]) / n;"
        "}"
    )
    assert dot > 0.999, f"camera not oriented at target (dot={dot})"


_VIEW_STATE_JS = (
    "() => {"
    " const v = window.threejsViewer;"
    " const p = v._camera.position, t = v._controls.target, u = v._camera.up;"
    " return { pos: [p.x, p.y, p.z], target: [t.x, t.y, t.z],"
    "          up: [u.x, u.y, u.z], tweening: !!v._viewTween };"
    "}"
)


@pytest.mark.browser
def test_set_view_top_reorients_camera(viewer_client, viewer_page):
    """set_view('top') puts the camera straight above the orbit target (+Z)
    with a +Y up vector, preserving the target and the orbit distance —
    reorient only, no framing. 'front' (animate=False) lands on -Y with
    +Z up immediately."""
    viewer_client.add_box("b")
    time.sleep(0.2)
    # Pin a known oblique pose first so distance preservation is checkable.
    viewer_client.set_camera(position=[6.0, -6.0, 3.0], target=[1.0, 2.0, 0.5])
    time.sleep(0.3)
    dist = math.sqrt(5.0**2 + 8.0**2 + 2.5**2)

    viewer_client.set_view("top")
    state = None
    for _ in range(80):  # WS delivery + ~450 ms tween
        time.sleep(0.05)
        state = viewer_page.evaluate(_VIEW_STATE_JS)
        if not state["tweening"] and abs(state["up"][1] - 1.0) < 1e-6:
            break
    assert state is not None and not state["tweening"], "view tween never finished"
    assert state["target"] == pytest.approx([1.0, 2.0, 0.5], abs=1e-6)
    assert state["pos"] == pytest.approx([1.0, 2.0, 0.5 + dist], abs=1e-4)
    assert state["up"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-6)

    viewer_client.set_view("front", animate=False)
    time.sleep(0.3)
    state = viewer_page.evaluate(_VIEW_STATE_JS)
    assert state["pos"] == pytest.approx([1.0, 2.0 - dist, 0.5], abs=1e-4)
    assert state["up"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6)


@pytest.mark.browser
def test_set_view_cancels_drag_inertia(viewer_client, viewer_page):
    """Residual damped drag inertia (pending ViewerControls rot/pan deltas
    from a just-finished orbit) must not drift the camera off the preset:
    _animate() bleeds those deltas into the camera every frame, and pan
    inertia even moves the orbit target. setView() cancels them. Deltas are
    injected and setView called in one evaluate so the check is
    deterministic (no damping decay between the two)."""
    viewer_client.add_box("b")
    viewer_client.set_camera(position=[6.0, -6.0, 3.0], target=[1.0, 2.0, 0.5])
    # The camera message must land before the preset, or it overwrites it.
    settle(viewer_client)
    frames(viewer_page, 2)
    dist = math.sqrt(5.0**2 + 8.0**2 + 2.5**2)

    viewer_page.evaluate(
        "() => {"
        " const c = window.threejsViewer._controls;"
        " c._rotDeltaTheta = 0.8; c._rotDeltaPhi = 0.4;"
        " c._panDeltaX = 3.0; c._panDeltaY = 2.0;"
        " window.threejsViewer.setView('top', { animate: false });"
        "}"
    )
    frames(
        viewer_page, 20
    )  # controls.update() runs every frame and would drain inertia
    state = viewer_page.evaluate(_VIEW_STATE_JS)
    assert state["target"] == pytest.approx([1.0, 2.0, 0.5], abs=1e-6)
    assert state["pos"] == pytest.approx([1.0, 2.0, 0.5 + dist], abs=1e-4)
    assert state["up"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-6)
    deltas = viewer_page.evaluate(
        "() => { const c = window.threejsViewer._controls;"
        " return [c._rotDeltaTheta, c._rotDeltaPhi, c._panDeltaX, c._panDeltaY]; }"
    )
    assert deltas == [0, 0, 0, 0]


_ORBIT_STATE_JS = (
    "() => {"
    " const v = window.threejsViewer;"
    " const c = v._controls;"
    " const f = v._camera.getWorldDirection(v._camera.position.clone());"
    " const u = v._camera.up;"
    " return { fwd: [f.x, f.y, f.z], up: [u.x, u.y, u.z], mode: c.mode,"
    "          ortho: v._isOrtho, dragging: c.isDragging(),"
    "          tweening: !!v._viewTween,"
    "          pending: Math.abs(c._rotDeltaTheta) + Math.abs(c._rotDeltaPhi) };"
    "}"
)
_COS_POLE_EPS = math.cos(math.radians(5.0))


def _drag_canvas(page, dx, dy, steps=20):
    """Real left-button pointer drag across the viewer canvas: press at the
    canvas centre, move by `steps` increments of (dx, dy) screen pixels,
    release, then wait for the damped orbit inertia to drain so the camera
    pose is final."""
    cx, cy = page.evaluate(
        "() => { const r = window.threejsViewer._renderer.domElement"
        ".getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }"
    )
    page.mouse.move(cx, cy)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(cx + i * dx, cy + i * dy)
    page.mouse.up()

    def drained():
        s = page.evaluate(_ORBIT_STATE_JS)
        return not s["dragging"] and not s["tweening"] and s["pending"] == 0

    assert _wait_until(drained), "orbit inertia never drained"


def _wait_view_tween_done(page):
    assert _wait_until(
        lambda: not page.evaluate("() => !!window.threejsViewer._viewTween")
    )


@pytest.mark.browser
@pytest.mark.parametrize("view", ["top", "bottom"])
def test_turntable_drag_leaves_pole_after_axis_view(viewer_client, viewer_page, view):
    """Issue #202: after a top/bottom view snap the forward vector sits exactly
    on the pole, and every mouse-sized pitch step used to be refused because it
    landed inside the 5 degree pole cone, so a vertical left-drag only yawed.
    A pitch that moves away from the pole is now always applied, and once the
    orbit leaves the cone the turntable re-levels camera.up to world +Z (the
    view preset set it to +Y, which every later lookAt would read as a roll)."""
    viewer_client.add_box("b")
    settle(viewer_client)
    viewer_page.evaluate(
        "(view) => { const v = window.threejsViewer; v._controls.setMode('turntable');"
        " v.setView(view, { animate: false }); }",
        view,
    )
    frames(viewer_page)
    before = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert abs(before["fwd"][2]) == pytest.approx(1.0, abs=1e-6)
    assert before["up"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-6)

    _drag_canvas(viewer_page, 0, -10)  # 200 px vertical drag
    after = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert abs(after["fwd"][2]) < _COS_POLE_EPS - 0.01, (
        f"forward stayed on the pole after a vertical drag: {after}"
    )
    assert after["up"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6), (
        f"turntable did not re-level camera.up after leaving the pole: {after}"
    )


@pytest.mark.browser
def test_turntable_drag_leaves_pole_after_gizmo_top_click(viewer_client, viewer_page):
    """The same escape through the gimbal bubble path: `_gizmoAxisClick('top')`
    auto-enters ortho, and a real vertical drag both pitches the view off the
    pole and returns to perspective (auto-projection)."""
    viewer_client.add_box("b")
    settle(viewer_client)
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v._controls.setMode('turntable');"
        " v._gizmoAxisClick('top'); }"
    )
    _wait_view_tween_done(viewer_page)
    before = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert before["ortho"] is True
    assert abs(before["fwd"][2]) == pytest.approx(1.0, abs=1e-6)

    _drag_canvas(viewer_page, 0, 10)
    after = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert after["ortho"] is False, (
        "orbiting away from the snap should return to perspective"
    )
    assert abs(after["fwd"][2]) < _COS_POLE_EPS - 0.01, after
    assert after["up"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6), after


@pytest.mark.browser
def test_turntable_drag_toward_pole_never_flips(viewer_client, viewer_page):
    """The pole clamp is preserved: from an oblique view a hard vertical drag
    in either direction lands the forward vector at the cone boundary at most
    (|fwd.z| <= cos(5 deg)) and the camera never flips through the pole: its
    own up axis keeps a positive world-Z component, so the view is never
    upside down."""
    viewer_client.add_box("b")
    settle(viewer_client)
    for direction in (-1, 1):
        viewer_page.evaluate(
            "() => { const v = window.threejsViewer; v._controls.setMode('turntable');"
            " v.setCameraPose({ position: [6, -6, 3], target: [0, 0, 0], up: [0, 0, 1] }); }"
        )
        frames(viewer_page)
        # 40 x 15 px = 600 px, far more than the ~150 px needed to reach the pole.
        _drag_canvas(viewer_page, 0, 15 * direction, steps=40)
        after = viewer_page.evaluate(_ORBIT_STATE_JS)
        assert abs(after["fwd"][2]) <= _COS_POLE_EPS + 1e-6, (direction, after)
        assert after["up"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6)
        cam_up_z = viewer_page.evaluate(
            "() => { const c = window.threejsViewer._camera;"
            " return c.up.clone().set(0, 1, 0).applyQuaternion(c.quaternion).z; }"
        )
        assert cam_up_z > 0.05, (direction, after, cam_up_z)


@pytest.mark.browser
def test_camera_switch_hands_over_up_for_relevel(viewer_client, viewer_page):
    """`_switchCamera` copies `up` along with position and quaternion, so the
    turntable re-level lands on whichever camera is active next. A perspective
    `setView('top')` leaves +Y on the persp camera; the gimbal top click enters
    ortho, and the drag auto-returns to perspective, which must then carry the
    re-levelled +Z rather than the stale +Y."""
    viewer_client.add_box("b")
    settle(viewer_client)
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v._controls.setMode('turntable');"
        " v.setView('top', { animate: false }); v._gizmoAxisClick('top'); }"
    )
    _wait_view_tween_done(viewer_page)
    before = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert before["ortho"] is True
    persp_up = viewer_page.evaluate(
        "() => { const u = window.threejsViewer._perspCamera.up; return [u.x, u.y, u.z]; }"
    )
    assert persp_up == pytest.approx([0.0, 1.0, 0.0], abs=1e-6)

    _drag_canvas(viewer_page, 0, 10)
    after = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert after["ortho"] is False
    assert abs(after["fwd"][2]) < _COS_POLE_EPS - 0.01, after
    assert after["up"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-6), after


@pytest.mark.browser
def test_free_mode_drag_keeps_camera_up(viewer_client, viewer_page):
    """Free mode is untouched by the turntable re-level: after a top snap and a
    vertical drag, camera.up keeps the preset's +Y instead of being reset to
    world +Z. Free mode yaws about camera-up and the horizon may roll; that is
    the intended behaviour, not a regression."""
    viewer_client.add_box("b")
    settle(viewer_client)
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v._controls.setMode('free');"
        " v.setView('top', { animate: false }); }"
    )
    frames(viewer_page)
    _drag_canvas(viewer_page, 0, -10)
    after = viewer_page.evaluate(_ORBIT_STATE_JS)
    assert after["mode"] == "free"
    assert abs(after["fwd"][2]) < _COS_POLE_EPS - 0.01, after
    assert after["up"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-6), (
        f"free mode must not force camera.up to world +Z: {after}"
    )


@pytest.mark.browser
def test_edl_auto_enables_on_points_and_pin_wins(viewer_client, viewer_page):
    """EDL switches on automatically when the first point cloud is added,
    but an explicit set_edl choice (including OFF) pins the state so the
    auto-enable never overrides it; strength/radius reach the shader."""
    pts = np.random.default_rng(0).random((500, 3)).astype(np.float32)
    viewer_client.add_points("pc", pts)
    active = None
    for _ in range(40):
        time.sleep(0.05)
        active = viewer_page.evaluate("() => window.threejsViewer._depthCue.edlActive")
        if active:
            break
    assert active is True, "EDL did not auto-enable on first point cloud"

    # Explicit OFF pins the state: a second cloud must not re-enable it.
    viewer_client.set_edl(False)
    time.sleep(0.2)
    viewer_client.add_points("pc2", pts + 2.0)
    time.sleep(0.4)
    state = viewer_page.evaluate(
        "() => ({active: window.threejsViewer._depthCue.edlActive,"
        "        pinned: window.threejsViewer._depthCue._edlUserSet})"
    )
    assert state == {"active": False, "pinned": True}, (
        f"auto-enable overrode the pinned OFF: {state}"
    )

    # Tuning params reach the live shader pass.
    viewer_client.set_edl(True, strength=77.0, radius=3.5)
    vals = None
    for _ in range(40):
        time.sleep(0.05)
        vals = viewer_page.evaluate(
            "() => {"
            " const dc = window.threejsViewer._depthCue;"
            " if (!dc._edlPass) return null;"
            " return [dc._edlPass.uniforms.edlStrength.value,"
            "         dc._edlPass.uniforms.edlRadius.value];"
            "}"
        )
        if vals == [77.0, 3.5]:
            break
    assert vals == [77.0, 3.5], f"EDL tuning did not reach the shader: {vals}"


@pytest.mark.browser
def test_follow_path_pose_scale_and_track_target(viewer_client, viewer_page):
    """set_follow_path drives the object's exact pose from the path at the
    animation playhead: position lerped, local +z onto the (nlerped) axis,
    and the object's own scale preserved (regression: composing with
    (1,1,1) silently un-scaled the tool). The followed object is also the
    preferred camera-track target."""
    viewer_client.add_box("fp_tool")
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_tool')"):
            break
    viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('fp_tool').scale.set(2, 2, 2)"
    )
    viewer_client.set_follow_path(
        "fp_tool",
        times=[0.0, 2.0],
        positions=[[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]],
        axes=[[0.0, 0.0, 1.0], [1.0, 0.0, 0.0]],
    )
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=2, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False, initial_time=1.0)
    _wait_for_animation_loaded(viewer_page)

    state = None
    for _ in range(40):
        time.sleep(0.05)
        state = viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " if (!v._followPaths || !v._followPaths.has('fp_tool')) return null;"
            " const e = v._objects.get('fp_tool').matrix.elements;"
            " return {pos: [e[12], e[13], e[14]],"
            "         zcol: [e[8], e[9], e[10]],"
            "         xlen: Math.hypot(e[0], e[1], e[2])};"
            "}"
        )
        if state is not None:
            break
    assert state is not None, "follow-path track never arrived in the browser"
    # position: halfway along the path at t=1 of [0, 2]
    assert state["pos"] == pytest.approx([2.0, 0.0, 0.0], abs=1e-5)
    # local +z: nlerp of [0,0,1] and [1,0,0] at w=0.5, scaled by 2
    zdir = np.array(state["zcol"]) / np.linalg.norm(state["zcol"])
    assert zdir == pytest.approx([2**-0.5, 0.0, 2**-0.5], abs=1e-5)
    # scale survives the per-tick matrix compose
    assert state["xlen"] == pytest.approx(2.0, abs=1e-5)
    assert np.linalg.norm(state["zcol"]) == pytest.approx(2.0, abs=1e-5)

    # The followed object is the preferred auto camera-track target.
    guess = viewer_page.evaluate("() => window.threejsViewer._guessTrackTarget()")
    assert guess == "fp_tool"


@pytest.mark.browser
def test_follow_path_float64_time_precision(viewer_client, viewer_page):
    """Keys 8 ms apart at t=160,000 s must interpolate, not collapse.
    float32's ulp at that magnitude is ~15.6 ms, so the old f32-packed
    times quantized both keys to the same value (dt=0 -> the tool held at
    the first key); the (K,) float64 time vector keeps them distinct and
    the pose lands halfway."""
    viewer_client.add_box("fp_prec")
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_prec')"):
            break
    t0, t1 = 160_000.0, 160_000.008
    viewer_client.set_follow_path(
        "fp_prec",
        times=[t0, t1],
        positions=[[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]],
        axes=[[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]],
    )
    anim = Animation(
        frames=[Frame(time=t0, transforms={}), Frame(time=t1, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False, initial_time=(t0 + t1) / 2)
    _wait_for_animation_loaded(viewer_page)

    pos = None
    for _ in range(40):
        time.sleep(0.05)
        pos = viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " if (!v._followPaths || !v._followPaths.has('fp_prec')) return null;"
            " const e = v._objects.get('fp_prec').matrix.elements;"
            " return [e[12], e[13], e[14]];"
            "}"
        )
        if pos is not None:
            break
    assert pos is not None, "follow-path track never arrived in the browser"
    assert pos == pytest.approx([2.0, 0.0, 0.0], abs=1e-3)


@pytest.mark.browser
def test_follow_path_cleaned_up_on_delete_and_clear(viewer_client, viewer_page):
    """Follow-path tracks must not leak: delete_object drops that id's
    track, clear() empties the map (issue #85)."""
    viewer_client.add_box("fp_a")
    viewer_client.add_box("fp_b")
    settle(viewer_client)
    path = dict(
        times=[0.0, 1.0],
        positions=[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
        axes=[[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]],
    )
    viewer_client.set_follow_path("fp_a", **path)
    viewer_client.set_follow_path("fp_b", **path)
    for _ in range(40):
        time.sleep(0.05)
        if viewer_page.evaluate("() => window.threejsViewer._followPaths.size") == 2:
            break
    assert viewer_page.evaluate("() => window.threejsViewer._followPaths.size") == 2

    viewer_client.delete("fp_a")
    time.sleep(0.2)
    assert viewer_page.evaluate(
        "() => [...window.threejsViewer._followPaths.keys()]"
    ) == ["fp_b"]

    viewer_client.clear()
    time.sleep(0.2)
    assert viewer_page.evaluate("() => window.threejsViewer._followPaths.size") == 0


@pytest.mark.browser
def test_follow_path_survives_mesh_add_that_lands_after_it(viewer_client, viewer_page):
    """A mesh and its follow path are sent back to back and their blobs fetch
    concurrently; when the path lands first, the mesh add's replace-step
    delete used to drop the track and the tool never moved (issue #257).
    Forcing the path-first order: the track must survive the add, pin the
    new mesh's matrixAutoUpdate off, and pose it from the path. An explicit
    delete still drops the track."""
    path = dict(
        times=[0.0, 2.0],
        positions=[[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]],
        axes=[[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]],
    )
    viewer_client.set_follow_path("fp_late", **path)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_late')"
    )

    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("fp_late", positions, indices, scale=[2.0, 2.0, 2.0])
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_late')"
    ), "the mesh add dropped the follow path that landed before it"
    # Pinned and posed at the current (t=0) time right after registration.
    assert (
        viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('fp_late').matrixAutoUpdate"
        )
        is False
    )

    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=2, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False, initial_time=1.0)
    _wait_for_animation_loaded(viewer_page)
    frames(viewer_page)
    state = viewer_page.evaluate(
        "() => {"
        " const e = window.threejsViewer._objects.get('fp_late').matrix.elements;"
        " return {pos: [e[12], e[13], e[14]], xlen: Math.hypot(e[0], e[1], e[2])};"
        "}"
    )
    assert state["pos"] == pytest.approx([2.0, 0.0, 0.0], abs=1e-5)
    # The header scale, applied after registration, is composed into the pose.
    assert state["xlen"] == pytest.approx(2.0, abs=1e-5)

    # A re-add under the same id keeps the track too.
    viewer_client.add_mesh("fp_late", positions, indices)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_late')"
    )

    viewer_client.delete("fp_late")
    settle(viewer_client)
    assert not viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_late')"
    )


def _hold_follow_path_blobs(viewer_client, viewer_page):
    """Route the follow-path blob fetches through a Playwright hold so a test
    can decide when the path lands relative to the object's own load. The
    patched _send_binary gives the blob a recognisable key; the route stores
    the held request, and release() lets it through."""
    held = []
    viewer_page.route("**/blob_heldfp_*", lambda route: held.append(route))

    real_send_binary = viewer_client._send_binary

    def send_binary(header, payload):
        if header.get("type") != "set_follow_path":
            return real_send_binary(header, payload)
        key = f"/blob_heldfp_{len(held)}_{header.get('id', '')}"
        viewer_client._blob_store[key] = payload
        header["blob_url"] = (
            f"http://{_url_host(viewer_client.host)}:{viewer_client._http_port}{key}"
        )
        viewer_client._send(header)
        return key

    viewer_client._send_binary = send_binary

    def wait_held(n, timeout_s=5.0):
        deadline = time.time() + timeout_s
        while len(held) < n and time.time() < deadline:
            viewer_page.wait_for_timeout(20)
        assert len(held) >= n, f"follow-path fetch {n} never reached the route"

    def release(i):
        try:
            held[i].continue_()
        except Exception:
            pass  # the viewer may already have aborted this request

    return wait_held, release


@pytest.mark.browser
def test_follow_path_fetch_survives_add_landing_first(viewer_client, viewer_page):
    """The other order of issue #257: the object's load finishes while the
    follow-path blob is still in flight. The add's replace-step delete (URL
    model through _addObject) and a binary add's superseding _trackFetch must
    leave the follow-path fetch running so the track installs when it lands;
    an explicit delete still aborts it."""
    wait_held, release = _hold_follow_path_blobs(viewer_client, viewer_page)
    path = dict(
        times=[0.0, 2.0],
        positions=[[0.0, 0.0, 0.0], [4.0, 0.0, 0.0]],
        axes=[[0.0, 0.0, 1.0], [0.0, 0.0, 1.0]],
    )

    # URL model (add_object path) lands while the path fetch is held.
    viewer_client._blob_store["/held_model.glb"] = _two_triangle_glb()
    glb_url = f"http://{_url_host(viewer_client.host)}:{viewer_client._http_port}/held_model.glb"
    viewer_client.set_follow_path("fp_model", **path)
    wait_held(1)
    viewer_client.add_model("fp_model", glb_url, format="glb")
    for _ in range(100):
        if viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_model')"):
            break
        viewer_page.wait_for_timeout(50)
    assert viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_model')")
    assert not viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_model')"
    )
    release(0)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_model')"
    ), "the model add aborted the in-flight follow-path fetch"
    assert (
        viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('fp_model').matrixAutoUpdate"
        )
        is False
    )

    # Binary mesh add (supersede: true in _trackFetch) with the path held.
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.set_follow_path("fp_mesh", **path)
    wait_held(2)
    viewer_client.add_mesh("fp_mesh", positions, indices)
    for _ in range(100):
        if viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_mesh')"):
            break
        viewer_page.wait_for_timeout(50)
    assert viewer_page.evaluate("() => window.threejsViewer._objects.has('fp_mesh')")
    release(1)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_mesh')"
    ), "the mesh add aborted the in-flight follow-path fetch"

    # An explicit delete while the path is in flight aborts the fetch.
    viewer_client.add_box("fp_gone")
    settle(viewer_client)
    viewer_client.set_follow_path("fp_gone", **path)
    wait_held(3)
    viewer_client.delete("fp_gone")
    settle(viewer_client)
    aborted = viewer_page.evaluate(
        "() => !window.threejsViewer._loadAborts.has('fp_gone')"
    )
    assert aborted, "delete left the follow-path fetch registered"
    release(2)
    settle(viewer_client)
    assert not viewer_page.evaluate(
        "() => window.threejsViewer._followPaths.has('fp_gone')"
    )


@pytest.mark.browser
def test_gizmo_report_carries_effective_mode(viewer_client, viewer_page):
    """Every gizmo report carries the *effective* mode of the drag, read off
    the live control — so an Alt momentary rotate override is observable by
    consumers even though the base mode stays translate (issue #84: without
    the field, embedders branched on the base mode and silently discarded
    Alt rotate-drags)."""
    viewer_client.add_box("box", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_gizmo("box", x=True, y=False, z=False)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo._extra[0];"
        " return g && g.helper.visible; }",
    )
    viewer_page.evaluate(
        "() => { window.__modes = [];"
        " window.threejsViewer.onObjectMove(p => window.__modes.push("
        "   [p.mode, p.phase])); }"
    )

    # A plain arrow drag: every report (throttled moves + final end) says
    # translate.
    _drag_handle(viewer_page, 0, "X", +10, 0)
    modes = viewer_page.evaluate("() => window.__modes")
    assert modes, "drag produced no reports"
    assert all(m == "translate" for m, _ in modes), modes
    assert modes[-1][1] == "end"

    # Hold Alt: the live control flips to rotate while the base mode stays
    # translate; a report issued during the override must say rotate.
    viewer_page.keyboard.down("Alt")
    _wait_for(
        viewer_page,
        "() => { const tg = window.threejsViewer._transformGizmo;"
        " const g = tg._extra[0];"
        " return g.control.getMode() === 'rotate' && g.mode === 'translate'; }",
    )
    viewer_page.evaluate(
        "() => { window.__modes = [];"
        " const tg = window.threejsViewer._transformGizmo;"
        " tg._report(tg._extra[0], true); }"
    )
    viewer_page.keyboard.up("Alt")
    modes = viewer_page.evaluate("() => window.__modes")
    assert modes == [["rotate", "end"]], (
        f"Alt override not visible in the report: {modes}"
    )


@pytest.mark.browser
def test_embedder_camera_pose_and_frame_box(viewer_client, viewer_page):
    """getCameraPose/setCameraPose round-trip from JS (both vector forms),
    re-orient the camera at the target, and frameBox fits a world AABB
    (issue #77)."""
    viewer_client.add_box("b")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('b')")

    got = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v.setCameraPose({position: {x: 5, y: -5, z: 4},"
        "                  target: [0.5, 0.25, 0], fov: 45});"
        " const pose = v.getCameraPose();"
        " v._camera.updateMatrixWorld(true);"
        " const e = v._camera.matrixWorld.elements;"
        " const dir = [-e[8], -e[9], -e[10]];"
        " const p = v._camera.position, t = v._controls.target;"
        " const d = [t.x - p.x, t.y - p.y, t.z - p.z];"
        " const n = Math.hypot(d[0], d[1], d[2]);"
        " const dot = (dir[0]*d[0] + dir[1]*d[1] + dir[2]*d[2]) / n;"
        " return {pose, dot};"
        "}"
    )
    pose = got["pose"]
    assert [pose["position"][k] for k in "xyz"] == pytest.approx([5, -5, 4])
    assert [pose["target"][k] for k in "xyz"] == pytest.approx([0.5, 0.25, 0])
    assert pose["fov"] == pytest.approx(45.0)
    assert got["dot"] > 0.999, f"camera not oriented at target (dot={got['dot']})"

    target = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v.frameBox([10, 10, 10], {x: 14, y: 14, z: 14});"
        " const t = v._controls.target;"
        " return [t.x, t.y, t.z];"
        "}"
    )
    # The perspective fit shifts the target sideways on the view axis so the
    # projected corners fill the view evenly; it stays inside the box (#287).
    assert target == pytest.approx([12.0, 12.0, 12.0], abs=0.5)

    # invalid input degrades to a warning, never throws
    assert viewer_page.evaluate(
        "() => { window.threejsViewer.frameBox(null, [1,2,3]); return true; }"
    )


@pytest.mark.browser
def test_set_points_lod_options_runtime_tuning(viewer_client, viewer_page):
    """set_points_lod_options re-tunes a streamed cloud's traversal live —
    no re-upload (issue #87): budget/refine_pixels land on the runtime
    state the per-frame traversal reads, and size_boost_max re-derives the
    point size on already-streamed node materials."""
    rng = np.random.default_rng(11)
    n = 40_000
    pts = (rng.random((n, 3)) * [8, 3, 1.5]).astype(np.float32)
    viewer_client.add_points(
        "cloud",
        pts,
        size=2.0,
        lod={"node_capacity": 4000, "point_budget": 30_000, "refine_pixels": 2},
    )
    state = None
    for _ in range(100):
        time.sleep(0.1)
        state = viewer_page.evaluate(
            "() => {"
            " const g = window.threejsViewer._objects.get('cloud');"
            " if (!g || !g.userData.pointsLOD) return null;"
            " const lod = g.userData.pointsLOD;"
            " let loaded = 0;"
            " for (const o of lod.objects) if (o) loaded++;"
            " return {loaded, budget: lod.budget};"
            "}"
        )
        if state and state["loaded"] >= 2:
            break
    assert state and state["loaded"] >= 2, f"nodes never streamed in: {state}"
    assert state["budget"] == 30_000

    viewer_client.set_points_lod_options(
        "cloud", point_budget=10_000, refine_pixels=50, size_boost_max=1.0
    )
    tuned = None
    for _ in range(40):
        time.sleep(0.05)
        tuned = viewer_page.evaluate(
            "() => {"
            " const lod = window.threejsViewer._objects.get('cloud')"
            "   .userData.pointsLOD;"
            " const sizes = [];"
            " for (const o of lod.objects) if (o) sizes.push(o.material.size);"
            " return {budget: lod.budget, refinePixels: lod.refinePixels,"
            "         sizeBoostMax: lod.sizeBoostMax, sizes,"
            "         baseSize: lod.baseSize};"
            "}"
        )
        if tuned and tuned["budget"] == 10_000:
            break
    assert tuned["budget"] == 10_000
    assert tuned["refinePixels"] == 50
    assert tuned["sizeBoostMax"] == 1.0
    # boost capped at 1.0 => every already-loaded node reverts to baseSize
    assert tuned["sizes"], "no loaded node materials to check"
    assert all(s == tuned["baseSize"] for s in tuned["sizes"]), tuned["sizes"]

    # The traversal reads the new budget on the next frames: the visible
    # set shrinks under the tightened budget.
    visible = None
    for _ in range(60):
        time.sleep(0.05)
        visible = viewer_page.evaluate(
            "() => {"
            " const lod = window.threejsViewer._objects.get('cloud')"
            "   .userData.pointsLOD;"
            " let v = 0;"
            " for (let i = 0; i < lod.nodes.count; i++) {"
            "   const o = lod.objects[i];"
            "   if (o && o.visible) v += lod.nodes.counts[i];"
            " }"
            " return v;"
            "}"
        )
        if visible is not None and 0 < visible <= 10_000:
            break
    assert visible is not None and 0 < visible <= 10_000, (
        f"visible points {visible} did not shrink under the new 10k budget"
    )


@pytest.mark.browser
def test_embedder_pick_and_controls_toggle(viewer_client, viewer_page):
    """viewer.pick() raycasts meshes and point clouds from client coords,
    resolves the top-level object id, returns null on empty space; and
    setControlsEnabled toggles orbiting (issue #77)."""
    viewer_client.add_box("part", position=[0, 0, 0])
    pts = np.array([[6.0, 0.0, 0.0], [6.0, 1.0, 0.0], [6.0, -1.0, 0.0]])
    viewer_client.add_points("cloud", pts, size=8.0)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._objects.has('part')"
        " && window.threejsViewer._objects.has('cloud')",
    )

    # Screen position of a world point -> client coords -> pick.
    pick_at = (
        "(args) => {"
        " const [wx, wy, wz, opts] = args;"
        " const v = window.threejsViewer;"
        " const rect = v._renderer.domElement.getBoundingClientRect();"
        " v._camera.updateMatrixWorld(true);"
        " const nd = v._camera.position.clone().set(wx, wy, wz).project(v._camera);"
        " const cx = rect.left + (nd.x * 0.5 + 0.5) * rect.width;"
        " const cy = rect.top + (-nd.y * 0.5 + 0.5) * rect.height;"
        " const hit = v.pick(cx, cy, opts || {});"
        " return hit && {objectId: hit.objectId, point: hit.point,"
        "                distance: hit.distance};"
        "}"
    )
    viewer_page.evaluate(
        "() => window.threejsViewer.setCameraPose("
        "{position: [0, 0, 9], target: [0, 0, 0], up: [0, 1, 0]})"
    )
    hit = viewer_page.evaluate(pick_at, [0.0, 0.0, 0.0, None])
    assert hit is not None, "pick at box centre missed"
    assert hit["objectId"] == "part"
    # box is 1 unit deep centred at origin, camera on +Z: front face at z=0.5
    assert hit["point"]["z"] == pytest.approx(0.5, abs=1e-3)

    # Empty space -> null (aim well away from both objects).
    assert viewer_page.evaluate(pick_at, [0.0, 3.5, 0.0, None]) is None

    # Point cloud pick with a world-space threshold.
    viewer_page.evaluate(
        "() => window.threejsViewer.setCameraPose({position: [6, 0, 9], target: [6, 0, 0]})"
    )
    hit = viewer_page.evaluate(pick_at, [6.0, 0.0, 0.0, {"pointsThreshold": 0.5}])
    assert hit is not None and hit["objectId"] == "cloud"

    # ids filter: restricted to the part, the same click misses the cloud.
    assert viewer_page.evaluate(pick_at, [6.0, 0.0, 0.0, {"ids": ["part"]}]) is None

    # Controls toggle.
    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.setControlsEnabled(false); const off = v._controls.enabled;"
        " v.setControlsEnabled(true); return {off, on: v._controls.enabled}; }"
    ) == {"off": False, "on": True}


@pytest.mark.browser
def test_embedder_animation_transport(viewer_client, viewer_page):
    """seekAnimationTime / getAnimationState / setAnimationPlaying /
    setAnimationSpeed / onAnimationTime — the public animation transport for
    embedders (issue #74), all against the one shared clock."""
    viewer_client.add_box("tbox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=4, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(viewer_page)

    state = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " window.__ticks = [];"
        " window.__unsub = v.onAnimationTime(s => window.__ticks.push(s.time));"
        " v.seekAnimationTime(1.5);"
        " return v.getAnimationState();"
        "}"
    )
    assert state["time"] == pytest.approx(1.5)
    assert state["duration"] == pytest.approx(4.0)
    assert state["playing"] is False
    assert state["loop"] is False
    # the hook saw the seek
    assert viewer_page.evaluate("() => window.__ticks.slice(-1)[0]") == pytest.approx(
        1.5
    )

    # seek clamps
    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.seekAnimationTime(99); return v.getAnimationState().time; }"
    ) == pytest.approx(4.0)

    # play/pause + speed; hook fires during playback ticks
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.seekAnimationTime(0); window.__ticks = [];"
        " v.setAnimationSpeed(2.0); v.setAnimationPlaying(true); }"
    )
    time.sleep(0.4)
    playing = viewer_page.evaluate("() => window.threejsViewer.getAnimationState()")
    assert playing["playing"] is True
    assert playing["speed"] == pytest.approx(2.0)
    assert playing["time"] > 0.3, "clock did not advance under playback"
    n_ticks = viewer_page.evaluate("() => window.__ticks.length")
    assert n_ticks >= 5, f"hook fired only {n_ticks}× during playback"
    viewer_page.evaluate("() => window.threejsViewer.setAnimationPlaying(false)")
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getAnimationState().playing")
        is False
    )
    # unsubscribe stops the hook
    viewer_page.evaluate(
        "() => { window.__unsub(); window.__ticks = [];"
        " window.threejsViewer.seekAnimationTime(1.0); }"
    )
    assert viewer_page.evaluate("() => window.__ticks.length") == 0
    # invalid speed is rejected without change
    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v.setAnimationSpeed(0);"
        " return v.getAnimationState().speed; }"
    ) == pytest.approx(2.0)


@pytest.mark.browser
def test_embedder_get_object_and_message_replies(viewer_client, viewer_page):
    """getObject(id) hands out the loaded Object3D (issue #75), and
    handleMessage() returns the reply payload for query messages so no-WS
    embedders don't need the socket round-trip."""
    viewer_client.add_box("gbox")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('gbox')")

    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const o = v.getObject('gbox');"
        " return !!o && o === v._objects.get('gbox') && o.isObject3D === true; }"
    )
    assert viewer_page.evaluate("() => window.threejsViewer.getObject('nope')") is None

    reply = viewer_page.evaluate(
        "async () => await window.threejsViewer.handleMessage({type: 'list_objects', requestId: 7})"
    )
    assert reply["type"] == "list_objects_response"
    assert reply["requestId"] == 7
    assert "gbox" in reply["objects"]
    # non-query messages resolve to null
    assert (
        viewer_page.evaluate(
            "async () => await window.threejsViewer.handleMessage({type: 'add_group', id: 'g2'})"
        )
        is None
    )


@pytest.mark.browser
def test_embedder_overlays(viewer_client, viewer_page):
    """addOverlay/removeOverlay (issue #76): overlays mount in the scene,
    are excluded from framing bounds unless includeInBounds, survive a
    scene clear, and removeOverlay unmounts without disposing."""
    viewer_client.add_box("obox")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('obox')")

    setup = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const ov = v.getObject('obox').clone();"
        " ov.position.set(1000, 0, 0);"
        " window.__ov = ov;"
        " const id = v.addOverlay(ov, {id: 'cutter'});"
        " const bounds = v._collectFrameableBounds();"
        " return {id, mounted: ov.parent === v._scene,"
        "         framedMaxX: bounds.max.x};"
        "}"
    )
    assert setup["id"] == "cutter"
    assert setup["mounted"] is True
    # default: excluded from framing — bounds stop at the real box, not 1000
    assert setup["framedMaxX"] < 100, setup

    # opt-in inclusion
    included = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v.addOverlay(window.__ov, {id: 'cutter', includeInBounds: true});"
        " return v._collectFrameableBounds().max.x;"
        "}"
    )
    assert included > 999

    # survives a scene clear (embedder owns it; _objects is emptied)
    viewer_client.clear()
    time.sleep(0.2)
    assert viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return v._objects.size === 0 && window.__ov.parent === v._scene; }"
    )

    # removeOverlay unmounts, does not dispose (geometry attrs intact)
    assert viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const removed = v.removeOverlay('cutter');"
        " return removed && window.__ov.parent === null"
        "   && !!window.__ov.geometry.attributes.position"
        "   && v.removeOverlay('cutter') === false;"
        "}"
    )

    # id reuse: a replaced (stale) instance must not be able to remove the
    # overlay currently registered under that id (#93 review follow-up)
    assert viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const a = window.__ov.clone(), b = window.__ov.clone();"
        " v.addOverlay(a, {id: 'reused'});"
        " v.addOverlay(b, {id: 'reused'});"  # replaces a
        " const staleNoop = v.removeOverlay(a) === false;"
        " const bStill = b.parent === v._scene;"
        " const bGone = v.removeOverlay(b) === true && b.parent === null;"
        " return staleNoop && bStill && bGone;"
        "}"
    )


# Overlay fixture for the parented-overlay tests (issue #254): a small box
# mesh at a parent-local offset, with a dispose listener on its geometry so
# a test can prove the viewer never disposed it.
_PARENTED_OVERLAY_SETUP = """(args) => {
  const v = window.threejsViewer;
  const geo = new window.tjsv.THREE.BoxGeometry(args.size, args.size, args.size);
  const mat = new window.tjsv.THREE.MeshBasicMaterial({color: 0x00ff00});
  const ov = new window.tjsv.THREE.Mesh(geo, mat);
  ov.position.set(args.x, args.y, args.z);
  window.__disposed = false;
  geo.addEventListener('dispose', () => { window.__disposed = true; });
  mat.addEventListener('dispose', () => { window.__disposed = true; });
  window.__ov = ov;
  const id = v.addOverlay(ov, {id: args.id, parentId: args.parentId,
                               includeInBounds: !!args.includeInBounds});
  const parent = v.getObject(args.parentId);
  return {id, mountedOnParent: !!parent && ov.parent === parent,
          waiting: ov.parent === null};
}"""

_PARENTED_OVERLAY_WORLD = """() => {
  const v = window.threejsViewer;
  const ov = window.__ov;
  ov.updateWorldMatrix(true, false);
  const p = new window.tjsv.THREE.Vector3().setFromMatrixPosition(ov.matrixWorld);
  let shown = true;
  for (let n = ov; n; n = n.parent) { if (n.visible === false) shown = false; }
  return {x: p.x, y: p.y, z: p.z, shown,
          parentIsTracked: ov.parent === v.getObject('link'),
          local: [ov.position.x, ov.position.y, ov.position.z],
          disposed: window.__disposed};
}"""

_PROJECT_WORLD = """(pt) => {
  const v = window.threejsViewer;
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  const ndc = new window.tjsv.THREE.Vector3(pt[0], pt[1], pt[2]).project(v._camera);
  return { x: (ndc.x*0.5+0.5)*w, y: (-ndc.y*0.5+0.5)*h };
}"""


@pytest.mark.browser
def test_parented_overlay_follows_parent_and_survives_readd(viewer_client, viewer_page):
    """addOverlay(parentId=) (issue #254): the overlay rides the tracked parent
    through batch_update, animation frames and set_visible; a delete, a
    same-id re-add (plain and preserveInflight), and a scene clear never
    dispose it and remount it with its local transform kept; removeOverlay
    works mounted and waiting."""
    page = viewer_page
    assert page.evaluate("() => typeof window.tjsv.THREE !== 'undefined'")
    viewer_client.add_box("link")
    _wait_for(page, "() => window.threejsViewer._objects.has('link')")

    setup = page.evaluate(
        _PARENTED_OVERLAY_SETUP,
        {"id": "triad", "parentId": "link", "size": 0.2, "x": 0, "y": 0, "z": 2},
    )
    assert setup["id"] == "triad"
    assert setup["mountedOnParent"] is True

    # Follows the parent through a streaming update.
    viewer_client.batch_update({"link": {"position": [5.0, 0.0, 0.0]}})
    settle(viewer_client)
    w = page.evaluate(_PARENTED_OVERLAY_WORLD)
    assert (w["x"], w["y"], w["z"]) == pytest.approx((5.0, 0.0, 2.0), abs=1e-6)

    # Follows the parent through an animation frame (matrixAutoUpdate off).
    n = 11
    times = np.arange(n, dtype=np.float64) * 0.1
    transforms = np.zeros((n, 1, 16), dtype=np.float32)
    transforms[:, 0, [0, 5, 10, 15]] = 1.0
    transforms[:, 0, 12] = np.linspace(0.0, 10.0, n)
    anim = Animation(loop=False)
    anim.set_frame_times(times)
    anim.set_transform_data(["link"], transforms)
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(page)
    page.evaluate("() => window.threejsViewer._seekToTime(1.0)")
    frames(page, 2)
    w = page.evaluate(_PARENTED_OVERLAY_WORLD)
    assert (w["x"], w["y"], w["z"]) == pytest.approx((10.0, 0.0, 2.0), abs=1e-4)
    viewer_client.unload_animation()
    settle(viewer_client)

    # Hides with the parent.
    viewer_client.set_visible("link", False)
    settle(viewer_client)
    assert page.evaluate(_PARENTED_OVERLAY_WORLD)["shown"] is False
    viewer_client.set_visible("link", True)
    settle(viewer_client)
    assert page.evaluate(_PARENTED_OVERLAY_WORLD)["shown"] is True

    # Delete: detached, parked, not disposed.
    viewer_client.delete("link")
    settle(viewer_client)
    parked = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return {parent: window.__ov.parent, disposed: window.__disposed,"
        "  waiting: v._pendingOverlayMounts.get('link')?.has('triad') === true,"
        "  still: v._overlays.get('triad') === window.__ov}; }"
    )
    assert parked == {"parent": None, "disposed": False, "waiting": True, "still": True}

    # Re-add under the same id: remounted, local transform kept.
    viewer_client.add_box("link", position=[1.0, 1.0, 1.0])
    _wait_for(
        page, "() => window.__ov.parent === window.threejsViewer.getObject('link')"
    )
    w = page.evaluate(_PARENTED_OVERLAY_WORLD)
    assert w["local"] == pytest.approx([0.0, 0.0, 2.0])
    assert (w["x"], w["y"], w["z"]) == pytest.approx((1.0, 1.0, 3.0), abs=1e-6)
    assert w["disposed"] is False

    # Same-id replace through a binary loader (preserveInflight delete path).
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("link", positions, indices)
    settle(viewer_client)
    w = page.evaluate(_PARENTED_OVERLAY_WORLD)
    assert w["parentIsTracked"] is True
    assert w["disposed"] is False
    assert (
        page.evaluate("() => window.threejsViewer.getObject('link').userData.isMesh")
        is True
    )

    # Scene clear: parked again, never disposed; a later add remounts.
    viewer_client.clear()
    settle(viewer_client)
    assert page.evaluate(
        "() => window.__ov.parent === null && window.__disposed === false"
        " && window.threejsViewer._pendingOverlayMounts.get('link').has('triad')"
    )
    viewer_client.add_box("link")
    _wait_for(
        page, "() => window.__ov.parent === window.threejsViewer.getObject('link')"
    )

    # removeOverlay while mounted.
    assert page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return v.removeOverlay('triad') === true && window.__ov.parent === null"
        "  && window.__disposed === false && v.removeOverlay('triad') === false; }"
    )

    # removeOverlay while waiting: the later parent must not pick it up.
    page.evaluate(
        _PARENTED_OVERLAY_SETUP,
        {"id": "waiter", "parentId": "ghost", "size": 0.2, "x": 0, "y": 0, "z": 0},
    )
    assert page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const waiting = v._pendingOverlayMounts.get('ghost').has('waiter');"
        " const removed = v.removeOverlay(window.__ov);"
        " return waiting && removed && !v._pendingOverlayMounts.has('ghost'); }"
    )
    viewer_client.add_box("ghost")
    _wait_for(page, "() => window.threejsViewer._objects.has('ghost')")
    assert page.evaluate("() => window.__ov.parent === null")


@pytest.mark.browser
def test_parented_overlay_excluded_from_hits_and_framing(viewer_client, viewer_page):
    """A parented overlay is skipped by pick(), object click and the shared
    dblclick hit test, by framing and scene bounds unless includeInBounds,
    and by set_color on the parent (issue #254)."""
    page = viewer_page
    viewer_client.add_box("link")
    _wait_for(page, "() => window.threejsViewer._objects.has('link')")
    page.evaluate(_GIZMO_TOPDOWN)
    frames(page, 2)
    # Overlay beside the parent, so a hit on it cannot be a hit on the parent.
    page.evaluate(
        _PARENTED_OVERLAY_SETUP,
        {"id": "triad", "parentId": "link", "size": 1.0, "x": 3, "y": 0, "z": 0},
    )
    frames(page, 2)
    on_overlay = page.evaluate(_PROJECT_WORLD, [3, 0, 0])
    on_parent = page.evaluate(_PROJECT_WORLD, [0, 0, 0])

    hits = page.evaluate(
        "(p) => { const v = window.threejsViewer;"
        " const h = v._hitTrackedObject(p.ov.x, p.ov.y);"
        " const k = v._hitTrackedObject(p.par.x, p.par.y);"
        " return {overlayHit: h, overlayPick: v.pick(p.ov.x, p.ov.y),"
        "  parentHit: k && k.id, parentPick: v.pick(p.par.x, p.par.y)?.objectId}; }",
        {"ov": on_overlay, "par": on_parent},
    )
    assert hits["overlayHit"] is None
    assert hits["overlayPick"] is None
    assert hits["parentHit"] == "link"
    assert hits["parentPick"] == "link"

    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(page, "() => window.threejsViewer._objectClickEnabled === true")
    page.mouse.click(on_overlay["x"], on_overlay["y"])
    assert _wait_until(lambda: bool(clicks))
    assert clicks[-1]["id"] is None
    page.mouse.click(on_parent["x"], on_parent["y"])
    assert _wait_until(lambda: len(clicks) >= 2)
    assert clicks[-1]["id"] == "link"

    # set_color on the parent leaves the overlay's material alone.
    viewer_client.set_color("link", 0xFF0000)
    settle(viewer_client)
    assert page.evaluate("() => window.__ov.material.color.getHex()") == 0x00FF00

    # So do colour animations, binary channel and JSON frames alike.
    read_colors = (
        "() => { const v = window.threejsViewer;"
        " return {parent: v.getObject('link').material.color.getHex(),"
        "  overlay: window.__ov.material.color.getHex()}; }"
    )
    anim = Animation(loop=False)
    anim.set_frame_times(np.array([0.0, 1.0]))
    anim.add_channel(
        "colors",
        ["link"],
        np.array([[0x0000FF], [0x0000FF]], dtype=np.uint32),
        "uint32",
    )
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(page)
    page.evaluate("() => window.threejsViewer._seekToTime(0.5)")
    frames(page, 2)
    assert page.evaluate(read_colors) == {"parent": 0x0000FF, "overlay": 0x00FF00}
    json_anim = Animation(
        frames=[
            Frame(time=0.0, transforms={}, colors={"link": 0xFFFF00}),
            Frame(time=2.0, transforms={}, colors={"link": 0xFFFF00}),
        ],
        loop=False,
    )
    viewer_client.load_animation(json_anim, autoplay=False)
    _wait_for_animation_duration(page, 2.0)
    page.evaluate("() => window.threejsViewer._seekToTime(0.5)")
    frames(page, 2)
    assert page.evaluate(read_colors) == {"parent": 0xFFFF00, "overlay": 0x00FF00}
    viewer_client.unload_animation()
    settle(viewer_client)

    # Framing and scene bounds: excluded by default, included on request.
    bounds = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " window.__ov.position.set(1000, 0, 0);"
        " v._sceneBoundsDirty = true; v._updateSceneBounds();"
        " return {frameMaxX: v._collectFrameableBounds().max.x,"
        "  sphereR: v._sceneSphere.radius}; }"
    )
    assert bounds["frameMaxX"] < 100, bounds
    assert bounds["sphereR"] < 100, bounds
    bounds = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.addOverlay(window.__ov, {id: 'triad', parentId: 'link', includeInBounds: true});"
        " v._updateSceneBounds();"
        " return {frameMaxX: v._collectFrameableBounds().max.x,"
        "  sphereR: v._sceneSphere.radius,"
        "  mounted: window.__ov.parent === v.getObject('link')}; }"
    )
    assert bounds["mounted"] is True
    assert bounds["frameMaxX"] > 999, bounds
    assert bounds["sphereR"] > 400, bounds


@pytest.mark.browser
def test_parented_overlay_gets_active_clipping_planes(viewer_client, viewer_page):
    """An overlay mounted while the section clip is on gets the active planes,
    both when its parent already exists and when it is mounted later by the
    parent's registration; disabling the clip clears them (issue #254)."""
    page = viewer_page
    viewer_client.add_box("link")
    _wait_for(page, "() => window.threejsViewer._objects.has('link')")
    viewer_client.set_clipping_plane(normal=[0, 0, 1], distance=0.0, show_helper=False)
    settle(viewer_client)
    assert page.evaluate("() => window.threejsViewer._clipEnabled") is True

    page.evaluate(
        _PARENTED_OVERLAY_SETUP,
        {"id": "triad", "parentId": "link", "size": 0.2, "x": 0, "y": 0, "z": 1},
    )
    planes = page.evaluate(
        "() => { const v = window.threejsViewer; const m = window.__ov.material;"
        " return {n: m.clippingPlanes.length, active: v._activeClippingPlanes().length,"
        "  same: m.clippingPlanes === v._activeClippingPlanes()}; }"
    )
    assert planes["active"] > 0
    assert planes["n"] == planes["active"]
    assert planes["same"] is True

    # Waiting overlay, mounted by the late parent while the clip is on.
    page.evaluate(
        _PARENTED_OVERLAY_SETUP,
        {"id": "late", "parentId": "late_link", "size": 0.2, "x": 0, "y": 0, "z": 1},
    )
    assert (
        page.evaluate("() => (window.__ov.material.clippingPlanes || []).length") == 0
    )
    viewer_client.add_box("late_link")
    _wait_for(
        page, "() => window.__ov.parent === window.threejsViewer.getObject('late_link')"
    )
    assert page.evaluate(
        "() => window.__ov.material.clippingPlanes === window.threejsViewer._activeClippingPlanes()"
    )

    viewer_client.disable_clipping_plane()
    settle(viewer_client)
    assert page.evaluate("() => window.__ov.material.clippingPlanes.length") == 0

    # Unmounted while clipping was on, remounted after it was turned off: the
    # mount must clear the stale planes, since _updateClipMaterials only
    # reaches mounted objects.
    viewer_client.set_clipping_plane(normal=[0, 0, 1], distance=0.0, show_helper=False)
    settle(viewer_client)
    stale = page.evaluate(
        "() => { const v = window.threejsViewer; const m = window.__ov.material;"
        " const had = m.clippingPlanes.length > 0 && m.side === window.tjsv.THREE.DoubleSide;"
        " v.removeOverlay('late'); return had; }"
    )
    assert stale is True
    viewer_client.disable_clipping_plane()
    settle(viewer_client)
    assert page.evaluate(
        "() => { const v = window.threejsViewer; const m = window.__ov.material;"
        " v.addOverlay(window.__ov, {id: 'late', parentId: 'late_link'});"
        " return m.clippingPlanes.length === 0 && m.side === window.tjsv.THREE.FrontSide"
        "  && window.__ov.parent === v.getObject('late_link'); }"
    )
    # Same through the waiting path: parked by a delete, remounted by a re-add.
    viewer_client.set_clipping_plane(normal=[0, 0, 1], distance=0.0, show_helper=False)
    settle(viewer_client)
    assert page.evaluate("() => window.__ov.material.clippingPlanes.length > 0")
    viewer_client.delete("late_link")
    settle(viewer_client)
    viewer_client.disable_clipping_plane()
    settle(viewer_client)
    viewer_client.add_box("late_link")
    _wait_for(
        page, "() => window.__ov.parent === window.threejsViewer.getObject('late_link')"
    )
    assert page.evaluate("() => window.__ov.material.clippingPlanes.length") == 0


@pytest.mark.browser
def test_toolbar_hidden_by_default_and_client_toggle(viewer_client, viewer_page):
    """The top-left menu button is hidden on a bare open; the Python client
    shows it with set_toolbar_visible and hides it again (closing the menu)."""
    page = viewer_page
    assert page.evaluate("() => window.threejsViewer._toolbarEl.hidden") is True
    assert page.evaluate("() => window.threejsViewer.isToolbarVisible()") is False

    viewer_client.set_toolbar_visible(True)
    settle(viewer_client)
    assert page.evaluate("() => window.threejsViewer._toolbarEl.hidden") is False
    assert page.locator(".tjsv-btn-menu").is_visible()

    page.locator(".tjsv-btn-menu").click()
    assert page.evaluate("() => window.threejsViewer._menuOpen") is True
    viewer_client.set_toolbar_visible(False)
    settle(viewer_client)
    assert page.evaluate("() => window.threejsViewer._toolbarEl.hidden") is True
    assert page.evaluate("() => window.threejsViewer._menuOpen") is False


@pytest.mark.browser
def test_toolbar_menu_lists_options_with_shortcuts(viewer_client, viewer_page):
    """The View menu groups every option into sections, renders booleans as
    toggles and modes as segmented/select rows with their shortcut chips, and
    a row and its key drive the same state."""
    page = viewer_page
    viewer_client.set_toolbar_visible(True)
    settle(viewer_client)
    assert (
        page.evaluate(
            "() => document.querySelector('.tjsv-btn-menu').getAttribute('aria-label')"
        )
        == "View"
    )
    page.locator(".tjsv-btn-menu").click()
    rows = page.evaluate(
        "() => [...document.querySelectorAll('[data-menu=viewer] .tjsv-menu > *')]"
        "  .filter(e => !e.hidden && !e.classList.contains('tjsv-menu-status'))"
        "  .map(e => e.dataset.item"
        "    ? [e.dataset.item, e.className.split(' ')[0],"
        "       e.querySelector('kbd').textContent]"
        "    : ['section', e.textContent])"
    )
    assert rows == [
        ["section", "Tools"],
        ["clip", "tjsv-menu-item", "C"],
        ["lighting", "tjsv-menu-item", "E"],
        ["section", "Camera"],
        ["projection", "tjsv-menu-row", "O"],
        ["orbit", "tjsv-menu-row", "R"],
        ["frame", "tjsv-menu-action", "F"],
        ["section", "Display"],
        ["wireframe", "tjsv-menu-row", "M"],
        ["shading", "tjsv-menu-row", "N"],
        ["fog", "tjsv-menu-item", "D"],
        ["edl", "tjsv-menu-item", "\u21e7D"],
    ]
    # Camera tracking only shows once an animation with a track target exists.
    assert (
        page.evaluate("() => document.querySelector('[data-item=track]').hidden")
        is True
    )

    wire_state = (
        "() => ({mode: window.threejsViewer._shading.wireframeMode,"
        "        active: document.querySelector("
        "          '[data-item=wireframe] .tjsv-seg-btn.active').textContent,"
        "        open: window.threejsViewer._menuOpen})"
    )
    page.locator("[data-item=wireframe] .tjsv-seg-btn[data-value='2']").click()
    assert page.evaluate(wire_state) == {"mode": 2, "active": "Both", "open": True}
    # The key cycles the same state, and the row follows it.
    _press_viewer_key(page, "m", "KeyM")
    page.evaluate("() => new Promise(r => queueMicrotask(r))")
    assert page.evaluate(wire_state) == {"mode": 0, "active": "Off", "open": True}

    page.locator("[data-item=projection] .tjsv-seg-btn[data-value=ortho]").click()
    assert page.evaluate("() => window.threejsViewer._isOrtho") is True
    page.locator("[data-item=fog]").click()
    assert page.evaluate(
        "() => [window.threejsViewer._depthCue.fogActive,"
        " document.querySelector('[data-item=fog]').classList.contains('active')]"
    ) == [True, True]
    page.locator("[data-item=shading] select").select_option("1")
    assert page.evaluate("() => window.threejsViewer._shading.shadingMode") == 1

    # A pointerdown outside the toolbar closes the menu.
    page.mouse.click(400, 300)
    assert page.evaluate("() => window.threejsViewer._menuOpen") is False


_RAIL_PANEL_STATE = """() => {
  const v = window.threejsViewer;
  const tab = (id) => {
    const m = v.getMenu(id);
    return {hidden: m.el.hidden, open: m.isOpen(),
            left: m.el.classList.contains('tjsv-side-left')};
  };
  const ls = (id) => localStorage.getItem('tjsv.toolPanel.' + id);
  return {clip: v._clipEnabled, clipTab: tab('clip'), lightTab: tab('lighting'),
          clipStored: ls('clip'), lightStored: ls('lighting'),
          item: document.querySelector('[data-menu=viewer] [data-item=clip]')
            .classList.contains('active'),
          lightItem: document.querySelector('[data-menu=viewer] [data-item=lighting]')
            .classList.contains('active'),
          leftTabs: [...document.querySelectorAll('.tjsv-rail-panel.tjsv-side-left')]
            .filter(e => !e.hidden).length,
          inBody: !!v.getMenu('clip').el.querySelector('.tjsv-menu .tjsv-clipping-panel')};
}"""


@pytest.mark.browser
def test_clip_panel_is_a_left_rail_tool_in_sync_with_key_menu_and_python(
    viewer_client, viewer_page
):
    """The clip controls live in the body of a Clipping tab on the LEFT rail.
    No tool panel is enabled at first, so there is no left rail. C (with the
    toolbar hidden) and set_clipping_plane enable and unfold it; the View
    menu toggle decides whether the tab exists, persisted in localStorage."""
    page = viewer_page
    viewer_client.add_box("b")
    settle(viewer_client)
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["inBody"] and st["clipTab"]["left"]
    assert st["leftTabs"] == 0 and not st["clip"] and st["clipStored"] is None

    # C with the toolbar hidden: the panel is enabled, unfolded, the cut on.
    _press_viewer_key(page, "c", "KeyC")
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["clip"] and st["item"] and st["clipStored"] == "true"
    assert st["clipTab"] == {"hidden": False, "open": True, "left": True}
    # The panel's own switch turns the cut off and keeps the panel open.
    page.locator(".tjsv-clip-enabled").click()
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert not st["clip"] and st["clipTab"]["open"]
    page.locator(".tjsv-clip-enabled").click()
    # C again: cut off and folded; the panel stays enabled.
    _press_viewer_key(page, "c", "KeyC")
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert not st["clip"] and st["leftTabs"] == 1
    assert st["clipTab"] == {"hidden": False, "open": False, "left": True}
    # Unfolding the tab turns the cut on.
    page.locator("[data-menu=clip] .tjsv-menu-btn").click()
    assert page.evaluate(_RAIL_PANEL_STATE)["clip"] is True

    # Python: disable turns the cut off and leaves the panel; set reopens it.
    viewer_client.disable_clipping_plane()
    settle(viewer_client)
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert not st["clip"] and not st["clipTab"]["hidden"]
    page.locator("[data-menu=clip] .tjsv-menu-btn").click()
    page.locator("[data-menu=clip] .tjsv-menu-btn").click()
    viewer_client.disable_clipping_plane()
    page.locator("[data-menu=clip] .tjsv-menu-btn").click()
    settle(viewer_client)
    viewer_client.set_clipping_plane(normal=[0, 0, 1], distance=0.1)
    settle(viewer_client)
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["clip"] and st["clipTab"]["open"]

    # The View toggle removes the tab (the cut stays) and brings it back folded.
    viewer_client.set_toolbar_visible(True)
    settle(viewer_client)
    page.locator(".tjsv-btn-menu").click()
    page.locator("[data-menu=viewer] [data-item=clip]").click()
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["clip"] and not st["item"] and st["clipStored"] == "false"
    assert st["clipTab"]["hidden"] and st["leftTabs"] == 0
    page.locator("[data-menu=viewer] [data-item=clip]").click()
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["item"] and st["clipTab"] == {
        "hidden": False,
        "open": False,
        "left": True,
    }

    # A fresh viewer in the same browser restores the enabled panels.
    fresh = page.evaluate(
        "() => { const V = window.threejsViewer.constructor;"
        " const div = document.createElement('div');"
        " div.style.cssText = 'width:300px;height:200px;position:absolute;left:-2000px;top:0';"
        " document.body.appendChild(div);"
        " const live = window.threejsViewer;"
        " const w = new V(div, {htmlTemplate: live._options.htmlTemplate,"
        "   cubemapData: live._options.cubemapData, autoConnect: false});"
        " const r = [w.getMenu('clip').el.hidden, w.getMenu('lighting').el.hidden];"
        " w.destroy(); div.remove(); return r; }"
    )
    assert fresh == [False, True]


@pytest.mark.browser
def test_lighting_panel_is_a_left_rail_tool_toggled_by_e(viewer_client, viewer_page):
    """E enables and unfolds the Lighting tool panel even with the toolbar
    hidden; E again folds it and the tab stays; the View toggle removes it."""
    page = viewer_page
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["lightTab"]["hidden"] and st["leftTabs"] == 0
    _press_viewer_key(page, "e", "KeyE")
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["lightTab"] == {"hidden": False, "open": True, "left": True}
    assert st["lightItem"] and st["lightStored"] == "true"
    assert page.evaluate(
        "() => !!window.threejsViewer.getMenu('lighting').el"
        ".querySelector('.tjsv-menu .tjsv-lighting-panel .tjsv-lighting-exposure')"
    )
    _press_viewer_key(page, "e", "KeyE")
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["lightTab"] == {"hidden": False, "open": False, "left": True}
    page.evaluate("() => window.threejsViewer._setToolPanelEnabled('lighting', false)")
    st = page.evaluate(_RAIL_PANEL_STATE)
    assert st["lightTab"]["hidden"] and st["lightStored"] == "false"


@pytest.mark.browser
def test_left_and_right_rail_bodies_open_together(viewer_client, viewer_page):
    """Each rail side keeps its own open body: a left tool panel and a right
    client legend are open at once. Both tool tabs stack on the left, and a
    closed right tab never covers the open right body."""
    page = viewer_page
    viewer_client.set_toolbar_visible(True)
    settle(viewer_client)
    page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.addMenu({id: 'legend', label: 'Legend', mode: 'panel',"
        "   items: [{type: 'label', label: 'Legend'}]});"
        " v.addMenu({id: 'demo', label: 'Demo', items: [{type: 'button', label: 'Go'}]}); }"
    )
    _press_viewer_key(page, "e", "KeyE")
    _press_viewer_key(page, "c", "KeyC")
    st = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const r = (id) => v.getMenu(id).el.querySelector(':scope > .tjsv-menu-btn')"
        "   .getBoundingClientRect();"
        " return {clip: v.getMenu('clip').isOpen(), light: v.getMenu('lighting').isOpen(),"
        "   legend: v.getMenu('legend').isOpen(),"
        "   clipLeft: r('clip').left, lightLeft: r('lighting').left,"
        "   stacked: r('lighting').top >= r('clip').bottom}; }"
    )
    # Opening Clipping folded Lighting (same side) but not the right legend.
    assert st["clip"] and st["legend"] and not st["light"] and st["stacked"]
    # Closed tabs sit alongside the open body on the same rail.
    assert st["lightLeft"] == st["clipLeft"]

    page.locator(".tjsv-btn-menu").click()
    page.wait_for_timeout(300)  # the 0.18 s slide transition
    geo = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const body = v.getMenu('viewer').el.querySelector(':scope > .tjsv-menu')"
        "   .getBoundingClientRect();"
        " return ['legend', 'demo'].map(id => v.getMenu(id).el"
        "   .querySelector(':scope > .tjsv-menu-btn').getBoundingClientRect().right"
        "   <= body.left + 0.5)"
        "   .concat([v.getMenu('clip').isOpen()]); }"
    )
    assert geo == [True, True, True]


@pytest.mark.browser
def test_streamed_clipping_plane_never_reopens_a_folded_panel(
    viewer_client, viewer_page
):
    """Only the off-to-on transition of the cut unfolds the Clipping panel: a
    script streaming the plane leaves a folded tab folded and an open
    Lighting body open."""
    page = viewer_page
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0)
    settle(viewer_client)
    assert page.evaluate("() => window.threejsViewer.getMenu('clip').isOpen()")
    page.locator("[data-menu=clip] .tjsv-menu-btn").click()
    _press_viewer_key(page, "e", "KeyE")
    for i in range(5):
        viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.1 * i)
        viewer_client.set_clipping_slab(normal=[0, 1, 0], center=0.1 * i, thickness=1)
    settle(viewer_client)
    st = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return [v._clipEnabled, v.getMenu('clip').isOpen(),"
        "         v.getMenu('lighting').isOpen(), v._clipPosition]; }"
    )
    assert st == [True, False, True, 0.4]


@pytest.mark.browser
def test_page_owned_clipping_plane_leaves_the_panel_alone(viewer_client, viewer_page):
    """panel=False cuts without unfolding the Clipping panel or adding its tab, and
    the cut drops picks on the clipped side as any plane does."""
    page = viewer_page
    page.evaluate(
        "() => { try { localStorage.removeItem('tjsv.toolPanel.clip'); } catch (e) {} }"
    )
    viewer_client.set_clipping_plane(
        normal=[0, 0, -1], distance=-0.5, show_helper=False, panel=False
    )
    settle(viewer_client)
    st = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " let stored = null; try { stored = localStorage.getItem('tjsv.toolPanel.clip'); } catch (e) {}"
        " return [v._clipEnabled, v.getMenu('clip').isOpen(), v._toolPanels.clip, stored,"
        "         v._clipPlanes[0].distanceToPoint({x: 0, y: 0, z: 1}) < 0]; }"
    )
    assert st == [True, False, False, None, True]


@pytest.mark.browser
def test_space_on_panel_buttons_stays_with_the_button(viewer_client, viewer_page):
    """Space on a focused panel button (the clip switch, a segmented button)
    activates that button and never reaches the play/pause key."""
    page = viewer_page
    viewer_client.add_box("spinner")
    viewer_client.load_animation(_spin_animation("spinner"), autoplay=False)
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0)
    settle(viewer_client)
    state = (
        "() => { const v = window.threejsViewer;"
        " return [v._clipEnabled, v._clipSlabMode, v.getAnimationState().playing]; }"
    )
    page.focus(".tjsv-clip-mode-slab")
    page.keyboard.press("Space")
    assert page.evaluate(state) == [True, True, False]
    page.focus(".tjsv-clip-enabled")
    page.keyboard.press("Space")
    assert page.evaluate(state) == [False, True, False]


@pytest.mark.browser
def test_focused_select_keeps_its_keys_from_viewer_shortcuts(
    viewer_client, viewer_page
):
    """Letters and arrows in a focused select (tone mapping) do not fire the
    viewer's shortcuts or move the clip plane."""
    page = viewer_page
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0)
    settle(viewer_client)
    _press_viewer_key(page, "e", "KeyE")
    page.focus(".tjsv-lighting-tone-mapping")
    page.keyboard.press("m")
    page.keyboard.press("ArrowLeft")
    st = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return [v._shading.wireframeMode, v._clipPosition]; }"
    )
    assert st == [0, 0]


@pytest.mark.browser
def test_clip_normal_fields_have_no_spinners_and_commit(viewer_client, viewer_page):
    """The normal fields are plain numeric inputs (no spinner arrows), commit
    on Enter, and arrow keys inside them never move the plane."""
    page = viewer_page
    viewer_client.add_box("b")
    viewer_client.set_clipping_plane(normal=[1, 0, 0], distance=0.0)
    settle(viewer_client)
    looks = page.evaluate(
        "() => ['.tjsv-clip-nx', '.tjsv-clip-ny', '.tjsv-clip-nz'].map(sel => {"
        " const el = document.querySelector(sel);"
        " return [el.type, getComputedStyle(el).appearance]; })"
    )
    assert looks == [["number", "textfield"]] * 3
    # Blink paints the spin buttons as pseudo-elements that computed style
    # cannot read, so check the rule that removes them.
    spin = page.evaluate(
        "() => [...document.styleSheets].flatMap(s => [...s.cssRules])"
        "  .filter(r => r.selectorText && r.selectorText.includes("
        "    '.tjsv-num-input::-webkit-inner-spin-button'))"
        "  .map(r => r.style.getPropertyValue('appearance'))"
    )
    assert spin == ["none"]
    page.locator(".tjsv-clip-nz").fill("1")
    page.locator(".tjsv-clip-nz").press("Enter")
    page.locator(".tjsv-clip-nz").press("ArrowRight")
    page.locator(".tjsv-clip-nz").press("ArrowLeft")
    st = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return [v._clipPlane.normal.toArray().map(c => +c.toFixed(4)), v._clipPosition]; }"
    )
    assert st == [[0.7071, 0, 0.7071], 0]


@pytest.mark.browser
def test_toolbar_option_and_url_param(viewer_client, viewer_page):
    """`toolbar: true` as a constructor option shows the menu button on a
    fresh viewer, mirroring the `toolbar=true` URL param the Python kwarg sends."""
    result = viewer_page.evaluate(
        "() => {"
        " const live = window.threejsViewer;"
        " const V = live.constructor;"
        " const mk = (opts) => {"
        "   const div = document.createElement('div');"
        "   div.style.cssText ="
        "     'width:300px;height:200px;position:absolute;left:-2000px;top:0';"
        "   document.body.appendChild(div);"
        "   const v = new V(div, Object.assign({"
        "     htmlTemplate: live._options.htmlTemplate,"
        "     cubemapData: live._options.cubemapData,"
        "     autoConnect: false }, opts));"
        "   return v._toolbarEl.hidden;"
        " };"
        " return {plain: mk({}), opt: mk({toolbar: true}), off: mk({toolbar: 'false'})};"
        "}"
    )
    assert result == {"plain": True, "opt": False, "off": True}


def _press_viewer_key(page, key, code, shift=False):
    """Dispatch a keydown on the viewer container (its keyboard handler is
    scoped there, so a page-level keyboard.press needs focus it may not have)."""
    page.evaluate(
        "([key, code, shift]) => window.threejsViewer.container.dispatchEvent("
        "  new KeyboardEvent('keydown', {key, code, shiftKey: shift, bubbles: true}))",
        [key, code, shift],
    )


@pytest.mark.browser
def test_add_menu_dropdown_items_and_callbacks(viewer_client, viewer_page):
    """addMenu builds a dropdown next to the built-in menu; each item type
    renders, fires its callback, and setItem patches from outside."""
    page = viewer_page
    result = page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " window.__log = [];"
        " const m = v.addMenu({id: 'demo', label: 'Demo', items: ["
        "   {type: 'label', label: 'Scene'},"
        "   {id: 'go', label: 'Go', shortcut: 'G', bindKey: true,"
        "    onClick: () => window.__log.push('go')},"
        "   {type: 'toggle', id: 'spin', label: 'Spin', checked: false,"
        "    onChange: (on) => window.__log.push('spin:' + on)},"
        "   {type: 'select', id: 'size', label: 'Size',"
        "    options: [{value: 's', label: 'S'}, {value: 'm', label: 'M'}], value: 'm',"
        "    onChange: (val) => window.__log.push('size:' + val)},"
        "   {type: 'segmented', id: 'side', options: ['left', 'right'], value: 'right',"
        "    onChange: (val) => window.__log.push('side:' + val)},"
        "   {type: 'divider'},"
        "   {type: 'custom', id: 'legend', render: (el) => { el.textContent = 'legend'; }},"
        " ]});"
        " v.onMenuAction(a => window.__log.push('action:' + a.item + ':' + a.type + ':' + a.value));"
        " const root = m.el;"
        " return {inBar: root.parentElement.classList.contains('tjsv-rail'),"
        "         btnText: root.querySelector('.tjsv-menu-btn').textContent.trim(),"
        "         hidden: !root.classList.contains('open'),"
        "         kbd: root.querySelector('[data-item=go] kbd').textContent,"
        "         custom: root.querySelector('[data-item=legend]').textContent,"
        "         segActive: root.querySelector('[data-item=side] .tjsv-seg-btn.active').dataset.value};"
        "}"
    )
    assert result == {
        "inBar": True,
        "btnText": "Demo",
        "hidden": True,
        "kbd": "G",
        "custom": "legend",
        "segActive": "right",
    }

    page.locator("[data-menu=demo] .tjsv-menu-btn").click()
    assert page.evaluate("() => window.threejsViewer.getMenu('demo').isOpen()") is True
    # Opening one dropdown closes the other.
    viewer_client.set_toolbar_visible(True)
    settle(viewer_client)
    page.locator(".tjsv-btn-menu").click()
    assert page.evaluate("() => window.threejsViewer.getMenu('demo').isOpen()") is False
    page.locator("[data-menu=demo] .tjsv-menu-btn").click()

    page.locator("[data-menu=demo] [data-item=go]").click()
    page.locator("[data-menu=demo] [data-item=spin]").click()
    page.locator("[data-menu=demo] [data-item=size] select").select_option("s")
    page.locator(
        "[data-menu=demo] [data-item=side] .tjsv-seg-btn[data-value=left]"
    ).click()
    # A bound shortcut runs the item without the menu.
    page.keyboard.press("Escape")
    _press_viewer_key(page, "g", "KeyG")
    log = page.evaluate("() => window.__log")
    assert log == [
        "go",
        "action:go:button:undefined",
        "spin:true",
        "action:spin:toggle:true",
        "size:s",
        "action:size:select:s",
        "side:left",
        "action:side:segmented:left",
        "go",
        "action:go:button:undefined",
    ]

    state = page.evaluate(
        "() => {"
        " const m = window.threejsViewer.getMenu('demo');"
        " m.setItem('spin', {checked: false, state: 'idle'});"
        " m.setItem('size', {options: [{value: 'xl', label: 'XL'}], value: 'xl'});"
        " m.setItem('go', {disabled: true, label: 'Gone'});"
        " const r = m.el;"
        " return {spinOn: r.querySelector('[data-item=spin]').classList.contains('active'),"
        "         spinState: r.querySelector('[data-item=spin] .tjsv-menu-state').textContent,"
        "         size: r.querySelector('[data-item=size] select').value,"
        "         goDisabled: r.querySelector('[data-item=go]').disabled,"
        "         goLabel: r.querySelector('[data-item=go] .tjsv-menu-label').textContent,"
        "         value: m.getValue('spin')};"
        "}"
    )
    assert state == {
        "spinOn": False,
        "spinState": "idle",
        "size": "xl",
        "goDisabled": True,
        "goLabel": "Gone",
        "value": False,
    }
    assert page.evaluate("() => window.threejsViewer.removeMenu('demo')") is True
    assert page.evaluate("() => document.querySelector('[data-menu=demo]')") is None


@pytest.mark.browser
def test_add_menu_radio_lists_every_option(viewer_client, viewer_page):
    """A radio item renders one row per option with the selected one marked,
    commits on click, and follows setItem for options, value and disabled."""
    page = viewer_page
    page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " window.__log = [];"
        " v.addMenu({id: 'demo', label: 'Demo', items: ["
        "   {type: 'radio', id: 'pick', label: 'Pick',"
        "    options: [{value: 'a', label: 'Alpha'}, 'b', 'c'], value: 'b',"
        "    onChange: (val) => window.__log.push('pick:' + val)},"
        " ]});"
        " v.onMenuAction(a => window.__log.push(a.type + ':' + a.value));"
        "}"
    )
    read = (
        "() => { const r = document.querySelector('[data-menu=demo] [data-item=pick]');"
        " return {caption: r.querySelector('.tjsv-radio-caption').textContent,"
        "  rows: [...r.querySelectorAll('.tjsv-radio-opt')].map(b =>"
        "   [b.dataset.value, b.textContent, b.getAttribute('aria-checked'), b.disabled]),"
        "  value: window.threejsViewer.getMenu('demo').getValue('pick')}; }"
    )
    assert page.evaluate(read) == {
        "caption": "Pick",
        "rows": [
            ["a", "Alpha", "false", False],
            ["b", "b", "true", False],
            ["c", "c", "false", False],
        ],
        "value": "b",
    }

    page.locator("[data-menu=demo] .tjsv-menu-btn").click()
    page.locator("[data-menu=demo] .tjsv-radio-opt[data-value=c]").click()
    assert page.evaluate("() => window.__log") == ["pick:c", "radio:c"]
    assert page.evaluate(read)["value"] == "c"

    page.evaluate(
        "() => window.threejsViewer.getMenu('demo').setItem('pick',"
        " {options: ['x', 'y'], value: 'y', disabled: true, label: 'Other'})"
    )
    assert page.evaluate(read) == {
        "caption": "Other",
        "rows": [["x", "x", "false", True], ["y", "y", "true", True]],
        "value": "y",
    }

    # Keyboard: Space and the arrows select within the group and never reach
    # the viewer's playback keys; the group is one tab stop.
    page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.addMenu({id: 'kb', label: 'Kb', items: ["
        "   {type: 'radio', id: 'r', options: ['a', 'b', 'c'], value: 'a', shortcut: 'Q'},"
        " ]});"
        " window.__toggled = 0; v._togglePlay = () => { window.__toggled++; }; }"
    )
    page.locator("[data-menu=kb] .tjsv-menu-btn").click()
    rows = "[data-menu=kb] [data-item=r] .tjsv-radio-opt"
    assert page.evaluate(
        f"() => [...document.querySelectorAll('{rows}')].map(b => b.tabIndex)"
    ) == [0, -1, -1]
    page.locator(f"{rows}[data-value=a]").focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Space")
    kb = (
        "() => ({value: window.threejsViewer.getMenu('kb').getValue('r'),"
        " focused: document.activeElement.dataset.value, toggled: window.__toggled,"
        " caption: document.querySelector('[data-menu=kb] .tjsv-radio-caption').hidden})"
    )
    assert page.evaluate(kb) == {
        "value": "c",
        "focused": "c",
        "toggled": 0,
        "caption": True,
    }

    # A shortcut steps to the next option; a label set later gets a caption;
    # an options swap without a value drops a value no longer offered.
    page.keyboard.press("Escape")
    _press_viewer_key(page, "q", "KeyQ")
    assert (
        page.evaluate("() => window.threejsViewer.getMenu('kb').getValue('r')") == "a"
    )
    late = page.evaluate(
        "() => { const m = window.threejsViewer.getMenu('kb');"
        " m.setItem('r', {label: 'Late'});"
        " m.setItem('r', {options: ['p', 'q']});"
        " const r = document.querySelector('[data-menu=kb] [data-item=r]');"
        " const cap = r.querySelector('.tjsv-radio-caption');"
        " return {caption: cap.textContent, hidden: cap.hidden,"
        "  aria: r.getAttribute('aria-label'), value: m.getValue('r'),"
        "  checked: r.querySelector('.tjsv-radio-opt.active').dataset.value}; }"
    )
    assert late == {
        "caption": "Late",
        "hidden": False,
        "aria": "Late",
        "value": "p",
        "checked": "p",
    }


@pytest.mark.browser
def test_add_menu_eyes_persist_and_follow_late_objects(viewer_client, viewer_page):
    """An eye item hides every object it owns, keeps hiding objects that are
    added later, persists under storageKey, and hidingEyeFor names it."""
    page = viewer_page
    viewer_client.add_box("box_a", 1, 1, 1)
    settle(viewer_client)
    page.evaluate(
        "() => {"
        " try { localStorage.removeItem('tjsv-test.eyes'); } catch (e) {}"
        " window.threejsViewer.addMenu({id: 'layers', label: 'Layers', storageKey: 'tjsv-test.eyes',"
        "   items: [{type: 'eye', id: 'boxes', label: 'Boxes', prefix: 'box_'}]});"
        "}"
    )
    assert (
        page.evaluate("() => window.threejsViewer.getObject('box_a').visible") is True
    )
    page.locator("[data-menu=layers] .tjsv-menu-btn").click()
    page.locator("[data-menu=layers] [data-item=boxes]").click()
    assert (
        page.evaluate("() => window.threejsViewer.getObject('box_a').visible") is False
    )
    assert page.evaluate("() => window.threejsViewer.hidingEyeFor('box_a')") == "Boxes"
    assert page.evaluate("() => window.threejsViewer.hidingEyeFor('other')") is None

    viewer_client.add_box("box_b", 1, 1, 1, position=[2, 0, 0])
    settle(viewer_client)
    assert (
        page.evaluate("() => window.threejsViewer.getObject('box_b').visible") is False
    )
    assert page.evaluate(
        "() => JSON.parse(localStorage.getItem('tjsv-test.eyes'))"
    ) == {"boxes": False}
    # A fresh mount under the same storageKey starts from the stored choice.
    stored = page.evaluate(
        "() => {"
        " const m = window.threejsViewer.addMenu({id: 'layers', label: 'Layers',"
        "   storageKey: 'tjsv-test.eyes', items: [{type: 'eye', id: 'boxes', prefix: 'box_'}]});"
        " return [m.getValue('boxes'), m.el.querySelector('[data-item=boxes]').classList.contains('off')];"
        "}"
    )
    assert stored == [False, True]


@pytest.mark.browser
def test_eye_that_is_off_wins_over_later_visibility_messages(
    viewer_client, viewer_page
):
    """A visibility message or an animation baseline cannot show an object an eye hides;
    switching the eye on again shows what those messages asked for."""
    page = viewer_page
    viewer_client.add_box("box_a", 1, 1, 1)
    viewer_client.add_box("box_b", 1, 1, 1, position=[2, 0, 0])
    viewer_client.add_box("other", 1, 1, 1, position=[4, 0, 0])
    settle(viewer_client)
    page.evaluate(
        "() => {"
        " try { localStorage.removeItem('tjsv-test.eyewins'); } catch (e) {}"
        " window.__eyeMenu = window.threejsViewer.addMenu({id: 'layers', label: 'Layers',"
        "   storageKey: 'tjsv-test.eyewins', items: [{type: 'eye', id: 'boxes', prefix: 'box_'}]});"
        " window.__eyeMenu.setItem('boxes', {checked: false});"
        "}"
    )
    vis = "() => ['box_a', 'box_b', 'other'].map((id) => window.threejsViewer.getObject(id).visible)"
    assert page.evaluate(vis) == [False, False, True]
    viewer_client.set_scene_visibility({"box_a": True, "box_b": False, "other": True})
    page.evaluate(
        "() => window.threejsViewer.handleMessage({type: 'set_visibility', id: 'box_b', visible: true})"
    )
    settle(viewer_client)
    assert page.evaluate(vis) == [False, False, True]
    viewer_client.load_animation(_spin_animation("other"), autoplay=False)
    settle(viewer_client)
    page.evaluate("() => window.threejsViewer._seekToTime(3.0)")
    assert page.evaluate(vis) == [False, False, True]
    page.evaluate("() => window.__eyeMenu.setItem('boxes', {checked: true})")
    assert page.evaluate(vis) == [True, True, True]
    # Playback restores only what the animation switches: a page-side hide survives a seek.
    page.evaluate(
        "() => { window.threejsViewer.getObject('other').visible = false; window.threejsViewer._seekToTime(4.0); }"
    )
    assert page.evaluate(vis) == [True, True, False]


@pytest.mark.browser
def test_add_menu_eye_glyph_animates_between_states(viewer_client, viewer_page):
    """The eye glyph is one SVG whose open/closed transition is a pair of SMIL
    animations: each eye mounts them, an eye that starts hidden rests closed
    without playing, and each toggle fires the matching direction (#216)."""
    page = viewer_page
    viewer_client.add_box("box_a", 1, 1, 1)
    settle(viewer_client)
    state = page.evaluate(
        "() => {"
        " try { localStorage.removeItem('tjsv-test.eyeanim'); } catch (e) {}"
        " const fired = [];"
        " const orig = SVGAnimationElement.prototype.beginElement;"
        " SVGAnimationElement.prototype.beginElement = function () {"
        "   fired.push(this.getAttribute('class')); return orig.call(this); };"
        " window.__eyeFired = fired;"
        " const m = window.threejsViewer.addMenu({id: 'anim', label: 'Anim',"
        "   storageKey: 'tjsv-test.eyeanim',"
        "   items: [{type: 'eye', id: 'boxes', label: 'Boxes', prefix: 'box_'},"
        "           {type: 'eye', id: 'other', label: 'Other', prefix: 'zzz_'}]});"
        " const marks = [...m.el.querySelectorAll('.tjsv-menu-mark svg')];"
        " const masks = marks.map(s => s.querySelector('mask').id);"
        " return { animsPerEye: marks.map(s => ({"
        "     on: s.querySelectorAll('animate.on').length,"
        "     off: s.querySelectorAll('animate.off').length })),"
        "   maskIdsUnique: new Set(masks).size === masks.length,"
        "   cut: marks[0].querySelector('.tjsv-eye-cut').getAttribute('points'),"
        "   fired: fired.slice() };"
        "}"
    )
    assert state["animsPerEye"] == [{"on": 3, "off": 3}] * 2
    assert state["maskIdsUnique"] is True  # url(#id) resolves document-wide
    assert state["cut"] == "12,12 12,12"  # rests open, nothing played on mount
    assert state["fired"] == []

    page.locator("[data-menu=anim] .tjsv-menu-btn").click()
    page.locator("[data-menu=anim] [data-item=boxes]").click()
    assert page.evaluate("() => window.__eyeFired.splice(0)") == ["off"] * 3
    assert (
        page.evaluate("() => window.threejsViewer.getObject('box_a').visible") is False
    )
    page.locator("[data-menu=anim] [data-item=boxes]").click()
    assert page.evaluate("() => window.__eyeFired.splice(0)") == ["on"] * 3

    # A remount that starts hidden jumps to the closed pose without playing.
    page.locator("[data-menu=anim] [data-item=boxes]").click()
    page.evaluate("() => window.__eyeFired.splice(0)")
    rest = page.evaluate(
        "() => {"
        " const m = window.threejsViewer.addMenu({id: 'anim', label: 'Anim',"
        "   storageKey: 'tjsv-test.eyeanim',"
        "   items: [{type: 'eye', id: 'boxes', prefix: 'box_'}]});"
        " const svg = m.el.querySelector('[data-item=boxes] .tjsv-menu-mark svg');"
        " return { cut: svg.querySelector('.tjsv-eye-cut').getAttribute('points'),"
        "   slashWidth: svg.querySelector('.tjsv-eye-slash').getAttribute('stroke-width'),"
        "   fired: window.__eyeFired.splice(0) };"
        "}"
    )
    assert rest == {"cut": "3,20 21,4", "slashWidth": "2", "fired": []}


@pytest.mark.browser
def test_add_menu_eye_match_apply_and_veto(viewer_client, viewer_page):
    """An eye may own objects through `match` and show/hide through `apply`;
    an `apply` returning false vetoes the flip and the row reverts."""
    page = viewer_page
    viewer_client.add_box("ws_1_base", 1, 1, 1)
    viewer_client.add_box("ws_1_reach", 1, 1, 1)
    settle(viewer_client)
    result = page.evaluate(
        "() => {"
        " const v = window.threejsViewer; window.__applied = [];"
        " const m = v.addMenu({id: 'e', label: 'E', items: ["
        "   {type: 'eye', id: 'base', label: 'Base', match: id => /_base$/.test(id)},"
        "   {type: 'eye', id: 'tcp', label: 'TCP', ids: [], apply: on => { window.__applied.push(on); }},"
        "   {type: 'eye', id: 'locked', label: 'Locked', ids: [], apply: () => false,"
        "    onChange: () => window.__applied.push('never')},"
        " ]});"
        " m.setItem('base', {checked: false});"
        " m.setItem('tcp', {checked: false});"
        " const r = m.el;"
        " r.querySelector('.tjsv-menu-btn').click();"
        " r.querySelector('[data-item=locked]').click();"
        " return {base: v.getObject('ws_1_base').visible, reach: v.getObject('ws_1_reach').visible,"
        "         hiding: v.hidingEyeFor('ws_1_base'), applied: window.__applied,"
        "         locked: m.getValue('locked'),"
        "         lockedRow: r.querySelector('[data-item=locked]').classList.contains('active')};"
        "}"
    )
    assert result == {
        "base": False,
        "reach": True,
        "hiding": "Base",
        "applied": [True, False],
        "locked": True,
        "lockedRow": True,
    }


@pytest.mark.browser
def test_add_menu_rail_stacks_and_panel_mode(viewer_client, viewer_page):
    """Every menu is a tab on the right-edge rail, stacked top to bottom; a
    `panel` menu starts open and survives an outside click, a dropdown does not."""
    page = viewer_page
    result = page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const p = v.addMenu({id: 'legend', label: 'Colour', mode: 'panel', bodyWidth: '220px',"
        "   items: [{type: 'select', id: 'mode', label: 'By', options: ['a', 'b']}]});"
        " const d = v.addMenu({id: 'gz', label: 'Gizmo',"
        "   items: [{type: 'toggle', id: 'move', label: 'Move'}, {type: 'toggle', id: 'rot', label: 'Rotate'}]});"
        " const top = el => parseFloat(getComputedStyle(el).top);"
        " return {host: p.el.parentElement.className, tab: p.el.querySelector('.tjsv-menu-btn-label').textContent,"
        "         panelOpen: p.isOpen() && p.el.classList.contains('open'),"
        "         width: getComputedStyle(p.el.querySelector('.tjsv-menu')).width,"
        "         stacked: top(d.el) > top(p.el) + p.el.querySelector('.tjsv-menu-btn').getBoundingClientRect().height,"
        "         items: d.el.querySelectorAll('.tjsv-menu-item').length};"
        "}"
    )
    assert result == {
        "host": "tjsv-rail tjsv-toolbar",
        "tab": "Colour",
        "panelOpen": True,
        "width": "220px",
        "stacked": True,
        "items": 2,
    }
    page.locator("[data-menu=gz] .tjsv-menu-btn").click()
    assert page.evaluate("() => window.threejsViewer.getMenu('gz').isOpen()") is True
    page.locator("[data-menu=gz] [data-item=move]").click()
    assert (
        page.evaluate("() => window.threejsViewer.getMenu('gz').getValue('move')")
        is True
    )
    # Opening one tab folds the others (one open at a time), an outside click
    # folds a dropdown, and a panel re-opened by its tab survives that click.
    assert (
        page.evaluate("() => window.threejsViewer.getMenu('legend').isOpen()") is False
    )
    page.mouse.click(400, 300)
    assert page.evaluate("() => window.threejsViewer.getMenu('gz').isOpen()") is False
    page.locator("[data-menu=legend] .tjsv-menu-btn").click()
    page.mouse.click(400, 300)
    assert (
        page.evaluate("() => window.threejsViewer.getMenu('legend').isOpen()") is True
    )


@pytest.mark.browser
def test_menu_rail_is_solid_viewer_background(viewer_client, viewer_page):
    """Rail tabs and slide-out bodies are opaque in the viewer's background
    colour, and an embedder can re-theme them through --tjsv-menu-bg."""
    menu_bg = (
        "() => { const r = document.querySelector('.tjsv-rail-panel');"
        " return [r.querySelector(':scope > .tjsv-menu-btn'),"
        "         r.querySelector(':scope > .tjsv-menu')]"
        "   .map(e => [getComputedStyle(e).backgroundColor,"
        "              getComputedStyle(e).backdropFilter]); }"
    )
    assert viewer_page.evaluate(menu_bg) == [["rgb(34, 34, 34)", "none"]] * 2
    viewer_page.evaluate(
        "() => window.threejsViewer.el.style.setProperty('--tjsv-menu-bg', '#1c2128')"
    )
    assert viewer_page.evaluate(menu_bg) == [["rgb(28, 33, 40)", "none"]] * 2


@pytest.mark.browser
def test_add_menu_reserved_shortcut_is_not_bound(viewer_client, viewer_page):
    """A client item may display a viewer key but never binds it."""
    page = viewer_page
    warned = []
    page.on("console", lambda m: warned.append(m.text) if m.type == "warning" else None)
    page.evaluate(
        "() => { window.__hits = 0; window.threejsViewer.addMenu({id: 'k', label: 'K', items: ["
        "  {id: 'x', label: 'X', shortcut: 'M', bindKey: true, onClick: () => window.__hits++}]}); }"
    )
    _press_viewer_key(page, "m", "KeyM")
    frames(page)
    assert page.evaluate("() => window.__hits") == 0
    assert page.evaluate("() => window.threejsViewer._shading.wireframeMode") == 1
    assert any("is a viewer key" in w for w in warned)


@pytest.mark.browser
def test_python_add_menu_round_trip(viewer_client, viewer_page):
    """add_menu from Python renders in the viewer; a click comes back as a
    menu_action to on_menu_action; update_menu_item patches live."""
    import threading

    page = viewer_page
    got = []
    ev = threading.Event()

    def cb(action):
        got.append(action)
        ev.set()

    viewer_client.on_menu_action(cb)
    viewer_client.add_menu(
        "py",
        label="Py",
        items=[
            {"id": "hello", "label": "Hello", "shortcut": "H", "bind_key": True},
            {"type": "toggle", "id": "flag", "label": "Flag", "checked": True},
        ],
    )
    settle(viewer_client)
    page.locator("[data-menu=py] .tjsv-menu-btn").click()
    page.locator("[data-menu=py] [data-item=flag]").click()
    assert ev.wait(5), "no menu_action reached Python"
    assert got == [{"menu": "py", "item": "flag", "type": "toggle", "value": False}]

    viewer_client.update_menu_item("py", "hello", state="ready", disabled=True)
    settle(viewer_client)
    assert page.evaluate(
        "() => [document.querySelector('[data-item=hello] .tjsv-menu-state').textContent,"
        "       document.querySelector('[data-item=hello]').disabled]"
    ) == ["ready", True]
    viewer_client.remove_menu("py")
    settle(viewer_client)
    assert page.evaluate("() => document.querySelector('[data-menu=py]')") is None


@pytest.mark.browser
def test_add_menu_collapsible_sections(viewer_client, viewer_page):
    """A collapsible label folds the rows up to the next divider or
    collapsible label: the body shrinks, aria-expanded flips, Enter and Space
    toggle it, setItem/getValue drive it and onMenuAction reports it."""
    page = viewer_page
    page.evaluate(
        "() => {"
        " window.__log = [];"
        " const v = window.threejsViewer;"
        " v.addMenu({id: 'sec', label: 'Sec', items: ["
        "   {type: 'label', id: 'a', label: 'A', collapsible: true},"
        "   {type: 'toggle', id: 'a1', label: 'A1'},"
        "   {type: 'label', label: 'Plain caption'},"
        "   {type: 'toggle', id: 'a2', label: 'A2', hidden: () => window.__hideA2},"
        "   {type: 'divider'},"
        "   {type: 'toggle', id: 'after', label: 'After'},"
        "   {type: 'label', id: 'b', label: 'B', collapsible: true, collapsed: true},"
        "   {type: 'toggle', id: 'b1', label: 'B1'},"
        " ]});"
        " v.onMenuAction(a => window.__log.push([a.item, a.type, a.value]));"
        "}"
    )
    page.locator("[data-menu=sec] .tjsv-menu-btn").click()

    def snap():
        return page.evaluate(
            "() => { const r = document.querySelector('[data-menu=sec]');"
            " const vis = id => !r.querySelector(`[data-item=${id}]`).hidden;"
            " return {a1: vis('a1'), a2: vis('a2'), after: vis('after'), b1: vis('b1'),"
            "  caption: [...r.querySelectorAll('.tjsv-menu-caption')]"
            "     .find(e => e.textContent === 'Plain caption').hidden === false,"
            "  aExp: r.querySelector('[data-item=a]').getAttribute('aria-expanded'),"
            "  bExp: r.querySelector('[data-item=b]').getAttribute('aria-expanded'),"
            "  h: r.querySelector('.tjsv-menu').offsetHeight}; }"
        )

    start = snap()
    assert {k: v for k, v in start.items() if k != "h"} == {
        "a1": True,
        "a2": True,
        "after": True,
        "b1": False,
        "caption": True,
        "aExp": "true",
        "bExp": "false",
    }
    header = page.locator("[data-menu=sec] [data-item=a]")
    assert header.get_attribute("role") == "button"
    assert header.get_attribute("tabindex") == "0"
    header.click()
    folded = snap()
    assert folded["a1"] is False and folded["a2"] is False
    assert folded["caption"] is False
    assert folded["after"] is True, "the divider ends the section"
    assert folded["aExp"] == "false"
    assert folded["h"] < start["h"]

    # Enter unfolds and Space folds.
    header.focus()
    page.keyboard.press("Enter")
    assert snap()["a1"] is True
    page.keyboard.press(" ")
    assert snap()["a1"] is False

    # The item's own hidden still applies once the section is open again.
    page.evaluate(
        "() => { window.__hideA2 = true;"
        " window.threejsViewer.getMenu('sec').setItem('a', {collapsed: false}); }"
    )
    opened = snap()
    assert opened["a1"] is True and opened["a2"] is False
    menu = "window.threejsViewer.getMenu('sec')"
    assert page.evaluate(f"() => {menu}.getValue('a')") is False
    assert page.evaluate(f"() => {menu}.getValue('b')") is True
    page.locator("[data-menu=sec] [data-item=b]").click()
    assert snap()["b1"] is True
    assert page.evaluate("() => window.__log") == [
        ["a", "label", True],
        ["a", "label", False],
        ["a", "label", True],
        ["b", "label", False],
    ]


@pytest.mark.browser
def test_python_menu_section_fold_persists_across_reload(viewer_client, viewer_page):
    """With a storageKey the fold state survives a page reload (the menu is
    replayed on reconnect), and the fold reaches Python as a label action."""
    import threading

    page = viewer_page
    page.evaluate(
        "() => { try { localStorage.removeItem('tjsv-test.sec'); } catch (e) {} }"
    )
    got = []
    ev = threading.Event()

    def cb(action):
        got.append(action)
        ev.set()

    viewer_client.on_menu_action(cb)
    viewer_client.add_menu(
        "py",
        label="Py",
        storage_key="tjsv-test.sec",
        items=[
            {"type": "label", "id": "s", "label": "S", "collapsible": True},
            {"type": "toggle", "id": "t", "label": "T"},
        ],
    )
    settle(viewer_client)
    page.locator("[data-menu=py] .tjsv-menu-btn").click()
    page.locator("[data-menu=py] [data-item=s]").click()
    assert ev.wait(5), "no menu_action reached Python"
    assert got == [{"menu": "py", "item": "s", "type": "label", "value": True}]
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('tjsv-test.sec'))")
    assert stored == {"s": True}

    page.reload()
    page.wait_for_selector("[data-menu=py] [data-item=t]", state="attached")
    assert page.evaluate(
        "() => [document.querySelector('[data-item=t]').hidden,"
        "       document.querySelector('[data-item=s]').getAttribute('aria-expanded')]"
    ) == [True, "false"]


@pytest.mark.browser
def test_menu_body_contains_overscroll_on_short_viewer(viewer_client, viewer_page):
    """A long body in a short viewer is capped and scrolls, and its scroll
    does not chain to the page on touch."""
    page = viewer_page
    page.set_viewport_size({"width": 800, "height": 260})
    frames(page)
    out = page.evaluate(
        "() => { const items = [];"
        " for (let i = 0; i < 40; i++)"
        "   items.push({type: 'toggle', id: 't' + i, label: 'Row ' + i});"
        " const m = window.threejsViewer.addMenu({id: 'long', label: 'Long', items});"
        " m.open();"
        " const b = m.el.querySelector('.tjsv-menu'); const cs = getComputedStyle(b);"
        " return {overscroll: cs.overscrollBehaviorY, touch: cs.touchAction,"
        "         overflow: cs.overflowY, scrolls: b.scrollHeight > b.clientHeight}; }"
    )
    assert out == {
        "overscroll": "contain",
        "touch": "pan-y",
        "overflow": "auto",
        "scrolls": True,
    }


@pytest.mark.browser
def test_status_chip_neutral_default_and_set_status(viewer_client, viewer_page):
    """autoConnect:false defaults the status chip to a neutral 'Local data'
    instead of 'Waiting for Python...' (issue #78); setStatus lets the
    embedder drive text + state."""
    result = viewer_page.evaluate(
        "() => {"
        " const live = window.threejsViewer;"
        " const V = live.constructor;"
        " const div = document.createElement('div');"
        " div.style.cssText ="
        "   'width:300px;height:200px;position:absolute;left:-2000px;top:0';"
        " document.body.appendChild(div);"
        " const v2 = new V(div, {"
        "   htmlTemplate: live._options.htmlTemplate,"
        "   cubemapData: live._options.cubemapData,"
        "   autoConnect: false });"
        " const initial = {dot: v2._statusDot.className,"
        "                  text: v2._statusText.textContent};"
        " v2.setStatus('Static demo', 'connected');"
        " const set = {dot: v2._statusDot.className,"
        "              text: v2._statusText.textContent};"
        " v2.setStatus('Odd', 'bogus-state');"
        " const fallback = v2._statusDot.className;"
        " return {initial, set, fallback};"
        "}"
    )
    assert result["initial"] == {
        "dot": "tjsv-status-dot neutral",
        "text": "Local data",
    }
    assert result["set"] == {
        "dot": "tjsv-status-dot connected",
        "text": "Static demo",
    }
    assert result["fallback"] == "tjsv-status-dot neutral"


@pytest.mark.browser
def test_toolpath_travel_line_lockstep_reveal(viewer_client, viewer_page):
    """add_toolpath(travel="line") mounts one LineSegments child over the
    travel hops and reveals whole edges in lockstep with the beads via the
    group draw-range distribution (issue #88)."""
    from threejs_viewer import Toolpath

    pts = np.zeros((8, 3), dtype=np.float32)
    pts[:, 0] = np.arange(8, dtype=np.float32)
    widths = np.array([0.4, 0.4, 0.0, 0.0, 0.4, 0.4, 0.0, 0.0], dtype=np.float32)
    heights = np.where(widths > 0, 0.2, 0.0).astype(np.float32)
    tp = Toolpath.from_points(pts, bead_width=widths, bead_height=heights)
    viewer_client.add_toolpath("tl", tp, travel="line", travel_color=0xFF8800)
    _wait_for(
        viewer_page,
        "() => { const v = window.threejsViewer;"
        " const g = v._objects.get('tl');"
        " return !!g && g.userData.isToolpathGroup"
        "   && !!g.userData.toolpathTravelId"
        "   && !!v._objects.get('tl_travel'); }",
    )

    info = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const line = v._objects.get('tl_travel');"
        " return {type: line.type,"
        "         isSegs: line.userData.isLineSegments === true,"
        "         points: line.userData.totalPointCount,"
        "         parentIsGroup: line.parent === v._objects.get('tl')};"
        "}"
    )
    assert info["type"] == "LineSegments"
    assert info["isSegs"] is True
    assert info["points"] == 10  # 5 travel edges
    assert info["parentIsGroup"] is True

    def travel_count(frac):
        viewer_client.set_draw_range("tl", frac)
        time.sleep(0.15)
        return viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('tl_travel').geometry.drawRange.count"
        )

    # end fracs are [2/7, 3/7, 4/7, 6/7, 7/7] (draw_range convention
    # index/(n-1)): whole edges appear as the global fraction passes each
    # edge's end point.
    assert travel_count(0.0) == 0
    assert travel_count(0.20) == 0
    assert travel_count(0.30) == 2  # first hop edge (ends at 2/7 ~ 0.286)
    assert travel_count(0.45) == 4  # second edge (3/7 ~ 0.429)
    assert travel_count(0.60) == 6  # the whole first hop (4/7 ~ 0.571)
    assert travel_count(1.0) == 10  # everything


@pytest.mark.browser
def test_uniform_dt_fast_path_with_offset_start_time(viewer_client, viewer_page):
    """_getFrameAtTime's uniform-dt fast path must be relative to
    frames[0].time: a uniformly spaced timeline starting at t=100000
    previously clamped every lookup to the last frame (issue #96)."""
    viewer_client.add_box("obox")
    time.sleep(0.1)
    n = 200
    times = 100_000.0 + np.arange(n, dtype=np.float64) * 0.01
    transforms = np.zeros((n, 1, 16), dtype=np.float32)
    transforms[:, 0, [0, 5, 10, 15]] = 1.0
    transforms[:, 0, 12] = np.linspace(0.0, 1.0, n)  # x slides 0 -> 1
    anim = Animation(loop=False)
    anim.set_frame_times(times)
    anim.set_transform_data(["obox"], transforms)
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(viewer_page)

    state = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const mid = v._getFrameAtTime(100_001.005);"
        " v._seekToTime(100_001.0);"
        " const x = v._objects.get('obox').matrix.elements[12];"
        " return {index: mid.index, t: mid.t, x,"
        "         uniformDt: v._animation.uniformDt};"
        "}"
    )
    assert state["uniformDt"] > 0, "test premise: fast path must be active"
    assert state["index"] == 100
    assert state["t"] == pytest.approx(0.5, abs=1e-6)
    # seek to halfway: the box sits mid-slide, not at the end
    assert state["x"] == pytest.approx(0.5, abs=0.02)


@pytest.mark.browser
def test_playback_advances_by_wall_clock_and_caps_stalls(viewer_client, viewer_page):
    """The playhead advances by the RAW wall-clock delta (the issue #97 EMA
    smoothing is gone — the jitter it papered over was float32 quantization,
    fixed at the source), but a single stalled frame (fake 5 s old
    _lastAnimationUpdate, e.g. a backgrounded tab) is capped at
    PLAYBACK_MAX_FRAME_DELTA so it can't teleport the playhead by
    5 s x speed."""
    viewer_client.add_box("pbox")
    time.sleep(0.1)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=10_000, transforms={})],
        loop=False,
    )
    viewer_client.load_animation(anim, autoplay=False)
    _wait_for_animation_loaded(viewer_page)

    viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v.seekAnimationTime(0); v.setAnimationSpeed(100);"
        " v.setAnimationPlaying(true); }"
    )
    time.sleep(0.5)
    t = viewer_page.evaluate("() => window.threejsViewer.getAnimationState().time")
    # Raw pacing: ~0.5 s of wall time x 100 = ~50 s of timeline (generous
    # bounds — headless rAF cadence is noisy under suite load).
    assert t > 5, f"playhead barely advanced: {t}"

    # Fake a 5 s render stall: raw delta would advance 5 s x 100 = 500 s;
    # the cap must limit the next tick to <= 0.25 s x 100 = 25 s.
    jump = viewer_page.evaluate(
        "() => new Promise(resolve => {"
        " const v = window.threejsViewer;"
        " const before = v._animationTime;"
        " const off = v.onAnimationTime(state => {"
        "   off(); resolve(state.time - before); });"
        " v._lastAnimationUpdate = performance.now() - 5000;"
        "})"
    )
    assert jump == pytest.approx(25), (
        f"stalled frame advanced the playhead by {jump}s (uncapped would be ~500s)"
    )


@pytest.mark.browser
def test_lod_frontier_lands_on_true_point_under_rdp_collapse(
    viewer_client, viewer_page
):
    """Tube-LOD draw-range remap: RDP collapses collinear runs regardless of
    point spacing, and interpolating across the collapsed span BY INDEX put
    the frontier ~arbitrarily far from the true point (one long segment +
    a dense flatten-tolerance cluster => ~98 mm error). The remap now
    projects the true original-spine position onto the reduced chord."""
    n_dense = 60
    xs = np.concatenate([[0.0, 100.0], 100.0 + 0.1 * np.arange(1, n_dense + 1)])
    n = len(xs)
    spine = np.zeros((n, 3), dtype=np.float32)
    spine[:, 0] = xs
    viewer_client.add_parametric_tube(
        "tube",
        spine,
        np.full(n, 2.0, dtype=np.float32),
        np.full(n, 1.0, dtype=np.float32),
        lod={"threshold": 0},
        bead_ends="nozzle",
    )
    _wait_for(
        viewer_page,
        "() => { const o = window.threejsViewer._objects.get('tube');"
        " return !!o && !!o.userData.tubeLOD"
        "   && !!o.userData.tubeLOD.keptIndices; }",
        timeout=20000,
    )
    # frontier at original point index 1 => true position x = 100.0
    viewer_client.set_draw_range("tube", 1.0 / (n - 1))
    time.sleep(0.3)
    x = viewer_page.evaluate(
        "() => {"
        " const o = window.threejsViewer._objects.get('tube');"
        " const md = o.userData.tubeMorphData;"
        " if (!md || md.savedRingIndex == null) return null;"
        " const nCs = o.userData.tubeNCs;"
        " const pos = o.geometry.getAttribute('position').array;"
        " let s = 0;"
        " const rb = md.savedRingIndex * nCs;"
        " for (let j = 0; j < nCs; j++) s += pos[(rb + j) * 3];"
        " return s / nCs;"
        "}"
    )
    assert x is not None, "no morphed frontier ring"
    # buggy index-lerp put this at ~1.74; chord projection puts it at 100
    assert x == pytest.approx(100.0, abs=0.5), f"frontier at x={x}, want ~100"


@pytest.mark.browser
def test_group_frontier_tracks_true_point_index(viewer_client, viewer_page):
    """Travel-split toolpath groups: segmentRanges divided by n instead of
    n-1, skewing the recovered frontier index by `value` points — up to a
    full G-code segment near the end of the path (hundreds of mm on long
    moves: the nozzle-vs-frontier desync). The frontier must land on the
    exact point the draw_range value addresses, in every segment."""
    from threejs_viewer import Toolpath

    # segments with wildly different point spacing + a long trailing move
    pts = np.zeros((10, 3), dtype=np.float32)
    pts[:, 0] = [0, 1, 2, 3, 50, 51, 52, 53, 300, 301]
    widths = np.array(
        [0.5, 0.5, 0.5, 0.0, 0.0, 0.5, 0.5, 0.0, 0.5, 0.5], dtype=np.float32
    )
    heights = np.where(widths > 0, 0.3, 0.0).astype(np.float32)
    tp = Toolpath.from_points(pts, bead_width=widths, bead_height=heights)
    viewer_client.add_toolpath("g", tp, bead_ends="nozzle")
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._objects.get('g');"
        " return !!g && g.userData.isToolpathGroup"
        "   && g.children.filter(c => c.userData.isParametricTube).length === 3; }",
    )

    def frontier_x(value):
        viewer_client.set_draw_range("g", value)
        time.sleep(0.2)
        return viewer_page.evaluate(
            "() => {"
            " const g = window.threejsViewer._objects.get('g');"
            " for (const c of g.children) {"
            "   const md = c.userData.tubeMorphData;"
            "   if (!md || md.savedRingIndex == null) continue;"
            "   const nCs = c.userData.tubeNCs;"
            "   const pos = c.geometry.getAttribute('position').array;"
            "   let s = 0;"
            "   const rb = md.savedRingIndex * nCs;"
            "   for (let j = 0; j < nCs; j++) s += pos[(rb + j) * 3];"
            "   return s / nCs;"
            " }"
            " return null;"
            "}"
        )

    n = len(pts)
    # halfway between points 1 and 2 (x = 1.5), early in the path
    x = frontier_x(1.5 / (n - 1))
    assert x == pytest.approx(1.5, abs=0.05), f"early frontier at {x}"
    # halfway into the LAST segment's first edge (points 8-9, x = 300.5):
    # with the /n skew this recovered index ~9.4 -> clamped/wrong position
    x = frontier_x(8.5 / (n - 1))
    assert x == pytest.approx(300.5, abs=0.05), f"late frontier at {x}"


@pytest.mark.browser
def test_resize_noop_guard(viewer_client, viewer_page):
    """resize() skips the GL realloc when the size is unchanged (issue #128):
    embedders call viewer.resize() on every mousemove, and the ResizeObserver
    fires per-event during splitter drags. A genuinely new size still applies,
    including the very first explicit resize."""
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " let calls = 0;"
        " const orig = v._renderer.setSize.bind(v._renderer);"
        " v._renderer.setSize = (w, h) => { calls++; return orig(w, h); };"
        " v.resize(300, 200);"
        " const afterFirst = calls;"
        " for (let i = 0; i < 50; i++) v.resize(300, 200);"
        " const afterSame = calls;"
        " v.resize(320, 200);"
        " const afterNew = calls;"
        " v.resize(0, 0);"
        " const afterZero = calls;"
        " v._renderer.setSize = orig;"
        " return { afterFirst, afterSame, afterNew, afterZero };"
        "}"
    )
    assert result["afterFirst"] == 1, "first new size must apply"
    assert result["afterSame"] == 1, "repeated same-size resize must be a no-op"
    assert result["afterNew"] == 2, "a genuinely new size must apply"
    assert result["afterZero"] == 2, "zero-size rects stay guarded"


@pytest.mark.browser
def test_gizmo_axis_click_snaps_ortho_and_flips(viewer_client, viewer_page):
    """Gizmo axis-bubble click snaps to an ortho view down that axis (#514);
    re-clicking the same axis flips to the opposite side, a different axis does
    not."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v._gizmoAxisClick('front');"
        " const afterFront = { ortho: v._isOrtho, axis: v._gizmoAxisView,"
        "   zoom: v._orthoCamera.zoom };"
        " v._gizmoAxisClick('front');"  # same axis -> flip
        " const afterReclick = v._gizmoAxisView;"
        " v._gizmoAxisClick('top');"  # different axis -> no flip
        " const afterTop = v._gizmoAxisView;"
        " return { afterFront, afterReclick, afterTop };"
        "}"
    )
    assert result["afterFront"]["ortho"] is True, "axis click must switch to ortho"
    assert result["afterFront"]["axis"] == "front"
    assert result["afterFront"]["zoom"] > 0
    assert result["afterReclick"] == "back", "re-clicking the same axis flips it"
    assert result["afterTop"] == "top", "a different axis snaps without flipping"


@pytest.mark.browser
def test_gizmo_leaving_ortho_clears_axis_snap(viewer_client, viewer_page):
    """Switching back to perspective clears the gizmo axis snap so the next
    bubble click is treated as a fresh snap, not a flip (#514)."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    axis = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v._gizmoAxisClick('front');"
        " v._switchCamera(false);"  # back to perspective
        " const cleared = v._gizmoAxisView;"
        " v._gizmoAxisClick('front');"  # fresh snap, must not flip
        " return { cleared, after: v._gizmoAxisView };"
        "}"
    )
    assert axis["cleared"] is None, "leaving ortho clears the axis snap"
    assert axis["after"] == "front", (
        "a fresh click after re-entering ortho does not flip"
    )


@pytest.mark.browser
def test_gizmo_axis_click_keeps_zoom(viewer_client, viewer_page):
    """A bubble click reorients only — the user's ortho zoom is preserved
    across snaps and flips (a click must not reset the viewing distance)."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v._switchCamera(true);"  # ortho, zoom matched to persp framing
        " v._orthoCamera.zoom *= 3.7;"  # user zooms in
        " v._orthoCamera.updateProjectionMatrix();"
        " const before = v._orthoCamera.zoom;"
        " v._gizmoAxisClick('front');"
        " const afterSnap = v._orthoCamera.zoom;"
        " v._gizmoAxisClick('front');"  # flip
        " const afterFlip = v._orthoCamera.zoom;"
        " return { before, afterSnap, afterFlip };"
        "}"
    )
    assert result["afterSnap"] == pytest.approx(result["before"])
    assert result["afterFlip"] == pytest.approx(result["before"])


@pytest.mark.browser
def test_iso_snap_is_true_isometric(viewer_client, viewer_page):
    """The iso snap is a true isometric: orthographic projection down the
    (1,-1,1) direction, under the same auto-projection rule as the axis
    bubbles (orbiting away returns to perspective). It has no button since the
    orbit-mode toggle took its slot; `_snapOrthoAxisView('iso')` stays the
    programmatic path. The old ortho toolbar toggle stays removed."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " v._snapOrthoAxisView('iso');"
        " const afterIso = { ortho: v._isOrtho, snap: v._gizmoAxisView };"
        " const orig = v._controls.isOrbiting;"
        " v._controls.isOrbiting = () => true;"
        " v._controls.dispatchEvent({ type: 'change' });"
        " v._controls.isOrbiting = orig;"
        " const orthoAfterOrbit = v._isOrtho;"
        " const toolbarOrtho = !!document.querySelector('.tjsv-btn-ortho');"
        " return { afterIso, orthoAfterOrbit, toolbarOrtho };"
        "}"
    )
    assert result["afterIso"] == {"ortho": True, "snap": "iso"}, (
        "iso must snap into an orthographic isometric"
    )
    assert result["orthoAfterOrbit"] is False, "orbiting away returns to perspective"
    assert result["toolbarOrtho"] is False, "ortho toolbar toggle removed"


@pytest.mark.browser
def test_auto_projection_orbit_returns_to_perspective(viewer_client, viewer_page):
    """Auto-projection: ortho entered BY a bubble snap auto-exits back to
    perspective when the user orbits away; a manual `O` ortho never does."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const fakeDrag = () => {"
        "   const orig = v._controls.isOrbiting;"
        "   v._controls.isOrbiting = () => true;"
        "   v._controls.dispatchEvent({ type: 'change' });"
        "   v._controls.isOrbiting = orig;"
        " };"
        " v._gizmoAxisClick('top');"  # auto-enters ortho
        " const orthoSnapped = v._isOrtho;"
        " fakeDrag();"  # orbit away -> should return to perspective
        " const orthoAfterOrbit = v._isOrtho;"
        " v._switchCamera(true);"  # manual ortho (O key path)
        " v._gizmoAxisClick('top');"  # snap within manual ortho
        " fakeDrag();"  # orbit away -> manual ortho is respected
        " const manualOrthoKept = v._isOrtho;"
        " return { orthoSnapped, orthoAfterOrbit, manualOrthoKept };"
        "}"
    )
    assert result["orthoSnapped"] is True
    assert result["orthoAfterOrbit"] is False, "auto-entered ortho exits on orbit"
    assert result["manualOrthoKept"] is True, "manual O ortho is never auto-exited"


@pytest.mark.browser
def test_projection_button_indicates_and_toggles(viewer_client, viewer_page):
    """The gimbal-corner P/O button shows the CURRENT projection (P/O label +
    .ortho accent), toggles it on click, and tracks auto-projection switches."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const btn = v._viewProjBtn;"
        " const state = () => ({ label: btn.textContent,"
        "   accent: btn.classList.contains('ortho'), ortho: v._isOrtho });"
        " const initial = state();"
        " btn.click();"  # manual toggle -> ortho
        " const manualOrtho = state();"
        " btn.click();"  # manual toggle back -> perspective
        " const manualPersp = state();"
        " v._gizmoAxisClick('top');"  # auto-projection also updates the button
        " const autoOrtho = state();"
        " return { initial, manualOrtho, manualPersp, autoOrtho };"
        "}"
    )
    assert result["initial"] == {"label": "P", "accent": False, "ortho": False}
    assert result["manualOrtho"] == {"label": "O", "accent": True, "ortho": True}
    assert result["manualPersp"] == {"label": "P", "accent": False, "ortho": False}
    assert result["autoOrtho"] == {"label": "O", "accent": True, "ortho": True}


@pytest.mark.browser
def test_axis_snap_survives_pivot_but_clears_on_orbit(viewer_client, viewer_page):
    """The gizmo axis snap is preserved through a plain click-to-pivot (a
    controls 'change' fired while not dragging) so a re-click still flips, but
    an actual orbit drag ('change' while orbiting) clears it (#514)."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const c = v._controls;"
        " v._gizmoAxisClick('front');"
        " const snapped = v._gizmoAxisView;"
        # click-to-pivot: controls emit 'change' while NOT dragging.
        " c._state = 0;"
        " c.dispatchEvent({ type: 'change' });"
        " const afterPivot = v._gizmoAxisView;"
        " v._gizmoAxisClick('front');"  # snap preserved -> flip
        " const afterReclick = v._gizmoAxisView;"
        " v._gizmoAxisClick('front');"  # from 'back' -> 'front'
        # orbit drag: controls emit 'change' while in the ROTATE state with the
        # pointerdown mode snapshot taken.
        " c._state = 1; c._dragMode = c.mode;"
        " c.dispatchEvent({ type: 'change' });"
        " const afterOrbit = v._gizmoAxisView;"
        " c._state = 0; c._dragMode = null;"
        " v._gizmoAxisClick('front');"  # snap cleared -> fresh, no flip
        " const afterFreshClick = v._gizmoAxisView;"
        " return { snapped, afterPivot, afterReclick, afterOrbit,"
        "   afterFreshClick };"
        "}"
    )
    assert result["snapped"] == "front"
    assert result["afterPivot"] == "front", "click-to-pivot preserves the snap"
    assert result["afterReclick"] == "back", "re-click flips while snap preserved"
    assert result["afterOrbit"] is None, "an orbit drag clears the snap"
    assert result["afterFreshClick"] == "front", (
        "a fresh click after an orbit does not flip"
    )


_CANVAS_CENTER_JS = (
    "() => { const r = window.threejsViewer._renderer.domElement"
    ".getBoundingClientRect();"
    " return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; }"
)

_PROJECTION_STATE_JS = (
    "() => { const v = window.threejsViewer;"
    " return { ortho: v._isOrtho, snap: v._gizmoAxisView,"
    "   auto: v._orthoAutoEntered }; }"
)


def _drag_canvas_button(page, button, steps=8, step_px=10):
    """Press ``button`` at the canvas centre and drag it rightwards."""
    c = page.evaluate(_CANVAS_CENTER_JS)
    page.mouse.move(c["x"], c["y"])
    page.mouse.down(button=button)
    for i in range(1, steps + 1):
        page.mouse.move(c["x"] + i * step_px, c["y"])
    page.mouse.up(button=button)


@pytest.mark.browser
def test_pan_after_axis_snap_keeps_auto_ortho(viewer_client, viewer_page):
    """A right-button pan drag after a bubble snap from perspective keeps the
    orthographic projection and the axis snap, so the view stays axis-aligned
    and a re-click of the same bubble still flips (#193). A wheel zoom keeps
    both as well."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    viewer_page.evaluate("() => window.threejsViewer._snapOrthoAxisView('front')")
    frames(viewer_page)
    before = viewer_page.evaluate(_PROJECTION_STATE_JS)
    assert before == {"ortho": True, "snap": "front", "auto": True}

    _drag_canvas_button(viewer_page, "right")
    frames(viewer_page)
    after_pan = viewer_page.evaluate(_PROJECTION_STATE_JS)
    assert after_pan == {"ortho": True, "snap": "front", "auto": True}, (
        "a pan must keep the auto-entered ortho and the axis snap"
    )

    c = viewer_page.evaluate(_CANVAS_CENTER_JS)
    viewer_page.mouse.move(c["x"], c["y"])
    viewer_page.mouse.wheel(0, 200)
    frames(viewer_page)
    after_wheel = viewer_page.evaluate(_PROJECTION_STATE_JS)
    assert after_wheel == {"ortho": True, "snap": "front", "auto": True}, (
        "a wheel zoom must keep the auto-entered ortho and the axis snap"
    )

    flipped = viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v._gizmoAxisClick('front');"
        " return v._gizmoAxisView; }"
    )
    assert flipped == "back", "the snap survived the pan, so a re-click flips"


@pytest.mark.browser
def test_orbit_after_axis_snap_returns_to_perspective(viewer_client, viewer_page):
    """A left-button orbit drag after a bubble snap from perspective returns
    to perspective and clears the axis snap (#193)."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    viewer_page.evaluate("() => window.threejsViewer._snapOrthoAxisView('front')")
    frames(viewer_page)
    assert viewer_page.evaluate(_PROJECTION_STATE_JS) == {
        "ortho": True,
        "snap": "front",
        "auto": True,
    }

    _drag_canvas_button(viewer_page, "left")
    frames(viewer_page)
    after_orbit = viewer_page.evaluate(_PROJECTION_STATE_JS)
    assert after_orbit == {"ortho": False, "snap": None, "auto": False}, (
        "an orbit must return to perspective and clear the axis snap"
    )


@pytest.mark.browser
def test_manual_ortho_survives_orbit_after_axis_snap(viewer_client, viewer_page):
    """A manual `O` ortho is never auto-exited: a bubble snap taken while
    already in manual ortho followed by an orbit drag stays orthographic (the
    projection the user had before the snap), though the snap itself clears."""
    viewer_client.add_box("b")
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    # The viewer binds its shortcuts on the container, so dispatch there.
    viewer_page.evaluate(
        "() => window.threejsViewer.container.dispatchEvent(new KeyboardEvent("
        "'keydown', { key: 'o', code: 'KeyO', bubbles: true }))"
    )
    frames(viewer_page)
    assert viewer_page.evaluate(_PROJECTION_STATE_JS) == {
        "ortho": True,
        "snap": None,
        "auto": False,
    }
    viewer_page.evaluate("() => window.threejsViewer._snapOrthoAxisView('front')")
    frames(viewer_page)
    assert viewer_page.evaluate(_PROJECTION_STATE_JS) == {
        "ortho": True,
        "snap": "front",
        "auto": False,
    }

    _drag_canvas_button(viewer_page, "left")
    frames(viewer_page)
    after_orbit = viewer_page.evaluate(_PROJECTION_STATE_JS)
    assert after_orbit == {"ortho": True, "snap": None, "auto": False}, (
        "a manual ortho stays ortho through an orbit; only the snap clears"
    )


@pytest.mark.browser
def test_orbit_pivot_falls_back_to_bounds_center(viewer_client, viewer_page):
    """A click that hits no component pivots on the scene bounding-box center,
    not the old z=0 floor-plane intersection; the grid is excluded (#520)."""
    # Box centered at (10, 20, 30); a large grid that must not sway the center.
    viewer_client.add_box("b", position=[10.0, 20.0, 30.0])
    viewer_client.add_grid("floor", cell_size=10.0, extent=10000.0)
    assert "b" in viewer_client.query_scene()["objects"]  # sync: box is in-scene
    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const c = v._controls;"
        " c.target.set(999, 999, 999);"  # somewhere off-model
        " const fb = c._fallbackPivotGetter();"  # what a component-miss triggers
        " return fb ? { x: fb.x, y: fb.y, z: fb.z } : null;"
        "}"
    )
    assert result is not None, "fallback pivot must resolve when the scene has bounds"
    assert abs(result["x"] - 10.0) < 1.0
    assert abs(result["y"] - 20.0) < 1.0
    assert abs(result["z"] - 30.0) < 1.0


@pytest.mark.browser
def test_orbit_pivot_lands_on_grid_plane_under_cursor(viewer_client, viewer_page):
    """A click that misses every component but crosses a visible `add_grid`
    plane pivots on that floor point. Past the plane's finite extent, or with
    the grid hidden, it falls back to the content center as before."""
    viewer_client.add_box("b", position=[10.0, 20.0, 30.0])
    viewer_client.add_grid("floor", cell_size=1.0, extent=100.0)
    assert "floor" in viewer_client.query_scene()["objects"]
    frames(viewer_page)  # grid matrixWorld is refreshed by the render loop

    def fallback(origin, direction):
        return viewer_page.evaluate(
            "async ([o, d]) => {"
            " const T = await import('three');"
            " const ray = new T.Ray(new T.Vector3(...o), new T.Vector3(...d).normalize());"
            " const fb = window.threejsViewer._controls._fallbackPivotGetter(ray);"
            " return fb ? fb.toArray() : null;"
            "}",
            [origin, direction],
        )

    # Straight down onto the floor at (3, 4): pivot on the grid point.
    on_grid = fallback([3.0, 4.0, 10.0], [0.0, 0.0, -1.0])
    assert on_grid == pytest.approx([3.0, 4.0, 0.0], abs=1e-6)
    # Aimed past the 100 x 100 plane's edge: the content center wins.
    past_edge = fallback([500.0, 0.0, 10.0], [0.0, 0.0, -1.0])
    assert past_edge == pytest.approx([10.0, 20.0, 30.0], abs=1.0)
    # A hidden grid is not a pivot target.
    viewer_client.set_visible("floor", False)
    settle(viewer_client)
    hidden = fallback([3.0, 4.0, 10.0], [0.0, 0.0, -1.0])
    assert hidden == pytest.approx([10.0, 20.0, 30.0], abs=1.0)
    viewer_client.set_visible("floor", True)
    settle(viewer_client)

    # End to end: a real click on the canvas centre while looking straight
    # down at (3, 4, 0) moves the orbit target onto that floor point.
    viewer_page.evaluate(
        "() => window.threejsViewer.setCameraPose("
        "{position: [3, 4, 50], target: [3, 4, 0], up: [0, 1, 0]})"
    )
    frames(viewer_page)
    box = viewer_page.evaluate(
        "() => { const r = window.threejsViewer._renderer.domElement.getBoundingClientRect();"
        " return [r.left + r.width / 2, r.top + r.height / 2]; }"
    )
    viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.set(999, 999, 999)"
    )
    viewer_page.mouse.click(box[0], box[1])
    frames(viewer_page)
    target = viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.toArray()"
    )
    assert target == pytest.approx([3.0, 4.0, 0.0], abs=0.05)


# A KHR_draco_mesh_compression-encoded unit quad: 4 verts, 2 triangles, POSITION
# only, EDGEBREAKER, 14-bit quantization — 75 bytes, the smallest useful Draco
# payload. Checked in as base64 rather than as a binary fixture file because the
# test builds the GLB container around it in Python (mirroring _two_triangle_glb,
# so the two fixtures differ only in the compression), and because encoding it at
# test time would need a Draco *encoder* the project does not ship. Regenerate
# with three's examples/jsm/libs/draco/draco_encoder.js:
#   const mesh = new m.Mesh(), mb = new m.MeshBuilder();
#   mb.AddFacesToMesh(mesh, 2, new Uint32Array([0,1,2, 0,2,3]));
#   mb.AddFloatAttributeToMesh(mesh, m.POSITION, 4, 3, positions);  // -> attr id 0
#   encoder.SetEncodingMethod(m.MESH_EDGEBREAKER_ENCODING);
#   encoder.SetAttributeQuantization(m.POSITION, 14);
#   encoder.EncodeMeshToDracoBuffer(mesh, out);
_DRACO_QUAD_B64 = (
    "RFJBQ08CAgEBAAAABAIAAgAAAR//AREB/wAAAQAJAwAAAgEBAQADAwEwARADACiCmAAAAAAA"
    "/z8AAAAAAAAAAAAAAAAAAAAAgD8O"
)


def _draco_quad_glb() -> bytes:
    """The `_two_triangle_glb` quad, but with its geometry Draco-compressed.

    Per the KHR_draco_mesh_compression spec the accessors keep count/type/min/max
    but carry no bufferView — the decoder supplies the data — and the primitive
    points at the compressed bufferView plus the per-attribute unique ids.
    """
    bin_chunk = base64.b64decode(_DRACO_QUAD_B64)
    draco_len = len(bin_chunk)
    bin_chunk += b"\x00" * (-len(bin_chunk) % 4)
    gltf = {
        "asset": {"version": "2.0"},
        "extensionsUsed": ["KHR_draco_mesh_compression"],
        "extensionsRequired": ["KHR_draco_mesh_compression"],
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {
                        "attributes": {"POSITION": 0},
                        "indices": 1,
                        "extensions": {
                            "KHR_draco_mesh_compression": {
                                "bufferView": 0,
                                "attributes": {"POSITION": 0},
                            }
                        },
                    }
                ]
            }
        ],
        "buffers": [{"byteLength": len(bin_chunk)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": draco_len}],
        "accessors": [
            {
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            },
            {"componentType": 5125, "count": 6, "type": "SCALAR"},
        ],
    }
    json_chunk = json.dumps(gltf, separators=(",", ":")).encode()
    json_chunk += b" " * (-len(json_chunk) % 4)
    total = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    return (
        struct.pack("<III", 0x46546C67, 2, total)
        + struct.pack("<II", len(json_chunk), 0x4E4F534A)
        + json_chunk
        + struct.pack("<II", len(bin_chunk), 0x004E4942)
        + bin_chunk
    )


@pytest.mark.browser
def test_draco_compressed_glb_loads(viewer_client, viewer_page):
    """A KHR_draco_mesh_compression GLB decodes and renders (issue #167).

    The page is loaded from file:// with no network, so this also proves the
    decoder ships inside viewer.html: DRACOLoader never fetches a CDN, it gets
    the wasm + emscripten wrapper from the inlined gzip+base64 payload.
    """
    viewer_client.add_model_binary("quad", _draco_quad_glb(), format="glb")
    objects = {}
    for _ in range(100):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "quad" in objects:
            break
    assert "quad" in objects, "Draco GLB did not load"

    state = viewer_page.evaluate(
        "() => {"
        " const root = window.threejsViewer._objects.get('quad');"
        " let mesh = null;"
        " root.traverse(o => { if (o.isMesh && !mesh) mesh = o; });"
        " if (!mesh) return null;"
        " const g = mesh.geometry;"
        " g.computeBoundingBox();"
        " const bb = g.boundingBox;"
        " return {"
        "  verts: g.attributes.position.count,"
        "  indices: g.index ? g.index.count : 0,"
        "  min: bb.min.toArray(), max: bb.max.toArray(),"
        "  visible: mesh.visible,"
        "  decoderPath: window.threejsViewer._dracoLoader.decoderPath,"
        "  dracoWorkers: window.threejsViewer._dracoLoader.workerPool.length,"
        " };"
        "}"
    )
    assert state is not None, "no mesh under the loaded Draco model"
    # The decoder really ran (a worker was spun up) and it was never given a
    # URL prefix to fetch from — the bytes came from the inlined payload.
    assert state["dracoWorkers"] >= 1
    assert state["decoderPath"] == ""
    # Decoded geometry: the 4-vertex / 2-triangle unit quad in the XY plane.
    assert state["verts"] == 4
    assert state["indices"] == 6
    assert state["visible"] is True
    for got, want in zip(state["min"], [0.0, 0.0, 0.0]):
        assert abs(got - want) < 1e-3, state["min"]
    for got, want in zip(state["max"], [1.0, 1.0, 0.0]):
        assert abs(got - want) < 1e-3, state["max"]

    # The draw-range stamp (issue #104) runs on Draco models like any other.
    assert state["indices"] == viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('quad')"
        ".userData.drawRangeMeshes[0].userData.totalIndexCount"
    )


@pytest.mark.browser
def test_uncompressed_glb_still_loads_with_draco_wired(viewer_client, viewer_page):
    """Attaching a DRACOLoader must not change the uncompressed path: the
    extension is per-primitive and GLTFLoader falls back on its own, so a plain
    GLB loads without the decoder ever being touched (issue #167). The worker
    count asserts that laziness — DRACOLoader spins one up only on a compressed
    primitive, so an all-uncompressed scene never inflates the wasm."""
    viewer_client.add_model_binary("plain", _two_triangle_glb(), format="glb")
    objects = {}
    for _ in range(60):
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        if "plain" in objects:
            break
    assert "plain" in objects, "uncompressed GLB did not load"
    state = viewer_page.evaluate(
        "() => {"
        " const root = window.threejsViewer._objects.get('plain');"
        " let mesh = null;"
        " root.traverse(o => { if (o.isMesh && !mesh) mesh = o; });"
        " return { verts: mesh.geometry.attributes.position.count,"
        "          indices: mesh.geometry.index.count,"
        "          dracoWorkers: window.threejsViewer._dracoLoader.workerPool.length };"
        "}"
    )
    assert state["verts"] == 4
    assert state["indices"] == 6
    assert state["dracoWorkers"] == 0


@pytest.mark.browser
def test_orbit_pivot_ignores_invisible_objects(viewer_client, viewer_page):
    """A hidden object must not drag the fallback orbit pivot (#166).

    The near/far content sphere deliberately keeps invisible objects (they may
    be shown later and must not get clipped), so the pivot reads the framing
    bounds instead.
    """
    viewer_client.add_box("visible_box", position=[10.0, 0.0, 0.0])
    viewer_client.add_box("hidden_box", position=[1000.0, 0.0, 0.0])
    viewer_client.set_visible("hidden_box", False)
    assert "hidden_box" in viewer_client.query_scene()["objects"]  # sync

    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const fb = v._controls._fallbackPivotGetter();"
        " v._camController.updateSceneBounds();"
        " return { pivot: fb ? fb.x : null,"
        "          nearFarRadius: v._nearFarSphere.radius };"
        "}"
    )
    # Pivot sits on the visible box only...
    assert result["pivot"] is not None
    assert abs(result["pivot"] - 10.0) < 1.0
    # ...while the near/far fit still reaches the hidden one, so making it
    # visible later can't leave it clipped.
    assert result["nearFarRadius"] > 400


@pytest.mark.browser
def test_orbit_pivot_skips_hidden_ancestors_and_unpickable(viewer_client, viewer_page):
    """Click-to-pivot passes through a mesh under a hidden group and through a
    mesh sent with pickable=False, landing on what is actually seen (#215)."""
    cube = np.array(
        [
            [-3, -3, -3],
            [3, -3, -3],
            [3, 3, -3],
            [-3, 3, -3],
            [-3, -3, 3],
            [3, -3, 3],
            [3, 3, 3],
            [-3, 3, 3],
        ],
        dtype=np.float32,
    )
    tris = np.array(
        [
            [0, 1, 2],
            [0, 2, 3],
            [4, 6, 5],
            [4, 7, 6],
            [0, 4, 5],
            [0, 5, 1],
            [1, 5, 6],
            [1, 6, 2],
            [2, 6, 7],
            [2, 7, 3],
            [3, 7, 4],
            [3, 4, 0],
        ],
        dtype=np.uint32,
    )
    viewer_client.add_box("robot", width=0.5, height=0.5, depth=0.5)
    # Embedder layout: the fill is a child of the group but registered
    # under its own id, so it is a raycast root of its own.
    viewer_client.add_group("wz_hidden")
    viewer_client.add_mesh("fill_hidden", cube, tris, opacity=0.2, parent="wz_hidden")
    viewer_client.set_visible("wz_hidden", False)
    viewer_client.add_group("wz_shown")
    viewer_client.add_mesh(
        "fill_passthrough", cube, tris, opacity=0.2, parent="wz_shown", pickable=False
    )
    # A fat pickable=False tube across the view at y=-5, in front of both.
    spine = np.array([[-4, -5, 0], [4, -5, 0]], dtype=np.float32)
    viewer_client.add_parametric_tube(
        "tube_passthrough",
        spine,
        widths=np.full(2, 2.0, dtype=np.float32),
        heights=np.full(2, 2.0, dtype=np.float32),
        pickable=False,
    )
    viewer_client.set_camera(position=[0, -10, 0], target=[0, 0, 0], up=[0, 0, 1])
    settle(viewer_client)
    frames(viewer_page)

    result = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer, c = v._controls;"
        " const r = v._renderer.domElement.getBoundingClientRect();"
        " const cx = r.left + r.width / 2, cy = r.top + r.height / 2;"
        " c.target.set(9, 9, 9);"
        " c._tryPickPivot({ clientX: cx, clientY: cy });"
        " const centre = c.target.toArray();"
        " c.target.set(9, 9, 9);"
        " c._tryPickPivot({ clientX: cx + 200, clientY: cy });"
        " const fb = c._fallbackPivotGetter().toArray();"
        " return { centre, offCentre: c.target.toArray(), fallback: fb,"
        "          flag: v._objects.get('fill_passthrough').userData.pickable,"
        "          tubeFlag: v._objects.get('tube_passthrough').userData.pickable };"
        "}"
    )
    assert result["flag"] is False
    assert result["tubeFlag"] is False
    # Centre click: both fills cover the robot, the pivot lands on its near face.
    assert abs(result["centre"][1] - (-0.25)) < 1e-3
    # Off-centre click: only the fills and the tube are under the cursor, so no
    # hit and the fallback pivots on the visible content centre (which is not
    # the fill face at y=-3, nor the tube face at y=-6).
    assert result["offCentre"] == pytest.approx(result["fallback"], abs=1e-6)
    assert abs(result["offCentre"][1] - (-3.0)) > 0.5
    assert abs(result["offCentre"][1] - (-6.0)) > 0.5


@pytest.mark.browser
def test_set_highlight_default_style_is_silhouette(viewer_client, viewer_page):
    """The default highlight is an inverted-hull contour that shares the
    mesh's geometry — legible on a smooth body, where a feature-edge outline
    has no crease to draw at all (issues #158/#165)."""
    viewer_client.add_sphere("ball", radius=1.0)
    _wait_highlight_state(viewer_page, "ball", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("ball")
    state = _wait_highlight_state(viewer_page, "ball", lambda s: s["outlines"] == 1)
    assert state["outlineStyles"] == ["silhouette"]
    assert state["outlineSharesGeometry"] == [True]  # no duplicate buffers
    hull = viewer_page.evaluate(
        "() => {"
        " let h = null;"
        " window.threejsViewer._objects.get('ball').traverse((c) => {"
        "  if (c.userData.__highlightOutline) h = c;"
        " });"
        " const res = window.threejsViewer._highlightResolution.value;"
        " return h ? { side: h.material.side, depthTest: h.material.depthTest,"
        "              depthWrite: h.material.depthWrite,"
        "              width: h.material.userData.__highlightWidth.value,"
        "              resX: res.x } : null;"
        "}"
    )
    assert hull["side"] == 1  # THREE.BackSide
    # Depth-tested on purpose: a depthTest:false hull would paint its
    # backfaces over the object body.
    assert hull["depthTest"] is True
    assert hull["depthWrite"] is False
    assert hull["width"] == 3
    assert hull["resX"] > 0  # viewport uniform wired for screen-constant width


@pytest.mark.browser
def test_set_highlight_silhouette_is_visible_on_a_smooth_body(
    viewer_client, viewer_page
):
    """End-to-end: the silhouette actually renders around a sphere, which is
    the case the feature-edge outline cannot express (issue #165)."""
    viewer_client.add_sphere("ball", radius=1.0, color=0x1133AA)
    _wait_highlight_state(viewer_page, "ball", lambda s: len(s["meshes"]) == 1)
    viewer_client.frame_object("ball")

    def orange_pixels():
        # Render and read the drawing buffer in one JS turn: the canvas has no
        # preserveDrawingBuffer, so a later drawImage() would come back blank.
        return viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " v._renderer.render(v._scene, v._camera);"
            " const gl = v._renderer.getContext();"
            " const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;"
            " const px = new Uint8Array(w * h * 4);"
            " gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);"
            " let n = 0;"
            " for (let i = 0; i < px.length; i += 4) {"
            "  if (px[i] > 150 && px[i + 1] > 80 && px[i + 1] < 200 && px[i + 2] < 90) n++;"
            " }"
            " return n;"
            "}"
        )

    for _ in range(60):
        if orange_pixels() == 0:
            break
        time.sleep(0.05)
    assert orange_pixels() == 0, "no selection orange before highlighting"

    viewer_client.set_highlight("ball", width_px=6)
    _wait_highlight_state(viewer_page, "ball", lambda s: s["outlines"] == 1)
    lit = 0
    for _ in range(60):
        lit = orange_pixels()
        if lit > 200:
            break
        time.sleep(0.05)
    assert lit > 200, f"silhouette must draw a visible rim, got {lit} px"

    viewer_client.set_highlight("ball", enabled=False)
    for _ in range(60):
        if orange_pixels() == 0:
            break
        time.sleep(0.05)
    assert orange_pixels() == 0, "disable must leave no trace of the outline"


@pytest.mark.browser
def test_set_highlight_silhouette_falls_back_on_a_translucent_mesh(
    viewer_client, viewer_page
):
    """A silhouette hull needs the mesh in the depth buffer to cull its
    backfaces. set_opacity() below 1 clears depthWrite, so the hull would draw
    in full and paint a solid shell of the selection colour over the object —
    fall back to the feature-edge outline there instead."""
    viewer_client.add_box(
        "tbox", width=2.0, height=2.0, depth=2.0, color=0x1133AA, opacity=0.4
    )
    _wait_highlight_state(viewer_page, "tbox", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("tbox")
    state = _wait_highlight_state(viewer_page, "tbox", lambda s: s["outlines"] == 1)
    assert state["outlineStyles"] == ["edges"], (
        "a non-depth-writing mesh must not get a silhouette hull"
    )
    # And the object is genuinely the translucent case that triggers it.
    assert state["meshes"][0]["transparent"] is True


@pytest.mark.browser
def test_set_highlight_does_not_paint_a_shell_over_a_translucent_mesh(
    viewer_client, viewer_page
):
    """The visible consequence of the fallback: the highlight stays a thin
    outline instead of covering the object's whole projected footprint.

    A box is used rather than a sphere because it has creases for the edge
    outline to draw, so this measures 'outline, not shell' rather than
    'nothing at all'.
    """
    viewer_client.add_box(
        "tbox", width=2.0, height=2.0, depth=2.0, color=0x1133AA, opacity=0.4
    )
    _wait_highlight_state(viewer_page, "tbox", lambda s: len(s["meshes"]) == 1)
    viewer_client.frame_object("tbox")
    viewer_client.set_highlight("tbox", width_px=6)
    _wait_highlight_state(viewer_page, "tbox", lambda s: s["outlines"] == 1)

    def coverage():
        # Orange highlight pixels vs. all non-background pixels, in one JS turn
        # (no preserveDrawingBuffer, so the read must follow the render).
        return viewer_page.evaluate(
            "() => {"
            " const v = window.threejsViewer;"
            " v._renderer.render(v._scene, v._camera);"
            " const gl = v._renderer.getContext();"
            " const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;"
            " const px = new Uint8Array(w * h * 4);"
            " gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);"
            " let orange = 0, covered = 0;"
            " for (let i = 0; i < px.length; i += 4) {"
            "  const r = px[i], g = px[i + 1], b = px[i + 2];"
            "  if (Math.abs(r - 34) < 12 && Math.abs(g - 34) < 12"
            "      && Math.abs(b - 34) < 12) continue;"  # background #222222
            "  covered++;"
            "  if (r > 150 && g > 80 && g < 200 && b < 90) orange++;"
            " }"
            " return { orange, covered };"
            "}"
        )

    seen = {"orange": 0, "covered": 0}
    for _ in range(60):
        seen = coverage()
        if seen["covered"] > 500 and seen["orange"] > 0:
            break
        time.sleep(0.05)
    assert seen["covered"] > 500, "box must be framed and visible"
    assert seen["orange"] > 0, "highlight must draw something"
    # A silhouette hull on a non-depth-writing mesh covers essentially the
    # whole footprint; an outline is a thin fraction of it.
    assert seen["orange"] < 0.35 * seen["covered"], (
        f"highlight painted a shell, not an outline: {seen['orange']}/{seen['covered']} px"
    )


@pytest.mark.browser
def test_set_highlight_style_re_resolves_when_opacity_changes(
    viewer_client, viewer_page
):
    """The style is re-resolved when set_opacity flips depthWrite under an
    already-highlighted mesh, so the order of the two calls does not matter."""
    viewer_client.add_box("obox", width=2.0, height=2.0, depth=2.0, color=0x1133AA)
    _wait_highlight_state(viewer_page, "obox", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("obox")
    state = _wait_highlight_state(viewer_page, "obox", lambda s: s["outlines"] == 1)
    assert state["outlineStyles"] == ["silhouette"], "opaque mesh gets the hull"

    # Highlight first, opacity second: the hull must give way to edges.
    viewer_client.set_opacity("obox", 0.4)
    state = _wait_highlight_state(
        viewer_page, "obox", lambda s: s["outlineStyles"] == ["edges"]
    )
    assert state["outlineStyles"] == ["edges"]
    assert state["outlines"] == 1, "re-resolving must not stack a second outline"

    # Back to opaque: the hull comes back.
    viewer_client.set_opacity("obox", 1.0)
    state = _wait_highlight_state(
        viewer_page, "obox", lambda s: s["outlineStyles"] == ["silhouette"]
    )
    assert state["outlineStyles"] == ["silhouette"]
    assert state["outlines"] == 1

    # Still fully reversible after the style round-trip.
    viewer_client.set_highlight("obox", enabled=False)
    state = _wait_highlight_state(viewer_page, "obox", lambda s: s["outlines"] == 0)
    assert state["outlines"] == 0
    assert state["meshes"][0]["hasEdgeRef"] is False


@pytest.mark.browser
def test_set_highlight_edges_threshold_angle(viewer_client, viewer_page):
    """The outline's edge-detection threshold drops tessellation edges by
    default and is tunable per call, rebuilding in place (issue #158).

    A sphere is the worst case from the issue: at THREE's own 1 degree
    default every triangulation edge survives and the highlight reads as an
    X-ray wireframe.
    """
    viewer_client.add_sphere("ball", radius=1.0)
    _wait_highlight_state(viewer_page, "ball", lambda s: len(s["meshes"]) == 1)

    viewer_client.set_highlight("ball", style="edges")
    default = _wait_highlight_state(viewer_page, "ball", lambda s: s["outlines"] == 1)
    assert default["outlineThresholds"] == [30]

    # Same object at the old 1-degree behaviour: every tessellation edge.
    viewer_client.set_highlight("ball", style="edges", threshold_deg=1.0)
    fine = _wait_highlight_state(
        viewer_page, "ball", lambda s: s["outlineThresholds"] == [1]
    )
    assert fine["outlines"] == 1  # rebuilt in place, never stacked
    # A smooth-shaded sphere has no crease above 30 degrees at all, so the
    # default outline is empty where the 1-degree one is the full wire grid.
    assert default["outlineSegs"][0] == 0
    assert fine["outlineSegs"][0] > 500

    # A box's 90-degree creases survive the default threshold.
    viewer_client.add_box("cube")
    viewer_client.set_highlight("cube", style="edges")
    cube = _wait_highlight_state(viewer_page, "cube", lambda s: s["outlines"] == 1)
    assert cube["outlineSegs"][0] == 12  # exactly the 12 cube edges


@pytest.mark.browser
def test_set_highlight_threshold_survives_toggle_off(viewer_client, viewer_page):
    """Disposing and re-enabling after a custom threshold leaves no stale
    geometry and restores the default."""
    viewer_client.add_box("tbox")
    _wait_highlight_state(viewer_page, "tbox", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("tbox", style="edges", threshold_deg=120.0)
    coarse = _wait_highlight_state(
        viewer_page, "tbox", lambda s: s["outlineThresholds"] == [120]
    )
    assert coarse["outlineSegs"][0] == 0  # no crease that sharp on a box
    viewer_client.set_highlight("tbox", enabled=False)
    _wait_highlight_state(viewer_page, "tbox", lambda s: s["outlines"] == 0)
    viewer_client.set_highlight("tbox", style="edges")
    back = _wait_highlight_state(viewer_page, "tbox", lambda s: s["outlines"] == 1)
    assert back["outlineThresholds"] == [30]
    assert back["outlineSegs"][0] == 12


@pytest.mark.browser
def test_set_highlight_style_switch_rebuilds_in_place(viewer_client, viewer_page):
    """Switching style disposes the old outline and builds the new one — still
    exactly one outline per mesh, and off leaves nothing behind."""
    viewer_client.add_box("sbox")
    _wait_highlight_state(viewer_page, "sbox", lambda s: len(s["meshes"]) == 1)
    viewer_client.set_highlight("sbox")
    hull = _wait_highlight_state(
        viewer_page, "sbox", lambda s: s["outlineStyles"] == ["silhouette"]
    )
    assert hull["outlines"] == 1
    viewer_client.set_highlight("sbox", style="edges")
    edges = _wait_highlight_state(
        viewer_page, "sbox", lambda s: s["outlineStyles"] == ["edges"]
    )
    assert edges["outlines"] == 1  # replaced, not stacked
    assert edges["outlineSegs"][0] == 12
    assert edges["outlineSharesGeometry"] == [False]  # its own EdgesGeometry
    viewer_client.set_highlight("sbox", style="silhouette")
    back = _wait_highlight_state(
        viewer_page, "sbox", lambda s: s["outlineStyles"] == ["silhouette"]
    )
    assert back["outlines"] == 1
    viewer_client.set_highlight("sbox", enabled=False)
    off = _wait_highlight_state(viewer_page, "sbox", lambda s: s["outlines"] == 0)
    assert off["outlines"] == 0
    # The hull shares the mesh geometry — disabling must not have disposed it.
    still_drawable = viewer_page.evaluate(
        "() => { const g = window.threejsViewer._objects.get('sbox').geometry;"
        " return !!(g && g.attributes.position && g.attributes.position.count > 0); }"
    )
    assert still_drawable


_WORLD_POS_JS = """(id) => {
    const o = window.threejsViewer.getObject(id);
    if (!o) return null;
    o.updateWorldMatrix(true, false);
    const e = o.matrixWorld.elements;
    return { local: o.position.toArray(), world: [e[12], e[13], e[14]] };
}"""


_SKINNED_ARM_JS = """
async () => {
 const T = await import('three');
 const v = window.threejsViewer;
 // A bar along X with smooth normals: a flat-faced box seen face-on gives
 // the hull nothing to push outward.
 const geo = new T.CylinderGeometry(0.25, 0.25, 4, 16, 8).rotateZ(-Math.PI / 2);
 const pos = geo.attributes.position;
 const idx = [], wts = [];
 for (let i = 0; i < pos.count; i++) {
  idx.push(pos.getX(i) > 1e-6 ? 1 : 0, 0, 0, 0);
  wts.push(1, 0, 0, 0);
 }
 geo.setAttribute('skinIndex', new T.Uint16BufferAttribute(idx, 4));
 geo.setAttribute('skinWeight', new T.Float32BufferAttribute(wts, 4));
 const root = new T.Bone();
 const elbow = new T.Bone();
 root.add(elbow);
 const mesh = new T.SkinnedMesh(geo, new T.MeshStandardMaterial({ color: 0x1133aa }));
 const rig = v._objects.get('rig');
 rig.add(root);
 rig.add(mesh);
 rig.updateMatrixWorld(true);
 mesh.bind(new T.Skeleton([root, elbow]));
 // Fold the right half up: the posed arm is an L, the bind pose a straight bar.
 elbow.rotation.z = Math.PI / 2;
 window.__elbow = elbow;
}
"""

# Render and count selection-orange pixels inside two screen windows: the
# right half of the bind-pose bar (empty once folded) and the folded-up arm.
_ORANGE_IN_WINDOWS_JS = """
async () => {
 const T = await import('three');
 const v = window.threejsViewer;
 v._scene.updateMatrixWorld(true);
 v._renderer.render(v._scene, v._camera);
 const gl = v._renderer.getContext();
 const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;
 const px = new Uint8Array(w * h * 4);
 gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, px);
 const toPx = (x, y) => {
  const p = new T.Vector3(x, y, 0).project(v._camera);
  return [(p.x + 1) / 2 * w, (p.y + 1) / 2 * h];
 };
 const count = (x0, y0, x1, y1) => {
  const [ax, ay] = toPx(x0, y0), [bx, by] = toPx(x1, y1);
  let n = 0;
  for (let y = Math.floor(Math.min(ay, by)); y <= Math.ceil(Math.max(ay, by)); y++) {
   for (let x = Math.floor(Math.min(ax, bx)); x <= Math.ceil(Math.max(ax, bx)); x++) {
    const i = (y * w + x) * 4;
    if (px[i] > 150 && px[i + 1] > 80 && px[i + 1] < 200 && px[i + 2] < 90) n++;
   }
  }
  return n;
 };
 return { bindBar: count(0.8, -0.4, 2.0, 0.4), foldedArm: count(-0.4, 0.8, 0.4, 2.0) };
}
"""


@pytest.mark.browser
def test_set_highlight_follows_skinned_pose(viewer_client, viewer_page):
    """A skinned mesh's silhouette hull is a SkinnedMesh on the source's
    skeleton, so it outlines the posed shape and keeps following the bones;
    before, the edge fallback drew the bind pose (issue #288)."""
    viewer_client.add_group("rig")
    viewer_client.set_camera(position=[0, 0, 12], target=[0, 0, 0], up=[0, 1, 0])
    settle(viewer_client)
    viewer_page.evaluate(_SKINNED_ARM_JS)

    viewer_client.set_highlight("rig", width_px=6)
    state = _wait_highlight_state(viewer_page, "rig", lambda s: s["outlines"] == 1)
    assert state["outlineStyles"] == ["silhouette"]
    hull = viewer_page.evaluate(
        "() => {"
        " let h = null;"
        " window.threejsViewer._objects.get('rig').traverse((c) => {"
        "  if (c.userData.__highlightOutline) h = c;"
        " });"
        " return { skinned: !!h.isSkinnedMesh,"
        "          sameSkeleton: h.skeleton === h.parent.skeleton,"
        "          sameBindMatrix: h.bindMatrix.equals(h.parent.bindMatrix) };"
        "}"
    )
    assert hull == {"skinned": True, "sameSkeleton": True, "sameBindMatrix": True}

    folded = viewer_page.evaluate(_ORANGE_IN_WINDOWS_JS)
    assert folded["foldedArm"] > 20, folded
    assert folded["bindBar"] == 0, f"outline drawn in the bind pose: {folded}"

    # Straighten the arm: the outline moves with the bone, no re-send needed.
    viewer_page.evaluate("() => { window.__elbow.rotation.z = 0; }")
    straight = viewer_page.evaluate(_ORANGE_IN_WINDOWS_JS)
    assert straight["bindBar"] > 20, straight
    assert straight["foldedArm"] == 0, straight


@pytest.mark.browser
def test_set_highlight_skips_skinned_mesh_without_a_silhouette(
    viewer_client, viewer_page
):
    """The edge outline is not skinned, so a skinned mesh that cannot take a
    silhouette (style="edges", or translucent) gets no outline rather than a
    bind-pose one, and gains the hull once it turns opaque (issue #288)."""
    viewer_client.add_group("rig")
    settle(viewer_client)
    viewer_page.evaluate(_SKINNED_ARM_JS)

    viewer_client.set_highlight("rig", style="edges")
    settle(viewer_client)
    assert _highlight_state(viewer_page, "rig")["outlines"] == 0

    viewer_client.set_opacity("rig", 0.4)
    viewer_client.set_highlight("rig")
    settle(viewer_client)
    assert _highlight_state(viewer_page, "rig")["outlines"] == 0

    viewer_client.set_opacity("rig", 1.0)
    state = _wait_highlight_state(viewer_page, "rig", lambda s: s["outlines"] == 1)
    assert state["outlineStyles"] == ["silhouette"]


@pytest.mark.browser
@pytest.mark.parametrize(
    "kwargs",
    [{}, {"fat": False}, {"segments": True}],
    ids=["fat", "native", "segments"],
)
def test_add_polyline_applies_transform(viewer_client, viewer_page, kwargs):
    """add_polyline_binary honours data.transform on all three line variants
    (issue #194): the polyline lands at the requested pose, not the origin."""
    pts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [2, 1, 0]], dtype=np.float32)
    viewer_client.add_polyline("pl", pts, position=[5, 6, 7], **kwargs)
    settle(viewer_client)
    got = viewer_page.evaluate(_WORLD_POS_JS, "pl")
    assert got is not None
    assert got["local"] == pytest.approx([5, 6, 7])
    assert got["world"] == pytest.approx([5, 6, 7])


@pytest.mark.browser
def test_add_polyline_applies_matrix_under_parent(viewer_client, viewer_page):
    """A matrix transform composes under a transformed parent group."""
    viewer_client.add_group("g", position=[10, 0, 0])
    pts = np.array([[0, 0, 0], [1, 1, 1]], dtype=np.float32)
    mat = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 3, 1]
    viewer_client.add_polyline("pl", pts, parent="g", matrix=mat)
    settle(viewer_client)
    got = viewer_page.evaluate(_WORLD_POS_JS, "pl")
    assert got["local"] == pytest.approx([1, 2, 3])
    assert got["world"] == pytest.approx([11, 2, 3])


@pytest.mark.browser
def test_add_points_applies_transform(viewer_client, viewer_page):
    """add_points_binary honours data.transform (same omission as #194)."""
    pts = np.random.default_rng(1).random((100, 3)).astype(np.float32)
    viewer_client.add_points("pc", pts, position=[3, 4, 5])
    settle(viewer_client)
    got = viewer_page.evaluate(_WORLD_POS_JS, "pc")
    assert got is not None
    assert got["world"] == pytest.approx([3, 4, 5])


@pytest.mark.browser
def test_add_points_lod_applies_transform(viewer_client, viewer_page):
    """add_points_lod honours data.transform on the octree group."""
    pts = np.random.default_rng(2).random((5000, 3)).astype(np.float32)
    viewer_client.add_points(
        "cloud", pts, lod={"node_capacity": 1000}, position=[3, 4, 5]
    )
    got = None
    for _ in range(100):
        time.sleep(0.05)
        got = viewer_page.evaluate(_WORLD_POS_JS, "cloud")
        if got is not None:
            break
    assert got is not None
    assert got["world"] == pytest.approx([3, 4, 5])


@pytest.mark.browser
def test_points_lod_nonuniform_scale_uses_max_component(viewer_client, viewer_page):
    """A LOD cloud scaled [1, 1, 4] must refine exactly like one scaled
    [4, 4, 4]: the node-size estimate bounds the radius by the largest scale
    component, so the stretched axis never stops refinement early. Under
    ortho the estimate ignores camera position, so the wanted sets compare
    exactly."""
    pts = np.random.default_rng(5).random((20_000, 3)).astype(np.float32)
    lod = {"node_capacity": 1000, "point_budget": 1_000_000, "refine_pixels": 100}
    for cid, scale in (("s111", [1, 1, 1]), ("s114", [1, 1, 4]), ("s444", [4, 4, 4])):
        viewer_client.add_points(cid, pts, lod=lod, scale=scale)
    viewer_page.evaluate("() => window.threejsViewer._camController.switch(true)")
    wanted = None
    for _ in range(100):
        time.sleep(0.05)
        wanted = viewer_page.evaluate(
            "() => {"
            " const out = {};"
            " for (const id of ['s111', 's114', 's444']) {"
            "   const g = window.threejsViewer._objects.get(id);"
            "   if (!g || !g.userData.pointsLOD) return null;"
            "   out[id] = g.userData.pointsLOD.wanted.reduce((a, b) => a + b, 0);"
            " }"
            " return out;"
            "}"
        )
        if wanted and wanted["s444"] > 1 and wanted["s114"] == wanted["s444"]:
            break
    assert wanted, "LOD clouds never appeared"
    assert wanted["s444"] > 1, f"scaled cloud never refined past the root: {wanted}"
    assert wanted["s114"] == wanted["s444"], wanted
    assert wanted["s111"] < wanted["s444"], wanted


_ZOOM_PROJECT_JS = """([x, y, z]) => {
    const v = window.threejsViewer;
    const THREE = window.tjsv.THREE;
    const rect = v._renderer.domElement.getBoundingClientRect();
    const cam = v._camera;
    cam.updateMatrixWorld(true);
    const ndc = new THREE.Vector3(x, y, z).project(cam);
    return {
        px: rect.left + ((ndc.x + 1) / 2) * rect.width,
        py: rect.top + ((1 - ndc.y) / 2) * rect.height,
        dist: cam.position.distanceTo(v._controls.target),
        zoom: cam.zoom,
        ortho: !!v._isOrtho,
        target: v._controls.target.toArray(),
    };
}"""


def _zoom_drift_at_cursor(page, world_point, delta_y, n_events):
    """Put the mouse on `world_point`'s projection, wheel n times, and return
    the pixel drift of that world point plus the before/after camera state.

    Chromium rounds a synthetic wheel event's clientX/clientY to whole pixels
    (a move to 791.39 arrives as 791), so the anchor sits up to 0.5 px off the
    projected point and the drift after a 1.85x zoom lands around 0.5 px. The
    1 px tolerance covers that; the exact-NDC test below shows the math itself
    is exact to 1e-13 px.
    """
    before = page.evaluate(_ZOOM_PROJECT_JS, world_point)
    page.mouse.move(before["px"], before["py"])
    for _ in range(n_events):
        page.mouse.wheel(0, delta_y)
    frames(page, 3)
    after = page.evaluate(_ZOOM_PROJECT_JS, world_point)
    drift = math.hypot(after["px"] - before["px"], after["py"] - before["py"])
    return drift, before, after


@pytest.mark.browser
def test_wheel_zoom_anchors_on_cursor_perspective_and_ortho(viewer_client, viewer_page):
    """Issue #192: wheel zoom keeps the world point under the cursor at the
    same screen pixel, in both projections, instead of converging on the orbit
    target. The camera still moves (distance / zoom change), and the target
    shifts with the camera so the ViewHelper centre (same Vector3) follows."""
    viewer_client.add_box(
        "b", width=0.5, height=0.5, depth=0.5, position=[1.5, 0.5, 0.0]
    )
    viewer_client.set_camera(position=[6, -6, 5], target=[0, 0, 0], up=[0, 0, 1])
    settle(viewer_client)
    frames(viewer_page, 2)
    world_point = [1.5, 0.5, 0.0]

    # Perspective: zoom in, then zoom out, cursor parked on the box.
    drift_in, before, after = _zoom_drift_at_cursor(viewer_page, world_point, -300, 4)
    assert after["ortho"] is False
    assert after["dist"] < before["dist"] * 0.8, "zoom in shortened the dolly"
    assert drift_in < 1.0, f"perspective zoom-in drift {drift_in:.3f}px"
    assert after["target"] != before["target"], "target rides along with the camera"
    drift_out, before, after = _zoom_drift_at_cursor(viewer_page, world_point, 300, 4)
    assert after["dist"] > before["dist"] * 1.2
    assert drift_out < 1.0, f"perspective zoom-out drift {drift_out:.3f}px"
    # The screen centre (the old anchor) is not fixed anymore when the cursor
    # is off-centre: the target projection should have moved.
    print(f"perspective drift in={drift_in:.4f}px out={drift_out:.4f}px")

    # Orthographic (manual O key path), same check on cam.zoom.
    viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")
    frames(viewer_page, 2)
    drift_o_in, before, after = _zoom_drift_at_cursor(viewer_page, world_point, -300, 4)
    assert after["ortho"] is True
    assert after["zoom"] > before["zoom"] * 1.2, "ortho zoom increased"
    assert drift_o_in < 1.0, f"ortho zoom-in drift {drift_o_in:.3f}px"
    drift_o_out, before, after = _zoom_drift_at_cursor(viewer_page, world_point, 300, 4)
    assert after["zoom"] < before["zoom"] * 0.8
    assert drift_o_out < 1.0, f"ortho zoom-out drift {drift_o_out:.3f}px"
    print(f"ortho drift in={drift_o_in:.4f}px out={drift_o_out:.4f}px")

    # After the long zoom the ViewHelper centre is still the controls' target
    # (same Vector3, mutated in place), so click-to-pivot and the gimbal agree.
    same = viewer_page.evaluate(
        "() => window.threejsViewer._viewHelper.center === window.threejsViewer._controls.target"
    )
    assert same is True


@pytest.mark.browser
def test_wheel_zoom_anchor_math_is_exact(viewer_client, viewer_page):
    """Drive `_applyZoom` with the float NDC of a world point directly, so the
    wheel event's integer pixel rounding is out of the picture: 12 steps in and
    12 back out leave the point's projection where it was to sub-1e-6 px."""
    viewer_client.add_box(
        "b", width=0.5, height=0.5, depth=0.5, position=[1.5, 0.5, 0.0]
    )
    viewer_client.set_camera(position=[6, -6, 5], target=[0, 0, 0], up=[0, 0, 1])
    settle(viewer_client)
    frames(viewer_page, 2)
    js = (
        "([x, y, z]) => {"
        " const v = window.threejsViewer; const THREE = window.tjsv.THREE;"
        " const cam = v._camera; cam.updateMatrixWorld(true);"
        " const rect = v._renderer.domElement.getBoundingClientRect();"
        " const n0 = new THREE.Vector3(x, y, z).project(cam);"
        " const d0 = cam.position.distanceTo(v._controls.target), z0 = cam.zoom;"
        " const out = [];"
        " for (const s of [1 / 0.95, 0.95]) {"
        "   for (let i = 0; i < 12; i++) v._controls._applyZoom(s, n0.x, n0.y);"
        "   cam.updateMatrixWorld(true);"
        "   const n1 = new THREE.Vector3(x, y, z).project(cam);"
        "   out.push(Math.hypot((n1.x - n0.x) / 2 * rect.width, (n1.y - n0.y) / 2 * rect.height));"
        " }"
        " return { drift: out, d0, d1: cam.position.distanceTo(v._controls.target),"
        "          z0, z1: cam.zoom };"
        "}"
    )
    persp = viewer_page.evaluate(js, [1.5, 0.5, 0.0])
    assert max(persp["drift"]) < 1e-6, persp
    assert abs(persp["d1"] - persp["d0"]) < 1e-9, "in then out restores the distance"
    viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")
    frames(viewer_page, 2)
    ortho = viewer_page.evaluate(js, [1.5, 0.5, 0.0])
    assert max(ortho["drift"]) < 1e-6, ortho
    assert abs(ortho["z1"] - ortho["z0"]) < 1e-9 * ortho["z0"], (
        "in then out restores the zoom"
    )


@pytest.mark.browser
def test_wheel_zoom_with_cursor_on_target_is_pure_dolly(viewer_client, viewer_page):
    """With the cursor exactly on the orbit target the zoom degenerates to the
    old about-target dolly: the target does not move at all."""
    viewer_client.add_box("b", width=0.5, height=0.5, depth=0.5, position=[0, 0, 0])
    viewer_client.set_camera(position=[6, -6, 5], target=[0, 0, 0], up=[0, 0, 1])
    settle(viewer_client)
    frames(viewer_page, 2)
    drift, before, after = _zoom_drift_at_cursor(viewer_page, [0, 0, 0], -300, 4)
    assert drift < 1.0
    assert after["dist"] < before["dist"] * 0.8
    assert max(abs(a - b) for a, b in zip(after["target"], before["target"])) < 1e-6
    # Programmatic zoom without a cursor keeps the about-target behaviour.
    moved = viewer_page.evaluate(
        "() => {"
        " const v = window.threejsViewer;"
        " const t0 = v._controls.target.toArray();"
        " v._controls._applyZoom(1.5);"
        " const t1 = v._controls.target.toArray();"
        " return t0.some((c, i) => Math.abs(c - t1[i]) > 1e-9);"
        "}"
    )
    assert moved is False


# Object click (issue #178) and dblclick framing switch (issue #177).


def _object_click_setup(viewer_client, viewer_page):
    """Box at the origin under a top-down camera; returns its screen centre."""
    viewer_client.add_box("box")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page, 2)
    return viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)


@pytest.mark.browser
def test_object_click_reports_id_to_python_and_js_hook(viewer_client, viewer_page):
    """A stationary click on an object reaches Python as object_clicked with
    the top-level id, the hit point and the button, and fires the JS hook."""
    proj = _object_click_setup(viewer_client, viewer_page)
    # Nothing is enabled yet, so the pointerup path skips the raycast.
    assert (
        viewer_page.evaluate("() => window.threejsViewer._objectClickEnabled") is False
    )
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")
    viewer_page.evaluate(
        "() => { window.__clicks = [];"
        " window.threejsViewer.onObjectClick((p) => window.__clicks.push("
        "   {id: p.id, button: p.button, hasObj: !!p.object3D})); }"
    )

    viewer_page.mouse.click(proj["x"], proj["y"])
    assert _wait_until(lambda: len(clicks) >= 1), "no object_clicked reached Python"
    c = clicks[-1]
    assert c["id"] == "box"
    assert c["button"] == 0
    assert c["modifiers"] == {
        "shift": False,
        "ctrl": False,
        "alt": False,
        "meta": False,
    }
    # Top-down camera: the ray hits the box's +Z face (unit box, top at z=0.5).
    assert abs(c["point"][0]) < 0.1 and abs(c["point"][1]) < 0.1, c["point"]
    assert abs(c["point"][2] - 0.5) < 1e-3, c["point"]

    # Right-click reports button 2; shift-click carries the modifier.
    viewer_page.mouse.click(proj["x"], proj["y"], button="right")
    assert _wait_until(lambda: len(clicks) >= 2)
    assert clicks[-1]["id"] == "box" and clicks[-1]["button"] == 2
    viewer_page.keyboard.down("Shift")
    viewer_page.mouse.click(proj["x"], proj["y"])
    viewer_page.keyboard.up("Shift")
    assert _wait_until(lambda: len(clicks) >= 3)
    assert clicks[-1]["modifiers"]["shift"] is True

    js = viewer_page.evaluate("() => window.__clicks")
    assert [j["id"] for j in js] == ["box", "box", "box"]
    assert [j["button"] for j in js] == [0, 2, 0]
    assert all(j["hasObj"] for j in js)


@pytest.mark.browser
def test_object_click_drag_is_not_a_click(viewer_client, viewer_page):
    """A 20 px drag between pointerdown and pointerup (an orbit) reports
    nothing; a stationary click afterwards still does."""
    proj = _object_click_setup(viewer_client, viewer_page)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")

    cx, cy = proj["x"], proj["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    for i in range(1, 5):
        viewer_page.mouse.move(cx + i * 5, cy)
    viewer_page.mouse.up()
    # The drag orbited the camera; give the WS a moment to prove silence.
    assert not _wait_until(lambda: bool(clicks), timeout=0.4)

    # Positive control on the same setup: reset the camera the drag moved,
    # re-project the box, and a stationary click reports it.
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page, 2)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    viewer_page.mouse.click(proj["x"], proj["y"])
    assert _wait_until(lambda: bool(clicks))
    assert clicks[-1]["id"] == "box"


@pytest.mark.browser
def test_object_click_empty_space_reports_null(viewer_client, viewer_page):
    """A click that hits nothing reports id None and point None, so a
    consumer can deselect on it."""
    proj = _object_click_setup(viewer_client, viewer_page)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")
    w = viewer_page.evaluate(
        "() => window.threejsViewer._renderer.domElement.clientWidth"
    )
    # Well clear of the unit box (a few hundred px at this camera distance)
    # and away from the bottom-right view gimbal.
    viewer_page.mouse.click(proj["x"] - 0.3 * w, proj["y"])
    assert _wait_until(lambda: bool(clicks))
    assert clicks[-1] == {
        "id": None,
        "point": None,
        "button": 0,
        "modifiers": {"shift": False, "ctrl": False, "alt": False, "meta": False},
    }


@pytest.mark.browser
def test_object_click_not_on_gizmo_handle(viewer_client, viewer_page):
    """With a move gizmo attached, a press on one of its handles is the
    gizmo's gesture and never reports as an object click; click-select still
    works alongside the object-click event without double effects."""
    proj = _object_click_setup(viewer_client, viewer_page)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    viewer_client.enable_move_gizmo()
    _wait_for(viewer_page, "() => window.threejsViewer._transformGizmo.enabled")
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")

    # Click-select attaches the gizmo, and the same click reports to Python.
    viewer_page.mouse.click(proj["x"] - 15, proj["y"] + 15)
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo.objectId === 'box'"
    )
    assert _wait_until(lambda: len(clicks) == 1)
    assert clicks[0]["id"] == "box"

    # Hover the gizmo centre until TransformControls reports an axis, then
    # click there: the press lands on a handle, so no object click fires.
    viewer_page.mouse.move(proj["x"], proj["y"])
    frames(viewer_page, 2)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._transformGizmo.control.axis != null",
    )
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    assert not _wait_until(lambda: len(clicks) > 1, timeout=0.4)


@pytest.mark.browser
def test_dblclick_frame_option_and_setter(viewer_client, viewer_page):
    """dblclickFrame:false leaves the camera untouched on a double-click
    (issue #177); the default still frames, and the runtime setter flips it."""
    viewer_client.add_box("box", position=[3.0, 0.0, 0.0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('box')")
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page, 2)
    proj = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const w = v._renderer.domElement.clientWidth,"
        "       h = v._renderer.domElement.clientHeight;"
        " const ndc = v._camera.position.clone().set(3,0,0).project(v._camera);"
        " return { x: (ndc.x*0.5+0.5)*w, y: (-ndc.y*0.5+0.5)*h }; }"
    )
    cam = "() => window.threejsViewer._camera.position.toArray()"

    viewer_page.evaluate("() => window.threejsViewer.setDblclickFrame(false)")
    before = viewer_page.evaluate(cam)
    viewer_page.mouse.dblclick(proj["x"], proj["y"])
    frames(viewer_page, 5)
    assert viewer_page.evaluate(cam) == before

    viewer_page.evaluate("() => window.threejsViewer.setDblclickFrame(true)")
    viewer_page.mouse.dblclick(proj["x"], proj["y"])
    _wait_for(
        viewer_page,
        "() => { const p = window.threejsViewer._camera.position.toArray();"
        f" return p.some((c, i) => Math.abs(c - {json.dumps(before)}[i]) > 1e-3); }}",
    )

    # The constructor option lands on the instance without a runtime call.
    flags = viewer_page.evaluate(
        "() => {"
        " const live = window.threejsViewer;"
        " const V = live.constructor;"
        " const mk = (opts) => {"
        "   const div = document.createElement('div');"
        "   div.style.cssText ="
        "     'width:300px;height:200px;position:absolute;left:-2000px;top:0';"
        "   document.body.appendChild(div);"
        "   return new V(div, { htmlTemplate: live._options.htmlTemplate,"
        "     cubemapData: live._options.cubemapData, autoConnect: false, ...opts });"
        " };"
        " return [mk({})._dblclickFrame, mk({dblclickFrame: false})._dblclickFrame];"
        "}"
    )
    assert flags == [True, False]


@pytest.mark.browser
def test_object_click_skips_hidden_ancestor(viewer_client, viewer_page):
    """A tracked child under a group hidden with set_visible is unrendered,
    so a click on it reports null; showing the group again reports the child.
    The dblclick framing shares the hit test, so it must not frame it either."""
    viewer_client.add_group("grp")
    viewer_client.add_box("child", parent="grp")
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('child')")
    viewer_client.set_visible("grp", False)
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page, 2)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")

    # The child itself is still .visible === true; only its parent is hidden.
    assert viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('child').visible"
    )
    viewer_page.mouse.click(proj["x"], proj["y"])
    assert _wait_until(lambda: bool(clicks))
    assert clicks[-1]["id"] is None
    assert (
        viewer_page.evaluate(
            f"() => window.threejsViewer._hitTrackedObject({proj['x']}, {proj['y']})"
        )
        is None
    )

    viewer_client.set_visible("grp", True)
    settle(viewer_client)
    viewer_page.mouse.click(proj["x"], proj["y"])
    assert _wait_until(lambda: len(clicks) >= 2)
    assert clicks[-1]["id"] == "child"


@pytest.mark.browser
def test_object_click_skips_hidden_and_unpickable_descendants(
    viewer_client, viewer_page
):
    """A hidden descendant of a visible group is not hit, so it neither
    resolves to that group nor occludes the visible child behind it, and a
    pickable=False subtree is a passthrough as for click-to-pivot (issue #287)."""
    viewer_client.add_group("grp")
    viewer_client.add_box("child", parent="grp")
    viewer_client.add_box(
        "shell",
        width=6,
        height=6,
        depth=0.5,
        position=[0, 0, 2],
        parent="grp",
        visible=False,
    )
    viewer_client.add_group("vol", pickable=False)
    viewer_client.add_box(
        "fill", width=2, height=2, depth=0.5, position=[0, 0, 3], parent="vol"
    )
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page, 2)
    hit_at = """([x, y, z]) => { const v = window.threejsViewer;
      const w = v._renderer.domElement.clientWidth,
            h = v._renderer.domElement.clientHeight;
      const r = v._renderer.domElement.getBoundingClientRect();
      const ndc = v._camera.position.clone().set(x, y, z).project(v._camera);
      const hit = v._hitTrackedObject(r.left + (ndc.x*0.5+0.5)*w,
                                      r.top + (-ndc.y*0.5+0.5)*h);
      return hit && hit.id; }"""
    # Through the hidden shell and the unpickable fill onto the child.
    assert viewer_page.evaluate(hit_at, [0, 0, 0]) == "child"
    # Through only the hidden shell: nothing, not the parent group.
    assert viewer_page.evaluate(hit_at, [2, 0, 0]) is None

    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    viewer_page.mouse.click(proj["x"], proj["y"])
    assert _wait_until(lambda: bool(clicks))
    assert clicks[-1]["id"] == "child"


@pytest.mark.browser
def test_frame_object_ignores_hidden_and_grid_descendants(viewer_client, viewer_page):
    """frameObject applies the framing rules of F/Home: a hidden mesh and a
    parented floor grid under the group leave its fit unchanged, while an
    object with nothing visible still frames its own extent (issue #287)."""
    viewer_client.add_group("grp")
    viewer_client.add_box("child", parent="grp")
    settle(viewer_client)
    dist = """(id) => { const v = window.threejsViewer;
      v.frameObject(v._objects.get(id));
      return v._camera.position.distanceTo(v._controls.target); }"""
    before = viewer_page.evaluate(dist, "grp")

    viewer_client.add_box(
        "shell",
        width=40,
        height=40,
        depth=40,
        position=[30, 0, 0],
        parent="grp",
        visible=False,
    )
    viewer_client.add_grid("floor", extent=200, parent="grp")
    settle(viewer_client)
    assert viewer_page.evaluate(dist, "grp") == pytest.approx(before, rel=1e-6)
    # Framing the hidden shell itself falls back to its full box.
    assert viewer_page.evaluate(dist, "shell") > 10 * before


# Shared page helpers for the framing tests: set an oblique pose, run a framing
# call, and measure the projected NDC extent of a point set and the view direction.
_FRAME_HELPERS = """() => {
  const v = window.threejsViewer;
  window.__frame = {
    pose(ortho, pos = [7, -3, 4], up = [0, 0, 1]) {
      if (v._isOrtho !== ortho) v._switchCamera(ortho);
      v._camera.up.set(...up);
      v._camera.position.set(...pos);
      v._controls.target.set(0, 0, 0);
      v._camera.lookAt(0, 0, 0);
      v._controls.update();
    },
    dir() {
      return v._camera.position.clone().sub(v._controls.target).normalize().toArray();
    },
    dist() { return v._camera.position.distanceTo(v._controls.target); },
    ndc(boxes) {
      v._camera.updateMatrixWorld(true);
      let mx = 0, my = 0;
      for (const [min, max] of boxes) for (let i = 0; i < 8; i++) {
        const n = v._camera.position.clone().set(
          i & 1 ? max[0] : min[0], i & 2 ? max[1] : min[1], i & 4 ? max[2] : min[2]
        ).project(v._camera);
        mx = Math.max(mx, Math.abs(n.x)); my = Math.max(my, Math.abs(n.y));
      }
      return [mx, my];
    },
  };
}"""

_BOX = [[-1, -0.5, -2], [3, 0.5, 1]]


@pytest.mark.browser
@pytest.mark.parametrize("ortho", [False, True])
def test_frame_fill_is_the_same_in_both_projections(viewer_client, viewer_page, ortho):
    """`fill` is the share of the half-view the projected corners span on the
    tighter axis, identical in perspective and ortho; a bare frameBox number
    is the old margin, fill = 1 / margin; the default is 0.9 (issue #287)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_page.evaluate(_FRAME_HELPERS)
    for opts, want in (
        ({"fill": 0.8}, 0.8),
        ({}, 0.9),
        (1.25, 0.8),
        ({"fill": 1}, 1.0),
    ):
        got = viewer_page.evaluate(
            "([ortho, box, opts]) => { const f = window.__frame; f.pose(ortho);"
            " window.threejsViewer.frameBox(box[0], box[1], opts);"
            " return f.ndc([box]); }",
            [ortho, _BOX, opts],
        )
        assert max(got) == pytest.approx(want, rel=0.01)


@pytest.mark.browser
@pytest.mark.parametrize("ortho", [False, True])
def test_framing_keeps_view_direction(viewer_client, viewer_page, ortho):
    """Every framing call except Home keeps the view direction, including a
    straight-down view framed twice, which must stay exactly top-down."""
    viewer_client.add_box("a", position=[2, 1, 0])
    viewer_client.add_box("b", width=3, position=[-4, 2, 1])
    settle(viewer_client)
    viewer_page.evaluate(_FRAME_HELPERS)
    calls = [
        "v.frameObject('a')",
        "v.frameObject(v.getObject('b'), {fill: 0.5})",
        "v.frameBox([0,0,0], [1,2,3])",
        "v.frameBoxes([{min:[0,0,0], max:[1,1,1]}, {min:[5,5,5], max:[6,7,8]}])",
        "v.framePoints([[0,0,0], [4,-2,1], {x: 1, y: 5, z: -3}])",
        "v.frameAll()",
    ]
    for call in calls:
        before, after = viewer_page.evaluate(
            "([ortho, call]) => { const f = window.__frame, v = window.threejsViewer;"
            " f.pose(ortho); const d0 = f.dir(); eval(call); return [d0, f.dir()]; }",
            [ortho, call],
        )
        assert after == pytest.approx(before, abs=1e-9), call
    top = viewer_page.evaluate(
        "(ortho) => { const f = window.__frame, v = window.threejsViewer;"
        " f.pose(ortho, [0, 0, 10], [0, 1, 0]);"
        " v.framePoints([[-3,-1,0], [5,2,1]]); v.framePoints([[-3,-1,0], [5,2,1]]);"
        " return f.dir(); }",
        ortho,
    )
    assert top == [0, 0, 1]


@pytest.mark.browser
def test_home_fits_diagonal_parts_tighter_than_one_world_box(
    viewer_client, viewer_page
):
    """Home frames one box per top-level object, so a long diagonal rail of
    parts sits closer than its common AABB would put it, while every part
    still fits inside the default fill."""
    rail = []
    for i in range(4):
        c = [i * 1.0, i * 4.0, i * 3.0]  # diagonal on screen from Home
        viewer_client.add_box(f"rail{i}", width=1, height=1, depth=1, position=c)
        rail.append([[x - 0.5 for x in c], [x + 0.5 for x in c]])
    settle(viewer_client)
    viewer_page.evaluate(_FRAME_HELPERS)
    parts, ndc, whole = viewer_page.evaluate(
        "(rail) => { const f = window.__frame, v = window.threejsViewer;"
        " v.resetView(); const d = f.dist(); const n = f.ndc(rail);"
        " v.frameBox([-0.5, -0.5, -0.5], [3.5, 12.5, 9.5]);"
        " return [d, n, f.dist()]; }",
        rail,
    )
    assert max(ndc) == pytest.approx(0.9, rel=0.01)
    assert parts < 0.9 * whole


@pytest.mark.browser
def test_object_click_pointercancel_drops_press(viewer_client, viewer_page):
    """A pointercancel between press and release (a cancelled touch or pen)
    clears the pending press, so the later pointerup is not a click."""
    proj = _object_click_setup(viewer_client, viewer_page)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")
    viewer_page.mouse.move(proj["x"], proj["y"])
    viewer_page.mouse.down()
    assert viewer_page.evaluate("() => window.threejsViewer._objectClickDown !== null")
    viewer_page.evaluate(
        "() => window.dispatchEvent(new PointerEvent('pointercancel', {pointerId: 1}))"
    )
    assert viewer_page.evaluate("() => window.threejsViewer._objectClickDown === null")
    viewer_page.mouse.up()
    assert not _wait_until(lambda: bool(clicks), timeout=0.4)


@pytest.mark.browser
def test_destroy_removes_object_click_listeners(viewer_client, viewer_page):
    """destroy() removes the stored canvas pointerdown and window
    pointerup/pointercancel handlers, so a destroyed instance never raycasts."""
    removed = viewer_page.evaluate(
        "() => {"
        " const live = window.threejsViewer;"
        " const V = live.constructor;"
        " const div = document.createElement('div');"
        " div.style.cssText ="
        "   'width:300px;height:200px;position:absolute;left:-2000px;top:0';"
        " document.body.appendChild(div);"
        " const v2 = new V(div, { htmlTemplate: live._options.htmlTemplate,"
        "   cubemapData: live._options.cubemapData, autoConnect: false });"
        " const canvas = v2._renderer.domElement;"
        " const seen = [];"
        " const origWin = window.removeEventListener.bind(window);"
        " const origCanvas = canvas.removeEventListener.bind(canvas);"
        " window.removeEventListener = (t, fn, ...r) => {"
        "   if (fn === v2._onObjectClickUp || fn === v2._onObjectClickCancel) seen.push('window:' + t);"
        "   return origWin(t, fn, ...r); };"
        " canvas.removeEventListener = (t, fn, ...r) => {"
        "   if (fn === v2._onObjectClickDown) seen.push('canvas:' + t);"
        "   return origCanvas(t, fn, ...r); };"
        " try { v2.destroy(); } finally { window.removeEventListener = origWin; }"
        " return seen.sort();"
        "}"
    )
    assert removed == ["canvas:pointerdown", "window:pointercancel", "window:pointerup"]


# --- ws_host: WebSocket and sidecar on one non-default hostname (issue #187) ---


@pytest.mark.browser
def test_ws_host_param_routes_websocket_and_blobs_to_one_host(page):
    """``ViewerClient(host="127.0.0.1")`` must connect the WebSocket to that
    host (via ``ws_host``) and fetch blobs from it, not from localhost."""
    client = _start_client(host="127.0.0.1")
    try:
        page.goto(client.viewer_url, timeout=90_000)
        assert client._connected_event.wait(timeout=60)
        assert page.evaluate("() => window.threejsViewer._wsUrl") == (
            f"ws://127.0.0.1:{client.port}"
        )
        positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        indices = np.array([[0, 1, 2]], dtype=np.uint32)
        client.add_mesh("wh", positions, indices)
        settle(client)
        assert "wh" in client.query_scene()["objects"]
    finally:
        client.disconnect()


def _block_external_hosts(page):
    """Abort every request to a host other than this machine; returns their URLs.

    The predicate runs in Python, so every request waits while the test thread
    blocks (settle, Event.wait); pump with page calls or unroute before that.
    """
    blocked = []

    def external(url):
        host = urllib.parse.urlsplit(url).hostname
        return url.startswith(("http:", "https:")) and host not in (
            "localhost",
            "127.0.0.1",
            "::1",
        )

    def abort(route):
        blocked.append(route.request.url)
        route.abort()

    page.route(external, abort)
    return blocked


@pytest.mark.browser
def test_standalone_viewer_renders_without_network(viewer_client, page):
    """viewer.html inlines three.js, so it initialises and renders with every
    request off this machine refused, and makes none (#375: production runs
    offline, so there is no CDN fallback)."""
    blocked = _block_external_hosts(page)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(
        f"{viewer_client.viewer_path.resolve().as_uri()}?ws_port={viewer_client.port}",
        timeout=90_000,
    )
    assert page.evaluate(
        "async () => (await window.threejsViewerReady) === window.threejsViewer"
    )
    # Pump Playwright while waiting: the route predicate runs on this thread.
    deadline = time.monotonic() + 120
    while not viewer_client._connected_event.wait(timeout=0.05):
        assert time.monotonic() < deadline, errors
        page.wait_for_timeout(50)
    viewer_client.add_sphere("offline", radius=1.0, color=0xFF0000)
    settle(viewer_client)
    frames(page)
    redness = page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v._renderer.render(v._scene, v._camera);"
        " const gl = v._renderer.getContext();"
        " const p = v._camera.position.clone().set(0, 0, 0).project(v._camera);"
        " const px = new Uint8Array(4);"
        " gl.readPixels(Math.round((p.x + 1) / 2 * gl.drawingBufferWidth),"
        "               Math.round((p.y + 1) / 2 * gl.drawingBufferHeight),"
        "               1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);"
        " return px[0] - (px[1] + px[2]) / 2; }"
    )
    assert redness > 60, redness
    assert not blocked, blocked
    assert not errors, errors


_NO_WEBGL_JS = """
const getContext = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
    return /webgl/.test(kind) ? null : getContext.call(this, kind, ...rest);
};
"""

# Hands the viewer's import map dead blob URLs, so its three.js imports fail to load.
_DEAD_BLOBS_JS = """
const create = URL.createObjectURL;
URL.createObjectURL = (blob) => { const u = create(blob); URL.revokeObjectURL(u); return u; };
"""


@pytest.mark.browser
@pytest.mark.parametrize("breakage", ["no_webgl", "dead_modules", "host_error"])
def test_standalone_viewer_ready_settles(viewer_client, page, tmp_path, breakage):
    """threejsViewerReady rejects instead of staying pending when the viewer
    cannot start, so hosts that await it (the VS Code preview) can report it,
    and an error in an unrelated host script does not reject it (#381)."""
    viewer = viewer_client.viewer_path.resolve()
    if breakage == "host_error":
        viewer = tmp_path / "viewer.html"
        html = viewer_client.viewer_path.read_text(encoding="utf-8")
        host = "<script>throw new Error('host widget failed');</script>"
        viewer.write_text(html.replace("</body>", host + "</body>"), encoding="utf-8")
    else:
        page.add_init_script(_NO_WEBGL_JS if breakage == "no_webgl" else _DEAD_BLOBS_JS)
    page.goto(f"{viewer.as_uri()}?ws_port={viewer_client.port}", timeout=90_000)
    outcome = page.evaluate(
        "() => Promise.race(["
        " window.threejsViewerReady.then("
        "  (v) => v === window.threejsViewer && v.getCanvas() ? 'resolved' : 'wrong viewer',"
        "  (e) => 'rejected: ' + (e && e.message)),"
        " new Promise((r) => setTimeout(() => r('pending'), 20000))])"
    )
    expected = "resolved" if breakage == "host_error" else "rejected"
    assert outcome.startswith(expected), outcome


# --- Firefox smoke test: sidecar fetch from a file:// page (issue #187) ---


@pytest.mark.browser
def test_firefox_file_page_loads_binary_asset(viewer_client, playwright):
    """One binary asset must land under Firefox from a file:// viewer page.

    Firefox treats a blob URL on a different host than the page's WebSocket
    host as a cross-origin request and refuses it (#185 advertised
    127.0.0.1 while the page used localhost). Chromium allows that, so the
    Chromium-only suite never saw it; this test keeps the one-hostname
    contract honest in the browser that enforces it.
    """
    from playwright.sync_api import Error as PlaywrightError

    try:
        # Headless Firefox on a GPU-less Linux runner refuses to create a WebGL
        # context (the viewer constructor then throws before connect() runs);
        # allow software rendering so it has a chance.
        browser = playwright.firefox.launch(
            firefox_user_prefs={
                "webgl.force-enabled": True,
                "webgl.forbid-software": False,
                "gfx.webrender.software": True,
            }
        )
    except PlaywrightError as exc:
        pytest.skip(f"Firefox not installed for Playwright: {exc}")
    try:
        page = browser.new_page()
        has_webgl2 = page.evaluate(
            "() => !!document.createElement('canvas').getContext('webgl2')"
        )
        if not has_webgl2:
            pytest.skip("Playwright Firefox cannot create a WebGL2 context here")
        # Firefox has no devtools in the CI log; keep its console for the
        # failure message so a non-connecting page explains itself.
        log = []
        page.on("console", lambda m: log.append(f"console[{m.type}]: {m.text}"))
        page.on("pageerror", lambda e: log.append(f"pageerror: {e}"))
        page.on(
            "requestfailed", lambda r: log.append(f"requestfailed: {r.url} {r.failure}")
        )
        # Offline as in production: the inlined three.js must load from blob: URLs.
        blocked = _block_external_hosts(page)
        viewer_path = viewer_client.viewer_path.resolve()
        page.goto(
            f"{viewer_path.as_uri()}?ws_port={viewer_client.port}", timeout=90_000
        )
        page.evaluate("async () => { await window.threejsViewerReady; }")
        # Routed requests wait on this thread, which blocks below; the sidecar is local.
        page.unroute_all()
        assert not blocked, blocked
        assert viewer_client._connected_event.wait(timeout=120), (
            "Firefox did not connect to the WebSocket server; page log:\n"
            + "\n".join(log[-40:])
        )
        positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
        indices = np.array([[0, 1, 2]], dtype=np.uint32)
        viewer_client.add_mesh("ff_mesh", positions, indices)
        settle(viewer_client)
        objects = viewer_client.query_scene()["objects"]
        assert "ff_mesh" in objects, f"mesh did not load in Firefox: {sorted(objects)}"
        assert objects["ff_mesh"]["type"] == "Mesh"
    finally:
        browser.close()


def _material_flags(page, obj_id):
    """Read the first material's wireframe/transparent/depthWrite for an object."""
    return page.evaluate(
        "(id) => {"
        "  const obj = window.threejsViewer._objects.get(id);"
        "  if (!obj) return null;"
        "  const m = Array.isArray(obj.material) ? obj.material[0] : obj.material;"
        "  if (!m) return null;"
        "  return {wireframe: m.wireframe, transparent: m.transparent,"
        "          depthWrite: m.depthWrite, opacity: m.opacity,"
        "          polygonOffset: m.polygonOffset,"
        "          polygonOffsetFactor: m.polygonOffsetFactor,"
        "          polygonOffsetUnits: m.polygonOffsetUnits};"
        "}",
        obj_id,
    )


@pytest.mark.browser
def test_primitive_wireframe_param_is_honoured(viewer_client, viewer_page):
    """add_object's params.wireframe reaches the material (issue #207)."""
    viewer_client.add_box("wf", color=0x00CCFF, opacity=0.25, wireframe=True)
    viewer_client.add_box("solid", color=0x00CCFF, opacity=0.25)
    settle(viewer_client)
    assert _material_flags(viewer_page, "wf")["wireframe"] is True
    assert _material_flags(viewer_page, "solid")["wireframe"] is False


@pytest.mark.browser
def test_primitive_polygon_offset_param_is_honoured(viewer_client, viewer_page):
    """add_object's params.polygonOffset reaches the material (issue #207)."""
    viewer_client.add_box("po", polygon_offset=-1.0, polygon_offset_units=-2.0)
    settle(viewer_client)
    flags = _material_flags(viewer_page, "po")
    assert flags["polygonOffset"] is True
    assert flags["polygonOffsetFactor"] == -1.0


@pytest.mark.browser
def test_translucent_primitive_depth_write_matches_set_opacity(
    viewer_client, viewer_page
):
    """A primitive added translucent sorts like one turned translucent via
    set_color, and a round trip back to the original opacity restores the
    original state (issue #207)."""
    viewer_client.add_box("a", color=0x00CCFF, opacity=0.25)
    settle(viewer_client)
    assert _material_flags(viewer_page, "a")["depthWrite"] is False

    viewer_client.set_color("a", 0xFF2020, opacity=0.45)
    settle(viewer_client)
    assert _material_flags(viewer_page, "a")["depthWrite"] is False

    viewer_client.set_color("a", 0x00CCFF, opacity=0.25)
    settle(viewer_client)
    after = _material_flags(viewer_page, "a")
    assert after["depthWrite"] is False and abs(after["opacity"] - 0.25) < 1e-6

    viewer_client.set_opacity("a", 1.0)
    settle(viewer_client)
    assert _material_flags(viewer_page, "a")["depthWrite"] is True


@pytest.mark.browser
def test_explicit_depth_write_survives_set_opacity(viewer_client, viewer_page):
    """An explicit params.depthWrite outranks applyOpacity's opacity rule
    (issue #207)."""
    viewer_client.add_box("keep", opacity=0.25, depth_write=True)
    settle(viewer_client)
    assert _material_flags(viewer_page, "keep")["depthWrite"] is True
    viewer_client.set_opacity("keep", 0.5)
    settle(viewer_client)
    assert _material_flags(viewer_page, "keep")["depthWrite"] is True


def _material_side(page, obj_id):
    return page.evaluate(
        "(id) => {"
        "  const obj = window.threejsViewer._objects.get(id);"
        "  const m = Array.isArray(obj.material) ? obj.material[0] : obj.material;"
        "  return m.side;"
        "}",
        obj_id,
    )


@pytest.mark.browser
def test_translucent_primitive_is_double_sided(viewer_client, viewer_page):
    """A translucent body draws its far walls too, so the shape reads as a
    solid instead of a flat silhouette; an opaque one stays front-only."""
    viewer_client.add_box("clear", color=0x00CCFF, opacity=0.3)
    viewer_client.add_box("solid", color=0x00CCFF)
    viewer_client.add_box("cage", color=0x00CCFF, opacity=0.3, wireframe=True)
    viewer_client.add_box("forced", color=0x00CCFF, opacity=0.3, side="front")
    settle(viewer_client)
    # three's THREE.FrontSide / THREE.DoubleSide; the module is not a page global.
    front_side, double_side = 0, 2
    assert _material_side(viewer_page, "clear") == double_side
    assert _material_side(viewer_page, "solid") == front_side
    # A cage has no interior to reveal, so it keeps the cheaper front-only draw.
    assert _material_side(viewer_page, "cage") == front_side
    assert _material_side(viewer_page, "forced") == front_side


@pytest.mark.browser
def test_primitive_outline_children(viewer_client, viewer_page):
    """`outline` adds an edge accent to a box and a camera-facing ring to a
    sphere, both tagged so set_opacity leaves them alone."""
    viewer_client.add_box("ob", color=0x00CCFF, opacity=0.25, outline=True)
    viewer_client.add_sphere("os", color=0x00CCFF, opacity=0.25, outline=True)
    settle(viewer_client)
    kinds = viewer_page.evaluate(
        "() => ['ob','os'].map(id => {"
        "  const g = window.threejsViewer._objects.get(id);"
        "  const out = g.children.filter(c => c.userData.__primitiveOutline);"
        "  return {id, isGroup: !!g.isGroup, outlines: out.length,"
        "          type: out[0] && out[0].type,"
        "          opacity: out[0] && out[0].material.opacity,"
        "          billboard: window.threejsViewer._billboards.has(id + '::outline')};"
        "})"
    )
    box, sphere = kinds
    assert box["isGroup"] and box["outlines"] == 1
    assert box["type"] == "LineSegments" and not box["billboard"]
    assert sphere["outlines"] == 1 and sphere["type"] == "LineLoop"
    # The sphere ring is kept camera-facing by the generic billboard system.
    assert sphere["billboard"] is True


@pytest.mark.browser
def test_outline_keeps_its_opacity_but_follows_set_color(viewer_client, viewer_page):
    """set_color recolours the outline with the body; set_opacity does not
    dissolve it."""
    viewer_client.add_box("ob2", color=0x00CCFF, opacity=0.25, outline=True)
    settle(viewer_client)
    viewer_client.set_color("ob2", 0xFF2020, opacity=0.45)
    settle(viewer_client)
    state = viewer_page.evaluate(
        "() => {"
        "  const g = window.threejsViewer._objects.get('ob2');"
        "  const body = g.children.find(c => c.isMesh);"
        "  const out = g.children.find(c => c.userData.__primitiveOutline);"
        "  return {bodyOpacity: body.material.opacity,"
        "          outlineOpacity: out.material.opacity,"
        "          outlineColor: out.material.color.getHex()};"
        "}"
    )
    assert abs(state["bodyOpacity"] - 0.45) < 1e-6
    assert abs(state["outlineOpacity"] - 0.9) < 1e-6
    assert state["outlineColor"] == 0xFF2020


@pytest.mark.browser
def test_outlined_primitive_deletes_cleanly(viewer_client, viewer_page):
    """Deleting an outlined sphere prunes its ring's billboard entry."""
    viewer_client.add_sphere("os2", opacity=0.3, outline=True)
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._billboards.has('os2::outline')"
    )
    viewer_client.delete("os2")
    settle(viewer_client)
    assert viewer_page.evaluate(
        "() => !window.threejsViewer._billboards.has('os2::outline')"
        " && !window.threejsViewer._objects.has('os2')"
    )


@pytest.mark.browser
def test_mesh_transparent_and_render_order(viewer_client, viewer_page):
    """An opaque mesh can opt into the transparent pass and carry a
    renderOrder, so coplanar layers sort by paint order."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh("lay", positions, indices, transparent=True, render_order=3)
    settle(viewer_client)
    state = viewer_page.evaluate(
        "() => {"
        "  const m = window.threejsViewer._objects.get('lay');"
        "  return {transparent: m.material.transparent, renderOrder: m.renderOrder,"
        "          opacity: m.material.opacity};"
        "}"
    )
    assert state["transparent"] is True
    assert state["renderOrder"] == 3
    assert state["opacity"] == 1


@pytest.mark.browser
def test_mesh_binary_honours_depth_fields(viewer_client, viewer_page):
    """add_mesh_binary reads depthWrite and polygonOffset like primitives do
    (issue #227), and an explicit depthWrite survives set_opacity."""
    positions = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    indices = np.array([[0, 1, 2]], dtype=np.uint32)
    viewer_client.add_mesh(
        "ov",
        positions,
        indices,
        depth_write=False,
        polygon_offset=0.0,
        polygon_offset_units=-4.0,
    )
    viewer_client.add_mesh("plain", positions, indices)
    viewer_client.add_mesh("clear", positions, indices, opacity=0.5)
    settle(viewer_client)
    ov = _material_flags(viewer_page, "ov")
    assert ov["depthWrite"] is False
    assert ov["polygonOffset"] is True
    assert ov["polygonOffsetFactor"] == 0.0
    assert ov["polygonOffsetUnits"] == -4.0
    plain = _material_flags(viewer_page, "plain")
    assert plain["depthWrite"] is True and plain["polygonOffset"] is False
    assert _material_flags(viewer_page, "clear")["depthWrite"] is False

    viewer_client.set_opacity("ov", 1.0)
    settle(viewer_client)
    assert _material_flags(viewer_page, "ov")["depthWrite"] is False


def _uv_sphere(radius=1.0, center=(0.0, 0.0, 0.0), n=48):
    """Positions, normals and indices of a closed UV sphere."""
    theta = np.linspace(0, np.pi, n + 1)
    phi = np.linspace(0, 2 * np.pi, 2 * n + 1)
    t, p = np.meshgrid(theta, phi, indexing="ij")
    normals = np.stack([np.sin(t) * np.cos(p), np.sin(t) * np.sin(p), np.cos(t)], -1)
    normals = normals.reshape(-1, 3).astype(np.float32)
    positions = (normals * radius + np.asarray(center, np.float32)).astype(np.float32)
    cols = 2 * n + 1
    quads = []
    for i in range(n):
        for j in range(2 * n):
            a, b = i * cols + j, i * cols + j + 1
            c, d = a + cols, b + cols
            quads += [a, c, b, b, c, d]
    return positions, normals, np.asarray(quads, np.uint32)


@pytest.mark.browser
def test_mesh_grazing_opacity_is_introspectable_and_unset_is_unpatched(
    viewer_client, viewer_page
):
    """grazing_opacity lands in material.userData and patches the program;
    without it the program key carries no grazing patch, so nothing changes."""
    pos, nrm, idx = _uv_sphere(n=8)
    viewer_client.add_mesh("g", pos, idx, normals=nrm, opacity=0.2, grazing_opacity=0.9)
    viewer_client.add_mesh("plain", pos, idx, normals=nrm, opacity=0.2)
    settle(viewer_client)
    state = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const read = (id) => { const m = v.getObject(id).material;"
        "  return {g: m.userData.grazingOpacity ?? null, p: m.userData.grazingPower ?? null,"
        "   key: m.customProgramCacheKey(), transparent: m.transparent,"
        "   depthWrite: m.depthWrite}; };"
        " return {g: read('g'), plain: read('plain')}; }"
    )
    assert state["g"]["g"] == pytest.approx(0.9) and state["g"]["p"] == 2
    assert "tjsv-grazing-opacity-v1" in state["g"]["key"]
    assert state["g"]["transparent"] is True and state["g"]["depthWrite"] is False
    assert state["plain"]["g"] is None
    assert "grazing" not in state["plain"]["key"]

    viewer_client.set_opacity("g", 0.4)
    settle(viewer_client)
    kept = viewer_page.evaluate(
        "() => window.threejsViewer.getObject('g').material.userData.grazingOpacity"
    )
    assert kept == pytest.approx(0.9)


@pytest.mark.browser
def test_mesh_grazing_opacity_thickens_the_rim_only(viewer_client, viewer_page):
    """Head-on the grazing sphere matches the constant-alpha one; near its
    silhouette it is far more opaque."""
    viewer_client.set_camera(position=[0, 0, 20], target=[0, 0, 5], up=[0, 1, 0])
    red = 0xFF0000
    for mesh_id, cx, grazing in (("plain", -1.6, None), ("g", 1.6, 0.95)):
        pos, nrm, idx = _uv_sphere(center=(cx, 0.0, 5.0))
        viewer_client.add_mesh(
            mesh_id,
            pos,
            idx,
            normals=nrm,
            color=red,
            opacity=0.1,
            grazing_opacity=grazing,
            grazing_power=1.0,
            pickable=False,
        )
    settle(viewer_client)
    frames(viewer_page)
    # Head-on: the point facing the camera. Rim: a surface point near the
    # silhouette (normal ~76 degrees from the view axis).
    samples = []
    for cx in (-1.6, 1.6):
        samples += [[cx, 0.0, 6.0], [cx, 0.97, 5.0 + np.sqrt(1 - 0.97**2)]]
    redness = viewer_page.evaluate(
        "(pts) => { const v = window.threejsViewer;"
        " v._renderer.render(v._scene, v._camera);"
        " const gl = v._renderer.getContext();"
        " const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;"
        " const px = new Uint8Array(4);"
        " return pts.map(([x, y, z]) => {"
        "  const p = v._camera.position.clone().set(x, y, z).project(v._camera);"
        "  gl.readPixels(Math.round((p.x + 1) / 2 * w), Math.round((p.y + 1) / 2 * h),"
        "                1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);"
        "  return px[0] - (px[1] + px[2]) / 2; }); }",
        samples,
    )
    plain_center, plain_rim, g_center, g_rim = redness
    assert abs(g_center - plain_center) <= 6, redness
    assert g_rim > plain_rim + 60, redness


def _near_far(page):
    return page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v._sceneBoundsDirty = true; v._updateNearFar();"
        " const c = v._perspCamera;"
        " return {near: c.near, far: c.far,"
        "         target: c.position.distanceTo(v._controls.target)}; }"
    )


@pytest.mark.browser
def test_near_plane_keeps_precision_inside_scene(viewer_client, viewer_page):
    """Camera inside a 20 m scene: near is tied to the fitted far instead of
    the 1 mm floor (issue #227), but never clips the orbit target."""
    viewer_client.add_box("cell", width=20.0, height=20.0, depth=4.0)
    settle(viewer_client)
    viewer_client.set_camera(position=[3, -4, 2], target=[3, 6, 0])
    settle(viewer_client)
    nf = _near_far(viewer_page)
    assert nf["near"] > 0.01
    assert nf["near"] < nf["target"] * 0.5 + 1e-9

    # Zoomed in on a detail: the target guard wins over the far ratio.
    viewer_client.set_camera(position=[3, 5.99, 0], target=[3, 6, 0])
    settle(viewer_client)
    nf = _near_far(viewer_page)
    assert nf["near"] <= nf["target"] * 0.5 + 1e-9


@pytest.mark.browser
def test_fat_polyline_segments_uses_line_segments2(viewer_client, viewer_page):
    """issue #212: `segments` was ignored on the fat path, so disjoint point
    pairs were drawn as one connected strip with a false connector between
    every pair. The fat path must build a LineSegments2 whose instance count
    is one per pair, carry no pick data, and still honour set_draw_range."""
    # Four disjoint edges, well separated so a connector would be obvious.
    pairs = np.array(
        [
            [0, 0, 0],
            [1, 0, 0],
            [0, 5, 0],
            [1, 5, 0],
            [0, 10, 0],
            [1, 10, 0],
            [0, 15, 0],
            [1, 15, 0],
        ],
        dtype=np.float32,
    )
    viewer_client.add_polyline("fatseg", pairs, segments=True, fat=True, line_width=5)
    deadline = time.time() + 5
    while time.time() < deadline:
        settle(viewer_client)
        if "fatseg" in viewer_client.query_scene()["objects"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("fat segments polyline was never created")

    info = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            return {
                type: obj.type,
                isSegments: !!obj.userData.isLineSegments,
                isNative: !!obj.userData.isNativeLine,
                maxInstanceCount: obj.userData.maxInstanceCount,
                instanceCount: obj.geometry.instanceCount,
                hasPickPoints: !!obj.userData.pickPoints,
                lineWidth: obj.material.linewidth,
            };
        }""",
        "fatseg",
    )
    # 8 points ⇒ 4 independent edges, not 7 strip segments.
    assert info["maxInstanceCount"] == 4, info
    assert info["instanceCount"] == 4, info
    assert info["isSegments"] is True, info
    assert info["isNative"] is False, info
    assert info["hasPickPoints"] is False, info
    assert info["lineWidth"] == 5, info

    # Half the edges revealed: whole edges, no partial connector.
    viewer_client.set_draw_range("fatseg", 0.5)
    settle(viewer_client)
    assert (
        viewer_page.evaluate(
            "(id) => window.threejsViewer._objects.get(id).geometry.instanceCount",
            "fatseg",
        )
        == 2
    )

    # Per-vertex color updates address all 8 points (not maxInstanceCount + 1).
    rgb = np.tile(np.array([[0, 0, 1]], dtype=np.float32), (8, 1))
    viewer_client.update_polyline_colors("fatseg", rgb)
    read_blue = """(id) => {
        const obj = window.threejsViewer._objects.get(id);
        const start = obj.geometry.attributes.instanceColorStart;
        return start ? start.array[2] : null;
    }"""
    deadline = time.time() + 2
    blue = None
    while time.time() < deadline:
        blue = viewer_page.evaluate(read_blue, "fatseg")
        if blue is not None and blue > 0.99:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"fat segments color update did not land; last={blue}")


# === Parsed-model cache (issue #221) ===


def _cache_blob(viewer_client, key, payload):
    """Serve `payload` at a fixed sidecar key, like a content-addressed
    emitter would, and return its URL."""
    viewer_client._blob_store[key] = payload
    return f"http://{viewer_client.host}:{viewer_client._http_port}{key}"


def _count_fetches(viewer_page):
    viewer_page.evaluate(
        """() => {
            window.__fetchLog = [];
            if (!window.__origFetch) window.__origFetch = window.fetch;
            window.fetch = (url, ...rest) => {
                window.__fetchLog.push(String(url));
                return window.__origFetch(url, ...rest);
            };
        }"""
    )


def _fetches_of(viewer_page, url):
    return viewer_page.evaluate(
        "(url) => window.__fetchLog.filter(u => u === url).length", url
    )


def _add_cached_glb(viewer_page, obj_id, url):
    viewer_page.evaluate(
        """([id, url]) => window.threejsViewer.handleMessage(
            { type: 'add_model_binary', id, format: 'glb', blob_url: url })""",
        [obj_id, url],
    )


@pytest.mark.browser
def test_model_cache_reuses_parse_per_url(viewer_client, viewer_page):
    """A blob URL parsed once is not fetched or decoded again: the second add
    clones the cached template. Clones share vertex data but own their
    geometry wrapper (draw range) and materials (colour), and deleting one
    leaves the other's shared buffers alone."""
    url = _cache_blob(viewer_client, "/cache_two_tri", _two_triangle_glb())
    _count_fetches(viewer_page)
    _add_cached_glb(viewer_page, "ca", url)
    settle(viewer_client)
    _add_cached_glb(viewer_page, "cb", url)
    settle(viewer_client)
    assert _fetches_of(viewer_page, url) == 1

    state = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const mesh = (id) => v._objects.get(id).userData.drawRangeMeshes[0];
            const a = mesh('ca'), b = mesh('cb');
            window.__disposed = [];
            b.geometry.addEventListener('dispose', () => window.__disposed.push('b'));
            return {
                both: v._objects.has('ca') && v._objects.has('cb'),
                sameGeom: a.geometry === b.geometry,
                sameVerts: a.geometry.attributes.position === b.geometry.attributes.position,
                sameMat: a.material === b.material,
                stats: v.getModelCacheStats(),
            };
        }"""
    )
    assert state["both"]
    assert state["sameVerts"] and not state["sameGeom"] and not state["sameMat"]
    assert state["stats"]["entries"] == 1
    assert state["stats"]["hits"] >= 1

    viewer_client.set_draw_range("ca", 0.5)
    viewer_client.set_color("ca", 0xFF0000)
    settle(viewer_client)
    per_object = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const mesh = (id) => v._objects.get(id).userData.drawRangeMeshes[0];
            return {
                aCount: mesh('ca').geometry.drawRange.count,
                bCount: mesh('cb').geometry.drawRange.count,
                aColor: mesh('ca').material.color.getHex(),
                bColor: mesh('cb').material.color.getHex(),
            };
        }"""
    )
    assert per_object["aCount"] == 3
    assert per_object["bCount"] != 3
    assert per_object["aColor"] == 0xFF0000
    assert per_object["bColor"] != 0xFF0000

    viewer_client.delete("ca")
    settle(viewer_client)
    frames(viewer_page)
    after = viewer_page.evaluate(
        """() => ({
            disposed: window.__disposed.slice(),
            bLive: window.threejsViewer._objects.has('cb'),
        })"""
    )
    assert after == {"disposed": [], "bLive": True}

    # The last clone going away frees the shared GPU buffers.
    viewer_client.delete("cb")
    settle(viewer_client)
    assert viewer_page.evaluate("() => window.__disposed") == ["b"]

    # The CPU copy stays cached: a re-add is still a hit.
    _add_cached_glb(viewer_page, "cc", url)
    settle(viewer_client)
    frames(viewer_page)
    assert _fetches_of(viewer_page, url) == 1
    assert viewer_page.evaluate("() => window.threejsViewer._objects.has('cc')")


@pytest.mark.browser
def test_model_cache_dedupes_concurrent_adds(viewer_client, viewer_page):
    """Adds of one URL that arrive before its first parse lands share that
    fetch and parse."""
    url = _cache_blob(viewer_client, "/cache_concurrent", _two_triangle_glb())
    _count_fetches(viewer_page)
    for obj_id in ("k1", "k2", "k3"):
        _add_cached_glb(viewer_page, obj_id, url)
    settle(viewer_client)
    assert _fetches_of(viewer_page, url) == 1
    assert viewer_page.evaluate(
        "() => ['k1', 'k2', 'k3'].every(id => window.threejsViewer._objects.has(id))"
    )


@pytest.mark.browser
def test_model_cache_eviction_and_clear(viewer_client, viewer_page):
    """The cache is an LRU bounded by entry count; an evicted URL is fetched
    again, as is every URL after clearModelCache()."""
    glb = _two_triangle_glb()
    urls = [_cache_blob(viewer_client, f"/cache_evict_{i}", glb) for i in range(3)]
    viewer_page.evaluate("() => { window.threejsViewer._modelCache.maxEntries = 2; }")
    _count_fetches(viewer_page)
    for i, url in enumerate(urls):
        _add_cached_glb(viewer_page, f"e{i}", url)
        settle(viewer_client)
    stats = "() => window.threejsViewer.getModelCacheStats().entries"
    assert viewer_page.evaluate(stats) == 2

    # Oldest evicted: fetched again. Newest still cached.
    _add_cached_glb(viewer_page, "e0b", urls[0])
    _add_cached_glb(viewer_page, "e2b", urls[2])
    settle(viewer_client)
    assert _fetches_of(viewer_page, urls[0]) == 2
    assert _fetches_of(viewer_page, urls[2]) == 1
    # Evicting an entry whose clones are still live leaves them rendering.
    assert viewer_page.evaluate(
        "() => ['e0', 'e1', 'e2', 'e0b', 'e2b'].every(id => window.threejsViewer._objects.has(id))"
    )

    viewer_page.evaluate("() => window.threejsViewer.clearModelCache()")
    assert viewer_page.evaluate(stats) == 0
    _add_cached_glb(viewer_page, "e2c", urls[2])
    settle(viewer_client)
    assert _fetches_of(viewer_page, urls[2]) == 2


@pytest.mark.browser
def test_model_cache_clip_mixers_per_clone(viewer_client, viewer_page):
    """Two clones of an animated GLB each get their own mixer over the shared
    clips, so driving one leaves the other in its bind pose."""
    url = _cache_blob(viewer_client, "/cache_anim", _scale_animated_glb())
    _add_cached_glb(viewer_page, "m1", url)
    settle(viewer_client)
    _add_cached_glb(viewer_page, "m2", url)
    settle(viewer_client)
    hits = "() => window.threejsViewer.getModelCacheStats().hits"
    assert viewer_page.evaluate(hits) >= 1
    viewer_client.set_clip_progress("m1", 1.0)
    settle(viewer_client)
    _wait_for_scale(viewer_page, 0.857, obj_id="m1")
    assert abs(_node_scale(viewer_page, "m2") - 1.0) < 1e-6


@pytest.mark.browser
def test_model_cache_skipped_for_python_sidecar(viewer_client, viewer_page):
    """Python's add_model_binary uses a fresh blob URL per push and sends
    cache: false, so nothing it loads is retained by the cache."""
    viewer_client.add_model_binary("py1", _two_triangle_glb(), format="glb")
    settle(viewer_client)
    state = viewer_page.evaluate(
        """() => ({
            has: window.threejsViewer._objects.has('py1'),
            entries: window.threejsViewer.getModelCacheStats().entries,
        })"""
    )
    assert state == {"has": True, "entries": 0}


# ========== Axis Control (rotary / linear range widgets) ==========

_AXIS_CONTROL_HANDLE_PX = """(id) => {
  const v = window.threejsViewer;
  const c = v._axisControls.controls.get(id);
  if (!c) return null;
  const p = c.marker.getWorldPosition(new v._camera.position.constructor());
  p.project(v._camera);
  const w = v._renderer.domElement.clientWidth, h = v._renderer.domElement.clientHeight;
  return { x: (p.x * 0.5 + 0.5) * w, y: (-p.y * 0.5 + 0.5) * h };
}"""


def _axis_control_state(viewer_page, id):
    # The group is anchored to its target in the render loop, not on add.
    frames(viewer_page)
    return viewer_page.evaluate(
        "(id) => { const c = window.threejsViewer._axisControls.controls.get(id);"
        " if (!c) return null;"
        " return { value: c.value, min: c.min, max: c.max, kind: c.kind,"
        " markerPos: c.marker.position.toArray(), groupPos: c.group.position.toArray() }; }",
        id,
    )


def _hover_axis_control(viewer_page, id):
    """Move the pointer onto a control's handle until the viewer reports it hovered."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page)
    hovered = f"() => window.threejsViewer._axisControls.controls.get('{id}')._hovered === true"
    # Re-aim on a miss: a slow runner can render a frame that moves the handle
    # between projecting it and the pointer event arriving.
    for attempt in range(5):
        p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, id)
        viewer_page.mouse.move(p["x"] + attempt % 2, p["y"])
        try:
            _wait_for(viewer_page, hovered, timeout=1000)
            return
        except PlaywrightTimeoutError:
            frames(viewer_page)
    _wait_for(viewer_page, hovered)


def _drag_axis_control(viewer_page, id, dx, dy, steps=10):
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, id)
    assert p is not None, f"axis control {id!r} handle not found"
    cx, cy = p["x"], p["y"]
    viewer_page.mouse.move(cx, cy)
    viewer_page.mouse.down()
    for i in range(1, steps + 1):
        viewer_page.mouse.move(cx + i * dx, cy + i * dy)
    viewer_page.mouse.up()


@pytest.mark.browser
def test_axis_control_linear_basic_geometry(viewer_client, viewer_page):
    """add_axis_control('linear') places the handle at `value` along the
    target's local axis and the line spans [min, max]."""
    viewer_client.add_box("mount", position=[1, 2, 3])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")

    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="z",
        kind="linear",
        value=0.4,
        min=0.0,
        max=1.2,
        color=0x4488FF,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    state = _axis_control_state(viewer_page, "elz")
    assert state["markerPos"] == pytest.approx([0.4, 0, 0], abs=1e-6)
    assert state["groupPos"] == pytest.approx([1, 2, 3], abs=1e-6)

    line_ends = viewer_page.evaluate(
        "(id) => { const c = window.threejsViewer._axisControls.controls.get(id);"
        # Line2/LineGeometry packs points into overlapping (start,end) pairs
        # in one shared interleaved buffer, not a plain position attribute —
        # the buffer's own first/last 3 floats are still the first/last point.
        " const a = c.line.geometry.attributes.instanceStart.data.array;"
        " return [a[0], a[a.length - 3]]; }",
        "elz",
    )
    assert line_ends == pytest.approx([0.0, 1.2], abs=1e-6)


@pytest.mark.browser
def test_axis_control_rotary_basic_geometry(viewer_client, viewer_page):
    """add_axis_control('rotary') places the handle on a circle of the given
    radius, in the plane perpendicular to the axis."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")

    viewer_client.add_axis_control(
        "j1",
        target_id="mount",
        axis="x",
        kind="rotary",
        value=0.0,
        min=-1.0,
        max=1.0,
        radius=2.0,
        color=0xFF4466,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('j1')"
    )
    state = _axis_control_state(viewer_page, "j1")
    assert state["markerPos"] == pytest.approx(
        [0, 2.0, 0], abs=1e-6
    )  # cos(0)=1, sin(0)=0

    viewer_client.update_axis_control("j1", value=math.pi / 2)
    _wait_for(
        viewer_page,
        "() => Math.abs(window.threejsViewer._axisControls.controls.get('j1')"
        ".marker.position.z - 2.0) < 1e-4",
    )
    state = _axis_control_state(viewer_page, "j1")
    assert state["markerPos"] == pytest.approx([0, 0, 2.0], abs=1e-4)


@pytest.mark.browser
def test_axis_control_rotary_unlimited_full_circle(viewer_client, viewer_page):
    """rotary_unlimited draws a full 0..2pi circle regardless of min/max."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "spindle",
        target_id="mount",
        axis="y",
        kind="rotary_unlimited",
        value=0.0,
        radius=1.5,
        color=0x88FF44,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('spindle')"
    )
    # Points = (pair-buffer length / 6) + 1 — see the comment on `line_ends`
    # above re: LineGeometry's overlapping-pairs packing.
    point_count = viewer_page.evaluate(
        "() => { const a = window.threejsViewer._axisControls.controls.get('spindle')"
        ".line.geometry.attributes.instanceStart.data.array; return a.length / 6 + 1; }"
    )
    assert point_count == 65  # AXIS_CONTROL_ARC_SEGMENTS + 1


@pytest.mark.browser
def test_axis_control_linear_unlimited_window_follows_value(viewer_client, viewer_page):
    """linear_unlimited's line always spans [value-window, value+window]."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear_unlimited",
        value=5.0,
        window=1.0,
        color=0xFFFFFF,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('rail')"
    )

    def line_ends():
        return viewer_page.evaluate(
            "() => { const a = window.threejsViewer._axisControls.controls.get('rail')"
            ".line.geometry.attributes.instanceStart.data.array;"
            " return [a[0], a[a.length - 3]]; }"
        )

    assert line_ends() == pytest.approx([4.0, 6.0], abs=1e-6)
    viewer_client.update_axis_control("rail", value=10.0)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('rail').value === 10",
    )
    assert line_ends() == pytest.approx([9.0, 11.0], abs=1e-6)


@pytest.mark.browser
def test_axis_control_follows_moving_target(viewer_client, viewer_page):
    """The control is re-anchored at its target's live pivot every frame — a
    moved target carries its control with it with no separate message."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="z",
        kind="linear",
        value=0.0,
        min=0,
        max=1,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    viewer_page.evaluate(
        "() => { window.threejsViewer._objects.get('mount').position.set(3, 4, 5); }"
    )
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._axisControls.controls.get('elz').group;"
        " return Math.abs(g.position.x - 3) < 1e-4 && Math.abs(g.position.y - 4) < 1e-4; }",
    )


@pytest.mark.browser
def test_axis_control_linear_drag_reports_value(viewer_client, viewer_page):
    """Dragging a linear control's handle updates its value locally and
    reports {id, value, phase} through on_axis_control_change."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-2.0,
        max=2.0,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    changes = []
    viewer_client.on_axis_control_change(lambda m: changes.append(m))

    _drag_axis_control(viewer_page, "elz", 40, 0)

    # The final report crosses the WS after mouse.up returns.
    assert _wait_until(lambda: changes and changes[-1]["phase"] == "end"), changes
    assert changes[-1]["id"] == "elz"
    new_value = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('elz').value"
    )
    assert new_value > 0.15, (
        f"dragging +X did not increase the linear value ({new_value})"
    )
    assert changes[-1]["value"] == pytest.approx(new_value, abs=1e-3)


@pytest.mark.browser
def test_axis_control_rotary_drag_reports_value(viewer_client, viewer_page):
    """Dragging a rotary control's handle rotates it around its axis."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "j1",
        target_id="mount",
        axis="x",
        kind="rotary_unlimited",
        value=0.0,
        radius=1.5,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('j1')"
    )

    changes = []
    viewer_client.on_axis_control_change(lambda m: changes.append(m))

    _drag_axis_control(viewer_page, "j1", 30, 0, steps=15)

    # The final report crosses the WS after mouse.up returns.
    assert _wait_until(lambda: changes and changes[-1]["phase"] == "end"), changes
    new_value = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('j1').value"
    )
    assert abs(new_value) > 0.05, (
        f"dragging did not change the rotary value ({new_value})"
    )


@pytest.mark.browser
def test_axis_control_hover_highlights_handle(viewer_client, viewer_page):
    """Hovering (not dragging) a control's handle brightens its material; the
    resting colour is restored once the pointer moves away."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-1,
        max=1,
        color=0x4488FF,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )
    _hover_axis_control(viewer_page, "elz")
    # A fixed corner, not an offset from the handle: an offset risks landing
    # outside the default viewport, where a synthetic mouse move may not
    # deliver a real 'pointermove' at all.
    viewer_page.mouse.move(20, 20)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('elz')._hovered === false",
    )


@pytest.mark.browser
def test_axis_control_custom_hover_color(viewer_client, viewer_page):
    """`hover_color` overrides the auto-derived hover tint, and both the
    guide line and the handle segment are recoloured together."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-1,
        max=1,
        color=0x4488FF,
        hover_color=0xFF0000,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    def colors():
        return viewer_page.evaluate(
            "() => { const c = window.threejsViewer._axisControls.controls.get('elz');"
            " return { line: c.lineMaterial.color.getHex(),"
            " handle: c.handleLineMaterial.color.getHex() }; }"
        )

    base = colors()
    assert base == {"line": 0x4488FF, "handle": 0x4488FF}

    _hover_axis_control(viewer_page, "elz")
    assert colors() == {"line": 0xFF0000, "handle": 0xFF0000}

    viewer_page.mouse.move(20, 20)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('elz')._hovered === false",
    )
    assert colors() == base


@pytest.mark.browser
def test_axis_control_update_color(viewer_client, viewer_page):
    """update_axis_control(color=...) re-tints the control; passing `color`
    alone (no `hover_color`) re-derives the hover tint from the new color
    rather than leaving the old explicit one in place."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-1,
        max=1,
        color=0x4488FF,
        hover_color=0xFF0000,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    viewer_client.update_axis_control("elz", color=0x00FF00)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('elz')"
        ".lineMaterial.color.getHex() === 0x00ff00",
    )
    handle_hex = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('elz')"
        ".handleLineMaterial.color.getHex()"
    )
    assert handle_hex == 0x00FF00
    hover_hex = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('elz')._hoverColor.getHex()"
    )
    assert hover_hex != 0xFF0000, (
        "hover tint should be re-derived from the new color, not left at the old explicit value"
    )


@pytest.mark.browser
def test_axis_control_bbox_radius(viewer_client, viewer_page):
    """Omitting `radius` and passing `bbox_source_id` derives the rotary
    radius from half the source's world-AABB diagonal, projected onto the
    plane perpendicular to the axis (dropping the along-axis extent)."""
    viewer_client.add_box("arm", width=2.0, height=4.0, depth=6.0, position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('arm')")

    viewer_client.add_axis_control(
        "j1",
        target_id="arm",
        axis="x",
        kind="rotary_unlimited",
        value=0.0,
        bbox_source_id="arm",
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('j1')"
    )
    radius = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('j1').radius"
    )
    # Box world size ~ [2,4,6]; dropping the along-X extent (2) leaves a
    # diagonal of sqrt(4^2+6^2) = sqrt(52); radius is half of that.
    expected = math.sqrt(4.0**2 + 6.0**2) / 2
    assert radius == pytest.approx(expected, rel=0.05)


@pytest.mark.browser
def test_remove_axis_control(viewer_client, viewer_page):
    """remove_axis_control drops the control from the scene."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    _wait_for(viewer_page, "() => window.threejsViewer._objects.has('mount')")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="z",
        kind="linear",
        value=0.0,
        min=0,
        max=1,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    viewer_client.remove_axis_control("elz")
    _wait_for(
        viewer_page, "() => !window.threejsViewer._axisControls.controls.has('elz')"
    )


@pytest.mark.browser
def test_axis_control_drives_mounted_child_transform(viewer_client, viewer_page):
    """Mirrors examples/36_axis_control.py's mount+child pattern:
    a control anchored on a static mount group (never moved), with
    batch_update writing the reported value onto a child box's local
    position on the control's axis, and no drift across repeated drags."""
    viewer_client.add_group("mount", position=[0, 0, 0])
    viewer_client.add_box("child", parent="mount")
    viewer_client.add_axis_control(
        "elz",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-2.0,
        max=2.0,
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('elz')"
    )

    def on_change(m):
        viewer_client.batch_update({"child": {"position": [m["value"], 0, 0]}})

    viewer_client.on_axis_control_change(on_change)

    def child_x():
        return viewer_page.evaluate(
            "() => window.threejsViewer._objects.get('child').position.x"
        )

    def control_value():
        return viewer_page.evaluate(
            "() => window.threejsViewer._axisControls.controls.get('elz').value"
        )

    # Short drags so neither lands on the max=2.0 clamp.
    _drag_axis_control(viewer_page, "elz", 4, 0)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('elz').value !== 0",
    )
    v1 = control_value()
    assert 0.1 < v1 < 1.5, f"drag moved value to {v1}"
    _wait_for(
        viewer_page,
        f"() => Math.abs(window.threejsViewer._objects.get('child').position.x - {v1}) < 1e-3",
    )
    assert child_x() == pytest.approx(v1, abs=1e-3)

    # No drift: since the mount never moved, a second drag lands the
    # control's value exactly on the child's local position again (not
    # doubled, which is what would happen if the control were attached
    # directly to the moving child instead of the static mount).
    _drag_axis_control(viewer_page, "elz", 2, 0)
    # Wait for the child too: a throttled mid-drag report already satisfies
    # `value > v1`, while the final value still has to round-trip via Python.
    _wait_for(
        viewer_page,
        f"""() => {{
            const v = window.threejsViewer;
            const value = v._axisControls.controls.get('elz').value;
            return value > {v1}
                && Math.abs(v._objects.get('child').position.x - value) < 1e-3;
        }}""",
    )
    v2 = control_value()
    assert child_x() == pytest.approx(v2, abs=1e-3)


@pytest.mark.browser
def test_axis_control_hidden_until_target_exists(viewer_client, viewer_page):
    """A control whose target is not in the scene yet is hidden (not drawn at
    the origin), and a bbox-derived radius resolves once its source arrives."""
    viewer_client.add_axis_control(
        "late",
        target_id="mount",
        axis="z",
        kind="rotary_unlimited",
        value=0.0,
        bbox_source_id="mount",
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('late')"
    )
    frames(viewer_page)
    hidden = viewer_page.evaluate(
        "() => window.threejsViewer._axisControls.controls.get('late').group.visible"
    )
    assert hidden is False
    viewer_client.add_box("mount", width=2, height=2, depth=1, position=[3, 0, 0])
    settle(viewer_client)
    frames(viewer_page)
    state = viewer_page.evaluate(
        "() => { const c = window.threejsViewer._axisControls.controls.get('late');"
        " return { visible: c.group.visible, radius: c.radius,"
        " pos: c.group.position.toArray() }; }"
    )
    assert state["visible"] is True
    assert state["radius"] == pytest.approx(2**0.5, abs=1e-6)
    assert state["pos"] == pytest.approx([3, 0, 0], abs=1e-6)


@pytest.mark.browser
def test_axis_control_outside_framing_and_clipping(viewer_client, viewer_page):
    """Axis controls live in the overlay scene: a long linear range does not
    inflate frameAll bounds."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-100.0,
        max=100.0,
    )
    settle(viewer_client)
    frames(viewer_page)
    r = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const c = v._axisControls.controls.get('rail');
            const b = v._collectFrameableBounds();
            return { overlay: c.group.parent === v._gizmoScene, sizeX: b.max.x - b.min.x };
        }"""
    )
    assert r["overlay"] is True
    assert r["sizeX"] < 2, r


@pytest.mark.browser
def test_axis_control_remove_mid_drag_restores_orbit(viewer_client, viewer_page):
    """Removing (or clearing) a control while it is being dragged gives the
    camera controls back instead of leaving orbit disabled."""
    viewer_client.add_group("mount", position=[0, 0, 0])
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-2.0,
        max=2.0,
    )
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page)
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, "rail")
    viewer_page.mouse.move(p["x"], p["y"])
    viewer_page.mouse.down()
    viewer_page.mouse.move(p["x"] + 10, p["y"])
    assert viewer_page.evaluate("() => window.threejsViewer._controls.enabled") is False
    viewer_client.remove_axis_control("rail")
    _wait_for(
        viewer_page, "() => !window.threejsViewer._axisControls.controls.has('rail')"
    )
    assert viewer_page.evaluate("() => window.threejsViewer._controls.enabled") is True
    viewer_page.mouse.up()


@pytest.mark.browser
def test_axis_control_press_is_not_an_object_click(viewer_client, viewer_page):
    """A click on an axis-control handle belongs to the widget: no
    object_clicked report for whatever is behind it, and no pivot jump."""
    viewer_client.add_box("mount", position=[0, 0, 0])
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-2.0,
        max=2.0,
    )
    settle(viewer_client)
    viewer_page.evaluate(
        "() => { window.__clicks = [];"
        " window.threejsViewer.onObjectClick(m => window.__clicks.push(m.id)); }"
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page)
    target_before = viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.toArray()"
    )
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, "rail")
    viewer_page.mouse.move(p["x"], p["y"])
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    frames(viewer_page)
    assert viewer_page.evaluate("() => window.__clicks") == []
    target_after = viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.toArray()"
    )
    assert target_after == pytest.approx(target_before, abs=1e-9)


@pytest.mark.browser
def test_axis_control_rotary_guide_caps_at_one_turn(viewer_client, viewer_page):
    """A rotary range of several turns draws a single circle (the arc steps by
    2*pi/64), while the value keeps the whole range."""
    viewer_client.add_group("m")
    viewer_client.add_axis_control(
        "j",
        target_id="m",
        axis="z",
        kind="rotary",
        value=7.0,
        min=0.0,
        max=math.radians(18000),
        radius=1.0,
    )
    settle(viewer_client)
    r = viewer_page.evaluate(
        """() => {
            const c = window.threejsViewer._axisControls.controls.get('j');
            const a = c.line.geometry.attributes.instanceStart;
            const ang = i => Math.atan2(a.getZ(i), a.getY(i));
            let step = ang(1) - ang(0);
            if (step < 0) step += 2 * Math.PI;
            return { step, value: c.value };
        }"""
    )
    assert r["step"] == pytest.approx(2 * math.pi / 64, abs=1e-6)
    assert r["value"] == pytest.approx(7.0)


# Top-down camera at a given distance (perspective) or zoom (ortho), aimed at the origin.
_AXIS_CONTROL_CAMERA = """([dist, zoom]) => {
  const v = window.threejsViewer;
  const cam = v._camera;
  cam.position.set(0, 0, dist); cam.up.set(0, 1, 0);
  v._controls.target.set(0, 0, 0); cam.lookAt(0, 0, 0);
  if (cam.isOrthographicCamera) cam.zoom = zoom;
  cam.updateProjectionMatrix();
  v._controls.update(); cam.updateMatrixWorld(true);
}"""

# Largest screen offset, perpendicular to an x-axis handle at its value, that
# the handle pick still accepts; plus the handle's projected length in px.
_AXIS_CONTROL_PICK_REACH = """([id, pointerType]) => {
  const v = window.threejsViewer;
  const m = v._axisControls;
  const c = m.controls.get(id);
  const rect = v._renderer.domElement.getBoundingClientRect();
  const px = (x) => {
    const p = c.group.localToWorld(new v._camera.position.constructor(x, 0, 0)).project(v._camera);
    return { x: rect.left + (p.x * 0.5 + 0.5) * rect.width, y: rect.top + (-p.y * 0.5 + 0.5) * rect.height };
  };
  const mid = px(c.value);
  let reach = -1;
  for (let d = 0; d <= 80; d += 0.25) {
    if (m._pickHandle(mid.x, mid.y + d, pointerType) === c) reach = d; else break;
  }
  const a = px(c.value - 0.05), b = px(c.value + 0.05);
  return { reach, lengthPx: Math.hypot(b.x - a.x, b.y - a.y) };
}"""


@pytest.mark.browser
def test_axis_control_press_off_handle_does_not_drag(viewer_client, viewer_page):
    """Issue #284: close in, a press 40 px beside the handle used to land in
    the 0.1 m pick sphere. The pixel test only accepts presses near the drawn
    handle, and a press on it still drags and reports."""
    viewer_client.add_group("mount")
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear",
        value=0.0,
        min=-1.0,
        max=1.0,
    )
    settle(viewer_client)
    viewer_page.evaluate(
        "() => { window.__acChanges = [];"
        " window.threejsViewer.onAxisControlChange(m => window.__acChanges.push(m)); }"
    )
    viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [1.5, 1])
    frames(viewer_page)
    viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [1.5, 1])
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, "rail")

    viewer_page.mouse.move(p["x"], p["y"] + 40)
    viewer_page.mouse.down()
    active = viewer_page.evaluate("() => window.threejsViewer._axisControls._active")
    viewer_page.mouse.move(p["x"] + 30, p["y"] + 40)
    viewer_page.mouse.up()
    frames(viewer_page)
    assert active is None
    assert viewer_page.evaluate("() => window.__acChanges") == []

    viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [1.5, 1])
    frames(viewer_page)
    viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [1.5, 1])
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, "rail")
    viewer_page.mouse.move(p["x"], p["y"] + 3)
    viewer_page.mouse.down()
    for i in range(1, 11):
        viewer_page.mouse.move(p["x"] + i * 10, p["y"] + 3)
    viewer_page.mouse.up()
    _wait_for(
        viewer_page,
        "() => window.__acChanges.length && window.__acChanges.at(-1).phase === 'end'",
    )
    end = viewer_page.evaluate("() => window.__acChanges.at(-1)")
    assert end["id"] == "rail"
    assert end["value"] > 0.05, end


@pytest.mark.browser
@pytest.mark.parametrize("ortho", [False, True])
def test_axis_control_pick_radius_is_screen_constant(viewer_client, viewer_page, ortho):
    """The pick radius is the same number of pixels at two camera distances
    (perspective) or zooms (ortho), while the handle itself grows on screen.
    pick_radius_px overrides it and a touch press gets a wider default."""
    viewer_client.add_group("mount")
    viewer_client.add_axis_control(
        "rail",
        target_id="mount",
        axis="x",
        kind="linear_unlimited",
        value=0.0,
    )
    settle(viewer_client)
    if ortho:
        viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")
        _wait_for(
            viewer_page, "() => window.threejsViewer._camera.isOrthographicCamera"
        )
    settings = [[16, 1], [4, 4]]
    results = []
    for dist, zoom in settings:
        viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [dist, zoom])
        frames(viewer_page)
        viewer_page.evaluate(_AXIS_CONTROL_CAMERA, [dist, zoom])
        results.append(
            viewer_page.evaluate(_AXIS_CONTROL_PICK_REACH, ["rail", "mouse"])
        )
    # Default: half the 12 px handle width plus a 5 px margin.
    for r in results:
        assert r["reach"] == pytest.approx(11, abs=0.3), results
    assert results[1]["lengthPx"] > 3 * results[0]["lengthPx"], results

    touch = viewer_page.evaluate(_AXIS_CONTROL_PICK_REACH, ["rail", "touch"])
    assert touch["reach"] == pytest.approx(20, abs=0.3), touch

    viewer_client.update_axis_control("rail", pick_radius_px=25)
    _wait_for(
        viewer_page,
        "() => window.threejsViewer._axisControls.controls.get('rail').pickRadiusPx === 25",
    )
    viewer_page.evaluate(_AXIS_CONTROL_CAMERA, settings[1])
    custom = viewer_page.evaluate(_AXIS_CONTROL_PICK_REACH, ["rail", "mouse"])
    assert custom["reach"] == pytest.approx(25, abs=0.3), custom


@pytest.mark.browser
def test_move_gizmo_wins_over_axis_control_on_small_box(viewer_client, viewer_page):
    """Issue #284: on a box smaller than the handles, linear axis controls sit
    on top of the move gizmo's centre. A press on the gizmo centre drags the
    gizmo, the axis controls neither claim it nor report hover."""
    moves = []
    viewer_client.on_object_move(moves.append)
    viewer_client.add_box("box", width=0.05, height=0.05, depth=0.05)
    for axis in ("x", "y"):
        viewer_client.add_axis_control(
            f"face_{axis}",
            target_id="box",
            axis=axis,
            kind="linear_unlimited",
            value=0.0,
        )
    viewer_client.enable_move_gizmo("box")
    settle(viewer_client)
    _wait_for(
        viewer_page,
        "() => { const g = window.threejsViewer._transformGizmo;"
        " return g.objectId === 'box' && g.helper.visible; }",
    )
    viewer_page.evaluate(
        "() => { window.__acChanges = [];"
        " window.threejsViewer.onAxisControlChange(m => window.__acChanges.push(m)); }"
    )
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    frames(viewer_page)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    cx, cy = proj["x"], proj["y"]
    # The axis-control handles really do cover the gizmo centre.
    assert viewer_page.evaluate(
        "([x, y]) => window.threejsViewer._axisControls._pickHandle(x, y, 'mouse') !== null",
        [cx, cy],
    )
    viewer_page.mouse.move(cx, cy)
    frames(viewer_page)
    hover = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return { busy: v._axisControls.busy(), axis: v._transformGizmo.control.axis }; }"
    )
    assert hover["axis"] is not None, hover
    assert hover["busy"] is False, hover

    viewer_page.mouse.down()
    active = viewer_page.evaluate("() => window.threejsViewer._axisControls._active")
    for i in range(1, 13):
        viewer_page.mouse.move(cx + i * 12, cy)
    viewer_page.mouse.up()
    assert active is None
    assert _wait_until(lambda: bool(moves) and moves[-1]["phase"] == "end"), moves
    assert moves[-1]["id"] == "box"
    x = viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('box').position.x"
    )
    assert x > 0.1, x
    assert viewer_page.evaluate("() => window.__acChanges") == []


@pytest.mark.browser
def test_grid_center_lines_only_with_center_color(viewer_client, viewer_page):
    viewer_client.add_grid("plain")
    viewer_client.add_grid("axes", center_color=0xAA4444)
    settle(viewer_client)
    flags = viewer_page.evaluate(
        "() => ['plain', 'axes'].map(id => window.threejsViewer._objects.get(id)"
        ".material.uniforms.uCenterLines.value)"
    )
    assert flags == [0.0, 1.0]


@pytest.mark.browser
def test_enable_move_gizmo_scale_keeps_gizmo_state(viewer_client, viewer_page):
    """A new scale on the interactive gizmo is a live multiplier: same gizmo,
    same attached object and axis masks."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_client.enable_move_gizmo("box")
    viewer_client.set_gizmo_axes(x=False, y=False)
    _wait_for(
        viewer_page,
        "() => { const c = window.threejsViewer._transformGizmo.control;"
        " return c.object && !c.showX && !c.showY && c.showZ; }",
    )
    viewer_page.evaluate(
        "() => { window.__g = window.threejsViewer._transformGizmo._primary; }"
    )
    viewer_client.enable_move_gizmo("box", scale=2.0)
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo._primary.scale === 2"
    )
    r = viewer_page.evaluate(
        """() => {
            const t = window.threejsViewer._transformGizmo;
            const c = t.control;
            return { same: t._primary === window.__g, id: t.objectId,
                     axes: [c.showX, c.showY, c.showZ] };
        }"""
    )
    assert r == {"same": True, "id": "box", "axes": [False, False, True]}


@pytest.mark.browser
def test_gizmo_windows_modifier_keys(viewer_client, viewer_page):
    """On Windows Shift is the rotate override and Ctrl the snap key
    (window.__gizmoWindowsKeys forces the platform)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_client.enable_move_gizmo("box")
    _wait_for(
        viewer_page, "() => window.threejsViewer._transformGizmo.objectId === 'box'"
    )
    viewer_page.evaluate("() => { window.__gizmoWindowsKeys = true; }")
    assert viewer_page.evaluate("() => window.threejsViewer.gizmoModifierKeys()") == {
        "rotate": "Shift",
        "snap": "Control",
    }
    key = """([key, down, mods]) => {
        window.threejsViewer.container.dispatchEvent(new KeyboardEvent(
            down ? 'keydown' : 'keyup', { key, bubbles: true, ...mods }));
        const g = window.threejsViewer._transformGizmo;
        return { mode: g.control.getMode(), snap: g.control.translationSnap };
    }"""
    r = viewer_page.evaluate(key, ["Shift", True, {"shiftKey": True}])
    assert r["mode"] == "rotate" and r["snap"] is None
    r = viewer_page.evaluate(key, ["Shift", False, {}])
    assert r["mode"] == "translate"
    r = viewer_page.evaluate(key, ["Control", True, {"ctrlKey": True}])
    assert r["mode"] == "translate" and r["snap"] == 1.0
    viewer_page.evaluate(key, ["Control", False, {}])
    viewer_page.evaluate("() => { window.__gizmoWindowsKeys = false; }")
    assert viewer_page.evaluate("() => window.threejsViewer.gizmoModifierKeys()") == {
        "rotate": "Alt",
        "snap": "Shift",
    }


@pytest.mark.browser
def test_rail_panel_opens_upward_and_tabs_stay_on_top(viewer_client, viewer_page):
    """A low tab's tall panel is lifted to use the rail space above it, stays
    inside the rail, and never covers another menu's tab."""
    viewer_client.add_menu("a", [{"type": "label", "label": "A"}], label="First")
    viewer_client.add_menu("b", [{"type": "label", "label": "B"}], label="Second")
    items = [{"type": "button", "id": f"i{i}", "label": f"Item {i}"} for i in range(8)]
    viewer_client.add_menu("tall", items, label="Tall menu")
    settle(viewer_client)
    viewer_page.evaluate("() => window.threejsViewer.getMenu('tall').open()")
    frames(viewer_page)
    r = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            const m = v.getMenu('tall');
            const rail = v.el.querySelector('.tjsv-rail').getBoundingClientRect();
            const body = m.el.querySelector('.tjsv-rail-body') || m.el.lastElementChild;
            const tab = m.el.querySelector('button').getBoundingClientRect();
            const b = body.getBoundingClientRect();
            const other = v.getMenu('b').el.querySelector('button').getBoundingClientRect();
            const hit = document.elementFromPoint(other.left + other.width / 2, other.top + other.height / 2);
            return { bodyTop: b.top, bodyBottom: b.bottom, tabTop: tab.top,
                     railBottom: rail.bottom,
                     otherTabOnTop: !!hit && v.getMenu('b').el.contains(hit) };
        }"""
    )
    assert r["bodyTop"] < r["tabTop"], r
    assert r["bodyBottom"] <= r["railBottom"] + 0.5, r
    assert r["otherTabOnTop"] is True, r


@pytest.mark.browser
def test_sun_casts_shadow_and_set_sun_toggles(viewer_client, viewer_page):
    """The default sun (azimuth -80°, elevation 50°) throws a box's shadow
    toward +Y onto a floor: that floor spot reads darker than open floor.
    set_sun(enabled=False) removes it and syncs the Lighting panel."""
    viewer_client.add_box("floor", 10, 10, 0.2, color=0x777777, position=[0, 0, -0.1])
    viewer_client.add_box("tower", 1, 1, 2, color=0x3366CC, position=[0, 0, 1])
    viewer_client.add_box(
        "glass", 1, 1, 1, color=0xFFFFFF, opacity=0.3, position=[3, -3, 0.5]
    )
    viewer_client.set_camera(position=[0, 0, 14], target=[0, 0, 0], up=[0, 1, 0])
    settle(viewer_client)
    frames(viewer_page, 3)

    flags = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const m = (id) => v._objects.get(id);"
        " return [m('tower').castShadow, m('floor').receiveShadow,"
        "         m('glass').castShadow, m('glass').receiveShadow, v._sun.visible]; }"
    )
    assert flags == [True, True, False, True, True]

    def floor_luma(points):
        # Render with the shadow map as the viewer left it (never forced here,
        # so a stale map would show) and read floor pixels in one JS turn, no
        # preserveDrawingBuffer.
        return viewer_page.evaluate(
            "(pts) => { const v = window.threejsViewer;"
            " v._renderer.render(v._scene, v._camera);"
            " const gl = v._renderer.getContext();"
            " const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;"
            " const px = new Uint8Array(4);"
            " return pts.map(([x, y, z]) => {"
            "  const p = v._camera.position.clone().set(x, y, z).project(v._camera);"
            "  gl.readPixels(Math.round((p.x + 1) / 2 * w), Math.round((p.y + 1) / 2 * h),"
            "                1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);"
            "  return px[0] + px[1] + px[2]; }); }",
            points,
        )

    # Shadow spot: +Y of the tower, off its top-view footprint; open spot: -Y,
    # toward the sun.
    shadow_spot, lit_spot = [-0.2, 1.4, 0], [0, -2.5, 0]
    shadow, lit = floor_luma([shadow_spot, lit_spot])
    gap_on = lit - shadow

    # Move the tower 3 m along +X: the map must follow without any test-side
    # needsUpdate poke (the message flags the shadow map dirty).
    viewer_client.set_matrix("tower", [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 3, 0, 1, 1])
    settle(viewer_client)
    frames(viewer_page)
    old_spot, new_spot = floor_luma([shadow_spot, [2.8, 1.4, 0]])
    assert old_spot - new_spot > 40, (old_spot, new_spot)

    viewer_client.set_sun(enabled=False)
    settle(viewer_client)
    frames(viewer_page)
    shadow, lit = floor_luma([shadow_spot, lit_spot])
    gap_off = lit - shadow
    # The IBL lights the floor unevenly on its own (gap_off is not 0), so
    # compare the gaps: the shadow darkens its spot by ~50-70 summed RGB.
    assert gap_on - gap_off > 40, (gap_on, gap_off)
    assert viewer_page.evaluate(
        "() => [window.threejsViewer._sun.visible,"
        " document.querySelector('.tjsv-lighting-sun').checked]"
    ) == [False, False]


_SHADOW_RENDER_COUNTER_JS = (
    "() => { const sm = window.threejsViewer._renderer.shadowMap;"
    " if (!sm.__orig) { sm.__orig = sm.render; sm.__count = 0;"
    "   sm.render = function (lights, scene, camera) {"
    "     const before = sm.needsUpdate; sm.__orig.call(this, lights, scene, camera);"
    "     if (before && !sm.needsUpdate) sm.__count++; }; }"
    " const n = sm.__count; sm.__count = 0; return n; }"
)


@pytest.mark.browser
def test_shadow_map_refreshes_only_when_dirty(viewer_client, viewer_page):
    """A static scene renders no shadow pass: the map is refreshed once per
    change (message, animation tick), not once per frame."""
    viewer_client.add_box("floor", 10, 10, 0.2, color=0x777777, position=[0, 0, -0.1])
    viewer_client.add_box("tower", 1, 1, 2, color=0x3366CC, position=[0, 0, 1])
    settle(viewer_client)
    frames(viewer_page, 3)
    viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS)  # install + zero
    frames(viewer_page, 4)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) == 0
    # One transform message (fed directly, so no query_scene barrier message
    # adds a refresh of its own) = one refresh, then idle again.
    viewer_page.evaluate(
        "() => window.threejsViewer.handleMessage({ type: 'update_transform',"
        " id: 'tower', transform: { position: [2, 0, 1] } })"
    )
    frames(viewer_page, 2)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) == 1
    frames(viewer_page, 4)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) == 0
    # requestShadowUpdate is the escape hatch for an embedder that moved an
    # Object3D behind the viewer's back.
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v.getObject('tower').position.x = -2;"
        " v.requestShadowUpdate(); }"
    )
    frames(viewer_page, 2)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) == 1
    # A playing animation moves objects every frame, so every frame refreshes.
    viewer_client.load_animation(_spin_animation("tower", n=40, duration=2.0))
    settle(viewer_client)
    frames(viewer_page, 2)
    viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS)
    frames(viewer_page, 6)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) >= 4
    viewer_client.pause_animation()
    settle(viewer_client)
    frames(viewer_page, 2)
    viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS)
    frames(viewer_page, 4)
    assert viewer_page.evaluate(_SHADOW_RENDER_COUNTER_JS) == 0


@pytest.mark.browser
def test_shadow_caster_follows_opacity(viewer_client, viewer_page):
    """castShadow tracks the mesh's own opacity through set_opacity and
    set_color(opacity=), not only the object-set generation."""
    viewer_client.add_box("solid", 1, 1, 1, color=0x3366CC)
    viewer_client.add_box(
        "glass", 1, 1, 1, color=0xFFFFFF, opacity=0.3, position=[2, 0, 0]
    )
    settle(viewer_client)
    frames(viewer_page)
    casts = "() => ['solid', 'glass'].map(id => window.threejsViewer._objects.get(id).castShadow)"
    assert viewer_page.evaluate(casts) == [True, False]
    viewer_client.set_opacity("solid", 0.3)
    viewer_client.set_opacity("glass", 1.0)
    settle(viewer_client)
    assert viewer_page.evaluate(casts) == [False, True]
    viewer_client.set_color("solid", 0x3366CC, opacity=1.0)
    viewer_client.set_color("glass", 0xFFFFFF, opacity=0.5)
    settle(viewer_client)
    assert viewer_page.evaluate(casts) == [True, False]


@pytest.mark.browser
def test_billboard_does_not_cast_shadow(viewer_client, viewer_page):
    """A billboard re-poses per camera move; rather than refreshing the shadow
    map every frame it casts nothing, and set_opacity keeps that."""
    viewer_client.add_billboard("tag", 1, 1, color=0xFFFFFF, position=[0, 0, 2])
    viewer_client.add_box("box", 1, 1, 1, color=0x3366CC)
    settle(viewer_client)
    frames(viewer_page)
    casts = "() => ['tag', 'box'].map(id => window.threejsViewer._objects.get(id).castShadow)"
    assert viewer_page.evaluate(casts) == [False, True]
    viewer_client.set_billboard("box", mode="aim")
    settle(viewer_client)
    frames(viewer_page)
    assert viewer_page.evaluate(casts) == [False, False]
    viewer_client.set_opacity("box", 1.0)
    settle(viewer_client)
    assert viewer_page.evaluate(casts) == [False, False]
    viewer_client.set_billboard("box", enabled=False)
    settle(viewer_client)
    frames(viewer_page)
    assert viewer_page.evaluate(casts) == [False, True]


@pytest.mark.browser
def test_display_quality_low_clays_opaque_meshes_and_simplifies_lighting(
    viewer_client, viewer_page
):
    """Low: opaque lit meshes share one clay material, translucent ones keep
    theirs, the sun + IBL give way to the hemisphere/headlight rig. set_color
    while low edits the mesh's own material, and high restores it."""
    viewer_client.add_box("a", 1, 1, 1, color=0x3366CC, position=[0, 0, 0.5])
    viewer_client.add_box("b", 1, 1, 1, color=0xCC3333, position=[2, 0, 0.5])
    viewer_client.add_box(
        "glass", 1, 1, 1, color=0xFFFFFF, opacity=0.3, position=[4, 0, 0.5]
    )
    viewer_client.set_display_quality("low")
    viewer_client.add_box("late", 1, 1, 1, color=0x33CC33, position=[6, 0, 0.5])
    viewer_client.set_color("a", 0xFF8800)
    settle(viewer_client)
    frames(viewer_page)

    state = viewer_page.evaluate(
        "() => { const v = window.threejsViewer; const m = (id) => v._objects.get(id).material;"
        " const clay = v._shading._clayMat;"
        " return { quality: v.getDisplayQuality(),"
        "  shared: [m('a'), m('b'), m('late')].every(x => x === clay),"
        "  clayLambert: !!clay && clay.isMeshLambertMaterial,"
        "  clayHex: clay.color.getHex(),"
        "  glassOwn: m('glass') !== clay,"
        "  aOwnHex: v._objects.get('a').userData.originalMaterial.color.getHex(),"
        "  sun: v._sun.visible, env: v._scene.environment,"
        "  hemi: v._lowHemi.visible, head: v._headlight.visible }; }"
    )
    assert state["quality"] == "low"
    assert state["shared"] and state["clayLambert"] and state["glassOwn"]
    assert state["clayHex"] == 0xA8A6A2
    assert state["aOwnHex"] == 0xFF8800
    assert state["sun"] is False and state["env"] is None
    assert state["hemi"] is True and state["head"] is True

    viewer_client.set_display_quality("high")
    settle(viewer_client)
    frames(viewer_page)
    state = viewer_page.evaluate(
        "() => { const v = window.threejsViewer; const m = (id) => v._objects.get(id).material;"
        " return { std: ['a', 'b', 'late'].every(id => m(id).isMeshStandardMaterial"
        "            && v._objects.get(id).userData.originalMaterial === undefined),"
        "  aHex: m('a').color.getHex(), sun: v._sun.visible,"
        "  env: v._scene.environment !== null, hemi: v._lowHemi.visible }; }"
    )
    assert state == {
        "std": True,
        "aHex": 0xFF8800,
        "sun": True,
        "env": True,
        "hemi": False,
    }


def _load_long_animation(client, page):
    """A 100 s non-looping animation, playing, for render-loop clock tests."""
    client.add_box("clock_box")
    settle(client)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=100, transforms={})],
        loop=False,
    )
    client.load_animation(anim)
    _wait_for_animation_loaded(page)


_RENDER_STATE_JS = """() => {
    const v = window.threejsViewer;
    const s = v.getAnimationState();
    return {frame: v._renderer.info.render.frame, time: s.time, playing: s.playing};
}"""


@pytest.mark.browser
def test_render_loop_skips_while_container_hidden(viewer_client, viewer_page):
    """A 0x0 (display:none) container renders nothing and holds the playback
    clock; showing it again resumes rendering without a playhead jump (#237)."""
    _load_long_animation(viewer_client, viewer_page)
    frames(viewer_page, 3)
    viewer_page.evaluate(
        "() => { window.threejsViewer.container.style.display = 'none'; }"
    )
    viewer_page.wait_for_function(
        "() => window.threejsViewer._containerHidden === true", timeout=2000
    )
    frames(viewer_page)
    before = viewer_page.evaluate(_RENDER_STATE_JS)
    # Wall-clock wait on purpose: the hidden gap must exceed the 0.25 s
    # per-frame stall cap for a missing clock reset to show up as a jump.
    time.sleep(0.6)
    frames(viewer_page, 5)
    hidden = viewer_page.evaluate(_RENDER_STATE_JS)
    assert hidden["frame"] == before["frame"], "rendered while hidden"
    assert hidden["time"] == before["time"], "playback clock ran while hidden"

    # Capture the first resumed tick in the browser, before CDP round trips
    # and additional rendered frames can inflate the measured advance.
    resumed = viewer_page.evaluate(
        """() => new Promise(resolve => {
            const v = window.threejsViewer;
            const original = v._resetFrameClocks;
            const before = v.getAnimationState().time;
            let resetTime = null;
            v._resetFrameClocks = function () {
                original.call(this);
                resetTime = this._lastAnimationUpdate;
            };
            const off = v.onAnimationTime(state => {
                off();
                v._resetFrameClocks = original;
                resolve({reset: resetTime !== null,
                         jump: state.time - before,
                         elapsed: (v._lastAnimationUpdate - resetTime) / 1000});
            });
            v.container.style.display = '';
        })"""
    )
    viewer_page.wait_for_function(
        "() => window.threejsViewer._containerHidden === false", timeout=2000
    )
    frames(viewer_page, 3)
    shown = viewer_page.evaluate(_RENDER_STATE_JS)
    assert shown["frame"] > hidden["frame"], "rendering did not resume"
    assert shown["playing"] is True
    assert resumed["reset"], "showing the container did not reset its playback clock"
    assert resumed["jump"] == pytest.approx(min(resumed["elapsed"], 0.25)), resumed


@pytest.mark.browser
def test_pause_resume_render_loop(viewer_client, viewer_page):
    """pause() stops rendering and the playback clock without touching the
    play state; resume() continues without a jump; WS messages are still
    handled while paused (#237)."""
    _load_long_animation(viewer_client, viewer_page)
    frames(viewer_page, 3)
    before = viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v.pause(); v.pause();"
        " return {paused: v.isPaused(), frame: v._renderer.info.render.frame,"
        " time: v.getAnimationState().time}; }"
    )
    assert before["paused"] is True
    # Wall-clock gap longer than the 0.25 s stall cap (see the hidden test).
    time.sleep(0.6)
    viewer_client.add_sphere("added_while_paused")
    settle(viewer_client)
    paused = viewer_page.evaluate(_RENDER_STATE_JS)
    assert paused["frame"] == before["frame"], "rendered while paused"
    assert paused["time"] == before["time"], "playback clock ran while paused"
    assert paused["playing"] is True, "pause() must not flip the play state"
    assert "added_while_paused" in viewer_client.query_scene()["objects"]

    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v.resume(); v.resume(); }"
    )
    frames(viewer_page, 3)
    resumed = viewer_page.evaluate(_RENDER_STATE_JS)
    assert viewer_page.evaluate("() => window.threejsViewer.isPaused()") is False
    assert resumed["frame"] > paused["frame"]
    # Under the 0.6 s paused gap, with slack for slow frames on a loaded CI runner.
    assert 0 < resumed["time"] - paused["time"] < 0.45, (paused, resumed)

    # destroy() after pause() stays clean and resume() is then a no-op.
    assert viewer_page.evaluate(
        "() => { const Viewer = window.threejsViewer.constructor;"
        " const div = document.createElement('div');"
        " div.style.cssText = 'width:200px;height:100px';"
        " document.body.appendChild(div);"
        " const v = new Viewer(div, {...window.threejsViewer._options, autoConnect: false});"
        " v.pause(); v.destroy(); v.resume();"
        " const ok = v.isPaused() && v._animationFrameId === 0;"
        " div.remove(); return ok; }"
    )


@pytest.mark.browser
def test_max_pixel_ratio_precedence(viewer_client, browser):
    """maxPixelRatio caps devicePixelRatio: URL param > option > no cap, with
    a 0.5 floor; the EDL composer follows a runtime change (#237)."""
    context = browser.new_context(
        device_scale_factor=3, viewport={"width": 400, "height": 300}
    )
    try:
        page = context.new_page()
        viewer_path = viewer_client.viewer_path.resolve()
        page.goto(
            f"{viewer_path.as_uri()}?ws_port={viewer_client.port}&max_pixel_ratio=1.5",
            timeout=90_000,
        )
        assert viewer_client._connected_event.wait(timeout=120)
        assert page.evaluate("() => window.devicePixelRatio") == 3
        assert page.evaluate(
            "() => window.threejsViewer._renderer.getPixelRatio()"
        ) == pytest.approx(1.5)

        ratios = page.evaluate(
            """() => {
            const Viewer = window.threejsViewer.constructor;
            const make = (opts) => {
                const div = document.createElement('div');
                div.style.cssText = 'width:200px;height:100px';
                document.body.appendChild(div);
                const v = new Viewer(div, {...window.threejsViewer._options, autoConnect: false, ...opts});
                const pr = v._renderer.getPixelRatio();
                v.destroy();
                div.remove();
                return pr;
            };
            const out = {urlBeatsOption: make({maxPixelRatio: 2})};
            history.replaceState(null, '', location.pathname);
            out.option = make({maxPixelRatio: 2});
            out.floor = make({maxPixelRatio: 0.1});
            out.nanFallsThrough = make({maxPixelRatio: NaN});
            out.none = make({});
            return out;
        }"""
        )
        assert ratios == {
            "urlBeatsOption": 1.5,
            "option": 2,
            "floor": 0.5,
            "nanFallsThrough": 3,
            "none": 3,
        }

        # A runtime cap change reaches the renderer and the EDL targets.
        viewer_client.set_edl(True)
        settle(viewer_client)
        frames(page, 3)
        page.evaluate("() => { window.threejsViewer._maxPixelRatio = 1; }")
        frames(page, 3)
        sizes = page.evaluate(
            """() => {
            const v = window.threejsViewer;
            const dc = v._depthCue;
            return {pr: v._renderer.getPixelRatio(),
                    canvas: v._renderer.domElement.width,
                    css: v.container.clientWidth,
                    rt: dc._composer.renderTarget2.width,
                    line: dc._lineDepthTarget.width};
        }"""
        )
        assert sizes["pr"] == 1
        assert sizes["canvas"] == sizes["css"]
        assert sizes["rt"] == sizes["canvas"]
        assert sizes["line"] == sizes["canvas"]
    finally:
        context.close()


# === Dimension annotations ===

_DIM_STATE = """() => {
  const c = window.threejsViewer._dimensions;
  const out = {};
  for (const [id, r] of c.dims) {
    out[id] = { visible: r.group.visible, value: r.geom.value, direction: r.direction,
                a: r.geom.a.toArray(), b: r.geom.b.toArray(), n: r.geom.n.toArray() };
  }
  return out;
}"""

_DIM_PROJECT = """(p) => {
  const v = window.threejsViewer;
  const rect = v._renderer.domElement.getBoundingClientRect();
  const q = new window.tjsv.THREE.Vector3(p[0], p[1], p[2]).project(v._camera);
  return { x: rect.left + (q.x + 1) / 2 * rect.width, y: rect.top + (1 - q.y) / 2 * rect.height };
}"""


def _dim_state(viewer_page):
    frames(viewer_page)
    return viewer_page.evaluate(_DIM_STATE)


def _dim_click(viewer_page, world):
    p = viewer_page.evaluate(_DIM_PROJECT, world)
    viewer_page.mouse.move(p["x"], p["y"])
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    return p


@pytest.mark.browser
def test_dimension_geometry_and_clear_scene(viewer_client, viewer_page):
    """A single-axis dimension measures that axis only, its dimension line runs
    through draw_origin, and a scene clear leaves annotations alone."""
    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[2, 1, 0], draw_origin=[1, 2, 0], direction="x"
    )
    settle(viewer_client)
    state = _dim_state(viewer_page)["d"]
    assert state["direction"] == "X"
    assert state["value"] == pytest.approx(2.0)
    assert state["a"] == pytest.approx([0, 2, 0])
    assert state["b"] == pytest.approx([2, 2, 0])
    assert [abs(c) for c in state["n"]] == pytest.approx([0, 0, 1])

    viewer_client.add_dimension("d2", p1=[0, 0, 0], p2=[3, 4, 0], draw_origin=[1, 1, 0])
    viewer_client.clear()
    settle(viewer_client)
    state = _dim_state(viewer_page)
    assert state["d2"]["value"] == pytest.approx(5.0)
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getDimensions().length") == 2
    )

    viewer_client.remove_dimension("d")
    settle(viewer_client)
    assert list(_dim_state(viewer_page)) == ["d2"]
    viewer_client.clear_dimensions()
    settle(viewer_client)
    assert _dim_state(viewer_page) == {}


@pytest.mark.browser
def test_dimension_in_view_mode_follows_camera(viewer_client, viewer_page):
    """'in_view' draws only dimensions whose plane faces the camera."""
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_dimension("xy", p1=[0, 0, 0], p2=[2, 0, 0], draw_origin=[1, 1, 0])
    viewer_client.add_dimension("xz", p1=[0, 0, 0], p2=[2, 0, 0], draw_origin=[1, 0, 1])
    viewer_client.set_dimension_display("in_view")
    settle(viewer_client)
    state = _dim_state(viewer_page)
    assert state["xy"]["visible"] and not state["xz"]["visible"]

    viewer_client.set_dimension_display("all")
    settle(viewer_client)
    state = _dim_state(viewer_page)
    assert state["xy"]["visible"] and state["xz"]["visible"]

    viewer_client.set_dimension_display("none")
    settle(viewer_client)
    state = _dim_state(viewer_page)
    assert not state["xy"]["visible"] and not state["xz"]["visible"]


@pytest.mark.browser
def test_dimension_tool_direction_follows_cursor(viewer_client, viewer_page):
    """Click, click, move: near the diagonal the tool measures XY, far above
    the points it measures X, and the placing click reports the spec."""
    events = []
    viewer_client.on_dimension_create(events.append)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.start_dimension_tool()
    settle(viewer_client)
    _wait_for(viewer_page, "() => window.threejsViewer.isDimensionToolActive()")

    _dim_click(viewer_page, [0, 0, 0])
    _dim_click(viewer_page, [2, 1, 0])
    near = viewer_page.evaluate(_DIM_PROJECT, [1.02, 0.5, 0])
    viewer_page.mouse.move(near["x"], near["y"])
    frames(viewer_page)
    preview = _dim_state(viewer_page)["__dimension_preview__"]
    assert preview["direction"] == "XY"
    assert preview["value"] == pytest.approx(math.sqrt(5), rel=1e-6)

    above = viewer_page.evaluate(_DIM_PROJECT, [1, 2.5, 0])
    viewer_page.mouse.move(above["x"], above["y"])
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    deadline = time.time() + 5
    while not events and time.time() < deadline:
        time.sleep(0.05)
    assert events and events[0]["event"] == "created"
    assert events[0]["direction"] == "X"
    assert events[0]["value"] == pytest.approx(2.0, rel=1e-3)
    assert events[0]["draw_origin"][1] == pytest.approx(2.5, abs=0.05)
    assert not viewer_page.evaluate(
        "() => window.threejsViewer.isDimensionToolActive()"
    )
    assert _dim_state(viewer_page) == {}


@pytest.mark.browser
def test_dimension_tool_snaps_to_axis_and_escape_cancels(viewer_client, viewer_page):
    """A second point a few pixels off p1's X axis snaps onto it, locking the
    direction to X; Esc ends the tool with a cancel event."""
    events = []
    viewer_client.on_dimension_create(events.append)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate("() => window.threejsViewer.startDimensionTool()")
    _dim_click(viewer_page, [0, 0, 0])
    p2 = viewer_page.evaluate(_DIM_PROJECT, [2, 0, 0])
    viewer_page.mouse.move(p2["x"], p2["y"] - 4)
    viewer_page.mouse.down()
    viewer_page.mouse.up()
    off = viewer_page.evaluate(_DIM_PROJECT, [1, -1, 0])
    viewer_page.mouse.move(off["x"], off["y"])
    preview = _dim_state(viewer_page)["__dimension_preview__"]
    assert preview["direction"] == "X"
    assert preview["value"] == pytest.approx(2.0, abs=0.05)

    viewer_page.keyboard.press("Escape")
    assert not viewer_page.evaluate(
        "() => window.threejsViewer.isDimensionToolActive()"
    )
    assert _dim_state(viewer_page) == {}


@pytest.mark.browser
def test_dimension_tool_quick_picks_do_not_reframe(viewer_client, viewer_page):
    """Two quick picks form a dblclick; the tool swallows it, so the camera
    does not reset or frame an object."""
    viewer_client.add_box("b", position=[3, 3, 0])
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    before = viewer_page.evaluate(
        "() => window.threejsViewer._camera.position.toArray()"
    )
    viewer_page.evaluate("() => window.threejsViewer.startDimensionTool()")
    p = viewer_page.evaluate(_DIM_PROJECT, [3, 3, 0])
    viewer_page.mouse.click(p["x"], p["y"])
    viewer_page.mouse.click(p["x"] + 40, p["y"], click_count=2)
    frames(viewer_page, 10)
    after = viewer_page.evaluate(
        "() => window.threejsViewer._camera.position.toArray()"
    )
    assert after == pytest.approx(before)
    assert viewer_page.evaluate("() => window.threejsViewer.isDimensionToolActive()")


@pytest.mark.browser
def test_dimension_redraws_on_point_change_and_plane_holds_axis(
    viewer_client, viewer_page
):
    """Moving any of the three points rebuilds the dimension; an axis-locked
    dimension lies on the plane of its axis and draw origin, an XYZ one on the
    plane of the three points."""
    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[2, 1, 1], draw_origin=[1, -1, 0], direction="X"
    )
    settle(viewer_client)
    d = _dim_state(viewer_page)["d"]
    assert d["value"] == pytest.approx(2.0)
    assert d["n"][0] == pytest.approx(0, abs=1e-9)  # the plane holds the X axis

    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[3, 1, 1], draw_origin=[1, -1, 0], direction="X"
    )
    settle(viewer_client)
    assert _dim_state(viewer_page)["d"]["value"] == pytest.approx(3.0)

    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[3, 1, 1], draw_origin=[1, -1, 0], direction="XYZ"
    )
    settle(viewer_client)
    d = _dim_state(viewer_page)["d"]
    n = d["n"]
    for v in ([3, 1, 1], [1, -1, 0]):
        assert sum(a * b for a, b in zip(n, v)) == pytest.approx(0, abs=1e-9)


@pytest.mark.browser
def test_annotation_labels_are_plain_html_text(viewer_client, viewer_page):
    """Labels are HTML text in the CSS3D layer, in the annotation colour, with
    no plate or outline, and the layer lets clicks through to the canvas."""
    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[1, 0, 0], draw_origin=[0.5, 0.5, 0], color=0x3FA7D6
    )
    viewer_client.set_dimension_format(unit_scale=1000, decimals=0, unit="mm")
    settle(viewer_client)
    frames(viewer_page)
    got = viewer_page.evaluate(
        """() => {
          const v = window.threejsViewer;
          const el = v._dimensions.dims.get('d').text.element;
          const cs = getComputedStyle(el);
          const layer = v._dimensions.css.domElement;
          return { text: el.textContent, color: cs.color, shadow: cs.textShadow,
                   stroke: cs.webkitTextStrokeWidth, bg: cs.backgroundColor,
                   inLayer: layer.contains(el), events: getComputedStyle(el).pointerEvents,
                   layerEvents: getComputedStyle(layer).pointerEvents };
        }"""
    )
    assert got["text"] == "1000 mm" and got["inLayer"]
    assert got["color"] == "rgb(63, 167, 214)"
    assert got["shadow"] == "none" and got["stroke"] in ("0px", "")
    assert got["bg"] == "rgba(0, 0, 0, 0)"
    assert got["events"] == "none" and got["layerEvents"] == "none"
    viewer_client.remove_dimension("d")
    settle(viewer_client)
    assert (
        viewer_page.evaluate(
            "() => window.threejsViewer._dimensions.css.domElement"
            ".querySelectorAll('.tjsv-annotation-label').length"
        )
        == 0
    )


_DIM_LABEL_FRAME = """(id) => new Promise(res => requestAnimationFrame(() => requestAnimationFrame(() => {
  const r = window.threejsViewer._dimensions.dims.get(id);
  const e = r.text.matrix.elements;
  res({ x: e.slice(0, 3), y: e.slice(4, 7), z: e.slice(8, 11), c: e.slice(12, 15) });
})))"""


@pytest.mark.browser
@pytest.mark.parametrize("ortho", [False, True])
def test_dimension_is_fixed_in_world_space(viewer_client, viewer_page, ortho):
    """A dimension label lies flat on its plane with its font sized to the
    format's world text height, just off the line on the side away from the
    points, and neither zooming nor a small orbit moves or rescales it."""
    viewer_client.set_dimension_format(text_height=0.2)
    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[2, 0, 0], draw_origin=[1, -1, 0], direction="X"
    )
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate(
        f"() => window.threejsViewer._switchCamera({str(ortho).lower()})"
    )
    first = viewer_page.evaluate(_DIM_LABEL_FRAME, "d")
    font_px = viewer_page.evaluate(
        "() => parseFloat(window.threejsViewer._dimensions.dims.get('d').text.element.style.fontSize)"
    )
    assert math.hypot(*first["y"]) * font_px == pytest.approx(0.2)
    assert first["z"][0] == pytest.approx(0, abs=1e-12)  # flat on the XY plane
    assert first["z"][1] == pytest.approx(0, abs=1e-12)
    assert first["c"][1] < -1 - 0.6 * 0.2  # below the line, away from the points
    for scale in (3.0, 0.2):
        viewer_page.evaluate(
            f"() => window.threejsViewer._controls._applyZoom({scale})"
        )
        assert viewer_page.evaluate(_DIM_LABEL_FRAME, "d") == pytest.approx(first)
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " v._camera.position.set(1, -2, 8); v._camera.lookAt(0, 0, 0);"
        " v._camera.updateMatrixWorld(true); }"
    )
    assert viewer_page.evaluate(_DIM_LABEL_FRAME, "d") == pytest.approx(first)


@pytest.mark.browser
def test_dimension_label_flips_instead_of_reading_mirrored(viewer_client, viewer_page):
    """Seen from below the plane, the label turns 180 degrees in place rather
    than reading mirrored: its normal still faces the camera."""
    viewer_client.add_dimension(
        "d", p1=[0, 0, 0], p2=[2, 0, 0], draw_origin=[1, -1, 0], direction="X"
    )
    settle(viewer_client)
    for z in (8, -8):
        viewer_page.evaluate(
            f"() => {{ const v = window.threejsViewer; v._camera.position.set(0, 0, {z});"
            " v._camera.up.set(0, 1, 0); v._camera.lookAt(0, 0, 0);"
            " v._camera.updateMatrixWorld(true); }"
        )
        got = viewer_page.evaluate(_DIM_LABEL_FRAME, "d")
        assert got["z"][2] * z > 0


_POINT_LABEL_PX = """(id) => new Promise(res => requestAnimationFrame(() => requestAnimationFrame(() => {
  const v = window.threejsViewer;
  const r = v._dimensions.dims.get(id);
  const el = v._renderer.domElement;
  const S = (x, y) => {
    const q = new window.tjsv.THREE.Vector3(x, y, 0).applyMatrix4(r.text.matrix).project(v._camera);
    return [(q.x + 1) / 2 * el.clientWidth, (1 - q.y) / 2 * el.clientHeight];
  };
  const a = S(0, 0), b = S(0, 100);
  res([Math.hypot(a[0] - b[0], a[1] - b[1]),
       r.text.element.firstChild.getBoundingClientRect().height]);
})))"""


@pytest.mark.browser
@pytest.mark.parametrize("ortho", [False, True])
def test_point_labels_keep_their_pixel_size_when_zooming(
    viewer_client, viewer_page, ortho
):
    """A point label faces the screen one CSS pixel to the screen pixel,
    whatever the zoom, including off-centre under perspective."""
    viewer_client.add_point_annotation("p", position=[1.5, 1, 0.5], label="datum")
    settle(viewer_client)
    viewer_page.evaluate(
        f"() => window.threejsViewer._switchCamera({str(ortho).lower()})"
    )
    for scale in (1.0, 3.0, 0.2):
        viewer_page.evaluate(
            f"() => window.threejsViewer._controls._applyZoom({scale})"
        )
        hundred, box = viewer_page.evaluate(_POINT_LABEL_PX, "p")
        assert hundred == pytest.approx(100, abs=0.5), scale
        assert box == pytest.approx(18, abs=1), scale  # 15 px font, 1.2 line height


def _ann_visible(viewer_page):
    frames(viewer_page)
    return viewer_page.evaluate(
        "() => Object.fromEntries([...window.threejsViewer._dimensions.dims]"
        ".map(([id, r]) => [id, r.group.visible]))"
    )


@pytest.mark.browser
def test_point_and_polyline_annotations_draw_and_follow_in_view(
    viewer_client, viewer_page
):
    """Points and polylines join the layer: a scene clear keeps them, in_view
    keeps every point and a planar polyline facing the camera, hides one seen
    edge-on, and clear_dimensions drops them."""
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_point_annotation("p", position=[0, 0, 1])
    viewer_client.add_polyline_annotation(
        "flat", points=[[0, 0, 0], [1, 0, 0], [1, 1, 0]]
    )
    viewer_client.add_polyline_annotation(
        "wall", points=[[0, 0, 0], [1, 0, 0], [1, 0, 1]]
    )
    viewer_client.add_polyline_annotation("line", points=[[0, 0, 0], [0, 0, 2]])
    viewer_client.clear()
    viewer_client.set_dimension_display("in_view")
    settle(viewer_client)
    assert _ann_visible(viewer_page) == {
        "p": True,
        "flat": True,
        "wall": False,
        "line": True,
    }
    kinds = viewer_page.evaluate(
        "() => Object.fromEntries(window.threejsViewer.getAnnotations().map(a => [a.id, a.kind]))"
    )
    assert kinds == {
        "p": "point",
        "flat": "polyline",
        "wall": "polyline",
        "line": "polyline",
    }
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getDimensions().length") == 0
    )
    viewer_client.clear_dimensions()
    settle(viewer_client)
    assert _ann_visible(viewer_page) == {}


@pytest.mark.browser
def test_point_and_polyline_tools(viewer_page):
    """The point tool creates on one click; the polyline tool collects
    vertices, drops one on Backspace and closes on a click on the first
    vertex, and a double-click on the last finishes an open one."""
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate(
        "() => { window.__ann = []; const v = window.threejsViewer;"
        " window.__annTool = (k) => v[k]({ onCreate: s => window.__ann.push(s) }); }"
    )
    viewer_page.evaluate("() => window.__annTool('startPointTool')")
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getAnnotationTool()")
        == "point"
    )
    _dim_click(viewer_page, [1, 1, 0])
    got = viewer_page.evaluate("() => window.__ann.pop()")
    assert got["position"] == pytest.approx([1, 1, 0], abs=0.02)
    assert not viewer_page.evaluate(
        "() => window.threejsViewer.isDimensionToolActive()"
    )

    viewer_page.evaluate("() => window.__annTool('startPolylineTool')")
    for w in ([0, 0, 0], [2, 0, 0], [2, 2, 0], [0.5, 2.5, 0]):
        _dim_click(viewer_page, w)
    viewer_page.keyboard.press("Backspace")
    _dim_click(viewer_page, [0, 0, 0])
    got = viewer_page.evaluate("() => window.__ann.pop()")
    assert got["closed"] is True and len(got["points"]) == 3
    assert got["points"][1] == pytest.approx([2, 0, 0], abs=0.02)

    viewer_page.evaluate("() => window.__annTool('startPolylineTool')")
    _dim_click(viewer_page, [0, 0, 0])
    p = viewer_page.evaluate(_DIM_PROJECT, [1, 1, 0])
    viewer_page.mouse.dblclick(p["x"], p["y"])
    got = viewer_page.evaluate("() => window.__ann.pop()")
    assert got["closed"] is False and len(got["points"]) == 2
    assert not viewer_page.evaluate(
        "() => window.threejsViewer.isDimensionToolActive()"
    )


@pytest.mark.browser
def test_annotation_tool_surface_pick(viewer_client, viewer_page):
    """With `pick` a tool point lands on the surface under the cursor and
    carries its hit; off a surface it falls onto the fixed plane, and
    `describe` supplies the text beside the cursor."""
    viewer_client.add_box("box", 1, 1, 1)
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate(
        "() => { window.__ann = []; const v = window.threejsViewer;"
        " window.__pickTool = () => v.startPointTool({ pick: true,"
        " planeOrigin: [0, 0, -1], planeNormal: [0, 0, 1],"
        " describe: (i) => `${i.hit ? i.hit.objectId : 'plane'} ${i.point[2].toFixed(1)}`,"
        " onCreate: s => window.__ann.push("
        "{ position: s.position, id: s.hit && s.hit.objectId }) }); }"
    )
    hint = "() => document.querySelector('.tjsv-dim-hint').textContent"
    for world, want_id, want_hint in (
        ([0.2, 0.2, 0.5], "box", "box 0.5"),
        ([3, 2, -1], None, "plane -1.0"),
    ):
        viewer_page.evaluate("() => window.__pickTool()")
        p = viewer_page.evaluate(_DIM_PROJECT, world)
        viewer_page.mouse.move(p["x"], p["y"])
        frames(viewer_page)
        assert viewer_page.evaluate(hint) == want_hint
        viewer_page.mouse.down()
        viewer_page.mouse.up()
        got = viewer_page.evaluate("() => window.__ann.pop()")
        assert got["id"] == want_id
        assert got["position"] == pytest.approx(world, abs=0.02)


@pytest.mark.browser
@pytest.mark.parametrize("kind", ["dimension", "polyline"])
def test_annotation_surface_then_fixed_plane(viewer_client, viewer_page, kind):
    """Off-surface axis snapping must not retain the previous surface depth."""
    viewer_client.add_box("box", 1, 1, 1)
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate(
        "kind => { const v = window.threejsViewer; window.__ann = null;"
        " const start = kind === 'dimension' ? 'startDimensionTool' : 'startPolylineTool';"
        " v[start]({pick: true, planeOrigin: [0, 0, -1], planeNormal: [0, 0, 1],"
        " describe: i => `custom ${i.state}`, onCreate: s => window.__ann ="
        " {...s, hits: s.hits.map(h => h && {objectId: h.objectId})}}); }",
        kind,
    )
    _dim_click(viewer_page, [0, 0, 0.5])
    _dim_click(viewer_page, [2, 0, -1])
    if kind == "dimension":
        p = viewer_page.evaluate(_DIM_PROJECT, [1, 1, -0.25])
        viewer_page.mouse.move(p["x"], p["y"])
        frames(viewer_page)
        assert viewer_page.locator(".tjsv-dim-hint").text_content() == "custom place"
        viewer_page.mouse.click(p["x"], p["y"])
    else:
        viewer_page.keyboard.press("Enter")
    spec = viewer_page.evaluate("() => window.__ann")
    points = [spec["p1"], spec["p2"]] if kind == "dimension" else spec["points"]
    assert points[0] == pytest.approx([0, 0, 0.5], abs=0.02)
    assert points[1] == pytest.approx([2, 0, -1], abs=0.02)
    assert spec["hits"][0]["objectId"] == "box"
    assert spec["hits"][1] is None


@pytest.mark.browser
@pytest.mark.parametrize("kind", ["dimension", "polyline"])
def test_annotation_axis_snap_stays_in_oblique_plane(viewer_page, kind):
    """A world axis outside a fixed plane must not override its intersection."""
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_page.evaluate(
        "kind => { const v = window.threejsViewer; window.__ann = null;"
        " const start = kind === 'dimension' ? 'startDimensionTool' : 'startPolylineTool';"
        " v[start]({planeNormal: [1, 0, 1], onCreate: s => window.__ann = s}); }",
        kind,
    )
    _dim_click(viewer_page, [0, 0, 0])
    _dim_click(viewer_page, [2, 0, -2])
    if kind == "dimension":
        _dim_click(viewer_page, [1, 1, -1])
    else:
        viewer_page.keyboard.press("Enter")
    spec = viewer_page.evaluate("() => window.__ann")
    p2 = spec["p2"] if kind == "dimension" else spec["points"][1]
    assert p2 == pytest.approx([2, 0, -2], abs=0.02)


@pytest.mark.browser
def test_replacing_annotations_disposes_labels_and_preserves_literal_text(
    viewer_client, viewer_page
):
    viewer_client.add_dimension("same", p1=[0, 0, 0], p2=[1, 0, 0])
    settle(viewer_client)
    label = '<img src=x onerror="window.annotationInjected=true">'
    viewer_client.add_point_annotation("same", position=[0, 0, 0], label=label)
    settle(viewer_client)
    frames(viewer_page)
    got = viewer_page.evaluate(
        """() => {
          const v = window.threejsViewer;
          const layer = v._dimensions.css.domElement;
          const labels = [...layer.querySelectorAll('.tjsv-annotation-label')];
          return { count: labels.length, text: labels[0]?.textContent,
                   images: layer.querySelectorAll('img').length,
                   injected: !!window.annotationInjected,
                   kinds: v.getAnnotations().map(a => a.kind) };
        }"""
    )
    assert got == {
        "count": 1,
        "text": label,
        "images": 0,
        "injected": False,
        "kinds": ["point"],
    }
    viewer_client.clear_dimensions()
    settle(viewer_client)
    assert (
        viewer_page.evaluate(
            "() => window.threejsViewer._dimensions.css.domElement"
            ".querySelectorAll('.tjsv-annotation-label').length"
        )
        == 0
    )


@pytest.mark.browser
def test_annotation_colours_ignore_tone_mapping_and_exposure(
    viewer_client, viewer_page
):
    """Dimension, point and polyline pixels keep their colours as exposure changes."""
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.add_dimension(
        "lighting_dim",
        p1=[-1, -1, 0],
        p2=[1, -1, 0],
        draw_origin=[0, -2, 0],
        color="#3fa7d6",
    )
    viewer_client.add_point_annotation(
        "lighting_point", position=[0, 0, 0], color="#e05a47"
    )
    viewer_client.add_polyline_annotation(
        "lighting_line", points=[[-1, 1, 0], [1, 1, 0]], color="#f2c14e"
    )
    settle(viewer_client)
    frames(viewer_page)
    colours = viewer_page.evaluate("""() => {
  const v = window.threejsViewer, renderer = v._renderer, layer = v._dimensions;
  const gl = renderer.getContext();
  const exposure = renderer.toneMappingExposure, mode = renderer.toneMapping;
  const clear = renderer.getClearColor(layer.dims.values().next().value.color.clone());
  const alpha = renderer.getClearAlpha(), autoClear = renderer.autoClear;
  const visibility = new Map([...layer.dims.values()].map(r => [r.group, r.group.visible]));
  const results = {};
  const pixels = (toneMapping, toneMappingExposure) => {
    renderer.toneMapping = toneMapping;
    renderer.toneMappingExposure = toneMappingExposure;
    renderer.clear();
    renderer.render(layer.scene, v._camera);
    const data = new Uint8Array(gl.drawingBufferWidth * gl.drawingBufferHeight * 4);
    gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, data);
    return data;
  };
  try {
    renderer.setClearColor(0x000000, 1);
    renderer.autoClear = false;
    for (const kind of ['dimension', 'point', 'polyline']) {
      for (const r of layer.dims.values()) r.group.visible = r.kind === kind;
      const before = pixels(0, 1);
      const after = pixels(4, 3);
      let drawn = 0, changed = 0;
      for (let i = 0; i < before.length; i += 4) {
        if (before[i] || before[i + 1] || before[i + 2]) drawn++;
        if (before[i] !== after[i] || before[i + 1] !== after[i + 1] || before[i + 2] !== after[i + 2]) changed++;
      }
      results[kind] = { drawn, changed };
    }
  } finally {
    renderer.toneMapping = mode;
    renderer.toneMappingExposure = exposure;
    renderer.setClearColor(clear, alpha);
    renderer.autoClear = autoClear;
    for (const [group, visible] of visibility) group.visible = visible;
  }
  return results;
}""")
    for kind, result in colours.items():
        assert result["drawn"] > 0, (kind, result)
        assert result["changed"] == 0, (kind, result)


@pytest.mark.browser
def test_animation_controls_downstream_look_and_keys(viewer_client, viewer_page):
    """The animation toolbar wears an embedding app's step-button and range look
    (20 px buttons with an svg icon, 4 px track, 11 px thumb) and the keyboard
    shortcuts still drive playback after the markup change."""
    viewer_client.add_box("spinner")
    viewer_client.load_animation(_spin_animation("spinner"), autoplay=False)
    settle(viewer_client)
    frames(viewer_page, 2)
    r = viewer_page.evaluate(
        """() => {
            const el = window.threejsViewer.el;
            const box = (sel) => {
                const b = el.querySelector(sel).getBoundingClientRect();
                return [b.width, b.height];
            };
            const btns = ['start', 'prev-frame', 'play', 'next-frame', 'end'].map(
                (n) => {
                    const b = el.querySelector('.tjsv-btn-' + n);
                    const vis = [...b.querySelectorAll('svg')].some(
                        (s) => getComputedStyle(s).display !== 'none');
                    return [n, box('.tjsv-btn-' + n), vis];
                });
            const cs = getComputedStyle(el.querySelector('.tjsv-timeline-container'), '::before');
            return {
                btns,
                slower: box('.tjsv-btn-slower'),
                faster: box('.tjsv-btn-faster'),
                track: parseFloat(cs.height),
                progress: box('.tjsv-timeline-progress')[1],
                thumb: box('.tjsv-timeline-thumb'),
                container: box('.tjsv-timeline-container')[1],
            };
        }"""
    )
    for name, (w, h), has_icon in r["btns"]:
        assert (round(w), round(h)) == (20, 20), (name, r)
        assert has_icon, (name, r)
    assert [round(v) for v in r["slower"]] == [20, 20], r
    assert [round(v) for v in r["faster"]] == [20, 20], r
    assert r["track"] == 4 and round(r["progress"]) == 4, r
    assert [round(v) for v in r["thumb"]] == [11, 11], r
    assert r["container"] >= 16, r

    # Keyboard still drives playback.
    def playing():
        return viewer_page.evaluate(
            "() => window.threejsViewer.getAnimationState().playing"
        )

    _press_viewer_key(viewer_page, " ", "Space")
    frames(viewer_page, 2)
    assert playing()
    assert viewer_page.evaluate(
        "() => window.threejsViewer.el.querySelector('.tjsv-btn-play').classList.contains('playing')"
    )
    _press_viewer_key(viewer_page, " ", "Space")
    frames(viewer_page, 2)
    assert not playing()
    _press_viewer_key(viewer_page, "Home", "Home")
    frames(viewer_page, 2)
    assert _get_animation_time(viewer_page) == 0
    _press_viewer_key(viewer_page, "ArrowRight", "ArrowRight")
    frames(viewer_page, 2)
    assert _get_animation_time(viewer_page) > 0
    # The thumb tracks the playhead.
    left = viewer_page.evaluate(
        "() => window.threejsViewer.el.querySelector('.tjsv-timeline-thumb').style.left"
    )
    assert left.endswith("%") and float(left[:-1]) > 0, left


@pytest.mark.browser
def test_socket_send_and_connection_hooks_across_restart(viewer_client, viewer_page):
    """Issue #253: ``send()``, ``isConnected()`` and ``onConnectionChange()``.

    The hook records ``[connected, isConnected(), send() result]`` per call so
    the three agree at the moment of delivery. ``true`` must fire after the
    generation bumps in ``onopen``: the callback dispatches a binary add through
    ``handleMessage()`` and that mesh has to land in the scene instead of being
    discarded as stale. The server restart (``disconnect()`` then a new client
    on the same port) is a genuine wall-clock wait, so it is a bounded poll.
    """
    viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            // A valid add_mesh_binary payload for one triangle: f32 xyz * 3,
            // then u32 indices * 3, served from an in-page object URL.
            const buf = new ArrayBuffer(3 * 3 * 4 + 3 * 4);
            new Float32Array(buf, 0, 9).set([0, 0, 0, 1, 0, 0, 0, 1, 0]);
            new Uint32Array(buf, 36, 3).set([0, 1, 2]);
            const url = URL.createObjectURL(new Blob([buf]));
            window.__connLog = [];
            window.__connUnsub = v.onConnectionChange((connected) => {
                const sent = v.send({ type: 'assets_loaded' });
                window.__connLog.push([connected, v.isConnected(), sent]);
                if (connected) {
                    v.handleMessage({
                        type: 'add_mesh_binary', id: 'conn_mesh', blob_url: url,
                        numVertices: 3, numIndices: 3,
                    });
                }
            });
        }"""
    )
    # Already connected via the fixture: send() delivers, and the Python side
    # actually receives it (assets_loaded sets an event the client exposes).
    viewer_client._assets_loaded_event.clear()
    assert viewer_page.evaluate(
        "() => [window.threejsViewer.isConnected(),"
        " window.threejsViewer.send({ type: 'assets_loaded' })]"
    ) == [True, True]
    assert viewer_client._assets_loaded_event.wait(timeout=5.0)
    # Registering does not replay the current state.
    assert viewer_page.evaluate("() => window.__connLog") == []

    # Server goes away: exactly one false, delivered with the socket closed.
    port = viewer_client.port
    viewer_client.disconnect()
    viewer_page.wait_for_function("() => window.__connLog.length === 1", timeout=10_000)
    assert viewer_page.evaluate("() => window.__connLog") == [[False, False, False]]
    assert viewer_page.evaluate(
        "() => [window.threejsViewer.isConnected(),"
        " window.threejsViewer.send({ type: 'assets_loaded' })]"
    ) == [False, False]

    # Server comes back on the same port: true fires again, the send from
    # inside the callback goes out, and the add dispatched there survives.
    client2 = ViewerClient(port=port, open_browser=False)
    client2._start_servers(http_port=0)
    try:
        assert client2._connected_event.wait(timeout=30.0), "browser did not reconnect"
        viewer_page.wait_for_function(
            "() => window.__connLog.length === 2", timeout=10_000
        )
        assert viewer_page.evaluate("() => window.__connLog") == [
            [False, False, False],
            [True, True, True],
        ]
        settle(client2)
        assert "conn_mesh" in client2.query_scene()["objects"], (
            "binary add dispatched from onConnectionChange(true) was discarded"
        )

        # Unsubscribe stops delivery; destroy() fires nothing and reports
        # disconnected afterwards.
        viewer_page.evaluate("() => window.__connUnsub()")
        viewer_page.evaluate(
            "() => { const v = window.threejsViewer;"
            " window.__afterUnsub = v.onConnectionChange(() => window.__connLog.push('x'));"
            " v.destroy(); }"
        )
        viewer_page.wait_for_timeout(300)
        assert viewer_page.evaluate("() => window.__connLog.length") == 2
        assert viewer_page.evaluate(
            "() => [window.threejsViewer.isConnected(),"
            " window.threejsViewer.send({ type: 'assets_loaded' })]"
        ) == [False, False]
    finally:
        client2.disconnect()


@pytest.mark.browser
def test_send_is_false_without_autoconnect(viewer_page):
    """Issue #253: under ``autoConnect: false`` nothing is ever sent."""
    result = viewer_page.evaluate(
        """() => {
            const first = window.threejsViewer;
            const el = document.createElement('div');
            el.style.cssText = 'width:200px;height:150px';
            document.body.appendChild(el);
            const v = new first.constructor(el, { ...first._options, autoConnect: false });
            const calls = [];
            v.onConnectionChange((c) => calls.push(c));
            const out = [v.isConnected(), v.send({ type: 'assets_loaded' }), calls.length];
            v.destroy();
            return out;
        }"""
    )
    assert result == [False, False, 0]


@pytest.mark.browser
def test_destroy_during_reachability_probe_does_not_reconnect(viewer_page):
    """Issue #253 review: destroy() while connect()'s reachability probe is in
    flight must not open a socket, send hello, or fire onConnectionChange."""
    result = viewer_page.evaluate(
        """async () => {
            const first = window.threejsViewer;
            const realFetch = window.fetch;
            let release;
            // Hold the probe open so destroy() can land inside its await.
            window.fetch = () => new Promise((resolve) => { release = resolve; });
            const el = document.createElement('div');
            el.style.cssText = 'width:200px;height:150px';
            document.body.appendChild(el);
            let v;
            try {
                v = new first.constructor(el, { ...first._options, autoConnect: true });
                const calls = [];
                v.onConnectionChange((c) => calls.push(c));
                await new Promise((r) => setTimeout(r, 50));
                const probing = typeof release === 'function';
                v.destroy();
                release(new Response(null, { status: 200 }));
                await new Promise((r) => setTimeout(r, 300));
                return { probing, ws: v._ws === null, connected: v.isConnected(),
                         sent: v.send({ type: 'assets_loaded' }), calls };
            } finally {
                window.fetch = realFetch;
            }
        }"""
    )
    assert result == {
        "probing": True,
        "ws": True,
        "connected": False,
        "sent": False,
        "calls": [],
    }


# ---- issue #255: canvas / raycast / gizmo-state embedder API -------------

_RAYCAST_VS_PICK = """() => {
  const v = window.threejsViewer;
  const rect = v.getCanvas().getBoundingClientRect();
  v._camera.updateMatrixWorld(true);
  // Aim slightly off the box centre so a wrong camera would show up as a
  // different hit point rather than the same front-face centre.
  const nd = v._camera.position.clone().set(0.2, -0.1, 0.5).project(v._camera);
  const cx = rect.left + (nd.x * 0.5 + 0.5) * rect.width;
  const cy = rect.top + (-nd.y * 0.5 + 0.5) * rect.height;
  const pick = v.pick(cx, cy);
  const rc = v.raycasterAt(cx, cy);
  const hits = rc.intersectObject(v.getObject('box'), true);
  return {
    isOrtho: !!v._camera.isOrthographicCamera,
    pick: pick && [pick.point.x, pick.point.y, pick.point.z],
    ray: hits.length ? [hits[0].point.x, hits[0].point.y, hits[0].point.z] : null,
    canvasIsDom: v.getCanvas() === v._renderer.domElement,
    origin: rc.ray.origin.toArray(),
  };
}"""


@pytest.mark.browser
def test_raycaster_at_matches_pick_under_both_projections(viewer_client, viewer_page):
    """raycasterAt() returns the ray pick() uses: intersecting the box with it
    lands on the same point pick() reports, under the perspective and the
    orthographic camera; getCanvas() is the render canvas and a sizeless
    canvas yields null (issue #255)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_page.evaluate(
        "() => window.threejsViewer.setCameraPose("
        "{position: [0, 0, 9], target: [0, 0, 0], up: [0, 1, 0]})"
    )
    frames(viewer_page, 2)

    persp = viewer_page.evaluate(_RAYCAST_VS_PICK)
    assert persp["isOrtho"] is False
    assert persp["canvasIsDom"] is True
    assert persp["pick"] is not None and persp["ray"] is not None
    assert persp["pick"] == pytest.approx(persp["ray"], abs=1e-9)
    assert persp["pick"][2] == pytest.approx(0.5, abs=1e-3)
    # A perspective ray starts at the camera eye.
    assert persp["origin"] == pytest.approx([0, 0, 9], abs=1e-6)

    viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")
    _wait_for(viewer_page, "() => window.threejsViewer._camera.isOrthographicCamera")
    frames(viewer_page, 2)
    ortho = viewer_page.evaluate(_RAYCAST_VS_PICK)
    assert ortho["isOrtho"] is True
    assert ortho["pick"] is not None and ortho["ray"] is not None
    assert ortho["pick"] == pytest.approx(ortho["ray"], abs=1e-9)
    # An orthographic ray is parallel to the view axis, so it starts over the
    # aimed point, not at the eye.
    assert ortho["origin"][0] == pytest.approx(0.2, abs=1e-3)
    assert ortho["origin"][1] == pytest.approx(-0.1, abs=1e-3)

    # A viewer whose container has no size has nothing to aim through.
    assert (
        viewer_page.evaluate(
            "() => {"
            " const live = window.threejsViewer;"
            " const div = document.createElement('div');"
            " div.style.cssText = 'width:0;height:0;position:absolute;left:-2000px;top:0';"
            " document.body.appendChild(div);"
            " const v = new live.constructor(div, { htmlTemplate: live._options.htmlTemplate,"
            "   cubemapData: live._options.cubemapData, autoConnect: false });"
            " const r = v.raycasterAt(10, 10); v.destroy(); return r; }"
        )
        is None
    )


@pytest.mark.browser
def test_get_render_stats_reports_scene_pass(viewer_client, viewer_page):
    """getRenderStats() counts the scene pass of the last frame: a box adds
    its 12 triangles and one call; the gizmo overlay pass does not replace
    the numbers (issue #255)."""
    frames(viewer_page, 2)
    before = viewer_page.evaluate("() => window.threejsViewer.getRenderStats()")
    viewer_client.add_box("box")
    settle(viewer_client)
    frames(viewer_page, 2)
    after = viewer_page.evaluate("() => window.threejsViewer.getRenderStats()")
    assert set(after) == {"triangles", "calls"}
    assert after["triangles"] - before["triangles"] == 12
    assert after["calls"] - before["calls"] == 1

    # With a gizmo attached, the overlay pass renders last; the stats must
    # still describe the scene (the gizmo handles are hundreds of triangles).
    viewer_client.enable_move_gizmo("box")
    _wait_for(viewer_page, "() => window.threejsViewer.getMoveGizmo().id === 'box'")
    frames(viewer_page, 2)
    with_gizmo = viewer_page.evaluate("() => window.threejsViewer.getRenderStats()")
    assert with_gizmo == after


@pytest.mark.browser
def test_is_gizmo_handle_active_during_hover_and_drag(viewer_client, viewer_page):
    """isGizmoHandleActive() is false at rest, true while a move-gizmo handle
    is hovered and while it is dragged (getMoveGizmo().dragging follows), and
    true while an axis-control handle is hovered (issue #255)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    viewer_client.enable_move_gizmo("box")
    _wait_for(viewer_page, "() => window.threejsViewer.getMoveGizmo().id === 'box'")
    frames(viewer_page, 2)
    active = "() => window.threejsViewer.isGizmoHandleActive()"
    assert viewer_page.evaluate(active) is False

    viewer_page.evaluate(_GIZMO_TOPDOWN)
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    viewer_page.mouse.move(proj["x"], proj["y"])
    frames(viewer_page, 2)
    _wait_for(viewer_page, active)
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getMoveGizmo().dragging")
        is False
    )

    viewer_page.mouse.down()
    viewer_page.mouse.move(proj["x"] + 20, proj["y"])
    frames(viewer_page, 2)
    mid = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " return { active: v.isGizmoHandleActive(), dragging: v.getMoveGizmo().dragging }; }"
    )
    assert mid == {"active": True, "dragging": True}
    viewer_page.mouse.up()
    # Move clear of the handles so the hover state also clears.
    viewer_page.mouse.move(5, 5)
    frames(viewer_page, 2)
    _wait_for(viewer_page, f"() => !({active})()")
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getMoveGizmo().dragging")
        is False
    )

    # An axis-control handle counts too (AxisControlManager.busy()).
    viewer_client.disable_move_gizmo()
    viewer_client.add_axis_control(
        "ax", target_id="box", axis="x", kind="linear", value=0.0, min=-2.0, max=2.0
    )
    _wait_for(
        viewer_page, "() => window.threejsViewer._axisControls.controls.has('ax')"
    )
    frames(viewer_page, 2)
    assert viewer_page.evaluate(active) is False
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    p = viewer_page.evaluate(_AXIS_CONTROL_HANDLE_PX, "ax")
    assert p is not None
    viewer_page.mouse.move(p["x"], p["y"])
    frames(viewer_page, 2)
    _wait_for(viewer_page, active)


@pytest.mark.browser
def test_get_move_gizmo_follows_attach_click_select_and_disable(
    viewer_client, viewer_page
):
    """getMoveGizmo() reports null object/id while detached, the target after
    attachMoveGizmo() (id null for an untracked object) and after click-select,
    the live mode, and detaches on disableMoveGizmo() (issue #255)."""
    viewer_client.add_box("box")
    settle(viewer_client)
    viewer_page.evaluate(_GIZMO_TOPDOWN)
    state = (
        "() => { const s = window.threejsViewer.getMoveGizmo();"
        " return { id: s.id, has: !!s.object3D, mode: s.mode, space: s.space,"
        " dragging: s.dragging }; }"
    )
    assert viewer_page.evaluate(state) == {
        "id": None,
        "has": False,
        "mode": "translate",
        "space": "world",
        "dragging": False,
    }

    # attachMoveGizmo on an untracked Object3D: object3D set, id null.
    attached = viewer_page.evaluate(
        "() => { const v = window.threejsViewer;"
        " const Object3D = Object.getPrototypeOf(Object.getPrototypeOf(v._scene)).constructor;"
        " const obj = new Object3D(); v._scene.add(obj); v.attachMoveGizmo(obj);"
        " const s = v.getMoveGizmo(); return { id: s.id, same: s.object3D === obj }; }"
    )
    assert attached == {"id": None, "same": True}

    viewer_page.evaluate("() => window.threejsViewer.setGizmoMode('rotate')")
    assert (
        viewer_page.evaluate("() => window.threejsViewer.getMoveGizmo().mode")
        == "rotate"
    )
    viewer_page.evaluate("() => window.threejsViewer.setGizmoMode('translate')")

    viewer_page.evaluate("() => window.threejsViewer.disableMoveGizmo()")
    detached = viewer_page.evaluate(state)
    assert detached["id"] is None and detached["has"] is False

    # Click-select attaches to the tracked box and reports its id.
    viewer_client.enable_move_gizmo()
    _wait_for(viewer_page, "() => window.threejsViewer._transformGizmo.enabled")
    proj = viewer_page.evaluate(_GIZMO_PROJECT_ORIGIN)
    viewer_page.mouse.click(proj["x"] - 15, proj["y"] + 15)
    _wait_for(viewer_page, "() => window.threejsViewer.getMoveGizmo().id === 'box'")
    sel = viewer_page.evaluate(state)
    assert sel["has"] is True and sel["dragging"] is False

    viewer_client.disable_move_gizmo()
    _wait_for(
        viewer_page, "() => window.threejsViewer.getMoveGizmo().object3D === null"
    )
    assert viewer_page.evaluate(state)["id"] is None


@pytest.mark.browser
def test_set_gizmo_space_holds_across_attaches(viewer_client, viewer_page):
    """setGizmoSpace('local') orients the interactive gizmo to its target and
    survives detach, disable and a fresh attach until set back to 'world'; an
    unknown space is refused with a warning (issue #255)."""
    viewer_client.add_box("box", rotation=[0.0, 0.0, 0.7])
    viewer_client.add_box("other", position=[3.0, 0.0, 0.0])
    settle(viewer_client)
    space = "() => window.threejsViewer.getMoveGizmo().space"
    ctrl_space = "() => window.threejsViewer._transformGizmo.control.space"

    # Set before any attach, then attach: the attach must not reset it.
    viewer_page.evaluate("() => window.threejsViewer.setGizmoSpace('local')")
    assert viewer_page.evaluate(space) == "local"
    viewer_client.enable_move_gizmo("box")
    _wait_for(viewer_page, "() => window.threejsViewer.getMoveGizmo().id === 'box'")
    assert viewer_page.evaluate(space) == "local"
    assert viewer_page.evaluate(ctrl_space) == "local"

    # Detach via disable, re-attach to another object: still local.
    viewer_client.disable_move_gizmo()
    _wait_for(
        viewer_page, "() => window.threejsViewer.getMoveGizmo().object3D === null"
    )
    viewer_client.enable_move_gizmo("other")
    _wait_for(viewer_page, "() => window.threejsViewer.getMoveGizmo().id === 'other'")
    assert viewer_page.evaluate(space) == "local"

    # Back to world, and an invalid value is ignored with a console warning.
    warnings = []
    viewer_page.on(
        "console", lambda m: warnings.append(m.text) if m.type == "warning" else None
    )
    viewer_page.evaluate("() => window.threejsViewer.setGizmoSpace('world')")
    assert viewer_page.evaluate(space) == "world"
    viewer_page.evaluate("() => window.threejsViewer.setGizmoSpace('screen')")
    assert viewer_page.evaluate(space) == "world"
    assert _wait_until(lambda: any("setGizmoSpace" in w for w in warnings)), warnings


_CENTRE_PIXEL_JS = """() => {
    const v = window.threejsViewer;
    v._renderer.render(v._scene, v._camera);
    const gl = v._renderer.getContext();
    const x = Math.floor(gl.drawingBufferWidth / 2), y = Math.floor(gl.drawingBufferHeight / 2);
    const px = new Uint8Array(4);
    gl.readPixels(x, y, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px);
    return [px[0], px[1], px[2]];
}"""


def _zigzag_fill(rows: int = 3000) -> np.ndarray:
    # A dense zigzag covers the view centre fully, even for a 1 px native line.
    y = np.linspace(-1.0, 1.0, rows)
    x = np.where(np.arange(rows) % 2 == 0, -1.0, 1.0)
    return np.column_stack([x, y, np.zeros(rows)]).astype(np.float32)


@pytest.mark.browser
@pytest.mark.parametrize("fat", [True, False])
def test_polyline_exact_colors_render_the_sent_srgb_bytes(
    viewer_client, viewer_page, fat
):
    """exact_colors=True decodes sRGB bytes and skips tone mapping, so the
    canvas shows the palette colour itself (issue #291)."""
    target = np.array([93, 156, 116])
    pts = _zigzag_fill()
    rgb = np.tile(target / 255.0, (len(pts), 1))
    viewer_client.set_camera(position=[0, 0, 5], target=[0, 0, 0], up=[0, 1, 0])
    viewer_client.add_polyline(
        "line", pts, colors=rgb, fat=fat, line_width=6, exact_colors=True
    )
    settle(viewer_client)
    frames(viewer_page)
    exact = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert np.abs(exact - target).max() <= 3, exact

    # The update path converts the same way and keeps the add-time mode.
    viewer_client.update_polyline_colors("line", rgb[:, [1, 0, 2]])
    settle(viewer_client)
    swapped = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert np.abs(swapped - target[[1, 0, 2]]).max() <= 3, swapped

    # Switching the mode off on update restores the plain, lighter look.
    viewer_client.update_polyline_colors("line", rgb, exact_colors=False)
    settle(viewer_client)
    plain = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert plain.sum() > exact.sum() + 60, (plain, exact)
    assert viewer_page.evaluate(
        "() => window.threejsViewer.getObject('line').material.toneMapped"
    )

    # And back on, from a line that now carries plain colours.
    viewer_client.update_polyline_colors("line", rgb, exact_colors=True)
    settle(viewer_client)
    again = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert np.abs(again - target).max() <= 3, again


@pytest.mark.browser
def test_polyline_default_colors_unchanged(viewer_client, viewer_page):
    """Without exact_colors the line keeps the historical /255 + tone-mapped
    look: lighter than the sent bytes."""
    target = np.array([93, 156, 116])
    pts = _zigzag_fill()
    rgb = np.tile(target / 255.0, (len(pts), 1))
    viewer_client.set_camera(position=[0, 0, 5], target=[0, 0, 0], up=[0, 1, 0])
    viewer_client.add_polyline("line", pts, colors=rgb, fat=False)
    settle(viewer_client)
    frames(viewer_page)
    plain = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert (plain > target + 20).all(), plain
    state = viewer_page.evaluate(
        "() => { const o = window.threejsViewer.getObject('line');"
        " return [o.material.toneMapped, o.userData.exactColors ?? null]; }"
    )
    assert state == [True, None]


@pytest.mark.browser
def test_polyline_exact_colors_flat_color_is_untone_mapped(viewer_client, viewer_page):
    """A flat-colour line is already colour-managed by THREE.Color, so
    exact_colors only has to turn tone mapping off."""
    pts = _zigzag_fill()
    viewer_client.set_camera(position=[0, 0, 5], target=[0, 0, 0], up=[0, 1, 0])
    viewer_client.add_polyline(
        "line", pts, color=0x5D9C74, fat=True, line_width=6, exact_colors=True
    )
    settle(viewer_client)
    frames(viewer_page)
    px = np.array(viewer_page.evaluate(_CENTRE_PIXEL_JS))
    assert np.abs(px - [93, 156, 116]).max() <= 3, px


# --- Pointer input and accessible names (web guidance audit) ---


def _timeline_box(page):
    return page.locator(".tjsv-timeline-container").bounding_box()


@pytest.mark.browser
def test_timeline_scrub_uses_pointer_capture(viewer_client, viewer_page):
    """The scrubber follows a drag past its edge, through pointer capture, and
    restores the play state when the capture ends (#336)."""
    _load_long_animation(viewer_client, viewer_page)
    box = _timeline_box(viewer_page)
    y = box["y"] + box["height"] / 2
    viewer_page.mouse.move(box["x"] + box["width"] * 0.25, y)
    viewer_page.mouse.down()
    state = viewer_page.evaluate(
        "() => { const v = window.threejsViewer, tl = v._timelineContainer;"
        " return {scrubbing: v._scrubbing, playing: v._animationPlaying,"
        "  touchAction: getComputedStyle(tl).touchAction}; }"
    )
    assert state == {"scrubbing": True, "playing": False, "touchAction": "none"}
    # Far past the right edge: capture keeps the drag on the scrubber.
    viewer_page.mouse.move(box["x"] + box["width"] + 400, y)
    t = viewer_page.evaluate("() => window.threejsViewer.getAnimationState().time")
    assert t == pytest.approx(100.0)
    # Back to the middle, so the resumed playback does not stop at the end at once.
    viewer_page.mouse.move(box["x"] + box["width"] / 2, y)
    viewer_page.mouse.up()
    _wait_for(viewer_page, "() => window.threejsViewer._scrubbing === false")
    assert viewer_page.evaluate("() => window.threejsViewer._animationPlaying") is True


@pytest.mark.browser
def test_timeline_marker_press_seeks_to_marker(viewer_client, viewer_page):
    """A press on a marker lands on the marker's time, not the pixel under it."""
    viewer_client.add_box("marker_box")
    settle(viewer_client)
    anim = Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=100, transforms={})],
        loop=False,
    )
    anim.add_marker(37.5, "m")
    viewer_client.load_animation(anim)
    _wait_for_animation_loaded(viewer_page)
    viewer_page.evaluate("() => window.threejsViewer.setAnimationPlaying(false)")
    marker = viewer_page.locator(".timeline-marker").bounding_box()
    # Press the marker's right edge; its 2 px width maps to a different time.
    viewer_page.mouse.move(marker["x"] + marker["width"], marker["y"] + 2)
    viewer_page.mouse.down()
    t = viewer_page.evaluate("() => window.threejsViewer.getAnimationState().time")
    viewer_page.mouse.up()
    assert t == pytest.approx(37.5)


@pytest.mark.browser
def test_timeline_has_slider_semantics(viewer_client, viewer_page):
    """The scrubber is a focusable slider whose value tracks the playhead."""
    _load_long_animation(viewer_client, viewer_page)
    viewer_page.evaluate(
        "() => { const v = window.threejsViewer; v.setAnimationPlaying(false);"
        " v._seekToTime(25); v._updateAnimationUI(); }"
    )
    attrs = viewer_page.evaluate(
        "() => { const tl = window.threejsViewer._timelineContainer;"
        " return ['role', 'tabindex', 'aria-label', 'aria-valuemin', 'aria-valuemax',"
        "  'aria-valuenow'].map(a => tl.getAttribute(a)); }"
    )
    assert attrs == ["slider", "0", "Timeline", "0", "100.00", "25.00"]


@pytest.mark.browser
def test_camera_drag_ends_on_pointercancel(viewer_client, viewer_page):
    """An orbit drag the browser cancels (a touch gesture it takes over) does
    not leave the controls stuck in a drag (#337)."""
    box = viewer_page.locator(".threejs-viewer canvas").first.bounding_box()
    viewer_page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    viewer_page.mouse.down()
    assert viewer_page.evaluate("() => window.threejsViewer._controls.isDragging()")
    pid = viewer_page.evaluate("() => window.threejsViewer._controls._activePointerId")
    viewer_page.evaluate(
        "(pid) => window.dispatchEvent(new PointerEvent('pointercancel', {pointerId: pid}))",
        pid,
    )
    assert (
        viewer_page.evaluate("() => window.threejsViewer._controls.isDragging()")
        is False
    )
    viewer_page.mouse.up()


_TOUCH_JS = """
(steps) => {
    const v = window.threejsViewer, c = v._controls, el = c.domElement;
    const r = el.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    const fire = (target, type, id, x, y) => target.dispatchEvent(new PointerEvent(type, {
        pointerId: id, pointerType: 'touch', isPrimary: id === 11, button: 0, buttons: 1,
        clientX: cx + x, clientY: cy + y, bubbles: true }));
    const out = [];
    for (const [type, id, x, y] of steps) {
        fire(type === 'pointerdown' ? el : window, type, id, x, y);
        c.update();
        out.push({ state: c._state, dist: v._camera.position.distanceTo(c.target),
                   target: c.target.toArray(), zoom: v._camera.zoom });
    }
    return out;
}
"""


@pytest.mark.browser
def test_touch_pinch_zooms_and_two_finger_drag_pans(viewer_client, viewer_page):
    """Two fingers spreading zoom in about their midpoint, moving together pan,
    and lifting one hands the gesture back to a one-finger rotate."""
    viewer_page.evaluate(
        "() => window.threejsViewer.setCameraPose("
        "{position: [0, -10, 10], target: [0, 0, 0], up: [0, 0, 1]})"
    )
    viewer_page.evaluate("() => window.threejsViewer._controls.cancelInertia()")
    out = viewer_page.evaluate(
        _TOUCH_JS,
        [
            ["pointerdown", 11, -50, 0],
            ["pointerdown", 12, 50, 0],
            ["pointermove", 11, -100, 0],
            ["pointermove", 12, 100, 0],
        ],
    )
    assert out[0]["state"] == 1  # one finger: rotate
    assert out[1]["state"] == 3  # second finger: pinch
    # Spread from 100 to 200 px: the camera is about half as far from its target.
    assert out[3]["dist"] == pytest.approx(out[1]["dist"] / 2, rel=0.05)

    before = viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.toArray()"
    )
    viewer_page.evaluate(
        _TOUCH_JS, [["pointermove", 11, -100, 80], ["pointermove", 12, 100, 80]]
    )
    for _ in range(30):  # let pan damping drain
        viewer_page.evaluate("() => window.threejsViewer._controls.update()")
        frames(viewer_page, 1)
    after = viewer_page.evaluate(
        "() => window.threejsViewer._controls.target.toArray()"
    )
    assert after != pytest.approx(before, abs=1e-3), "a two-finger drag must pan"

    out = viewer_page.evaluate(
        _TOUCH_JS, [["pointerup", 12, 100, 80], ["pointermove", 11, -90, 80]]
    )
    c = "window.threejsViewer._controls"
    assert out[0]["state"] == 1, "the remaining finger rotates"
    assert viewer_page.evaluate(f"() => {c}._activePointerId") == 11
    viewer_page.evaluate(_TOUCH_JS, [["pointerup", 11, -90, 80]])
    assert viewer_page.evaluate(f"() => {c}.isDragging()") is False
    assert viewer_page.evaluate(f"() => {c}._touches.size") == 0


@pytest.mark.browser
def test_touch_pinch_zooms_ortho_camera(viewer_client, viewer_page):
    """Under an orthographic projection a pinch changes the camera zoom."""
    viewer_page.evaluate("() => window.threejsViewer._switchCamera(true)")
    frames(viewer_page)
    z0 = viewer_page.evaluate("() => window.threejsViewer._camera.zoom")
    viewer_page.evaluate(
        _TOUCH_JS,
        [
            ["pointerdown", 11, -50, 0],
            ["pointerdown", 12, 50, 0],
            ["pointermove", 12, 150, 0],
            ["pointerup", 12, 150, 0],
            ["pointerup", 11, -50, 0],
        ],
    )
    z1 = viewer_page.evaluate("() => window.threejsViewer._camera.zoom")
    assert z1 == pytest.approx(z0 * 2, rel=0.05)


_TOUCH_AT_JS = """
(steps) => {
    const el = window.threejsViewer._renderer.domElement;
    for (const [type, id, x, y] of steps) {
        (type === 'pointerdown' ? el : window).dispatchEvent(new PointerEvent(type, {
            pointerId: id, pointerType: 'touch', isPrimary: id === 21, button: 0,
            buttons: type === 'pointerup' ? 0 : 1, clientX: x, clientY: y, bubbles: true }));
    }
}
"""


@pytest.mark.browser
def test_touch_pinch_never_fires_an_object_click(viewer_client, viewer_page):
    """A pinch whose second finger stays still on an object and lifts first is
    not a click, for the JS hook or for Python; a one-finger tap still is."""
    proj = _object_click_setup(viewer_client, viewer_page)
    clicks = []
    viewer_client.on_object_click(clicks.append)
    _wait_for(viewer_page, "() => window.threejsViewer._objectClickEnabled === true")
    viewer_page.evaluate(
        "() => { window.__clicks = [];"
        " window.threejsViewer.onObjectClick((p) => window.__clicks.push(p.id)); }"
    )
    x, y = proj["x"], proj["y"]
    viewer_page.evaluate(
        _TOUCH_AT_JS,
        [
            ["pointerdown", 21, x - 60, y],
            ["pointerdown", 22, x, y],
            ["pointermove", 21, x - 120, y],
            ["pointerup", 22, x, y],
            ["pointerup", 21, x - 120, y],
        ],
    )
    settle(viewer_client)
    assert viewer_page.evaluate("() => window.__clicks") == []
    assert not _wait_until(lambda: bool(clicks), timeout=0.4), clicks

    # The same synthetic touch path still produces a click for a single tap.
    viewer_page.evaluate(
        _TOUCH_AT_JS, [["pointerdown", 21, x, y], ["pointerup", 21, x, y]]
    )
    assert viewer_page.evaluate("() => window.__clicks") == ["box"]
    assert _wait_until(lambda: len(clicks) == 1), "a tap no longer reaches Python"


@pytest.mark.browser
def test_viewer_controls_have_accessible_names_and_states(viewer_client, viewer_page):
    """Every panel input has a name, switches say so, and segmented and loop
    buttons expose their selection through aria-pressed (#338)."""
    unnamed = viewer_page.evaluate(
        "() => [...window.threejsViewer.el.querySelectorAll('input, select')]"
        " .filter(el => !el.getAttribute('aria-label') && !el.labels?.length"
        "   && !el.getAttribute('aria-labelledby'))"
        " .map(el => el.className)"
    )
    assert unnamed == []
    switches = viewer_page.evaluate(
        "() => [...window.threejsViewer.el.querySelectorAll('.tjsv-switch-input')]"
        " .map(el => el.getAttribute('role'))"
    )
    assert switches and set(switches) == {"switch"}

    pressed_js = (
        "() => { const el = window.threejsViewer.el;"
        " return {axis: [...el.querySelectorAll('.clip-axis-buttons button')]"
        "   .map(b => b.getAttribute('aria-pressed')),"
        "  single: el.querySelector('.tjsv-clip-mode-single').getAttribute('aria-pressed'),"
        "  slab: el.querySelector('.tjsv-clip-mode-slab').getAttribute('aria-pressed'),"
        "  loop: el.querySelector('.tjsv-btn-loop').getAttribute('aria-pressed'),"
        "  clip: el.querySelector('.tjsv-clip-enabled').getAttribute('aria-checked')}; }"
    )
    before = viewer_page.evaluate(pressed_js)
    assert before["axis"] == ["true", "false", "false", "false", "false", "false"]
    assert (before["single"], before["slab"], before["loop"]) == (
        "true",
        "false",
        "true",
    )
    viewer_page.evaluate(
        "() => window.threejsViewer.el.querySelector('[data-axis=\"z-\"]').click()"
    )
    axis = viewer_page.evaluate(pressed_js)["axis"]
    assert axis == ["false", "false", "false", "false", "false", "true"]
    viewer_page.evaluate(
        "() => { const el = window.threejsViewer.el;"
        " el.querySelector('.tjsv-clip-mode-slab').click();"
        " el.querySelector('.tjsv-btn-loop').click();"
        " el.querySelector('.tjsv-clip-enabled').click(); }"
    )
    after = viewer_page.evaluate(pressed_js)
    assert (after["single"], after["slab"], after["loop"]) == ("false", "true", "false")
    assert after["clip"] != before["clip"]


@pytest.mark.browser
def test_menu_items_expose_state_to_assistive_tech(viewer_client, viewer_page):
    """Client menu toggles are switches, segmented buttons carry aria-pressed,
    and select and segmented controls are named after their item label."""
    viewer_page.evaluate(
        "() => window.threejsViewer.addMenu({id: 'a11y', label: 'A11y', mode: 'panel', items: ["
        " {type: 'toggle', id: 't', label: 'Grid', checked: true},"
        " {type: 'segmented', id: 's', label: 'Side', options: ['left', 'right'], value: 'right'},"
        " {type: 'select', id: 'sel', label: 'Units', options: ['mm', 'm'], value: 'mm'}]})"
    )
    info = viewer_page.evaluate(
        "() => { const r = document.querySelector('[data-menu=a11y]');"
        " const t = r.querySelector('[data-item=t]');"
        " const s = r.querySelector('[data-item=s] .tjsv-segmented');"
        " return {role: t.getAttribute('role'), checked: t.getAttribute('aria-checked'),"
        "  seg: [...s.querySelectorAll('.tjsv-seg-btn')].map(b => b.getAttribute('aria-pressed')),"
        "  segName: s.getAttribute('aria-label'),"
        "  selName: r.querySelector('[data-item=sel] select').getAttribute('aria-label')}; }"
    )
    assert info == {
        "role": "switch",
        "checked": "true",
        "seg": ["false", "true"],
        "segName": "Side",
        "selName": "Units",
    }


@pytest.mark.browser
def test_render_loop_stops_while_scrolled_off_screen(viewer_client, viewer_page):
    """Scrolled out of view the loop stops without reporting a pause and the
    viewer keeps its size; back in view it runs again, unless pause() was
    called meanwhile, which a visibility change never overrides."""
    result = viewer_page.evaluate(
        "async () => {"
        " const v = window.threejsViewer;"
        " const until = async (f) => { for (let i = 0; i < 100 && !f(); i++)"
        "   await new Promise(r => setTimeout(r, 20)); return f(); };"
        " document.documentElement.style.overflow = 'auto';"
        " document.body.style.overflow = 'visible'; document.body.style.height = '400vh';"
        " const c = document.getElementById('viewer-container'); c.style.height = '100vh';"
        " const h0 = v.el.getBoundingClientRect().height;"
        " window.scrollTo(0, 3 * innerHeight);"
        " const stopped = await until(() => v._animationFrameId === 0);"
        " const out = {stopped, paused: v.isPaused(),"
        "  height: Math.round(v.el.getBoundingClientRect().height - h0)};"
        " window.scrollTo(0, 0);"
        " out.restarted = await until(() => v._animationFrameId !== 0);"
        " window.scrollTo(0, 3 * innerHeight); await until(() => v._animationFrameId === 0);"
        " v.pause(); window.scrollTo(0, 0);"
        " await until(() => !v._offscreen);"
        " out.heldByPause = v._animationFrameId === 0 && v.isPaused();"
        " v.resume(); out.resumed = v._animationFrameId !== 0;"
        " return out; }"
    )
    assert result == {
        "stopped": True,
        "paused": False,
        "height": 0,
        "restarted": True,
        "heldByPause": True,
        "resumed": True,
    }


@pytest.mark.browser
def test_ui_font_sizes_follow_root_font_size(viewer_client, viewer_page):
    """UI text is sized in rem: identical px at the default 16px root, it
    scales with the user's root font size, and --tjsv-rem pins it again."""
    sizes = viewer_page.evaluate(
        "() => { const el = window.threejsViewer.el;"
        " const read = () => ['.tjsv-rail-panel > .tjsv-menu', '.tjsv-rail-panel > .tjsv-menu-btn']"
        "  .map(q => getComputedStyle(el.querySelector(q)).fontSize);"
        " const base = read();"
        " document.documentElement.style.fontSize = '20px';"
        " const big = read();"
        " el.style.setProperty('--tjsv-rem', '16px');"
        " const pinned = read();"
        " el.style.removeProperty('--tjsv-rem'); document.documentElement.style.fontSize = '';"
        " return {base, big, pinned}; }"
    )
    assert sizes == {
        "base": ["12px", "11px"],
        "big": ["15px", "13.75px"],
        "pinned": ["12px", "11px"],
    }


@pytest.mark.browser
def test_playback_clock_holds_while_off_screen(viewer_client, viewer_page):
    """Playback does not advance while the viewer is scrolled out of view, and
    it resumes from the same time without a jump."""
    _load_long_animation(viewer_client, viewer_page)
    frames(viewer_page, 3)
    viewer_page.evaluate(
        "() => { window.threejsViewer.container.style.transform = 'translateY(-200vh)'; }"
    )
    _wait_for(viewer_page, "() => window.threejsViewer._animationFrameId === 0")
    before = viewer_page.evaluate(_RENDER_STATE_JS)
    # Wall-clock wait on purpose: the gap must exceed the 0.25 s stall cap.
    time.sleep(0.6)
    held = viewer_page.evaluate(_RENDER_STATE_JS)
    assert held["frame"] == before["frame"], "rendered while off-screen"
    assert held["time"] == before["time"], "playback clock ran while off-screen"
    assert held["playing"] is True
    resumed = viewer_page.evaluate(
        """() => new Promise(resolve => {
            const v = window.threejsViewer;
            const original = v._resetFrameClocks;
            const before = v.getAnimationState().time;
            let resetTime = null;
            v._resetFrameClocks = function () {
                original.call(this);
                resetTime = this._lastAnimationUpdate;
            };
            const off = v.onAnimationTime(state => {
                off();
                v._resetFrameClocks = original;
                resolve({reset: resetTime !== null,
                         jump: state.time - before,
                         elapsed: (v._lastAnimationUpdate - resetTime) / 1000});
            });
            v.container.style.transform = '';
        })"""
    )
    assert resumed["reset"], "coming back into view did not reset the playback clock"
    assert resumed["jump"] == pytest.approx(min(resumed["elapsed"], 0.25)), resumed
    frames(viewer_page, 3)
    assert viewer_page.evaluate(_RENDER_STATE_JS)["frame"] > held["frame"]


@pytest.mark.browser
def test_webgl_context_restore_rebuilds_environment_and_shadows(
    viewer_client, viewer_page
):
    """A restore builds a new environment target from the kept cube and marks
    the shadow map for redraw."""
    viewer_client.add_box("ctx_box", width=2, height=2, depth=2, color=0xCC2222)
    settle(viewer_client)
    _wait_for(viewer_page, "() => !!window.threejsViewer._envMap")
    state = viewer_page.evaluate(
        """() => new Promise(resolve => {
            const v = window.threejsViewer;
            const canvas = v._renderer.domElement;
            const ext = v._renderer.getContext().getExtension('WEBGL_lose_context');
            const envBefore = v._envTarget;
            canvas.addEventListener('webglcontextlost', () => {
                v._shadowDirty = false;
                setTimeout(() => ext.restoreContext(), 50);
            }, {once: true});
            // Registered after the viewer's own listener, so it sees what that left.
            canvas.addEventListener('webglcontextrestored', () => resolve({
                newTarget: !!v._envTarget && v._envTarget !== envBefore,
                envMap: v._envMap === v._envTarget.texture,
                shadow: v._shadowDirty,
            }), {once: true});
            ext.loseContext();
        })"""
    )
    assert state == {"newTarget": True, "envMap": True, "shadow": True}


@pytest.mark.browser
def test_webgl_context_loss_stops_loop_and_restore_renders_again(
    viewer_client, viewer_page
):
    """A lost WebGL context stops the loop without reporting a pause; once
    restored the loop runs again and the scene draws as before, environment
    map included."""
    viewer_client.add_box("box", width=2, height=2, depth=2, color=0xCC3333)
    viewer_client.set_camera(position=[6, 6, 4], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 3)
    before = viewer_page.evaluate(_CENTRE_PIXEL_JS)
    lost = viewer_page.evaluate(
        "async () => { const v = window.threejsViewer;"
        " const gl = v._renderer.getContext(), ext = gl.getExtension('WEBGL_lose_context');"
        " const until = async (f) => { for (let i = 0; i < 250 && !f(); i++)"
        "   await new Promise(r => setTimeout(r, 20)); return f(); };"
        " ext.loseContext(); await until(() => v._contextLost);"
        " const out = {stopped: v._animationFrameId === 0, paused: v.isPaused()};"
        " ext.restoreContext();"
        " out.running = await until(() => !v._contextLost && v._animationFrameId !== 0);"
        " out.env = !!v._scene.environment === (v._envEnabled && v._displayQuality !== 'low');"
        " return out; }"
    )
    assert lost == {"stopped": True, "paused": False, "running": True, "env": True}
    frames(viewer_page, 3)
    after = viewer_page.evaluate(_CENTRE_PIXEL_JS)
    assert before[0] > before[2] + 40, before
    assert all(abs(a - b) <= 2 for a, b in zip(after, before)), (before, after)


@pytest.mark.browser
def test_visible_stationary_scene_stops_drawing(viewer_client, viewer_page):
    viewer_client.add_box("idle-box", width=2, height=2, depth=2)
    settle(viewer_client)
    frames(viewer_page, 30)
    frame = "window.threejsViewer._renderer.info.render.frame"
    before = viewer_page.evaluate(frame)
    frames(viewer_page, 10)
    assert viewer_page.evaluate(frame) == before
    viewer_client.set_camera(position=[6, 6, 4], target=[0, 0, 0])
    settle(viewer_client)
    frames(viewer_page, 3)
    assert viewer_page.evaluate(frame) > before

    after_camera = viewer_page.evaluate(frame)
    viewer_client.set_color("idle-box", 0xCC3333)
    settle(viewer_client)
    frames(viewer_page, 3)
    assert viewer_page.evaluate(frame) > after_camera

    _load_long_animation(viewer_client, viewer_page)
    playing = viewer_page.evaluate(_RENDER_STATE_JS)
    frames(viewer_page, 5)
    later = viewer_page.evaluate(_RENDER_STATE_JS)
    assert later["playing"] and later["time"] > playing["time"]
    assert later["frame"] > playing["frame"]
