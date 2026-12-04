"""Adversarial regressions from the Codex (OpenAI) review of PR #321."""

import numpy as np
import pytest

from conftest import frames, settle
from test_clip_caps import (
    _Glb,
    _PIXEL_AT,
    _box_arrays,
    _caps,
    _model_url,
    _png,
    _shown_rgb,
    _textured_box_glb,
    _use_worker,
    _wait_caps,
    _worker_requests,
    _wait_object,
    _wait_settled,
)

pytestmark = pytest.mark.browser


def _clip(client, page, worker, id="m"):
    # A previous iteration may have left clipping enabled. Wait for its cap to
    # disappear so the next render must build one on the selected path.
    client.set_clipping_caps(False)
    settle(client)
    _wait_caps(page, id, 0)
    _use_worker(page, worker)
    before = _worker_requests(page)
    client.set_clipping_caps(True)
    client.set_clipping_plane(normal=[0, 0, 1], distance=0.123, show_helper=False)
    settle(client)
    _wait_caps(page, id, 1)
    assert (_worker_requests(page) > before) is worker, (id, worker)


def _drop(client, id):
    client.delete(id)
    settle(client)


def test_cap_rebuilds_when_position_attribute_is_replaced(viewer_client, viewer_page):
    pos, _, idx = _box_arrays()
    for worker in (False, True):
        id = f"m{int(worker)}"
        viewer_client.add_mesh(id, pos, idx)
        _clip(viewer_client, viewer_page, worker, id)
        assert _caps(viewer_page, id)[0]["area"] == pytest.approx(4), id
        viewer_page.evaluate(
            """(id) => {
            const g = window.threejsViewer.getObject(id).geometry;
            const p = g.getAttribute('position').clone();
            for (let i = 0; i < p.count; i++) p.setX(i, p.getX(i) * 2);
            g.setAttribute('position', p);
        }""",
            id,
        )
        frames(viewer_page)
        _wait_settled(viewer_page)
        assert _caps(viewer_page, id)[0]["area"] == pytest.approx(8), id
        _drop(viewer_client, id)


def test_cap_samples_selected_texture_uv_channel_on_the_worker(
    viewer_client, viewer_page
):
    # The main thread case is test_textured_cap_reads_the_maps_uv_channel_and_skips_clear_texels.
    g = _Glb()
    mesh = g.box_mesh()
    pos, _, _ = _box_arrays()
    prim = g.gltf["meshes"][mesh]["primitives"][0]
    for channel, x in [(0, 0.25), (1, 0.75)]:
        uv = np.tile(np.array([x, 0.5], dtype=np.float32), (len(pos), 1))
        prim["attributes"][f"TEXCOORD_{channel}"] = g.accessor(
            g.view(uv.tobytes()), 5126, len(pos), "VEC2"
        )
    png = _png(16, 16, (32, 32, 32), (224, 208, 192))
    g.gltf["images"] = [{"bufferView": g.view(png), "mimeType": "image/png"}]
    g.gltf["textures"] = [{"source": 0}]
    g.gltf["materials"] = [
        {"pbrMetallicRoughness": {"baseColorTexture": {"index": 0, "texCoord": 1}}}
    ]
    prim["material"] = 0
    viewer_client.add_model_binary("m", g.bytes([g.node(mesh=mesh)]), "glb")
    _clip(viewer_client, viewer_page, True)
    frames(viewer_page)
    assert _shown_rgb(viewer_page, "m") == pytest.approx([224, 208, 192], abs=2)


@pytest.mark.parametrize("vertex_colors", [False, True])
def test_cap_texture_rebake_reuses_color_buffer(
    viewer_client, viewer_page, vertex_colors
):
    viewer_client.set_camera(position=[0, 0, -6], target=[0, 0, 0], up=[0, 1, 0])
    viewer_client.add_model_binary(
        "m", _textured_box_glb(_png(8, 8, (32, 64, 96), (224, 96, 32))), "glb"
    )
    settle(viewer_client)
    _wait_object(viewer_page, "m")
    viewer_page.evaluate(
        """useColors => {
        const v = window.threejsViewer;
        v.getObject('m').traverse(n => {
            if (!n.isMesh) return;
            n.material.map.repeat.set(0, 0);
            n.material.map.offset.set(0.25, 0.5);
            if (useColors) {
                const color = n.geometry.getAttribute('position').clone();
                color.array.fill(0.5);
                n.geometry.setAttribute('color', color);
                n.material.vertexColors = true;
                n.material.needsUpdate = true;
            }
        });
        v.requestRender();
    }""",
        vertex_colors,
    )
    _clip(viewer_client, viewer_page, False)
    frames(viewer_page)
    pixel = viewer_page.evaluate("""() => {
        const r = window.threejsViewer._renderer.domElement.getBoundingClientRect();
        return {x:Math.floor(r.x + r.width/2), y:Math.floor(r.y + r.height/2), width:1, height:1};
    }""")
    before = viewer_page.screenshot(clip=pixel)
    linear = viewer_page.evaluate("""() => {
        let result;
        window.threejsViewer.getObject('m').traverse(n => {
            if (n.userData.__clipCap) result = Array.from(n.geometry.getAttribute('color').array.slice(0, 3));
        });
        return result;
    }""")
    expected = [((v / 255 + 0.055) / 1.055) ** 2.4 for v in (32, 64, 96)]
    assert linear == pytest.approx(
        np.array(expected) * (0.5 if vertex_colors else 1), rel=1e-5
    )
    viewer_page.evaluate("""() => {
        const root = window.threejsViewer.getObject('m');
        root.traverse(n => {
            if (n.userData.__clipCap) {
                window.reviewCap = n;
                window.reviewCapColor = n.geometry.getAttribute('color');
                window.reviewBake = n.userData.__regionBakeAt;
            }
            else if (n.isMesh) n.material.map.offset.x = 0.75;
        });
        window.threejsViewer.requestRender();
    }""")
    # Rebaking is intentionally throttled to 250 ms. Wait for its state change.
    viewer_page.wait_for_function(
        "() => window.reviewCap.userData.__regionBakeAt > window.reviewBake"
    )
    assert viewer_page.evaluate("""() => {
        let same = false;
        window.threejsViewer.getObject('m').traverse(n => {
            if (n.userData.__clipCap) same = n.geometry.getAttribute('color') === window.reviewCapColor;
        });
        return same;
    }""")

    frames(viewer_page)
    assert viewer_page.screenshot(clip=pixel) != before
    if vertex_colors:
        restored = viewer_page.evaluate("""() => {
            window.threejsViewer._clipCaps._bakeRegionColors(window.reviewCap, [{}]);
            return Array.from(window.reviewCap.geometry.getAttribute('color').array.slice(0, 3));
        }""")
        assert restored == pytest.approx([0.5] * 3)


def test_clones_with_different_maps_reuse_worker_sources(viewer_client, viewer_page):
    url = _model_url(
        viewer_client, "/review_clone.glb", _textured_box_glb(_png(8, 8, (32, 64, 96)))
    )
    viewer_client.add_model("m", url, format="glb")
    viewer_client.add_model("plain", url, format="glb", position=[3, 0, 0])
    settle(viewer_client)
    _wait_object(viewer_page, "m")
    _wait_object(viewer_page, "plain")
    viewer_page.evaluate("""() => window.threejsViewer.getObject('plain').traverse(n => {
        if (n.isMesh) { n.material.map = null; n.material.needsUpdate = true; }
    })""")
    _clip(viewer_client, viewer_page, True)
    _wait_caps(viewer_page, "plain", 1)
    sent = viewer_page.evaluate("() => window.threejsViewer._clipCaps.sourcesSent")
    for distance in [0.25, 0.5, 0.75]:
        viewer_client.set_clipping_plane(
            normal=[0, 0, 1], distance=distance, show_helper=False
        )
        settle(viewer_client)
        frames(viewer_page)
        _wait_settled(viewer_page)
    assert (
        viewer_page.evaluate("() => window.threejsViewer._clipCaps.sourcesSent") == sent
    )


def test_touching_sheet_does_not_disable_solid_cap_on_the_worker(
    viewer_client, viewer_page
):
    # The main thread case is merged1 in test_mesh_cap_tolerates_small_holes_per_part.
    pos, _, idx = _box_arrays()
    # The sheet shares exactly one corner with the box and crosses the cut.
    sheet = np.array([[1, 1, 1], [3, 1, 1], [3, 2, -1], [1, 2, -1]], dtype=np.float32)
    viewer_client.add_mesh(
        "m",
        np.concatenate([pos, sheet]),
        np.concatenate([idx, np.array([0, 1, 2, 0, 2, 3]) + len(pos)]).astype(
            np.uint32
        ),
    )
    _use_worker(viewer_page, True)
    viewer_client.set_clipping_caps(True)
    viewer_client.set_clipping_plane(
        normal=[0, 0, 1], distance=0.123, show_helper=False
    )
    settle(viewer_client)
    frames(viewer_page)
    _wait_settled(viewer_page)
    caps = _caps(viewer_page, "m")
    assert len(caps) == 1
    assert caps[0]["area"] == pytest.approx(4)


def test_overlapping_boxes_both_keep_their_cap(viewer_client, viewer_page):
    pos, _, idx = _box_arrays()
    cases = [
        (worker, offset, reversed_winding)
        for worker in (False, True)
        for offset in ([1, 0.5, 0], [1, 0, 0])
        for reversed_winding in (False, True)
    ]
    for k, (worker, offset, reversed_winding) in enumerate(cases):
        id = f"m{k}"
        tri = idx.reshape(-1, 3)[:, ::-1].ravel() if reversed_winding else idx
        other = pos + np.array(offset, dtype=np.float32)
        viewer_client.add_mesh(
            id, np.concatenate([pos, other]), np.concatenate([tri, tri + len(pos)])
        )
        _clip(viewer_client, viewer_page, worker, id)
        # Each solid keeps its full region; the shared area is drawn twice, not lost.
        cap = _caps(viewer_page, id)[0]
        assert cap["area"] == pytest.approx(8), cases[k]
        assert cap["dist"][0] < 1e-5, cases[k]
        _drop(viewer_client, id)


def test_overlapping_cap_preserves_holes_and_vertex_colors(viewer_client, viewer_page):
    outer, _, oi = _box_arrays(2)
    inner, _, ii = _box_arrays(1)
    plug, _, pi = _box_arrays(1)
    plug += np.array([1, 0.25, 0], dtype=np.float32)
    pos = np.concatenate([outer, inner, plug])
    idx = np.concatenate(
        [
            oi,
            ii.reshape(-1, 3)[:, ::-1].ravel() + len(outer),
            pi + len(outer) + len(inner),
        ]
    )
    # The uncovered hole must remain empty. The plug overlaps filled area, so
    # without polygon booleans it is not drawn, including its part in the hole.
    colors = np.zeros_like(pos)
    colors[:, 0] = (pos[:, 0] + 2) / 4
    colors[:, 1] = 0.5
    for worker in (False, True):
        id = f"m{int(worker)}"
        viewer_client.add_mesh(id, pos, idx, colors=colors)
        _clip(viewer_client, viewer_page, worker, id)
        cap = _caps(viewer_page, id)[0]
        assert cap["area"] == pytest.approx(12), id
        error = viewer_page.evaluate(
            """(id) => {
            const cap = window.threejsViewer.getObject(id).userData.__clipCapState.caps[0];
            const p = cap.geometry.getAttribute('position'), c = cap.geometry.getAttribute('color');
            let e = 0;
            for (let i = 0; i < p.count; i++) e = Math.max(e, Math.abs(c.getX(i) - (p.getX(i) + 2) / 4));
            return e;
        }""",
            id,
        )
        # add_mesh quantizes input RGB to bytes.
        assert error <= 1 / 255 + 1e-6, id
        _drop(viewer_client, id)


def test_cap_rebuilds_when_group_assignments_change(viewer_client, viewer_page):
    glb = _textured_box_glb(_png(8, 8, (32, 64, 96)))
    for worker in (False, True):
        id = f"m{int(worker)}"
        viewer_client.add_model_binary(id, glb, "glb")
        settle(viewer_client)
        _wait_object(viewer_page, id)
        viewer_page.evaluate(
            """(id) => window.threejsViewer.getObject(id).traverse(n => {
            if (!n.isMesh || n.userData.__clipCap) return;
            const other = n.material.clone();
            other.map = n.material.map.clone();
            const canvas = document.createElement('canvas'); canvas.width = canvas.height = 8;
            const ctx = canvas.getContext('2d'); ctx.fillStyle = '#d0a040'; ctx.fillRect(0, 0, 8, 8);
            other.map.source = new n.material.map.source.constructor(canvas); other.map.needsUpdate = true;
            n.material = [n.material, other];
            n.geometry.clearGroups(); n.geometry.addGroup(0, n.geometry.index.count, 0);
        })""",
            id,
        )
        _clip(viewer_client, viewer_page, worker, id)
        frames(viewer_page)
        assert _shown_rgb(viewer_page, id) == pytest.approx([32, 64, 96], abs=2), id
        viewer_page.evaluate(
            """(id) => window.threejsViewer.getObject(id).traverse(n => {
            if (n.isMesh && !n.userData.__clipCap) n.geometry.groups[0].materialIndex = 1;
        })""",
            id,
        )
        frames(viewer_page)
        _wait_settled(viewer_page)
        frames(viewer_page)
        assert _shown_rgb(viewer_page, id) == pytest.approx([208, 160, 64], abs=2), id
        _drop(viewer_client, id)


@pytest.mark.parametrize("worker", [False, True])
def test_cap_wireframe_cycle_rebuild_and_disposal(viewer_client, viewer_page, worker):
    pos, _, idx = _box_arrays()
    viewer_client.add_mesh("m", pos, idx)
    _clip(viewer_client, viewer_page, worker)
    # Real M-key events: wire-only must keep caps, solid+wire must include them.
    for mode in (1, 2):
        viewer_page.evaluate("""() => window.threejsViewer.container.dispatchEvent(
            new KeyboardEvent('keydown', {key:'m',code:'KeyM',bubbles:true}))""")
        frames(viewer_page)
        _wait_settled(viewer_page)
        assert viewer_page.evaluate(
            """mode => {
            const caps = window.threejsViewer.getObject('m').userData.__clipCapState?.caps;
            return caps?.length === 1 && caps.every(c => c.visible &&
                (mode === 1 ? c.material.wireframe : !c.material.wireframe &&
                c.userData.wireframeOverlay?.visible &&
                c.userData.wireframeOverlay.geometry === c.geometry &&
                c.userData.wireframeOverlay.material.clippingPlanes.length === 0));
        }""",
            mode,
        )
    viewer_page.evaluate("""() => {
        const cap = window.threejsViewer.getObject('m').userData.__clipCapState.caps[0];
        window.oldCapGeometry = cap.geometry;
        window.capOverlayMaterial = cap.userData.wireframeOverlay.material;
        window.overlayDisposed = 0;
        window.capOverlayMaterial.addEventListener('dispose', () => window.overlayDisposed++);
    }""")
    viewer_client.set_clipping_slab(normal=[0, 0, 1], center=0.1, thickness=0.5)
    settle(viewer_client)
    frames(viewer_page)
    _wait_settled(viewer_page)
    assert viewer_page.evaluate("""() => {
        const caps = window.threejsViewer.getObject('m').userData.__clipCapState.caps;
        return caps.length === 2 && caps.every(c => c.geometry !== window.oldCapGeometry &&
            c.userData.wireframeOverlay?.visible && c.userData.wireframeOverlay.geometry === c.geometry &&
            c.userData.wireframeOverlay.material.clippingPlanes.length === 1);
    }""")
    viewer_client.set_clipping_caps(False)
    settle(viewer_client)
    frames(viewer_page)
    assert viewer_page.evaluate("window.overlayDisposed") == 1


def test_cap_rebuilds_when_interleaved_data_is_replaced(viewer_client, viewer_page):
    g = _Glb()
    mesh = g.box_mesh("interleaved")
    glb = g.bytes([g.node(mesh=mesh)])
    for worker in (False, True):
        id = f"m{int(worker)}"
        viewer_client.add_model_binary(id, glb, "glb")
        _clip(viewer_client, viewer_page, worker, id)
        assert _caps(viewer_page, id)[0]["area"] == pytest.approx(4), id
        viewer_page.evaluate(
            """(id) => window.threejsViewer.getObject(id).traverse(n => {
            if (!n.isMesh || n.userData.__clipCap) return;
            const p = n.geometry.getAttribute('position');
            const previous = p.data;
            p.data = new previous.constructor(previous.array.slice(), previous.stride);
            for (let i=0; i<p.count; i++) p.setX(i,p.getX(i)*2);
        })""",
            id,
        )
        frames(viewer_page)
        _wait_settled(viewer_page)
        assert _caps(viewer_page, id)[0]["area"] == pytest.approx(8), id
        _drop(viewer_client, id)


def test_coplanar_caps_have_stable_winner(viewer_client, viewer_page):
    pos, _, idx = _box_arrays()
    angle = 0.37
    rotated = pos.copy()
    rotated[:, 0] = pos[:, 0] * np.cos(angle) - pos[:, 1] * np.sin(angle)
    rotated[:, 1] = pos[:, 0] * np.sin(angle) + pos[:, 1] * np.cos(angle)
    viewer_client.set_sun(enabled=False)
    viewer_client.set_clipping_caps(True)
    viewer_client.set_clipping_slab(
        normal=[0, 0, 1], center=0, thickness=0.4, show_helper=False
    )
    for worker in (False, True):
        _use_worker(viewer_page, worker)
        viewer_client.add_mesh("first", pos, idx, color=0xFF0000)
        viewer_client.add_mesh("last", rotated, idx, color=0x0000FF)
        settle(viewer_client)
        frames(viewer_page)
        _wait_settled(viewer_page)
        for x in (-2, -0.01, 0.01, 2):
            viewer_client.set_camera(
                position=[x, -3, 8], target=[0, 0, 0], up=[0, 1, 0]
            )
            settle(viewer_client)
            frames(viewer_page, 3)
            for px in (-0.4, 0, 0.4):
                for py in (-0.4, 0, 0.4):
                    rgb = viewer_page.evaluate(_PIXEL_AT, [px, py, 0.2])
                    assert rgb[2] > 80 and rgb[2] > 2 * rgb[0], (worker, x, px, py, rgb)
        viewer_client.delete("first")
        _drop(viewer_client, "last")


def _box_at(x0, x1, y0, y1, z0=-1.0, z1=1.0):
    pos, _, idx = _box_arrays()
    p = pos.copy()
    for axis, (lo, hi) in enumerate(((x0, x1), (y0, y1), (z0, z1))):
        p[:, axis] = np.where(pos[:, axis] > 0, hi, lo)
    return p, idx


def test_many_capped_meshes_keep_cap_bias_small(viewer_client, viewer_page):
    # A depth bias ranked over every mesh in the scene grew to world units in
    # ortho and drew the cap of the box behind through the front box's face.
    client, page = viewer_client, viewer_page
    client.set_sun(enabled=False)
    client.add_mesh("a", *_box_at(-1, 1, -1, 0), color=0xFF0000)
    for k in range(300):
        x = 40 + k * 0.01
        client.add_mesh(f"f{k}", *_box_at(x, x + 0.005, 0, 0.005), color=0x00FF00)
    client.add_mesh("z", *_box_at(-1, 1, 0.05, 1.05), color=0x0000FF)
    client.set_clipping_caps(True)
    client.set_clipping_plane(normal=[0, 0, 1], distance=0.123, show_helper=False)
    settle(client)
    for ortho in (False, True):
        if ortho:
            page.evaluate("() => window.threejsViewer._switchCamera(true)")
        client.set_camera(position=[0, -20, 3], target=[0, 0, 0.123], up=[0, 0, 1])
        settle(client)
        frames(page, 4)
        _wait_settled(page)
        frames(page, 2)
        # The plane keeps z > 0.123; sample the front face of the box in front.
        for z in np.linspace(0.15, 0.95, 17):
            for x in (-0.6, 0, 0.6):
                rgb = page.evaluate(_PIXEL_AT, [x, -1.0, float(z)])
                assert rgb[0] > 80 and rgb[2] < rgb[0] / 2, (ortho, x, z, rgb)


def _grouped_boxes(client, page):
    pos, _, idx = _box_arrays(0.7)
    client.add_mesh(
        "groups",
        np.concatenate([pos + [x, 0, 0] for x in (-2, 0, 2)]),
        np.concatenate([idx + i * len(pos) for i in range(3)]),
    )
    settle(client)
    page.evaluate("""() => {
        const v = window.threejsViewer, T = window.tjsv.THREE;
        const obj = v.getObject('groups'), g = obj.geometry;
        const canvas = document.createElement('canvas');
        canvas.width = 4; canvas.height = 2;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ff0000'; ctx.fillRect(0,0,2,2);
        ctx.fillStyle = '#0000ff'; ctx.fillRect(2,0,2,2);
        const first = new T.CanvasTexture(canvas), second = first.clone();
        second.channel = 1;
        const base = obj.material;
        obj.material = [base, base.clone(), base.clone()];
        obj.material[0].map = first; obj.material[1].map = second;
        obj.material[0].color.setHex(0xffffff); obj.material[1].color.setHex(0xffffff);
        obj.material[2].color.setHex(0x00ff00);
        for (const [channel,u] of [['uv',0.25],['uv1',0.75]]) {
            const uv = new Float32Array(g.attributes.position.count * 2);
            for (let i=0; i<uv.length; i+=2) { uv[i]=u; uv[i+1]=0.5; }
            g.setAttribute(channel, new T.BufferAttribute(uv,2));
        }
        g.clearGroups();
        for (let i=0; i<3; i++) g.addGroup(i*36,36,i);
        for (const m of obj.material) m.needsUpdate = true;
        v.requestShadowUpdate();
    }""")


@pytest.mark.parametrize("worker", [False, True])
def test_grouped_caps_use_each_material_uv_and_factor(
    viewer_client, viewer_page, worker
):
    _grouped_boxes(viewer_client, viewer_page)
    _clip(viewer_client, viewer_page, worker, "groups")
    result = viewer_page.evaluate("""() => {
        const v = window.threejsViewer, mesh = v.getObject('groups');
        const cap = mesh.children.find(c => c.userData.__clipCap);
        const colors = [], pos = cap.geometry.attributes.position, col = cap.geometry.attributes.color;
        for (let i=0; i<pos.count; i++) {
            const box = Math.round(pos.getX(i)/2)+1;
            colors[box] = [col.getX(i),col.getY(i),col.getZ(i)];
        }
        const tex = mesh.material[0].map, version = tex.userData.__capPixelsVersion;
        cap.userData.__regionBakeAt = performance.now();
        tex.needsUpdate = true;
        v._clipCaps._bakeRegionColors(cap, mesh.material);
        return {colors, skippedReadback: tex.userData.__capPixelsVersion === version};
    }""")
    assert result["colors"] == [[1, 0, 0], [0, 0, 1], [0, 1, 0]]
    assert result["skippedReadback"]

    viewer_page.evaluate("""() => {
        const v = window.threejsViewer, mesh = v.getObject('groups');
        mesh.geometry.deleteAttribute('uv');
        mesh.geometry.deleteAttribute('uv1');
        mesh.material.forEach((m, i) => {
            m.map = null;
            m.color.setHex([0xff0000, 0x0000ff, 0x00ff00][i]);
            m.needsUpdate = true;
        });
        v.requestShadowUpdate();
    }""")
    viewer_page.wait_for_function("""() => {
        const cap = window.threejsViewer.getObject('groups').children.find(c => c.userData.__clipCap);
        const regions = cap?.userData.__regions;
        if (!regions?.rmat || regions.ruv || !cap.material.vertexColors) return false;
        const {position, color} = cap.geometry.attributes;
        return Array.from({length:position.count}, (_, i) => {
            const box = Math.round(position.getX(i)/2)+1;
            return color.getX(i) === Number(box === 0) && color.getY(i) === Number(box === 2)
                && color.getZ(i) === Number(box === 1);
        }).every(Boolean);
    }""")
