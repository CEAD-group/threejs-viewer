"""Tests for per-channel interpolation (linear vs hold)."""

import numpy as np
import pytest

from conftest import frames, settle
from threejs_viewer import Animation, Frame


# --- Python API unit tests ---


def test_add_channel_default_interpolation_is_linear():
    """Every channel defaults to linear regardless of name."""
    anim = Animation()
    anim.set_frame_times(np.linspace(0, 1, 2))
    anim.add_channel(
        "draw_ranges",
        ["m1"],
        np.array([[0.0], [1.0]], dtype=np.float32),
        dtype="float32",
        stride=1,
    )
    assert anim._channels[0].interpolation == "linear"


def test_add_channel_hold_override():
    """add_channel accepts a per-channel 'hold' override."""
    anim = Animation()
    anim.set_frame_times(np.linspace(0, 1, 2))
    anim.add_channel(
        "draw_ranges",
        ["m1"],
        np.array([[0.0], [1.0]], dtype=np.float32),
        dtype="float32",
        stride=1,
        interpolation="hold",
    )
    assert anim._channels[0].interpolation == "hold"


def test_add_channel_invalid_interpolation_raises():
    """Unknown interpolation modes are rejected."""
    anim = Animation()
    with pytest.raises(ValueError, match="interpolation"):
        anim.add_channel(
            "draw_ranges",
            ["m1"],
            np.array([[0.0], [1.0]], dtype=np.float32),
            interpolation="cubic",
        )


def test_convenience_setters_default_to_linear():
    """All set_*_data convenience wrappers default to linear."""
    anim = Animation()
    mats = np.tile(np.eye(4, dtype=np.float32).flatten(), (2, 1, 1)).reshape(2, 1, 16)
    anim.set_transform_data(["b1"], mats)
    anim.set_draw_range_data(["b1"], np.array([[0.0], [1.0]], dtype=np.float32))
    anim.set_clip_time_data(["b1"], np.array([[0.0], [1.0]], dtype=np.float32))
    anim.set_camera_position(np.array([[0, 0, 0], [1, 1, 1]], dtype=np.float32))
    anim.set_camera_target(np.array([[0, 0, 0], [1, 1, 1]], dtype=np.float32))
    for ch in anim._channels:
        assert ch.interpolation == "linear", f"{ch.name} should default to linear"


def test_set_clip_time_data_hold_override():
    """set_clip_time_data accepts an explicit 'hold' for frame-accurate seeks."""
    anim = Animation()
    anim.set_clip_time_data(
        ["g1"],
        np.array([[0.0], [1.0]], dtype=np.float32),
        interpolation="hold",
    )
    assert anim._channels[0].interpolation == "hold"


# --- Browser integration: each channel kind at the midpoint ---


def _load_and_seek_to_midpoint(client, page, anim):
    """Load *anim* paused, then apply the frame at half its duration."""
    client.load_animation(anim, autoplay=False)
    settle(client)
    page.evaluate(
        """() => {
            const v = window.threejsViewer;
            v._animationTime = 0.5 * v._animation.duration;
            const { index, t } = v._getFrameAtTime(v._animationTime);
            v._applyFrame(index, t);
        }"""
    )
    frames(page)


def _make_grid_mesh():
    """Return (positions, indices) for a 100-triangle flat grid.

    Used so that draw_range midpoint (0.5) snaps cleanly to a valid integer
    index count (50 out of 100 triangles, 150/300 indices = 0.5 exactly).
    """
    n_tris = 100
    positions = np.zeros((n_tris * 3, 3), dtype=np.float32)
    for i in range(n_tris):
        positions[i * 3 + 0] = [i, 0, 0]
        positions[i * 3 + 1] = [i + 1, 0, 0]
        positions[i * 3 + 2] = [i, 1, 0]
    indices = np.arange(n_tris * 3, dtype=np.uint32)
    return positions, indices


def _object_rgb(page, object_id):
    """Return the first material's colour of an object as (r, g, b) bytes."""
    hex_ = page.evaluate(
        """(id) => {
            const v = window.threejsViewer;
            const obj = v._objects.get(id);
            if (!obj) return null;
            let hex = null;
            obj.traverse(c => {
                if (hex !== null || !c.material) return;
                const mats = Array.isArray(c.material) ? c.material : [c.material];
                for (const m of mats) { if (m.color) { hex = m.color.getHex(); return; } }
            });
            return hex;
        }""",
        object_id,
    )
    return (hex_ >> 16) & 0xFF, (hex_ >> 8) & 0xFF, hex_ & 0xFF


def _binary_anim(name, ids, values, dtype, transform_ids=(), **kwargs):
    """Two frames, one binary channel, plus identity transforms that drive playback."""
    anim = Animation(loop=False)
    anim.set_frame_times(np.array([0.0, 1.0]))
    anim.add_channel(
        name, ids, np.array(values, dtype=dtype), dtype=dtype, stride=1, **kwargs
    )
    if transform_ids:
        identity = np.tile(
            np.eye(4, dtype=np.float32).flatten(), (2, len(transform_ids), 1)
        )
        anim.set_transform_data(list(transform_ids), identity)
    return anim


@pytest.mark.browser
def test_json_frames_lerp_at_the_midpoint(viewer_client, viewer_page):
    """The JSON Frame path lerps draw ranges, transforms and colours."""
    positions, indices = _make_grid_mesh()
    viewer_client.add_mesh("m1", positions, indices)
    viewer_client.add_box("b1")
    viewer_client.add_box("jc1")
    settle(viewer_client)
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    translated = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 0, 0, 1]
    anim = Animation(
        frames=[
            Frame(
                time=0.0,
                transforms={"b1": identity},
                draw_ranges={"m1": 0.0},
                colors={"jc1": 0xFF0000},
            ),
            Frame(
                time=1.0,
                transforms={"b1": translated},
                draw_ranges={"m1": 1.0},
                colors={"jc1": 0x0000FF},
            ),
        ],
        loop=False,
    )
    _load_and_seek_to_midpoint(viewer_client, viewer_page, anim)

    # 100 triangles x 0.5 = 50 tris = 150/300 indices = 0.5 exactly.
    dr = viewer_client.query_scene()["objects"]["m1"]["drawRange"]
    assert abs(dr - 0.5) < 0.02, f"expected ~0.5, got {dr}"
    x = viewer_page.evaluate(
        """() => {
            const obj = window.threejsViewer._objects.get('b1');
            obj.updateMatrixWorld(true);
            return obj.matrixWorld.elements[12];
        }"""
    )
    assert abs(x - 5.0) < 0.1, f"expected ~5.0 at midpoint, got {x}"
    r, _, b = _object_rgb(viewer_page, "jc1")
    assert abs(r - 127) <= 1 and abs(b - 127) <= 1, (r, b)


@pytest.mark.browser
def test_binary_channels_at_the_midpoint(viewer_client, viewer_page):
    """Binary channels: hold draw range, RGB and colormap colour lerps, and
    visibility that holds even when asked to interpolate linearly."""
    positions, indices = _make_grid_mesh()
    viewer_client.add_mesh("m2", positions, indices)
    for id_ in ("cb1", "cb2", "vb1"):
        viewer_client.add_box(id_)
    settle(viewer_client)

    hold = _binary_anim(
        "draw_ranges", ["m2"], [[0.0], [1.0]], "float32", interpolation="hold"
    )
    _load_and_seek_to_midpoint(viewer_client, viewer_page, hold)
    dr = viewer_client.query_scene()["objects"]["m2"]["drawRange"]
    assert dr < 0.05, f"expected ~0.0 under hold mode, got {dr}"

    # Red to blue lerps component-wise in 8-bit RGB.
    rgb = _binary_anim(
        "colors", ["cb1"], [[0xFF0000], [0x0000FF]], "uint32", transform_ids=["cb1"]
    )
    _load_and_seek_to_midpoint(viewer_client, viewer_page, rgb)
    r, g, b = _object_rgb(viewer_page, "cb1")
    assert abs(r - 127) <= 1 and g == 0 and abs(b - 127) <= 1, (r, g, b)

    # Palette indices lerp between palette entries, red to green.
    palette = _binary_anim(
        "colors",
        ["cb2"],
        [[0], [1]],
        "uint8",
        transform_ids=["cb2"],
        metadata={"colormap": [0xFF0000, 0x00FF00]},
    )
    _load_and_seek_to_midpoint(viewer_client, viewer_page, palette)
    r, g, b = _object_rgb(viewer_page, "cb2")
    assert abs(r - 127) <= 1 and abs(g - 127) <= 1 and b == 0, (r, g, b)

    visibility = _binary_anim(
        "visibility",
        ["vb1"],
        [[1], [0]],
        "uint8",
        transform_ids=["vb1"],
        interpolation="linear",
    )
    _load_and_seek_to_midpoint(viewer_client, viewer_page, visibility)
    assert viewer_page.evaluate(
        "() => window.threejsViewer._objects.get('vb1').visible"
    ), "visibility should left-hold the floor keyframe"
