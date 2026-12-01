"""Tests for the parametric_tube primitive."""

import time

import numpy as np
import pytest
from conftest import settle

from threejs_viewer import Animation


def _wait_for_object(page, obj_id, timeout=5.0):
    """Poll until a named object appears in the viewer's _objects map."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        exists = page.evaluate(
            "(id) => window.threejsViewer && window.threejsViewer._objects.has(id)",
            obj_id,
        )
        if exists:
            return
        time.sleep(0.05)
    raise TimeoutError(f"Object '{obj_id}' never appeared in viewer")


def _wait_for_collapse(page, obj_id, timeout=20.0):
    """Wait until the LOD worker's collapseOnly pass has stashed both buffers
    on the tube's userData. Required before toggling strand_collapse off."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        ready = page.evaluate(
            """(id) => {
                const obj = window.threejsViewer
                    && window.threejsViewer._objects.get(id);
                return !!(obj && obj.userData
                    && obj.userData.uncollapsedPositions
                    && obj.userData.collapsedPositions);
            }""",
            obj_id,
        )
        if ready:
            return
        time.sleep(0.05)
    raise TimeoutError(f"strand_collapse buffers never landed for '{obj_id}'")


# --- Python API unit tests ---


def test_add_parametric_tube_validates_spine_length():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.array([[0.0, 0.0, 0.0]], dtype=np.float32)
    widths = np.array([1.0], dtype=np.float32)
    heights = np.array([1.0], dtype=np.float32)
    with pytest.raises(ValueError, match="spine points"):
        c.add_parametric_tube("t", spine, widths, heights)


def test_add_parametric_tube_validates_widths_length():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    widths = np.ones(3, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)
    with pytest.raises(ValueError, match="widths/heights"):
        c.add_parametric_tube("t", spine, widths, heights)


def test_add_parametric_tube_validates_colors_length():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    widths = np.ones(4, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)
    colors = np.zeros(3, dtype=np.uint32)
    with pytest.raises(ValueError, match="colors"):
        c.add_parametric_tube("t", spine, widths, heights, colors=colors)


def test_add_parametric_tube_validates_widths_non_negative():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    # Zero is allowed (travel/cap), negative is not
    widths = np.array([1.0, -0.1, 1.0, 1.0], dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)
    with pytest.raises(ValueError, match="widths"):
        c.add_parametric_tube("t", spine, widths, heights)


def test_add_parametric_tube_validates_heights_finite():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    widths = np.ones(4, dtype=np.float32)
    heights = np.array([1.0, np.inf, 1.0, 1.0], dtype=np.float32)
    with pytest.raises(ValueError, match="heights"):
        c.add_parametric_tube("t", spine, widths, heights)


def test_add_parametric_tube_anchor_rejects_invalid():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    widths = np.ones(4, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)
    with pytest.raises(ValueError, match="anchor"):
        c.add_parametric_tube("t", spine, widths, heights, anchor="bottom")


def test_add_parametric_tube_anchor_forwards_height_offset():
    """anchor="top" must send heightOffset=-0.5 so the spine sits at the top
    surface (+cv is up, so a negative shift moves the bead downward)."""
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    c._binary_messages = []
    c._send_binary = lambda h, p: c._binary_messages.append((h, p))

    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    widths = np.ones(4, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)

    c.add_parametric_tube("t_center", spine, widths, heights)
    header_center, _ = c._binary_messages[-1]
    assert "heightOffset" not in header_center  # default centered → omitted

    c.add_parametric_tube("t_top", spine, widths, heights, anchor="top")
    header_top, _ = c._binary_messages[-1]
    assert header_top["heightOffset"] == -0.5


def _capture_client():
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    c._binary_messages = []
    c._send_binary = lambda h, p: c._binary_messages.append((h, p))
    return c


def _simple_tube_args():
    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    widths = np.ones(4, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)
    return spine, widths, heights


def test_add_parametric_tube_lod_default_omits_header_key():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights)
    header, _ = c._binary_messages[-1]
    assert "lod" not in header


def test_add_parametric_tube_lod_false_serializes_false():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, lod=False)
    header, _ = c._binary_messages[-1]
    assert header["lod"] is False


def test_add_parametric_tube_lod_epsilon_divisor_only():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, lod={"epsilon_divisor": 10000})
    header, _ = c._binary_messages[-1]
    assert header["lod"] == {"epsilonDivisor": 10000.0}


def test_add_parametric_tube_lod_both_keys_serialize_camel():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t",
        spine,
        widths,
        heights,
        lod={"epsilon_divisor": 5000, "threshold": 0},
    )
    header, _ = c._binary_messages[-1]
    assert header["lod"] == {"epsilonDivisor": 5000.0, "threshold": 0}


def test_add_parametric_tube_lod_true_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="lod must be"):
        c.add_parametric_tube("t", spine, widths, heights, lod=True)


def test_add_parametric_tube_lod_non_dict_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="lod must be"):
        c.add_parametric_tube("t", spine, widths, heights, lod="bogus")


def _base_payload_len(n):
    """Bytes for spine + widths + heights only (no colours/orientations)."""
    return n * 3 * 4 + n * 4 + n * 4


def test_add_parametric_tube_break_before_none_is_byte_identical():
    """No break_before → no flag, no trailing bytes (default blob unchanged)."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights)
    header, payload = c._binary_messages[-1]
    assert header["hasBreakMask"] is False
    assert len(payload) == _base_payload_len(4)


def test_add_parametric_tube_break_before_all_zero_omits_mask():
    """An all-zero mask carries no information → treated as no breaks."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t", spine, widths, heights, break_before=np.zeros(4, dtype=bool)
    )
    header, payload = c._binary_messages[-1]
    assert header["hasBreakMask"] is False
    assert len(payload) == _base_payload_len(4)


def test_add_parametric_tube_break_before_packs_trailing_uint8():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    mask = np.array([0, 0, 1, 0], dtype=bool)  # break before spine point 2
    c.add_parametric_tube("t", spine, widths, heights, break_before=mask)
    header, payload = c._binary_messages[-1]
    assert header["hasBreakMask"] is True
    tail = np.frombuffer(payload[_base_payload_len(4) :], dtype=np.uint8)
    assert tail.tolist() == [0, 0, 1, 0]


def test_add_parametric_tube_break_before_non_bool_normalized():
    """Any non-zero value is a break; the mask is packed as 0/1 uint8."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    mask = np.array([0, 3, 0, -2], dtype=np.int32)
    c.add_parametric_tube("t", spine, widths, heights, break_before=mask)
    header, payload = c._binary_messages[-1]
    assert header["hasBreakMask"] is True
    tail = np.frombuffer(payload[_base_payload_len(4) :], dtype=np.uint8)
    assert tail.tolist() == [0, 1, 0, 1]


def test_add_parametric_tube_break_before_wrong_length_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="break_before must have length"):
        c.add_parametric_tube(
            "t", spine, widths, heights, break_before=np.zeros(3, dtype=bool)
        )


def test_add_parametric_tube_strand_collapse_default_omits_header_key():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights)
    header, _ = c._binary_messages[-1]
    assert "strandCollapse" not in header


def test_add_parametric_tube_joins_default_omits_header_keys():
    """The mitered strip at the default tolerance and budget is the viewer's
    own default, so an explicit "miter" sends the same header."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    for kw in ({}, {"joins": "miter"}):
        c.add_parametric_tube("t", spine, widths, heights, **kw)
        header, _ = c._binary_messages[-1]
        assert "joins" not in header
        assert "joinTolerance" not in header
        assert "joinBudget" not in header


def test_add_parametric_tube_joins_round_sets_header():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, joins="round")
    header, _ = c._binary_messages[-1]
    assert header["joins"] == "round"
    assert "joinTolerance" not in header
    assert "joinBudget" not in header


def test_add_parametric_tube_join_budget_in_header_when_changed():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, joins="round", join_budget=0.5)
    header, _ = c._binary_messages[-1]
    assert header["joinBudget"] == 0.5
    c.add_parametric_tube("t", spine, widths, heights, joins="round", join_budget=None)
    header, _ = c._binary_messages[-1]
    assert header["joinBudget"] is None
    c.add_parametric_tube(
        "t", spine, widths, heights, joins="round", join_budget=np.float32(1.0)
    )
    header, _ = c._binary_messages[-1]
    assert "joinBudget" not in header


@pytest.mark.parametrize("bad", [0.0, -0.1, float("nan"), float("inf"), "0.1", True])
def test_add_parametric_tube_join_budget_rejects_out_of_range(bad):
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="join_budget"):
        c.add_parametric_tube("t", spine, widths, heights, join_budget=bad)


def test_add_parametric_tube_join_tolerance_in_header_when_changed():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, join_tolerance=0.05)
    header, _ = c._binary_messages[-1]
    assert "joins" not in header
    assert header["joinTolerance"] == 0.05
    c.add_parametric_tube("t", spine, widths, heights, join_tolerance=np.float32(0.02))
    header, _ = c._binary_messages[-1]
    assert abs(header["joinTolerance"] - 0.02) < 1e-6


def test_add_parametric_tube_bead_ends_header():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    for kw in ({}, {"bead_ends": "volume"}):
        c.add_parametric_tube("t", spine, widths, heights, **kw)
        header, _ = c._binary_messages[-1]
        assert "beadEnds" not in header
    c.add_parametric_tube("t", spine, widths, heights, bead_ends="nozzle")
    header, _ = c._binary_messages[-1]
    assert header["beadEnds"] == "nozzle"
    with pytest.raises(ValueError, match="bead_ends"):
        c.add_parametric_tube("t", spine, widths, heights, bead_ends="round")


@pytest.mark.parametrize("bad", ["bevel", "", True])
def test_add_parametric_tube_joins_rejects_unknown(bad):
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="joins"):
        c.add_parametric_tube("t", spine, widths, heights, joins=bad)


def test_add_parametric_tube_strand_collapse_selects_miter_joins():
    """strand_collapse snaps the mitered strip's rings, so it keeps the
    default miter joins and is rejected together with an explicit "round"."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, strand_collapse=True)
    header, _ = c._binary_messages[-1]
    assert "joins" not in header
    assert header["strandCollapse"] is True
    c.add_parametric_tube(
        "t",
        spine,
        widths,
        heights,
        strand_collapse={"max_snap_factor": 1.0},
        joins="miter",
    )
    header, _ = c._binary_messages[-1]
    assert "joins" not in header
    with pytest.raises(ValueError, match="strand_collapse"):
        c.add_parametric_tube(
            "t", spine, widths, heights, strand_collapse=True, joins="round"
        )


@pytest.mark.parametrize(
    "bad", [0.0, 1.0, -0.1, float("nan"), float("inf"), "0.1", True]
)
def test_add_parametric_tube_join_tolerance_rejects_out_of_range(bad):
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="join_tolerance"):
        c.add_parametric_tube("t", spine, widths, heights, join_tolerance=bad)


def test_add_toolpath_forwards_joins():
    from threejs_viewer import Toolpath

    c = _capture_client()
    pts = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [2, 1, 0]], dtype=np.float32)
    tp = Toolpath.from_points(pts, bead_width=0.5, bead_height=0.2)
    c.add_toolpath("tp", tp, joins="round", join_tolerance=0.03, join_budget=None)
    header, _ = c._binary_messages[-1]
    assert header["joins"] == "round"
    assert header["joinTolerance"] == 0.03
    assert header["joinBudget"] is None


def test_add_parametric_tube_strand_collapse_true_sets_header():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, strand_collapse=True)
    header, _ = c._binary_messages[-1]
    assert header["strandCollapse"] is True


def test_add_parametric_tube_strand_collapse_dict_max_snap_factor_in_header():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t", spine, widths, heights, strand_collapse={"max_snap_factor": 1.5}
    )
    header, _ = c._binary_messages[-1]
    assert header["strandCollapse"] == {"maxSnapFactor": 1.5}


def test_add_parametric_tube_strand_collapse_large_seg_factor_in_header():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t",
        spine,
        widths,
        heights,
        strand_collapse={"max_snap_factor": 1.0, "large_seg_factor": 2.0},
    )
    header, _ = c._binary_messages[-1]
    assert header["strandCollapse"] == {"maxSnapFactor": 1.0, "largeSegFactor": 2.0}


def test_add_parametric_tube_strand_collapse_large_seg_factor_zero_kept():
    # 0 = "exemption off"; must survive serialization (not be dropped as falsy)
    # so it reaches the collapse pass and disables the exemption explicitly.
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t", spine, widths, heights, strand_collapse={"large_seg_factor": 0}
    )
    header, _ = c._binary_messages[-1]
    assert header["strandCollapse"] == {"largeSegFactor": 0.0}


def test_add_parametric_tube_strand_collapse_large_seg_factor_negative_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="large_seg_factor"):
        c.add_parametric_tube(
            "t", spine, widths, heights, strand_collapse={"large_seg_factor": -0.5}
        )


def test_add_parametric_tube_strand_collapse_large_seg_factor_non_number_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="large_seg_factor"):
        c.add_parametric_tube(
            "t", spine, widths, heights, strand_collapse={"large_seg_factor": "big"}
        )


def test_add_parametric_tube_strand_collapse_max_snap_factor_negative_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="max_snap_factor"):
        c.add_parametric_tube(
            "t", spine, widths, heights, strand_collapse={"max_snap_factor": -1.0}
        )


def test_add_parametric_tube_strand_collapse_max_snap_factor_non_number_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="max_snap_factor"):
        c.add_parametric_tube(
            "t", spine, widths, heights, strand_collapse={"max_snap_factor": "big"}
        )


def test_add_parametric_tube_strand_collapse_empty_dict_enables_defaults():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube("t", spine, widths, heights, strand_collapse={})
    header, _ = c._binary_messages[-1]
    # `{}` means "enabled with defaults", not "disabled" — must serialize
    # as True so the worker runs the collapse pass.
    assert header["strandCollapse"] is True


def test_add_parametric_tube_strand_collapse_unknown_key_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="unknown keys"):
        c.add_parametric_tube("t", spine, widths, heights, strand_collapse={"foo": 1})


def test_add_parametric_tube_strand_collapse_non_dict_non_bool_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="strand_collapse must be"):
        c.add_parametric_tube("t", spine, widths, heights, strand_collapse="bogus")


def test_add_parametric_tube_lod_unknown_key_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="unknown keys"):
        c.add_parametric_tube("t", spine, widths, heights, lod={"foo": 1})


def test_add_parametric_tube_lod_epsilon_divisor_zero_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="epsilon_divisor"):
        c.add_parametric_tube("t", spine, widths, heights, lod={"epsilon_divisor": 0})


def test_add_parametric_tube_lod_epsilon_divisor_negative_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="epsilon_divisor"):
        c.add_parametric_tube("t", spine, widths, heights, lod={"epsilon_divisor": -1})


def test_add_parametric_tube_lod_threshold_negative_rejected():
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="threshold"):
        c.add_parametric_tube("t", spine, widths, heights, lod={"threshold": -5})


def test_add_parametric_tube_lod_threshold_float_rejected():
    """threshold is documented as integer — reject floats to avoid silent
    truncation (1.9 → 1)."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    with pytest.raises(ValueError, match="threshold must be an integer"):
        c.add_parametric_tube("t", spine, widths, heights, lod={"threshold": 1.9})


def test_add_parametric_tube_lod_accepts_numpy_scalars():
    """numpy scalar types (np.float32, np.int64, ...) must be accepted —
    the rest of the client API accepts numpy-coercible numerics."""
    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    c.add_parametric_tube(
        "t",
        spine,
        widths,
        heights,
        lod={"epsilon_divisor": np.float32(7500), "threshold": np.int64(1000)},
    )
    header, _ = c._binary_messages[-1]
    assert header["lod"] == {"epsilonDivisor": 7500.0, "threshold": 1000}
    assert isinstance(header["lod"]["threshold"], int)
    assert isinstance(header["lod"]["epsilonDivisor"], float)


# --- Browser integration tests ---


def test_update_parametric_tube_colors_none_sends_reset():
    """colors=None is a synchronous reset: a plain JSON message with a null
    blob_url and no blob transfer; base_color rides along as baseColor."""
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    c._sent = []
    c._send = lambda h: c._sent.append(h)
    c._binary_messages = []
    c._send_binary = lambda h, p: c._binary_messages.append((h, p))

    c.update_parametric_tube_colors("bead", None, base_color=0x7AB8CC)
    c.update_parametric_tube_colors("bead", None)
    assert c._binary_messages == []
    with_base, without_base = c._sent
    assert with_base == {
        "type": "update_parametric_tube_colors",
        "id": "bead",
        "numSpinePoints": 0,
        "blob_url": None,
        "baseColor": 0x7AB8CC,
    }
    assert "baseColor" not in without_base
    assert without_base["blob_url"] is None

    # The colour path is unchanged: header plus blob through _send_binary.
    c.update_parametric_tube_colors("bead", np.full(3, 0xFF0000, dtype=np.uint32))
    assert len(c._sent) == 2
    ((header, payload),) = c._binary_messages
    assert header["numSpinePoints"] == 3
    assert len(payload) == 12


def _straight_spine(n=20, length=2.0):
    """Horizontal spine along +X so the derived frame has width=+Y, height=+Z."""
    x = np.linspace(0.0, length, n, dtype=np.float32)
    spine = np.column_stack(
        [x, np.zeros(n, dtype=np.float32), np.zeros(n, dtype=np.float32)]
    )
    return spine


@pytest.mark.browser
def test_parametric_tube_builds_expected_geometry(viewer_client, viewer_page):
    """Creating a parametric_tube produces a mesh with the expected vertex
    and index counts, and the width parameter shows up in the bounds."""
    n = 20
    n_cs = 6
    spine = _straight_spine(n=n, length=2.0)
    widths = np.full(n, 0.4, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)

    viewer_client.add_parametric_tube(
        "tube",
        spine=spine,
        widths=widths,
        heights=heights,
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube")

    info = viewer_page.evaluate(
        """(id) => {
            const v = window.threejsViewer;
            const obj = v._objects.get(id);
            if (!obj) return null;
            const geom = obj.geometry;
            geom.computeBoundingBox();
            const bb = geom.boundingBox;
            return {
                isTube: obj.userData.isParametricTube === true,
                nSpine: obj.userData.tubeNumSpinePoints,
                nCs: obj.userData.tubeNCs,
                ringPairs: obj.userData.tubeRingPairs,
                perPair: obj.userData.tubeIndicesPerRingPair,
                totalIndex: obj.userData.totalIndexCount,
                vertexCount: geom.getAttribute('position').count,
                indexCount: geom.getIndex().count,
                bbLength: bb.max.x - bb.min.x,
                bbWidth: bb.max.y - bb.min.y,
                bbHeight: bb.max.z - bb.min.z,
            };
        }""",
        "tube",
    )
    assert info is not None, "tube object was not created"
    assert info["isTube"] is True
    assert info["nSpine"] == n
    assert info["nCs"] == n_cs
    assert info["ringPairs"] == n - 1
    assert info["perPair"] == n_cs * 6
    n_cap_rings = 8
    cap_indices = n_cap_rings * n_cs * 6  # spoke quads only (no pole)
    assert info["totalIndex"] == 2 * cap_indices + (n - 1) * n_cs * 6
    # Tube ring verts + 2 caps (each: nCapRings * nCs, no pole)
    assert info["vertexCount"] == n * n_cs + 2 * (n_cap_rings * n_cs)
    assert info["indexCount"] == 2 * cap_indices + (n - 1) * n_cs * 6
    # Spine along +X. Frame derives width=+Y, height=+Z. Chamfered hex
    # with w=0.4 > h=0.2: right/left tips at ±hw, flat top/bottom at ±hh.
    # Revolution cap extends ~hw beyond each endpoint.
    assert info["bbLength"] > 2.3, info
    assert info["bbLength"] < 2.5, info
    assert abs(info["bbWidth"] - 0.4) < 0.05, info
    assert abs(info["bbHeight"] - 0.2) < 0.05, info


def _tube_geom_probe(page, obj_id):
    """Return {vertexCount, indexCount, totalIndex, maxEdge} for a tube. maxEdge
    is the longest triangle edge (degenerate triangles contribute 0), so a
    stray bridge across a spatial gap shows up as a large value."""
    return page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            if (!obj) return null;
            const geom = obj.geometry;
            const pos = geom.getAttribute('position').array;
            const idx = geom.getIndex().array;
            let maxEdge = 0;
            for (let t = 0; t < idx.length; t += 3) {
                const a = idx[t], b = idx[t + 1], c = idx[t + 2];
                const tri = [[a, b], [b, c], [c, a]];
                for (const [i, j] of tri) {
                    const dx = pos[i*3]-pos[j*3], dy = pos[i*3+1]-pos[j*3+1], dz = pos[i*3+2]-pos[j*3+2];
                    const d = Math.hypot(dx, dy, dz);
                    if (d > maxEdge) maxEdge = d;
                }
            }
            return {
                vertexCount: geom.getAttribute('position').count,
                indexCount: geom.getIndex().count,
                totalIndex: obj.userData.totalIndexCount,
                maxEdge,
            };
        }""",
        obj_id,
    )


@pytest.mark.browser
@pytest.mark.parametrize("joins", ["miter", "round"])
def test_parametric_tube_break_before_splits_and_caps(
    viewer_client, viewer_page, joins
):
    """A break_before at a spatial gap splits the tube into two closed strips
    and no triangle bridges the gap. Mitered tubes close them with flat caps in
    the pair's own slot; round joins close them with revolution caps."""
    n_cs = 6
    # Two collinear parts with a 4-unit gap: A at x∈[0,1], B at x∈[5,6].
    part_a = np.linspace(0.0, 1.0, 10, dtype=np.float32)
    part_b = np.linspace(5.0, 6.0, 10, dtype=np.float32)
    x = np.concatenate([part_a, part_b])
    n = x.shape[0]
    spine = np.column_stack([x, np.zeros(n, np.float32), np.zeros(n, np.float32)])
    widths = np.full(n, 0.4, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    mask = np.zeros(n, dtype=bool)
    mask[10] = True  # break before the first point of part B

    # Same spine, no break → the reference (bridged) geometry.
    viewer_client.add_parametric_tube(
        "tube_nobreak",
        spine=spine,
        widths=widths,
        heights=heights,
        lod=False,
        joins=joins,
    )
    viewer_client.add_parametric_tube(
        "tube_break",
        spine=spine,
        widths=widths,
        heights=heights,
        break_before=mask,
        lod=False,
        joins=joins,
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube_nobreak")
    _wait_for_object(viewer_page, "tube_break")

    ref = _tube_geom_probe(viewer_page, "tube_nobreak")
    brk = _tube_geom_probe(viewer_page, "tube_break")

    if joins == "round":
        # The break's slot holds two caps of 8 revolution rings instead of one pair.
        n_cap_rings = 8
        extra_idx = 2 * n_cap_rings * n_cs * 6 - n_cs * 6
        extra_verts = 2 * n_cap_rings * n_cs
        a_end, b_start = 1.2, 4.8  # half the width past each strip end
    else:
        # Flat fans in the pair's own slot, on one rim ring per side.
        extra_idx, extra_verts = 0, 2 * n_cs
        a_end, b_start = 1.0, 5.0
    assert brk["totalIndex"] == ref["totalIndex"] + extra_idx, (ref, brk)
    assert brk["indexCount"] == brk["totalIndex"], brk
    assert brk["vertexCount"] == ref["vertexCount"] + extra_verts, (ref, brk)
    # The un-broken tube bridges the 4-unit gap (a long stray quad edge); the
    # broken tube must not — its longest edge stays within a single part.
    assert ref["maxEdge"] > 3.5, ref
    assert brk["maxEdge"] < 1.5, brk

    ends = _drawn_x_extent(viewer_page, "tube_break")
    assert ends["aMax"] == pytest.approx(a_end, abs=1e-3), ends
    assert ends["bMin"] == pytest.approx(b_start, abs=1e-3), ends


def _drawn_x_extent(page, obj_id):
    """Largest drawn x of part A (x < 3) and smallest drawn x of part B."""
    return page.evaluate(
        """(id) => {
            const g = window.threejsViewer._objects.get(id).geometry;
            const idx = g.getIndex().array, pos = g.getAttribute('position').array;
            const end = Math.min(idx.length, g.drawRange.start + g.drawRange.count);
            let aMax = -Infinity, bMin = Infinity;
            for (let i = g.drawRange.start; i < end; i++) {
                const x = pos[idx[i] * 3];
                if (x < 3) aMax = Math.max(aMax, x); else bMin = Math.min(bMin, x);
            }
            return { aMax, bMin: bMin === Infinity ? null : bMin };
        }""",
        obj_id,
    )


@pytest.mark.browser
def test_round_reveal_on_a_travel_move_stops_at_the_finished_bead(
    viewer_client, viewer_page
):
    """With round joins, while the draw range is on a travel move the finished
    bead shows its round end cap and nothing of the next bead is drawn; once
    the next bead starts, its round start cap is drawn too."""
    part_a = np.linspace(0.0, 1.0, 10, dtype=np.float32)
    part_b = np.linspace(5.0, 6.0, 10, dtype=np.float32)
    x = np.concatenate([part_a, part_b])
    n = x.shape[0]
    spine = np.column_stack([x, np.zeros(n, np.float32), np.zeros(n, np.float32)])
    mask = np.zeros(n, dtype=bool)
    mask[10] = True
    viewer_client.add_parametric_tube(
        "tube",
        spine=spine,
        widths=np.full(n, 0.4, np.float32),
        heights=np.full(n, 0.2, np.float32),
        break_before=mask,
        lod=False,
        joins="round",
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube")
    pairs = n - 1
    for frac in (9.0 / pairs, 9.5 / pairs, 10.0 / pairs):
        viewer_client.set_draw_range("tube", frac)
        settle(viewer_client)
        ends = _drawn_x_extent(viewer_page, "tube")
        assert ends["aMax"] == pytest.approx(1.2, abs=1e-3), (frac, ends)
        assert ends["bMin"] is None, (frac, ends)
    viewer_client.set_draw_range("tube", 10.5 / pairs)
    settle(viewer_client)
    ends = _drawn_x_extent(viewer_page, "tube")
    assert ends["aMax"] == pytest.approx(1.2, abs=1e-3), ends
    assert ends["bMin"] == pytest.approx(4.8, abs=1e-3), ends


def _drawn_max_x(page, obj_id):
    return page.evaluate(
        """(id) => {
            const g = window.threejsViewer._objects.get(id).geometry;
            const idx = g.getIndex().array, pos = g.getAttribute('position').array;
            const end = Math.min(idx.length, g.drawRange.start + g.drawRange.count);
            let m = -Infinity;
            for (let i = g.drawRange.start; i < end; i++) m = Math.max(m, pos[idx[i] * 3]);
            return m;
        }""",
        obj_id,
    )


@pytest.mark.browser
@pytest.mark.parametrize("lod", [False, True])
def test_round_reveal_across_a_travel_move_with_lod(viewer_client, viewer_page, lod):
    """LOD keeps the two stations of a travel break, so with LOD on the reveal
    passes the travel move like it does at full resolution instead of treating
    a whole simplified span as travel."""
    x = np.concatenate([np.linspace(0, 9, 10), np.linspace(20, 30, 11)])
    n = x.shape[0]
    spine = np.column_stack([x, np.zeros(n), np.zeros(n)]).astype(np.float32)
    mask = np.zeros(n, dtype=bool)
    mask[10] = True
    viewer_client.add_parametric_tube(
        "tube",
        spine=spine,
        widths=np.full(n, 1.0, np.float32),
        heights=np.full(n, 0.2, np.float32),
        break_before=mask,
        lod={"threshold": 0} if lod else False,
        joins="round",
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube")
    if lod:
        # The worker's rebuild, not only the main thread's first reduction:
        # dispatch is armed by a camera move.
        viewer_client.set_camera(position=[2000, -2000, 2000], target=[15, 0, 0])
        settle(viewer_client)
        viewer_page.evaluate("() => { window.threejsViewer._lodDirty = true; }")
        viewer_page.wait_for_function(
            "() => !!window.threejsViewer._objects.get('tube').userData.tubeLOD.lastTiming",
            timeout=10000,
        )
    pairs = n - 1
    # Before the travel, on it, and well into the second bead.
    for frac, want in ((4.0 / pairs, 4.5), (9.5 / pairs, 9.5), (16.0 / pairs, 26.5)):
        viewer_client.set_draw_range("tube", frac)
        settle(viewer_client)
        assert _drawn_max_x(viewer_page, "tube") == pytest.approx(want, abs=1e-3), frac


@pytest.mark.browser
def test_parametric_tube_break_before_survives_lod(viewer_client, viewer_page):
    """The break mask is remapped onto the LOD-reduced spine: with LOD forced
    on (threshold=0), the un-broken tube still bridges the gap but the broken
    tube stays split — breaks are not lost to simplification."""

    # Two shallow-zigzag parts (curvature makes RDP retain points) with a
    # 4-unit x gap between them, so a bridge would be a long stray edge.
    def _zigzag(x0):
        x = np.linspace(x0, x0 + 1.0, 12, dtype=np.float32)
        y = 0.3 * np.sin(np.linspace(0, 6.0, 12)).astype(np.float32)
        return np.column_stack([x, y, np.zeros(12, np.float32)])

    spine = np.concatenate([_zigzag(0.0), _zigzag(5.0)]).astype(np.float32)
    n = spine.shape[0]
    widths = np.full(n, 0.4, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    mask = np.zeros(n, dtype=bool)
    mask[12] = True  # break before part B

    lod = {"threshold": 0}  # force LOD on this short spine
    viewer_client.add_parametric_tube(
        "lod_nobreak", spine=spine, widths=widths, heights=heights, lod=lod
    )
    viewer_client.add_parametric_tube(
        "lod_break",
        spine=spine,
        widths=widths,
        heights=heights,
        break_before=mask,
        lod=lod,
    )
    _wait_for_object(viewer_page, "lod_nobreak")
    _wait_for_object(viewer_page, "lod_break")

    # Confirm LOD actually engaged (reduced spine present).
    lod_on = viewer_page.evaluate(
        "(id) => !!(window.threejsViewer._objects.get(id).userData.tubeLOD)",
        "lod_break",
    )
    assert lod_on, "LOD did not engage"

    ref = _tube_geom_probe(viewer_page, "lod_nobreak")
    brk = _tube_geom_probe(viewer_page, "lod_break")
    assert ref["maxEdge"] > 3.5, ref  # bridge across the gap under LOD
    assert brk["maxEdge"] < 1.5, brk  # break preserved through remap


@pytest.mark.browser
def test_parametric_tube_draw_range_morphs_frontier(viewer_client, viewer_page):
    """draw_range morphs the frontier ring, showing one extra ring pair beyond
    the floor so the tube grows smoothly."""
    n = 10
    n_cs = 6
    spine = _straight_spine(n=n, length=1.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)

    viewer_client.add_parametric_tube(
        "tube2",
        spine=spine,
        widths=widths,
        heights=heights,
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube2")

    # 0.37 * 9 ring pairs = 3.33 → 3 complete + 1 morphed frontier = 4 ring pairs visible
    viewer_client.set_draw_range("tube2", 0.37)
    time.sleep(0.1)

    count = viewer_page.evaluate(
        """(id) => window.threejsViewer._objects.get(id).geometry.drawRange.count""",
        "tube2",
    )
    n_cap_rings = 8
    cap = n_cap_rings * n_cs * 6  # spoke quads per cap (no pole)
    expected = 2 * cap + 4 * n_cs * 6  # start cap + 4 ring pairs + end cap
    assert count == expected, f"expected {expected}, got {count}"


@pytest.mark.browser
def test_parametric_tube_frontier_morph_positions(viewer_client, viewer_page):
    """The frontier ring's positions are interpolated between adjacent spine points."""
    n = 10
    spine = _straight_spine(n=n, length=9.0)  # 1.0 spacing between spine points
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)

    viewer_client.add_parametric_tube(
        "tube_morph",
        spine=spine,
        widths=widths,
        heights=heights,
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube_morph")

    # 0.5 * 9 ring pairs = 4.5 → frontier ring is ring 5, morphed to 50% between ring 4 and 5
    viewer_client.set_draw_range("tube_morph", 0.5)
    time.sleep(0.1)

    x_avg = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const pos = obj.geometry.getAttribute('position').array;
            const nCs = obj.userData.tubeNCs;
            const frontierRing = 5;
            let sum = 0;
            for (let j = 0; j < nCs; j++) sum += pos[(frontierRing * nCs + j) * 3];
            return sum / nCs;
        }""",
        "tube_morph",
    )
    # Ring 4 center at x=4.0, ring 5 center at x=5.0, morphed at 0.5 → x≈4.5
    assert abs(x_avg - 4.5) < 0.05, f"Expected frontier ring center X ~4.5, got {x_avg}"


@pytest.mark.browser
def test_parametric_tube_frontier_restores_on_full(viewer_client, viewer_page):
    """When draw_range reaches 1.0, the morphed frontier ring is restored."""
    n = 10
    spine = _straight_spine(n=n, length=9.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)

    viewer_client.add_parametric_tube(
        "tube_restore",
        spine=spine,
        widths=widths,
        heights=heights,
        bead_ends="nozzle",
    )
    _wait_for_object(viewer_page, "tube_restore")

    ring5_x = (
        "() => {"
        " const obj = window.threejsViewer._objects.get('tube_restore');"
        " const pos = obj.geometry.getAttribute('position').array;"
        " const nCs = obj.userData.tubeNCs;"
        " let sum = 0;"
        " for (let j = 0; j < nCs; j++) sum += pos[(5 * nCs + j) * 3];"
        " return sum / nCs;"
        "}"
    )

    # Morph ring 5 by setting draw_range to 0.5 — POLL until the morph has
    # actually applied (fixed sleeps raced the WS delivery under full-suite
    # load and read the ring mid-restore, #95).
    viewer_client.set_draw_range("tube_restore", 0.5)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if abs(viewer_page.evaluate(ring5_x) - 4.5) < 0.05:
            break
        time.sleep(0.02)
    else:
        pytest.fail("draw_range 0.5 never morphed ring 5 to x~4.5")

    # Now set to 1.0 — all rings should return to original positions.
    viewer_client.set_draw_range("tube_restore", 1.0)
    x_avg = None
    deadline = time.time() + 5.0
    while time.time() < deadline:
        x_avg = viewer_page.evaluate(ring5_x)
        if abs(x_avg - 5.0) < 0.05:
            break
        time.sleep(0.02)
    assert abs(x_avg - 5.0) < 0.05, (
        f"Expected restored ring 5 center X ~5.0, got {x_avg}"
    )


@pytest.mark.browser
def test_parametric_tube_color_swap(viewer_client, viewer_page):
    """update_parametric_tube_colors replaces the color attribute without
    rebuilding positions/indices."""
    n = 8
    spine = _straight_spine(n=n, length=1.0)
    widths = np.full(n, 0.2, dtype=np.float32)
    heights = np.full(n, 0.1, dtype=np.float32)
    initial_colors = np.full(n, 0xFF0000, dtype=np.uint32)

    viewer_client.add_parametric_tube(
        "tube3",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=initial_colors,
    )
    _wait_for_object(viewer_page, "tube3")

    before = viewer_page.evaluate(
        """(id) => {
            const g = window.threejsViewer._objects.get(id).geometry;
            const pos = g.getAttribute('position');
            const col = g.getAttribute('color');
            return {
                posHash: pos.array[0] + pos.array[1] * 7 + pos.array[2] * 13,
                colLen: col.array.length,
                // First vertex color channels (red).
                r0: col.array[0], g0: col.array[1], b0: col.array[2],
            };
        }""",
        "tube3",
    )
    assert abs(before["r0"] - 1.0) < 1e-3
    assert before["g0"] < 0.01

    new_colors = np.full(n, 0x0000FF, dtype=np.uint32)
    viewer_client.update_parametric_tube_colors("tube3", new_colors)
    time.sleep(0.3)

    after = viewer_page.evaluate(
        """(id) => {
            const g = window.threejsViewer._objects.get(id).geometry;
            const pos = g.getAttribute('position');
            const col = g.getAttribute('color');
            return {
                posHash: pos.array[0] + pos.array[1] * 7 + pos.array[2] * 13,
                colLen: col.array.length,
                r0: col.array[0], g0: col.array[1], b0: col.array[2],
            };
        }""",
        "tube3",
    )
    assert after["colLen"] == before["colLen"]
    assert after["posHash"] == before["posHash"]  # positions untouched
    assert after["r0"] < 0.01
    assert abs(after["b0"] - 1.0) < 1e-3


_TUBE_COLOR_STATE = """(id) => {
    const o = window.threejsViewer._objects.get(id);
    const col = o.geometry.getAttribute('color');
    const mat = Array.isArray(o.material) ? o.material[0] : o.material;
    const lod = o.userData.tubeLOD;
    return {
        hasColorAttr: !!col,
        r0: col ? col.array[0] : null, b0: col ? col.array[2] : null,
        vertexColors: mat.vertexColors,
        colorHex: mat.color.getHex(),
        tubeHasColors: o.userData.tubeHasColors,
        ringColors: !!(o.userData.tubeMorphData && o.userData.tubeMorphData.ringColors),
        lodRingColors: lod ? !!lod.originalRingColors : null,
        geomUuid: o.geometry.uuid,
        nSpine: o.userData.tubeNumSpinePoints,
    };
}"""


def _console_errors(messages):
    return [(t, text) for t, text in messages if t in ("error", "warning")]


@pytest.mark.browser
def test_parametric_tube_color_reset_reverts_to_base_color(viewer_client, viewer_page):
    """update_parametric_tube_colors(colors=None) drops the vertex colours
    synchronously, with no fetch and no console error, and a later colour
    update colours the tube again (issue #256)."""
    from conftest import settle

    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))

    n = 8
    spine = _straight_spine(n=n, length=1.0)
    widths = np.full(n, 0.2, dtype=np.float32)
    heights = np.full(n, 0.1, dtype=np.float32)
    viewer_client.add_parametric_tube(
        "reset_tube",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=np.full(n, 0xFF0000, dtype=np.uint32),
    )
    settle(viewer_client)
    before = viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_tube")
    assert before["hasColorAttr"] and before["vertexColors"] and before["tubeHasColors"]

    viewer_client.update_parametric_tube_colors("reset_tube", None, base_color=0x112233)
    settle(viewer_client)
    after = viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_tube")
    assert after["hasColorAttr"] is False
    assert after["vertexColors"] is False
    assert after["colorHex"] == 0x112233
    assert after["tubeHasColors"] is False
    assert after["ringColors"] is False

    # Without base_color the add path's default colour comes back.
    viewer_client.update_parametric_tube_colors("reset_tube", None)
    settle(viewer_client)
    assert viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_tube")["colorHex"] == 0x7AB8CC

    # A later colour update colours the tube again.
    viewer_client.update_parametric_tube_colors(
        "reset_tube", np.full(n, 0x0000FF, dtype=np.uint32)
    )
    settle(viewer_client)
    again = viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_tube")
    assert again["hasColorAttr"] and again["vertexColors"] and again["tubeHasColors"]
    assert again["r0"] < 0.01 and abs(again["b0"] - 1.0) < 1e-3
    assert again["colorHex"] == 0xFFFFFF
    assert _console_errors(messages) == []


@pytest.mark.browser
def test_parametric_tube_color_reset_during_draw_range(viewer_client, viewer_page):
    """A colour-only reset at a fractional draw range leaves the active
    frontier morph alone: positions, draw range and the relocated end cap are
    byte-identical before and after, and the morph keeps running colourless
    once the draw range moves on."""
    from conftest import frames, settle

    probe = """(id) => {
        const o = window.threejsViewer._objects.get(id);
        const g = o.geometry;
        return {
            pos: Array.from(g.getAttribute('position').array),
            idx: Array.from(g.index.array),
            drawCount: g.drawRange.count,
            savedRingIndex: o.userData.tubeMorphData.savedRingIndex,
        };
    }"""
    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))
    n = 10
    spine = _straight_spine(n=n, length=1.0)
    viewer_client.add_parametric_tube(
        "reset_morph",
        spine=spine,
        widths=np.full(n, 0.2, dtype=np.float32),
        heights=np.full(n, 0.1, dtype=np.float32),
        colors=np.full(n, 0x00FF00, dtype=np.uint32),
    )
    viewer_client.set_draw_range("reset_morph", 0.37)
    settle(viewer_client)
    frames(viewer_page)
    before = viewer_page.evaluate(probe, "reset_morph")
    assert before["savedRingIndex"] is not None, "no frontier morph active"

    # No set_draw_range after the reset: the geometry must not move on its own.
    viewer_client.update_parametric_tube_colors("reset_morph", None)
    settle(viewer_client)
    frames(viewer_page)
    after = viewer_page.evaluate(probe, "reset_morph")
    assert after == before
    state = viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_morph")
    assert state["hasColorAttr"] is False and state["vertexColors"] is False
    assert state["colorHex"] == 0x7AB8CC

    # Advancing the frontier afterwards restores the old ring without colours.
    viewer_client.set_draw_range("reset_morph", 0.61)
    settle(viewer_client)
    frames(viewer_page)
    later = viewer_page.evaluate(probe, "reset_morph")
    assert later["drawCount"] > before["drawCount"]
    assert (
        viewer_page.evaluate(_TUBE_COLOR_STATE, "reset_morph")["hasColorAttr"] is False
    )
    assert _console_errors(messages) == []


@pytest.mark.browser
def test_parametric_tube_color_reset_survives_lod_rebuild(viewer_client, viewer_page):
    """With LOD forced on, a rebuild after a reset comes back uncoloured: the
    worker's cached ring colours are cleared along with the main thread's."""
    from conftest import settle

    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))
    n = 400
    x = np.linspace(0.0, 40.0, n, dtype=np.float32)
    y = (0.5 * np.sin(np.linspace(0.0, 60.0, n))).astype(np.float32)
    spine = np.column_stack([x, y, np.zeros(n, dtype=np.float32)])
    viewer_client.add_parametric_tube(
        "lod_reset",
        spine=spine,
        widths=np.full(n, 0.4, dtype=np.float32),
        heights=np.full(n, 0.2, dtype=np.float32),
        colors=np.full(n, 0xFF0000, dtype=np.uint32),
        lod={"threshold": 0},
    )
    settle(viewer_client)
    deadline = time.time() + 20
    while time.time() < deadline:
        ready = viewer_page.evaluate(
            "(id) => { const o = window.threejsViewer._objects.get(id);"
            " return !!(o && o.userData.tubeLOD && o.userData.tubeLOD.keptIndices); }",
            "lod_reset",
        )
        if ready:
            break
        time.sleep(0.05)
    else:
        pytest.fail("LOD never engaged")
    first = viewer_page.evaluate(_TUBE_COLOR_STATE, "lod_reset")
    assert first["hasColorAttr"] and first["lodRingColors"]

    viewer_client.update_parametric_tube_colors("lod_reset", None, base_color=0x445566)
    settle(viewer_client)
    reset = viewer_page.evaluate(_TUBE_COLOR_STATE, "lod_reset")
    assert reset["hasColorAttr"] is False and reset["lodRingColors"] is False

    # Zoom far out so the worker rebuilds a coarser tube. The LOD dispatch is
    # armed by an orbit/zoom gesture, not by set_camera.
    viewer_client.set_camera(position=[2000, -2000, 2000], target=[20, 0, 0])
    settle(viewer_client)
    viewer_page.evaluate("() => { window.threejsViewer._lodDirty = true; }")
    deadline = time.time() + 10
    while time.time() < deadline:
        time.sleep(0.3)  # 2 Hz tube-LOD throttle
        rebuilt = viewer_page.evaluate(_TUBE_COLOR_STATE, "lod_reset")
        if rebuilt["geomUuid"] != reset["geomUuid"]:
            break
    else:
        pytest.fail("LOD worker never rebuilt the tube")
    assert rebuilt["nSpine"] != first["nSpine"]
    assert rebuilt["hasColorAttr"] is False
    assert rebuilt["vertexColors"] is False
    assert rebuilt["colorHex"] == 0x445566
    assert rebuilt["ringColors"] is False
    assert _console_errors(messages) == []


@pytest.mark.browser
def test_parametric_tube_color_reset_discards_in_flight_fetch(
    viewer_client, viewer_page
):
    """A colour fetch still in flight when the reset arrives must not repaint
    the tube afterwards. The blob fetch is delayed in the page so the reset
    is guaranteed to land first."""
    from conftest import settle

    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))
    n = 8
    spine = _straight_spine(n=n, length=1.0)
    viewer_client.add_parametric_tube(
        "inflight",
        spine=spine,
        widths=np.full(n, 0.2, dtype=np.float32),
        heights=np.full(n, 0.1, dtype=np.float32),
        colors=np.full(n, 0xFF0000, dtype=np.uint32),
    )
    settle(viewer_client)
    # Hold every blob fetch for 600 ms before issuing it.
    viewer_page.evaluate(
        """() => {
            const orig = window.fetch.bind(window);
            window.__origFetch = orig;
            window.fetch = (url, opts) => new Promise((resolve, reject) => {
                setTimeout(() => orig(url, opts).then(resolve, reject), 600);
            });
        }"""
    )
    try:
        viewer_client.update_parametric_tube_colors(
            "inflight", np.full(n, 0x0000FF, dtype=np.uint32)
        )
        viewer_client.update_parametric_tube_colors(
            "inflight", None, base_color=0x010203
        )
        # settle waits for the delayed fetch to drain either way.
        settle(viewer_client)
        state = viewer_page.evaluate(_TUBE_COLOR_STATE, "inflight")
    finally:
        viewer_page.evaluate("() => { window.fetch = window.__origFetch; }")
    assert state["hasColorAttr"] is False
    assert state["vertexColors"] is False
    assert state["colorHex"] == 0x010203
    assert state["tubeHasColors"] is False
    assert _console_errors(messages) == []
    # The superseded fetch is reported with the quiet line, not an error.
    assert any("Discarding superseded" in text for _, text in messages), messages


@pytest.mark.browser
def test_parametric_tube_color_swap_during_draw_range(viewer_client, viewer_page):
    """Swapping colors while draw_range animation is playing must update ALL
    visible rings — not just the rings outside the frontier morph zone.

    This reproduces the bug from example 18 where update_parametric_tube_colors
    mid-animation leaves some rings with stale colors.
    """
    n = 20
    spine = _straight_spine(n=n, length=4.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    initial_colors = np.full(n, 0xFF0000, dtype=np.uint32)  # all red

    viewer_client.add_parametric_tube(
        "tube_anim",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=initial_colors,
    )
    _wait_for_object(viewer_page, "tube_anim")

    # Set draw_range to 0.5 to trigger frontier morphing (like animation mid-play)
    viewer_client.set_draw_range("tube_anim", 0.5)
    time.sleep(0.15)

    # Verify frontier is morphed (savedRingIndex should be set)
    morph_state = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const md = obj.userData.tubeMorphData;
            return {
                savedRingIndex: md ? md.savedRingIndex : null,
                hasRingColors: md ? !!md.ringColors : false,
                hasSavedRingColors: md ? !!md.savedRingColors : false,
            };
        }""",
        "tube_anim",
    )
    assert morph_state["savedRingIndex"] is not None, (
        "Frontier ring should be morphed at draw_range=0.5"
    )

    # Now swap colors to blue (while frontier is morphed)
    new_colors = np.full(n, 0x0000FF, dtype=np.uint32)  # all blue
    viewer_client.update_parametric_tube_colors("tube_anim", new_colors)
    time.sleep(0.5)

    # Sample colors at multiple rings — ALL should be blue now
    color_check = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const col = obj.geometry.getAttribute('color');
            const nCs = obj.userData.tubeNCs;
            const nSpine = obj.userData.tubeNumSpinePoints;
            const results = [];
            // Sample first vertex of each ring
            for (let ring = 0; ring < nSpine; ring++) {
                const base = ring * nCs * 3;
                results.push({
                    ring: ring,
                    r: col.array[base],
                    g: col.array[base + 1],
                    b: col.array[base + 2],
                });
            }
            // Also check md.ringColors
            const md = obj.userData.tubeMorphData;
            const mdColors = [];
            if (md && md.ringColors) {
                for (let i = 0; i < nSpine; i++) {
                    mdColors.push({
                        ring: i,
                        r: md.ringColors[i * 3],
                        g: md.ringColors[i * 3 + 1],
                        b: md.ringColors[i * 3 + 2],
                    });
                }
            }
            return { vertexColors: results, ringColors: mdColors };
        }""",
        "tube_anim",
    )

    # Check that ALL rings in the vertex buffer are blue (b≈1, r≈0)
    stale_rings = []
    for entry in color_check["vertexColors"]:
        if entry["r"] > 0.1 or entry["b"] < 0.9:
            stale_rings.append(entry)
    assert not stale_rings, (
        f"Rings still have stale (non-blue) colors after swap: {stale_rings}"
    )

    # Check that md.ringColors is also fully updated
    stale_md = []
    for entry in color_check["ringColors"]:
        if entry["r"] > 0.1 or entry["b"] < 0.9:
            stale_md.append(entry)
    assert not stale_md, f"md.ringColors still has stale colors: {stale_md}"


@pytest.mark.browser
def test_parametric_tube_color_swap_then_advance_draw_range(viewer_client, viewer_page):
    """After a color swap during draw_range animation, advancing draw_range
    further must use the NEW colors for frontier lerp, not stale saved colors."""
    n = 20
    spine = _straight_spine(n=n, length=4.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    initial_colors = np.full(n, 0xFF0000, dtype=np.uint32)  # all red

    viewer_client.add_parametric_tube(
        "tube_advance",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=initial_colors,
    )
    _wait_for_object(viewer_page, "tube_advance")

    # Set draw_range to 0.3 to trigger frontier morphing
    viewer_client.set_draw_range("tube_advance", 0.3)
    time.sleep(0.15)

    # Swap to blue
    new_colors = np.full(n, 0x0000FF, dtype=np.uint32)
    viewer_client.update_parametric_tube_colors("tube_advance", new_colors)
    time.sleep(0.3)

    # Now advance draw_range to 0.7 — this triggers more morphing
    viewer_client.set_draw_range("tube_advance", 0.7)
    time.sleep(0.15)

    # Then set to 1.0 to show all rings
    viewer_client.set_draw_range("tube_advance", 1.0)
    time.sleep(0.15)

    # ALL rings should be blue
    color_check = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const col = obj.geometry.getAttribute('color');
            const nCs = obj.userData.tubeNCs;
            const nSpine = obj.userData.tubeNumSpinePoints;
            const stale = [];
            for (let ring = 0; ring < nSpine; ring++) {
                const base = ring * nCs * 3;
                const r = col.array[base];
                const b = col.array[base + 2];
                if (r > 0.1 || b < 0.9) {
                    stale.push({ ring, r, g: col.array[base + 1], b });
                }
            }
            return stale;
        }""",
        "tube_advance",
    )
    assert not color_check, (
        f"Rings have stale colors after swap + draw_range advance: {color_check}"
    )


@pytest.mark.browser
def test_parametric_tube_color_swap_during_looping_animation(
    viewer_client, viewer_page
):
    """Reproduces example 18: color swap while a looping draw_range animation
    is actively playing.  After the swap, ALL rings must show the new color —
    checked by pausing the animation and sampling the buffer."""
    n = 20
    spine = _straight_spine(n=n, length=4.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    initial_colors = np.full(n, 0xFF0000, dtype=np.uint32)  # all red

    viewer_client.add_parametric_tube(
        "tube_loop",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=initial_colors,
    )
    _wait_for_object(viewer_page, "tube_loop")

    # Build a looping draw_range animation (like example 18)
    n_frames = 60
    frame_times = np.linspace(0, 3.0, n_frames, dtype=np.float32)
    draw_fracs = np.linspace(0.0, 1.0, n_frames, dtype=np.float32)

    anim = Animation(loop=True)
    anim.set_frame_times(frame_times)
    anim.set_draw_range_data(["tube_loop"], draw_fracs.reshape(n_frames, 1))
    viewer_client.load_animation(anim)

    # Let the animation play for a bit so frontier morphing is actively happening
    time.sleep(1.0)

    # Swap colors to blue while animation is playing
    new_colors = np.full(n, 0x0000FF, dtype=np.uint32)
    viewer_client.update_parametric_tube_colors("tube_loop", new_colors)

    # Wait for the color update to be processed
    time.sleep(0.5)

    # Pause animation and set draw_range to 1.0 so all rings are visible
    viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer;
            // Stop animation playback
            v._animationPlaying = false;
        }"""
    )
    viewer_client.set_draw_range("tube_loop", 1.0)
    time.sleep(0.2)

    # Check ALL ring vertex colors — should all be blue
    color_check = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const col = obj.geometry.getAttribute('color');
            const nCs = obj.userData.tubeNCs;
            const nSpine = obj.userData.tubeNumSpinePoints;
            const md = obj.userData.tubeMorphData;
            const stale = [];
            for (let ring = 0; ring < nSpine; ring++) {
                const base = ring * nCs * 3;
                const r = col.array[base];
                const g = col.array[base + 1];
                const b = col.array[base + 2];
                if (r > 0.1 || b < 0.9) {
                    stale.push({ ring, r, g, b });
                }
            }
            // Also check md.ringColors
            const mdStale = [];
            if (md && md.ringColors) {
                for (let i = 0; i < nSpine; i++) {
                    const r = md.ringColors[i * 3];
                    const b = md.ringColors[i * 3 + 2];
                    if (r > 0.1 || b < 0.9) {
                        mdStale.push({ ring: i, r, g: md.ringColors[i * 3 + 1], b });
                    }
                }
            }
            // Check savedRingColors if frontier is morphed
            let savedInfo = null;
            if (md && md.savedRingIndex != null && md.savedRingColors) {
                savedInfo = {
                    savedRingIndex: md.savedRingIndex,
                    r: md.savedRingColors[0],
                    g: md.savedRingColors[1],
                    b: md.savedRingColors[2],
                };
            }
            return { staleVertexRings: stale, staleMdRings: mdStale, savedInfo };
        }""",
        "tube_loop",
    )
    assert not color_check["staleVertexRings"], (
        f"Vertex buffer has stale ring colors: {color_check['staleVertexRings']}"
    )
    assert not color_check["staleMdRings"], (
        f"md.ringColors has stale entries: {color_check['staleMdRings']}"
    )
    if color_check["savedInfo"]:
        si = color_check["savedInfo"]
        assert si["r"] < 0.1 and si["b"] > 0.9, f"savedRingColors has stale color: {si}"


@pytest.mark.browser
def test_parametric_tube_color_update_clears_pending_update_ranges(
    viewer_client, viewer_page
):
    from conftest import frames

    """Race condition: morphFrontierRing adds addUpdateRange on the color attr.
    If update_parametric_tube_colors runs before the renderer consumes those
    ranges, Three.js only uploads the partial ranges instead of the full buffer.

    The fix: the color update sets _colorFullUploadNeeded, the tube adds no
    color update ranges while that flag is set, and the flag is cleared from
    the mesh's onBeforeRender once the full upload has happened.

    This test simulates the frame sequence:
    1. morphFrontierRing adds partial color ranges (via set_draw_range)
    2. Color update writes full buffer, sets flag
    3. Next set_draw_range runs; morphFrontierRing must add no ranges
    4. A render clears the flag
    """
    n = 20
    spine = _straight_spine(n=n, length=4.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    initial_colors = np.full(n, 0xFF0000, dtype=np.uint32)

    viewer_client.add_parametric_tube(
        "tube_race",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=initial_colors,
    )
    _wait_for_object(viewer_page, "tube_race")

    result = viewer_page.evaluate(
        """(id) => {
            const v = window.threejsViewer;
            const obj = v._objects.get(id);
            const ud = obj.userData;
            const nCs = ud.tubeNCs;
            const nSpine = ud.tubeNumSpinePoints;
            const colAttr = obj.geometry.getAttribute('color');
            const md = ud.tubeMorphData;

            // Phase 1: morphFrontierRing adds partial color ranges
            v._setDrawRange(id, 0.5);
            const rangesFromMorph = colAttr.updateRanges.length;

            // Phase 2: Simulate color update (clears ranges, writes full buffer, sets flag)
            const out = colAttr.array;
            for (let i = 0; i < nSpine * nCs; i++) {
                out[i * 3] = 0; out[i * 3 + 1] = 0; out[i * 3 + 2] = 1;
            }
            colAttr.clearUpdateRanges();
            colAttr.needsUpdate = true;
            ud._colorFullUploadNeeded = true;
            if (md && md.ringColors) {
                for (let i = 0; i < nSpine; i++) {
                    md.ringColors[i * 3] = 0;
                    md.ringColors[i * 3 + 1] = 0;
                    md.ringColors[i * 3 + 2] = 1;
                }
            }

            // Phase 3: Next draw_range update. morphFrontierRing runs again
            // but must not add ranges while the full upload is pending.
            v._setDrawRange(id, 0.6);

            return {
                rangesFromMorph,
                rangesAfterFix: colAttr.updateRanges.length,
                flagStillPending: !!ud._colorFullUploadNeeded,
            };
        }""",
        "tube_race",
    )

    # Phase 1 should have added color ranges from morphFrontierRing
    assert result["rangesFromMorph"] > 0, (
        "morphFrontierRing should add color update ranges"
    )
    # Phase 3 must leave the attribute without ranges, so the next upload is full
    assert result["rangesAfterFix"] == 0, (
        f"Expected 0 pending color ranges after fix, got {result['rangesAfterFix']}"
    )
    assert result["flagStillPending"], (
        "_colorFullUploadNeeded must stay set until the renderer has uploaded"
    )

    # Phase 4: a render performs the full upload and clears the flag
    frames(viewer_page, 2)
    assert not viewer_page.evaluate(
        "(id) => !!window.threejsViewer._objects.get(id).userData._colorFullUploadNeeded",
        "tube_race",
    ), "_colorFullUploadNeeded was not cleared by a render"


@pytest.mark.browser
def test_parametric_tube_color_update_survives_two_draw_range_writes_per_frame(
    viewer_client, viewer_page
):
    """Issue #264: colours updated while a looping draw_range animation plays,
    then two draw-range writes land in one frame (the animation tick plus an
    embedder's own `_setDrawRange` from `onAnimationTime`). The second write
    used to re-add partial colour ranges after the first had consumed the
    full-upload flag, so the renderer uploaded only those ranges and the
    already-drawn part kept its old GPU colours."""
    from conftest import frames, settle

    n = 20
    spine = _straight_spine(n=n, length=4.0)
    widths = np.full(n, 0.3, dtype=np.float32)
    heights = np.full(n, 0.2, dtype=np.float32)
    viewer_client.add_parametric_tube(
        "tube_264",
        spine=spine,
        widths=widths,
        heights=heights,
        colors=np.full(n, 0xFF0000, dtype=np.uint32),
    )
    settle(viewer_client)

    n_frames = 60
    anim = Animation(loop=True)
    anim.set_frame_times(np.linspace(0, 3.0, n_frames, dtype=np.float32))
    anim.set_draw_range_data(
        ["tube_264"], np.linspace(0.0, 1.0, n_frames, dtype=np.float32).reshape(-1, 1)
    )
    viewer_client.load_animation(anim)
    settle(viewer_client)
    # Playback must advance the clock so the frontier is mid-pair and morphing.
    time.sleep(0.5)

    # Pause the render loop so nothing can perform the full upload before the
    # two draw-range writes land. settle() polls query_scene, which needs no
    # render, so the colour fetch still completes while paused.
    viewer_page.evaluate("() => window.threejsViewer.pause()")
    try:
        viewer_client.update_parametric_tube_colors(
            "tube_264", np.full(n, 0x0000FF, dtype=np.uint32)
        )
        settle(viewer_client)

        # Two draw-range writes in one task, the way an embedder's per-tick
        # write follows the animation's own, then inspect the attribute as the
        # renderer would see it.
        state = viewer_page.evaluate(
            """(id) => {
                const v = window.threejsViewer;
                const obj = v._objects.get(id);
                const col = obj.geometry.getAttribute('color');
                const pendingBefore = !!obj.userData._colorFullUploadNeeded;
                const st = v.getAnimationState();
                const t = st.time / st.duration;
                v._setDrawRange(id, Math.min(0.95, t + 0.013));
                v._setDrawRange(id, Math.min(0.96, t + 0.017));
                return {
                    pendingBefore,
                    pending: !!obj.userData._colorFullUploadNeeded,
                    ranges: col.updateRanges.length,
                    version: col.version,
                };
            }""",
            "tube_264",
        )
    finally:
        viewer_page.evaluate("() => window.threejsViewer.resume()")

    assert state["pendingBefore"], "colour update did not request a full upload"
    assert state["pending"], (
        "_colorFullUploadNeeded was consumed by a draw-range write before any render"
    )
    assert state["ranges"] == 0, (
        f"draw-range writes added {state['ranges']} partial colour ranges while a "
        "full upload was pending"
    )

    # A render performs the full upload and clears the flag.
    frames(viewer_page, 3)
    assert not viewer_page.evaluate(
        "(id) => !!window.threejsViewer._objects.get(id).userData._colorFullUploadNeeded",
        "tube_264",
    ), "_colorFullUploadNeeded was not cleared by a render"


# 100-spine-point bead extracted from the downstream dump tube_8f5bba97.
# Triggers the strand_collapse cross-link and wide-bead-corner bugs that
# previously rendered as a flat triangulated diamond fan / cube-cluster.
# See repro_min.py for the manual visual repro context.
_REPRO_SPINE_W_H_B64 = (
    "IAa3PYAKIb7ALya7oHu2PQApIL7O2SO7IC+2PYCrH74+CBq74OG1PSAuH75m5gK7AJa1PUCwHr7U"
    "9My6AEi1PTAzHr5IInG6wEazPcDaGr4gmvs5QFCxPXCCF76g2fM5gGetPRDNEL6gzvQ5QJClPUhp"
    "A77Ap/Q5AOqVPbAt0b2gpvQ5gEttPUCgS72ghfQ5QOpqPYBoRr0Ag/Q5QMNlPaD1Q71AlPQ5AEwj"
    "O8BAA71gnPQ5ACLHvADjxbzgHvQ5YHMavcCxpbwgnfY5oOQ1vUCFlbwgue85gJ1DvUB+jbzA/v05"
    "YFxRvUCUhbxAnvO5gDBTvYCLhLy4uHi64ANVvcB5g7xwfLC6wNZWvQBogrw8ete6IKxYvUBjgbyc"
    "5ue6IHhbvYAdf7ywr+m6QEJevYBOe7ywuem6QKdjvYD/cbyMsem6AH1ovYCQY7yQxem6wEBrvYBC"
    "TrwYuum6QLBrvQBiOrzkyum6oJ9rvYBlMLxAium64DNrvQB+Jrw4Sd+6oOxqvYD8HrxASMK6oKRq"
    "vYBxF7y0GJq6oDZqvYATELxodUC6wMJpvQCrCLzAire5wI9kvQD6e7sA7f05oDxfvQDgKzrgse05"
    "YGRUvYCBHTwAAvc5IAM/vQAR4jzA8vQ5wHIUvVBCgj2AB/U5IKERvbCGhj3gnvU5AN0HvfAYiz2g"
    "mfQ5wKT9vACajD0AdvQ5AKSsPBCeqz2gpPQ5gNFAPSAruz1gsfQ5gPl1PXD/wj3AqfQ5IE6IPQDh"
    "xj3ArvQ54PGOPTDXyD1gq/Q5QKaVPZCZyj0ArfQ5YJuWPTDLyj1ArPQ54JGXPZD5yj3grPQ5YIiY"
    "PZAlyz2grPQ5wIGZPWA4yz3ArPQ54LmaPTBayz3ArPQ5IPCbPXBeyz3ArPQ5AF+ePTAeyz3ArPQ5"
    "ALigPeAWyj3ArPQ5QKmhPWAxyT3ArPQ5AD2iPTAPyD3ArPQ5IJaiPeAhxz3ArPQ5IKqiPRAtxj3A"
    "rPQ5QLuiPYAxxT3ArPQ5QKeiPQA4xD3ArPQ54EKgPaCiuj3ArPQ5QHadPaAfsT3ArPQ5QOmXPVAf"
    "nj3ArPQ5gMSMPYApcD3ArPQ5wPNsPUDcrzzArPQ5gIRqPYBwpTzArPQ5AE9lPQCboDzArPQ5AGgw"
    "OwDrgjvArPQ5wCPEvADOebvArPQ5oJEYvQDJ/LvArPQ5oNgzvYBnHrzArPQ5IHhBvQBXLrzArPQ5"
    "IDVPvQDVPLzArPQ5gCdRvQCRPrzArPQ5gB5TvQD7P7zArPQ5QBZVvQBPQbzArPQ5gA5XvYCgQrzA"
    "rPQ5ILdZvYBwRLzArPQ5IGZcvYDDRbzArPQ5AL5hvYCaSLzArPQ5YORnvYCzTbzArPQ5ABptvYAf"
    "W7zArPQ54ORvvQC/a7zArPQ5oPZxvQDwfbzArPQ5YKZyvYC9grzArPQ5gGpzvUBohrzArPQ54AF0"
    "vQBCirygrPQ5AKN0vcACjrzArPQ5oKp4vUAfqbyArPQ5IMV8vcDlw7xArfQ50D+CvUBw+rwArPQ5"
    "4FGGvaAMGL2ArfQ5IBeLvQByMb3AsfQ5UO6MvcBiM72gsfQ5IJSPveB4Mr0AmvQ5kAKSvaAfK72A"
    "lvQ5XPyCPHJTgjzIgH087S9xPBLVYTwFQ1I8f2o8PH9qPDx/ajw8f2o8PH9qPDx/ajw8f2o8PH9q"
    "PDx/ajw8f2o8PH9qPDx/ajw8f2o8POS0ZTyNUXk8fGaFPODAizxNgI486sqOPOrKjjzqyo486sqO"
    "POrKjjzqyo486sqOPPgLjTzhYog8slyBPF7mcTxkR2A8f2o8PH9qPDx/ajw8f2o8PH9qPDx/ajw8"
    "f2o8PH9qPDx/ajw8f2o8PH9qPDx/ajw8f2o8PJIyXDzRcXA8WfiBPJKdiTxu54086sqOPOrKjjzq"
    "yo486sqOPOrKjjz6uY48uNaLPGpdhTxEnng8VjdkPH9qPDx/ajw8f2o8PH9qPDx/ajw8f2o8PH9q"
    "PDx/ajw8f2o8PH9qPDx/ajw8f2o8PJO+WzxodXA8MC6CPCDbiTyxCY486sqOPOrKjjzqyo486sqO"
    "POrKjjzqyo48WnyNPGhaiTw9iYI8JD10PIb3YTx/ajw8f2o8PH9qPDx/ajw8f2o8PH9qPDx/ajw8"
    "f2o8PKabRDsmX0Y7A+1PO61iYDsZ6HQ7ptuEO7x0kzuMZ5M7vHSTO2x0kztadJM7SnKTOyBykzs0"
    "c5M7t3OTO+Brkzu8dJM7giWTO7x0kzu3QGg7tCVKO0L2LzvFlhw7MFcUO7x0Ezu8dBM7vHQTOxpx"
    "Ezu8dBM7cW4TO7x0EztFrxg7TOYmO4ZHOzvTv1U7Tn1wO7x0kzsPBZM7vHSTO7x0kzu8dJM7vHST"
    "O4pzkztQcZM7O3STO7x0kzuNdJM7vHSTO6V0kzvXrnY7LfVXO25fOjsyKyM7JicWO7x0Ezu8dBM7"
    "vHQTO7x0Ezu8dBM7IqgTO9FrHDvJETA72Y1LO7yDaju8dJM7vHSTO7x0kzu8dJM7vHSTO7x0kzu8"
    "dJM7vHSTO7x0kzu8dJM7vHSTO7x0kzveXnc7uu9XOwW8OTtgcCI7Kr8VO7x0Ezu8dBM7vHQTO7x0"
    "Ezu8dBM7vHQTOyRsFzsM9yM7sKc4OywzUjuJ7W07t3STO7x0kzuxdJM7vHSTO7x0kzu8dJM7knOT"
    "O1hzkzs="
)


def _decode_repro_bead(scale=100.0):
    import base64

    n = 100
    buf = np.frombuffer(base64.b64decode(_REPRO_SPINE_W_H_B64), dtype=np.float32)
    spine = buf[: n * 3].reshape(n, 3).copy() * scale
    widths = buf[n * 3 : n * 3 + n].copy() * scale
    heights = buf[n * 3 + n :].copy() * scale
    return spine, widths, heights


@pytest.mark.browser
def test_parametric_tube_strand_collapse_repro_renders_clean(
    viewer_client, viewer_page
):
    """Regression for the strand_collapse cross-link / wide-bead-corner bugs.

    The 100-pt bead previously rendered as a flat triangulated diamond fan /
    cube-cluster across multi-corner spans when strand_collapse=True. After
    the fix, the mesh must (a) have no NaN/Inf positions and (b) have a
    bounding box that matches strand_collapse=False within tolerance — the
    fold only pulls inside-bend strands inward, so the outer envelope is
    preserved.
    """
    spine, widths, heights = _decode_repro_bead()

    viewer_client.add_parametric_tube(
        "repro_baseline",
        spine=spine,
        widths=widths,
        heights=heights,
        anchor="top",
        lod=False,
    )
    _wait_for_object(viewer_page, "repro_baseline")

    viewer_client.add_parametric_tube(
        "repro_collapsed",
        spine=spine,
        widths=widths,
        heights=heights,
        anchor="top",
        lod=False,
        strand_collapse=True,
    )
    _wait_for_object(viewer_page, "repro_collapsed")
    _wait_for_collapse(viewer_page, "repro_collapsed")

    info = viewer_page.evaluate(
        """(ids) => {
            const out = {};
            for (const id of ids) {
                const obj = window.threejsViewer._objects.get(id);
                const pos = obj.geometry.getAttribute('position').array;
                let nonFinite = 0;
                for (let i = 0; i < pos.length; i++) {
                    if (!Number.isFinite(pos[i])) nonFinite++;
                }
                obj.geometry.computeBoundingBox();
                const bb = obj.geometry.boundingBox;
                const u = obj.userData.uncollapsedPositions;
                let maxMove = 0;
                if (u && u.length === pos.length) {
                    for (let i = 0; i < pos.length; i += 3) {
                        const dx = pos[i] - u[i];
                        const dy = pos[i + 1] - u[i + 1];
                        const dz = pos[i + 2] - u[i + 2];
                        const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
                        if (d > maxMove) maxMove = d;
                    }
                }
                out[id] = {
                    nonFinite,
                    w: bb.max.x - bb.min.x,
                    h: bb.max.y - bb.min.y,
                    d: bb.max.z - bb.min.z,
                    maxMove,
                };
            }
            return out;
        }""",
        ["repro_baseline", "repro_collapsed"],
    )

    base = info["repro_baseline"]
    coll = info["repro_collapsed"]

    # The genuine fold must still fire under the default snap factor (0.25) —
    # at least one ring vertex should have moved noticeably from its mitered
    # baseline. Use the smallest width in the bead (~50 mm at scale) as a
    # conservative lower bound; the actual fold pulls strands by a larger
    # fraction of W on this dataset even at the gentler default.
    min_w = float(np.min(widths))
    assert coll["maxMove"] > 0.1 * min_w, (
        "strand_collapse fold did not fire: max ring movement "
        f"{coll['maxMove']:.3f} ≤ 0.1·minW ({0.1 * min_w:.3f}) — "
        "the default snap factor may have over-rejected the genuine fold"
    )

    assert base["nonFinite"] == 0, f"baseline has {base['nonFinite']} NaN/Inf positions"
    assert coll["nonFinite"] == 0, (
        f"strand_collapse has {coll['nonFinite']} NaN/Inf positions"
    )

    # Outer envelope is set by the cross-section's outside strands, which
    # strand_collapse never touches. Bbox must match within a couple percent
    # of the larger dimension. Before the cross-link guard, the diamond fan
    # warped the envelope by snapping inside-bend strands of unrelated
    # corners together (visually flat, geometrically detectable as bbox
    # drift on this dataset).
    tol = 0.02 * max(base["w"], base["h"], base["d"])
    assert abs(coll["w"] - base["w"]) < tol, (
        f"bbox width drifted: baseline={base['w']:.3f}, collapsed={coll['w']:.3f}"
    )
    assert abs(coll["h"] - base["h"]) < tol, (
        f"bbox height drifted: baseline={base['h']:.3f}, collapsed={coll['h']:.3f}"
    )
    assert abs(coll["d"] - base["d"]) < tol, (
        f"bbox depth drifted: baseline={base['d']:.3f}, collapsed={coll['d']:.3f}"
    )


def _u_shaped_cross_toolpath(separation_factor=0.3, W=10.0, leg_n=20):
    """Two parallel legs separated by ``separation_factor * W`` in Y.

    The spines pass the existing FOLD_SEP_FACTOR=0.5 guard (separation < 0.5·W)
    but the seg-seg midpoint between offset strands lands far from the rings,
    which used to produce > 2·W ring displacement. The snap-distance guard
    introduced here rejects that snap; max(|pos - uncollapsed|) must remain
    ≤ max(W, H).
    """
    x_fwd = np.linspace(0.0, 50.0, leg_n, dtype=np.float32)
    x_back = x_fwd[::-1]
    fwd = np.column_stack([x_fwd, np.zeros_like(x_fwd), np.zeros_like(x_fwd)])
    back = np.column_stack(
        [x_back, np.full_like(x_back, separation_factor * W), np.zeros_like(x_back)]
    )
    spine = np.vstack([fwd, back]).astype(np.float32)
    widths = np.full(spine.shape[0], W, dtype=np.float32)
    heights = np.full(spine.shape[0], W, dtype=np.float32)
    return spine, widths, heights


@pytest.mark.browser
def test_parametric_tube_strand_collapse_snap_distance_guarded(
    viewer_client, viewer_page
):
    """Cross-toolpath coincidence — snap target sits far from rings.

    With ``max_snap_factor=1.0`` no ring should move more than ``max(W, H)``
    from its mitered baseline. Without the guard, this same input produced
    displacements > 2·W on real downstream dumps.
    """
    spine, widths, heights = _u_shaped_cross_toolpath()
    W = float(widths[0])

    viewer_client.add_parametric_tube(
        "u_guard",
        spine=spine,
        widths=widths,
        heights=heights,
        anchor="top",
        lod=False,
        strand_collapse={"max_snap_factor": 1.0},
    )
    _wait_for_object(viewer_page, "u_guard")
    _wait_for_collapse(viewer_page, "u_guard")

    max_move = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const pos = obj.geometry.getAttribute('position').array;
            const u = obj.userData.uncollapsedPositions;
            let maxMove = 0;
            for (let i = 0; i < pos.length; i += 3) {
                const dx = pos[i] - u[i];
                const dy = pos[i + 1] - u[i + 1];
                const dz = pos[i + 2] - u[i + 2];
                const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
                if (d > maxMove) maxMove = d;
            }
            return maxMove;
        }""",
        "u_guard",
    )
    assert max_move <= W + 1e-3, (
        f"strand_collapse moved a ring by {max_move:.3f} mm — exceeds "
        f"max_snap_factor * max(W, H) = {W:.3f} mm"
    )


@pytest.mark.browser
def test_parametric_tube_set_strand_collapse_enabled_round_trips(
    viewer_client, viewer_page
):
    """Toggling strand_collapse off then back on restores the collapsed buffer.

    The viewer keeps both buffers alive in userData; toggling is an O(N)
    copy from the right buffer into the geometry's position attribute.
    """
    spine, widths, heights = _decode_repro_bead()
    tube_id = "toggle_tube"

    viewer_client.add_parametric_tube(
        tube_id,
        spine=spine,
        widths=widths,
        heights=heights,
        anchor="top",
        lod=False,
        strand_collapse=True,
    )
    _wait_for_object(viewer_page, tube_id)
    _wait_for_collapse(viewer_page, tube_id)

    def positions():
        return viewer_page.evaluate(
            """(id) => Array.from(
                window.threejsViewer._objects.get(id)
                    .geometry.getAttribute('position').array
            )""",
            tube_id,
        )

    collapsed = np.asarray(positions(), dtype=np.float32)

    viewer_client.set_strand_collapse_enabled(tube_id, False)
    time.sleep(0.2)
    uncollapsed = np.asarray(positions(), dtype=np.float32)
    assert not np.allclose(collapsed, uncollapsed), (
        "toggle off did not change the rendered position buffer"
    )

    viewer_client.set_strand_collapse_enabled(tube_id, True)
    time.sleep(0.2)
    re_collapsed = np.asarray(positions(), dtype=np.float32)
    np.testing.assert_allclose(collapsed, re_collapsed)


# --- Corner / reversal rendering regressions (directional miter, frame
# freeze, miter limit, deposition bias) ---


def _elbow_spine(step=0.5, leg=2.0):
    """L in the x-z plane: horizontal leg along +x, then vertical leg up."""
    n_leg = int(leg / step)
    pts = [(i * step, 0.0, 0.0) for i in range(n_leg + 1)]
    pts += [(leg, 0.0, (i + 1) * step) for i in range(n_leg)]
    return np.array(pts, dtype=np.float32)


@pytest.mark.browser
def test_parametric_tube_vertical_elbow_no_lateral_flare(viewer_client, viewer_page):
    """A turn in the vertical plane miters along V (the turn plane), not U:
    the bead must not flare sideways at a layer-change elbow. The old
    u-axis-only miter inflated the corner ring's lateral extent by
    1/cos(45 deg) ~ 1.41x."""
    spine = _elbow_spine()
    n = len(spine)
    w, h = 0.4, 0.2
    viewer_client.add_parametric_tube(
        "elbow",
        spine=spine,
        widths=np.full(n, w, dtype=np.float32),
        heights=np.full(n, h, dtype=np.float32),
    )
    _wait_for_object(viewer_page, "elbow")
    info = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const pos = obj.geometry.getAttribute('position').array;
            let maxAbsY = 0, nonFinite = 0;
            for (let i = 0; i < pos.length; i += 3) {
                const y = Math.abs(pos[i + 1]);
                if (y > maxAbsY) maxAbsY = y;
                if (!Number.isFinite(pos[i]) || !Number.isFinite(pos[i+1])
                    || !Number.isFinite(pos[i+2])) nonFinite++;
            }
            return { maxAbsY, nonFinite };
        }""",
        "elbow",
    )
    assert info["nonFinite"] == 0
    # Lateral extent stays at half-width everywhere (+ deposition bias and
    # fp slack). Old behavior: 0.5 * w * 1.414 = 0.283.
    assert info["maxAbsY"] < 0.5 * w * 1.02, info


@pytest.mark.browser
def test_parametric_tube_dense_riser_frames_frozen(viewer_client, viewer_page):
    """Interior riser samples (vertical tangent, |T.up| > 0.99) must inherit a
    neighboring out-of-cone frame instead of the fallback-axis seed. The old
    seed flip planted V ~90-135 deg away from the neighbors (crumple knots)."""
    spine = _elbow_spine(step=0.1)
    n = len(spine)
    viewer_client.add_parametric_tube(
        "riser",
        spine=spine,
        widths=np.full(n, 0.4, dtype=np.float32),
        heights=np.full(n, 0.2, dtype=np.float32),
    )
    _wait_for_object(viewer_page, "riser")
    worst = viewer_page.evaluate(
        """([id, n]) => {
            const ud = window.threejsViewer._objects.get(id).userData;
            const md = ud.tubeMorphData;
            const lf = md.localFrames, tg = md.tangents, jv = ud.tubeJointVerts;
            const jointOf = (i) => { for (let q = 0; q < jv.length; q++) if (jv[q] === i) return q; return -1; };
            const cone = (i) => jointOf(i) < 0 && Math.abs(tg[i * 3 + 2]) > 0.99;
            // Every in-cone ring's V must equal a *bracketing out-of-cone*
            // ring's V verbatim (frame freeze). In-cone neighbors don't
            // count: a run touching the spine end has only one valid side.
            // A joined elbow bounds the run with its outgoing ring (entry)
            // or its incoming strip ring (exit).
            let worst = 1;
            for (let i = 0; i < n; i++) {
                if (!cone(i)) continue;
                let a = i; while (a > 0 && cone(a)) a--;
                let b = i; while (b < n - 1 && cone(b)) b++;
                const dot = (j, k) =>
                    lf[j*6+3]*lf[k*6+3] + lf[j*6+4]*lf[k*6+4] + lf[j*6+5]*lf[k*6+5];
                const dotJoint = (j, q) =>
                    lf[j*6+3]*md.jointFrames[q*9+3] + lf[j*6+4]*md.jointFrames[q*9+4] + lf[j*6+5]*md.jointFrames[q*9+5];
                let best = -1;
                if (!cone(a)) best = Math.max(best, jointOf(a) >= 0 ? dotJoint(i, jointOf(a)) : dot(i, a));
                if (!cone(b)) best = Math.max(best, dot(i, b));
                if (best === -1) continue; // whole spine in cone: not this test
                if (best < worst) worst = best;
            }
            return worst;
        }""",
        ["riser", n],
    )
    # Frozen frames are copied verbatim from a run-bracketing ring. Old
    # behavior: fallback-seeded V at ~45-135 deg from both sides (dot <= 0.71).
    assert worst > 0.999, f"in-cone ring V matches no bracketing frame: dot={worst}"


@pytest.mark.browser
@pytest.mark.parametrize("joins", ["miter", "round"])
def test_parametric_tube_miter_limit_bevels_sharp_corners(
    viewer_client, viewer_page, joins
):
    """With joins="miter": turns sharper than 120 deg (miter ratio >
    TUBE_MITER_LIMIT = 2) drop to a bevel; a 119 deg turn keeps its ~2x miter.
    The old limit of 4 let a 150 deg corner grow a 3.86x blade. With round
    joins both corners carry a fan instead: the outside of the corner ring
    stays on the bead and its inside meets the next leg at the inner miter."""

    def corner_spine(turn_deg):
        a = np.radians(turn_deg)
        d_in = np.array([1.0, 0.0, 0.0])
        d_out = np.array([np.cos(a), np.sin(a), 0.0])
        pts = [(-2 + i * 0.5) * d_in for i in range(5)]  # ... -> origin
        pts += [(i * 0.5) * d_out for i in range(1, 5)]
        return np.array(pts, dtype=np.float32)

    w, h = 0.8, 0.3
    results = {}
    for name, deg in [("c150", 150.0), ("c119", 119.0)]:
        spine = corner_spine(deg)
        n = len(spine)
        viewer_client.add_parametric_tube(
            name,
            spine=spine,
            widths=np.full(n, w, dtype=np.float32),
            heights=np.full(n, h, dtype=np.float32),
            joins=joins,
        )
        _wait_for_object(viewer_page, name)
        # corner ring = index 4 (origin); max planar offset of its verts
        results[name] = viewer_page.evaluate(
            """([id, ringIdx]) => {
                const obj = window.threejsViewer._objects.get(id);
                const pos = obj.geometry.getAttribute('position').array;
                const nCs = obj.userData.tubeNCs;
                let maxR = 0, minR = Infinity;
                for (let j = 0; j < nCs; j++) {
                    const k = (ringIdx * nCs + j) * 3;
                    const r = Math.hypot(pos[k], pos[k + 1]);
                    if (r > maxR) maxR = r;
                    if (r < minR) minR = r;
                }
                return [maxR, minR];
            }""",
            [name, 4],
        )
        joints = viewer_page.evaluate(
            "id => Array.from(window.threejsViewer._objects.get(id).userData.tubeJointVerts)",
            name,
        )
        assert joints == ([4] if joins == "round" else []), (name, joints)
    hw = w / 2
    if joins == "round":
        for name, deg in [("c150", 150.0), ("c119", 119.0)]:
            far, near = results[name]
            # Inside: the tip sits on the inner miter point. Outside: on the bead.
            assert far == pytest.approx(hw / np.cos(np.radians(deg / 2)), rel=0.01)
            assert near < hw * 1.05, results
        return
    # 150 deg: beveled -> corner verts stay within the unmitered half-width.
    assert results["c150"][0] < hw * 1.05, results
    # 119 deg: mitered -> widest vert sits at ~1.97x half-width along the
    # bisector (old and new behavior agree here; guards the limit boundary).
    assert hw * 1.8 < results["c119"][0] < hw * 2.1, results


@pytest.mark.browser
def test_parametric_tube_retrace_nests_by_deposition_bias(viewer_client, viewer_page):
    """An exact retrace A->B->A renders the return leg strictly nested outside
    the forward leg (later-deposited wins) instead of two coincident,
    tie-breaking surfaces."""
    n_half = 21
    fwd = np.linspace(0.0, 4.0, n_half, dtype=np.float32)
    xs = np.concatenate([fwd, fwd[-2::-1]])
    spine = np.column_stack([xs, np.zeros_like(xs), np.zeros_like(xs)])
    n = len(spine)
    viewer_client.add_parametric_tube(
        "retrace",
        spine=spine,
        widths=np.full(n, 0.8, dtype=np.float32),
        heights=np.full(n, 0.3, dtype=np.float32),
    )
    _wait_for_object(viewer_page, "retrace")
    i_fwd = 10  # x = 2.0 forward
    i_ret = n - 1 - i_fwd  # same x on the return leg
    d = viewer_page.evaluate(
        """([id, iF, iR]) => {
            const obj = window.threejsViewer._objects.get(id);
            const pos = obj.geometry.getAttribute('position').array;
            const nCs = obj.userData.tubeNCs;
            const ext = (i) => {
                let zTop = -Infinity, yMax = -Infinity;
                for (let j = 0; j < nCs; j++) {
                    const k = (i * nCs + j) * 3;
                    if (pos[k + 2] > zTop) zTop = pos[k + 2];
                    if (Math.abs(pos[k + 1]) > yMax) yMax = Math.abs(pos[k + 1]);
                }
                return { zTop, yMax };
            };
            return { f: ext(iF), r: ext(iR) };
        }""",
        ["retrace", i_fwd, i_ret],
    )
    dz = d["r"]["zTop"] - d["f"]["zTop"]
    dy = d["r"]["yMax"] - d["f"]["yMax"]
    assert dz > 1e-6, f"return top not above forward top: dz={dz}"
    assert dy > 1e-6, f"return side not outside forward side: dy={dy}"
    # and the bias stays sub-visual (< 0.1% of the bead size)
    assert dz < 0.3 * 1e-3 and dy < 0.8 * 1e-3, (dz, dy)


@pytest.mark.browser
def test_parametric_tube_retrace_anchor_top_nests_on_all_faces(
    viewer_client, viewer_page
):
    """anchor="top" retrace must nest on the TOP face too. The bias used to
    scale the section about the spine point — which sits ON the top face for
    anchor="top", so both legs kept their top facet at exactly v=0 and the
    face seen from above still z-fought. The anchor offset is now captured
    from the unbiased heights (scale about the anchored section centre)."""
    n_half = 21
    fwd = np.linspace(0.0, 4.0, n_half, dtype=np.float32)
    xs = np.concatenate([fwd, fwd[-2::-1]])
    spine = np.column_stack([xs, np.zeros_like(xs), np.zeros_like(xs)])
    n = len(spine)
    viewer_client.add_parametric_tube(
        "retrace_top",
        spine=spine,
        widths=np.full(n, 0.8, dtype=np.float32),
        heights=np.full(n, 0.3, dtype=np.float32),
        anchor="top",
    )
    _wait_for_object(viewer_page, "retrace_top")
    i_fwd = 10
    i_ret = n - 1 - i_fwd  # same x on the return leg
    d = viewer_page.evaluate(
        """([id, iF, iR]) => {
            const obj = window.threejsViewer._objects.get(id);
            const pos = obj.geometry.getAttribute('position').array;
            const nCs = obj.userData.tubeNCs;
            const ext = (i) => {
                let zTop = -Infinity, zBot = Infinity, yMax = -Infinity;
                for (let j = 0; j < nCs; j++) {
                    const k = (i * nCs + j) * 3;
                    if (pos[k + 2] > zTop) zTop = pos[k + 2];
                    if (pos[k + 2] < zBot) zBot = pos[k + 2];
                    if (Math.abs(pos[k + 1]) > yMax) yMax = Math.abs(pos[k + 1]);
                }
                return { zTop, zBot, yMax };
            };
            return { f: ext(iF), r: ext(iR) };
        }""",
        ["retrace_top", i_fwd, i_ret],
    )
    dz_top = d["r"]["zTop"] - d["f"]["zTop"]
    dz_bot = d["f"]["zBot"] - d["r"]["zBot"]
    dy = d["r"]["yMax"] - d["f"]["yMax"]
    assert dz_top > 1e-6, f"anchored top face did not separate: dz={dz_top}"
    assert dz_bot > 1e-6, f"return bottom not below forward bottom: dz={dz_bot}"
    assert dy > 1e-6, f"return side not outside forward side: dy={dy}"
    # sub-visual: the whole bias is <= 0.1% of the bead size
    assert dz_top < 0.3 * 1e-3 and dz_bot < 0.5 * 1e-3 and dy < 0.8 * 1e-3, d


@pytest.mark.browser
def test_parametric_tube_anchor_top_bias_survives_lod(viewer_client, viewer_page):
    """The anchor-top deposition bias must hold on the LOD-reduced build too:
    vOffs (anchor offsets from the unbiased heights) are subset alongside
    widths/heights through RDP, so each kept ring's top face sits above its
    spine point by (k-1)*h/2 — zero at the start, ~1.5e-4 (h*1e-3/2) at the
    end. The old spine-point scaling kept every top face at exactly v=0."""
    n = 2000
    x = np.linspace(0.0, 8.0, n, dtype=np.float32)
    y = 0.5 * np.sin(np.linspace(0, 6 * np.pi, n)).astype(np.float32)
    spine = np.column_stack([x, y, np.full(n, 1.0, dtype=np.float32)])
    viewer_client.add_parametric_tube(
        "lod_top",
        spine=spine,
        widths=np.full(n, 0.8, dtype=np.float32),
        heights=np.full(n, 0.3, dtype=np.float32),
        anchor="top",
        lod={"threshold": 0},
    )
    _wait_for_object(viewer_page, "lod_top")
    d = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const md = obj.userData.tubeMorphData;
            const pos = obj.geometry.getAttribute('position').array;
            const nCs = obj.userData.tubeNCs;
            const nRed = obj.userData.tubeNumSpinePoints;
            const topExcess = (i) => {
                let zTop = -Infinity;
                for (let j = 0; j < nCs; j++) {
                    const k = (i * nCs + j) * 3;
                    if (pos[k + 2] > zTop) zTop = pos[k + 2];
                }
                return zTop - md.spine[i * 3 + 2];
            };
            return { nRed, first: topExcess(0), last: topExcess(nRed - 1) };
        }""",
        "lod_top",
    )
    assert d["nRed"] >= 2
    ramp = d["last"] - d["first"]
    assert 5e-5 < ramp < 3e-4, (
        f"anchored top face does not ramp with deposition bias through LOD: {d}"
    )


def test_add_parametric_tube_bias_index_validation():
    """Negative offsets would scale rings down/negative in the viewer; a total
    smaller than offset + n means the ramp overshoots its own range. Both are
    caller bugs — reject in Python before anything hits the wire."""
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    spine = np.zeros((4, 3), dtype=np.float32)
    spine[:, 0] = [0, 1, 2, 3]
    widths = np.ones(4, dtype=np.float32)
    heights = np.ones(4, dtype=np.float32)

    with pytest.raises(ValueError, match="bias_index_offset"):
        c.add_parametric_tube("t", spine, widths, heights, bias_index_offset=-1)
    with pytest.raises(ValueError, match="bias_index_total"):
        c.add_parametric_tube(
            "t", spine, widths, heights, bias_index_offset=10, bias_index_total=12
        )
    # exact fit is allowed: total == offset + n
    c._binary_messages = []
    c._send_binary = lambda h, p: c._binary_messages.append((h, p))
    c.add_parametric_tube(
        "t", spine, widths, heights, bias_index_offset=10, bias_index_total=14
    )
    header, _ = c._binary_messages[-1]
    assert header["biasIndexOffset"] == 10
    assert header["biasIndexTotal"] == 14


def test_add_toolpath_threads_bias_ramp_across_segments():
    """A toolpath split at travel moves must thread ONE deposition-bias ramp
    across its segment tubes (global spine index), so a deposit/travel/retrace
    toolpath still nests later-deposited-outside across the split."""
    from threejs_viewer import ViewerClient
    from threejs_viewer.toolpath import Toolpath

    c = ViewerClient(port=0, open_browser=False)
    c._binary_messages = []
    c._send_binary = lambda h, p: c._binary_messages.append((h, p))
    c._sent = []
    c._send = lambda h: c._sent.append(h)

    # columns [t, x, y, z, w, h]; width 0 at index 3 = travel point
    t = np.arange(7, dtype=np.float32)
    x = np.arange(7, dtype=np.float32)
    zeros = np.zeros(7, dtype=np.float32)
    w = np.array([1, 1, 1, 0, 1, 1, 1], dtype=np.float32)
    h = np.full(7, 0.5, dtype=np.float32)
    tp = Toolpath(np.column_stack([t, x, zeros, zeros, w, h]))

    c.add_toolpath("tp", tp)

    headers = [hdr for hdr, _ in c._binary_messages]
    assert len(headers) == 2, [h["id"] for h in headers]
    seg0, seg1 = headers
    assert seg0["id"] == "tp_seg_0"
    # offset 0 is omitted (falsy) but the total must pin the global ramp
    assert "biasIndexOffset" not in seg0
    assert seg0["biasIndexTotal"] == 7
    assert seg1["id"] == "tp_seg_1"
    assert seg1["biasIndexOffset"] == 4
    assert seg1["biasIndexTotal"] == 7


# --- Per-draw WebGL index-cap chunking (issues #113/#114) ------------------


def _helix_tube_args(n):
    """A helix spine of n points — enough ring-pairs to exceed a lowered cap."""
    t = np.linspace(0.0, 6.0 * np.pi, n)
    spine = np.column_stack(
        [np.cos(t) * 20.0, np.sin(t) * 20.0, np.linspace(0.0, 60.0, n)]
    ).astype(np.float32)
    widths = np.full(n, 3.0, np.float32)
    heights = np.full(n, 2.0, np.float32)
    return spine, widths, heights


@pytest.mark.browser
def test_parametric_tube_chunks_when_over_draw_cap(viewer_client, viewer_page):
    """A tube whose index count exceeds the per-draw WebGL cap is split into
    geometry groups + a material array so it renders in multiple draw calls
    instead of silently truncating (#113). Uses a lowered cap test seam so we
    don't have to build a genuinely 24M-index tube."""
    # 5000-index cap: a 400-pt tube (399 ring-pairs * 36 = 14364 idx + caps)
    # exceeds it and must chunk into 3 groups.
    viewer_page.evaluate("() => { window.__tubeDrawCapOverride = 5000; }")
    spine, widths, heights = _helix_tube_args(400)
    viewer_client.add_parametric_tube("big", spine, widths, heights, lod=False)
    _wait_for_object(viewer_page, "big")

    info = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            const geo = obj.geometry;
            const groups = geo.groups.map(g => ({ start: g.start, count: g.count }));
            return {
                total: geo.getIndex().count,
                cap: 5000,
                isArray: Array.isArray(obj.material),
                matLen: Array.isArray(obj.material) ? obj.material.length : 1,
                groups,
            };
        }""",
        "big",
    )

    assert info["total"] > info["cap"], "tube should exceed the lowered cap"
    assert info["isArray"], "over-cap tube must use a material array for multi-draw"
    assert len(info["groups"]) > 1, "over-cap tube must be split into >1 group"
    # Groups must tile [0, total) contiguously, each <= cap and triangle-aligned.
    expected_start = 0
    covered = 0
    for g in info["groups"]:
        assert g["start"] == expected_start, "groups must be contiguous"
        assert g["count"] <= info["cap"], "each group must fit under the cap"
        assert g["count"] % 3 == 0, "each group must be whole triangles"
        expected_start += g["count"]
        covered += g["count"]
    assert covered == info["total"], "groups must cover the whole index buffer"


@pytest.mark.browser
def test_parametric_tube_draw_range_spans_chunks(viewer_client, viewer_page):
    """set_draw_range on a chunked tube reveals a single contiguous [0, N)
    range that the renderer intersects with each group — the reveal spans
    chunks with no special handling."""
    viewer_page.evaluate("() => { window.__tubeDrawCapOverride = 5000; }")
    spine, widths, heights = _helix_tube_args(400)
    viewer_client.add_parametric_tube("dr", spine, widths, heights, lod=False)
    _wait_for_object(viewer_page, "dr")

    viewer_client.set_draw_range("dr", 0.5)
    time.sleep(0.3)
    info = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            return {
                total: obj.geometry.getIndex().count,
                drawStart: obj.geometry.drawRange.start,
                drawCount: obj.geometry.drawRange.count,
                nGroups: obj.geometry.groups.length,
            };
        }""",
        "dr",
    )
    # Half-reveal draws a partial contiguous range that crosses group
    # boundaries; groups stay intact (they partition the buffer positionally).
    assert info["drawStart"] == 0
    assert 0 < info["drawCount"] < info["total"], (
        f"draw range {info['drawCount']} should be a partial reveal of {info['total']}"
    )
    assert info["nGroups"] > 1, "chunking must survive a draw-range update"


@pytest.mark.browser
def test_parametric_tube_under_cap_no_chunking(viewer_client, viewer_page):
    """A tube under the cap keeps a single material and no geometry groups —
    byte-identical to the pre-#113 behaviour."""
    viewer_page.evaluate("() => { window.__tubeDrawCapOverride = 0; }")  # default cap
    spine, widths, heights = _simple_tube_args()
    viewer_client.add_parametric_tube("small", spine, widths, heights, lod=False)
    _wait_for_object(viewer_page, "small")
    info = viewer_page.evaluate(
        """(id) => {
            const obj = window.threejsViewer._objects.get(id);
            return {
                isArray: Array.isArray(obj.material),
                nGroups: obj.geometry.groups.length,
            };
        }""",
        "small",
    )
    assert not info["isArray"], "under-cap tube must keep a single material"
    assert info["nGroups"] == 0, "under-cap tube must have no geometry groups"


# --- Bead texture (arc-length UVs) ---


def _png_bytes(width=8, height=4):
    """A tiny valid RGB PNG, built by hand (no image dependency)."""
    import struct
    import zlib

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + bytes((60 * y, 200, 128)) * width for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


_TUBE_UV_INFO = """(id) => {
    const o = window.threejsViewer._objects.get(id);
    const uv = o.geometry.getAttribute('uv');
    const mat = Array.isArray(o.material) ? o.material[0] : o.material;
    const lod = o.userData.tubeLOD;
    return {
        uv: uv ? Array.from(uv.array) : null,
        nVerts: o.geometry.getAttribute('position').count,
        nSpine: o.userData.tubeNumSpinePoints,
        endCapBase: o.userData.tubeEndCapBase,
        kept: lod && lod.keptIndices ? Array.from(lod.keptIndices) : null,
        hasMap: !!mat.map,
        normalMap: mat.normalMap ? [mat.normalMap.colorSpace, mat.normalMap.repeat.x] : null,
        roughnessMap: mat.roughnessMap ? [mat.roughnessMap.colorSpace, mat.roughnessMap.repeat.x] : null,
        mapColorSpace: mat.map ? mat.map.colorSpace : null,
        repeat: mat.map ? [mat.map.repeat.x, mat.map.repeat.y] : null,
        wrapS: mat.map ? mat.map.wrapS : null,
        color: mat.color.getHex(),
        textures: window.threejsViewer._tubeTextures.size,
    };
}"""


def _bent_spine():
    """Straight run, a 90 degree corner, then a climbing run: arc length is
    not any single coordinate."""
    return np.array(
        [[0, 0, 0], [10, 0, 0], [20, 0, 0], [20, 15, 0], [20, 30, 5]],
        dtype=np.float32,
    )


def _arc(spine):
    return np.concatenate(
        [[0.0], np.cumsum(np.linalg.norm(np.diff(spine, axis=0), axis=1))]
    )


def test_add_parametric_tube_texture_header(tmp_path):
    from threejs_viewer import ViewerClient

    c = ViewerClient(port=0, open_browser=False)
    sent = []
    c._send = sent.append
    spine = _bent_spine()
    w = np.full(len(spine), 4.0, dtype=np.float32)
    h = np.full(len(spine), 2.0, dtype=np.float32)
    png = _png_bytes()
    path = tmp_path / "bead.png"
    path.write_bytes(png)

    c.add_parametric_tube("a", spine, w, h, texture=png)
    c.add_parametric_tube("b", spine, w, h, texture=path, texture_length=10)
    c.add_parametric_tube("plain", spine, w, h)

    a, b, plain = sent
    assert a["texture"]["length"] == 25.0
    assert b["texture"]["length"] == 10.0
    # Same bytes, same URL: the viewer loads the image once.
    assert a["texture"]["url"] == b["texture"]["url"]
    key = "/" + a["texture"]["url"].rsplit("/", 1)[1]
    assert c._blob_store[key] == png
    # The colour multiplies the texture, so a textured bead defaults to white.
    assert a["color"] == 0xFFFFFF
    assert "texture" not in plain and plain["color"] == 0x7AB8CC

    with pytest.raises(ValueError, match="texture_length"):
        c.add_parametric_tube("bad", spine, w, h, texture=png, texture_length=0)

    # Normal and roughness maps ride in the same header field, with or
    # without a colour map (which is what turns the default colour white).
    other = _png_bytes(4, 4)
    c.add_parametric_tube("m", spine, w, h, normal_map=other, roughness_map=png)
    maps = sent[-1]["texture"]
    assert set(maps) == {"normalUrl", "roughnessUrl", "length"}
    assert maps["roughnessUrl"] == a["texture"]["url"] != maps["normalUrl"]
    assert sent[-1]["color"] == 0x7AB8CC


@pytest.mark.browser
def test_parametric_tube_texture_uvs_follow_arc_length(viewer_client, viewer_page):
    """A textured bead gets u = arc length along the spine (so the image
    follows the path round corners and repeats every texture_length) and a
    v that mirrors top to bottom; an untextured bead gets no uv attribute."""
    from conftest import settle

    spine = _bent_spine()
    n = len(spine)
    w = np.full(n, 4.0, dtype=np.float32)
    h = np.full(n, 2.0, dtype=np.float32)
    png = _png_bytes()
    viewer_client.add_parametric_tube(
        "bead",
        spine,
        w,
        h,
        texture=png,
        texture_length=10,
        bead_ends="nozzle",
    )
    viewer_client.add_parametric_tube(
        "twin",
        spine + [0, 0, 20],
        w,
        h,
        texture=png,
        texture_length=10,
        normal_map=png,
        roughness_map=_png_bytes(4, 4),
        bead_ends="nozzle",
    )
    viewer_client.add_parametric_tube(
        "plain", spine + [0, 0, 40], w, h, bead_ends="nozzle"
    )
    settle(viewer_client)

    info = viewer_page.evaluate(_TUBE_UV_INFO, "bead")
    assert info["hasMap"] and info["color"] == 0xFFFFFF
    assert info["repeat"] == pytest.approx([0.1, 1.0])
    assert info["wrapS"] == 1000  # THREE.RepeatWrapping
    # One sRGB colour texture shared by both beads, plus the twin's two
    # linear data maps (the same image as a normal map is a separate, linear
    # texture).
    assert info["textures"] == 3
    assert info["mapColorSpace"] == "srgb"
    twin = viewer_page.evaluate(_TUBE_UV_INFO, "twin")
    assert twin["normalMap"] == ["", pytest.approx(0.1)]
    assert twin["roughnessMap"] == ["", pytest.approx(0.1)]
    assert info["normalMap"] is None and info["roughnessMap"] is None

    uv = np.array(info["uv"]).reshape(-1, 2)
    assert len(uv) == info["nVerts"]
    rings = uv[: n * 6].reshape(n, 6, 2)
    arc = _arc(spine)
    assert rings[:, :, 0] == pytest.approx(np.repeat(arc[:, None], 6, axis=1), abs=1e-4)
    # w >= h section: right tip, top-right, top-left, left tip, bottom-left,
    # bottom-right. v runs 0 -> 1 across the top and the bottom mirrors it.
    v = rings[0, :, 1]
    assert v[0] == 0 and v[3] == 1
    assert 0 < v[1] < v[2] < 1
    assert v[4] == v[2] and v[5] == v[1]
    # Caps carry the image on past the ends instead of smearing one column.
    start_cap = uv[n * 6 : info["endCapBase"]]
    end_cap = uv[info["endCapBase"] : info["endCapBase"] + len(start_cap)]
    assert start_cap[:, 0].min() == pytest.approx(-2.0, abs=1e-2)
    assert end_cap[:, 0].max() == pytest.approx(arc[-1] + 2.0, abs=1e-2)

    assert viewer_page.evaluate(_TUBE_UV_INFO, "plain")["uv"] is None

    # Half-way along pair (1, 2): the frontier ring takes the interpolated
    # arc length, and the end cap rides on it.
    viewer_client.set_draw_range("bead", 1.5 / (n - 1))
    settle(viewer_client)
    uv = np.array(viewer_page.evaluate(_TUBE_UV_INFO, "bead")["uv"]).reshape(-1, 2)
    assert uv[2 * 6 : 3 * 6, 0] == pytest.approx(15.0, abs=1e-4)
    base = info["endCapBase"]
    assert uv[base : base + len(start_cap), 0].max() == pytest.approx(17.0, abs=1e-2)
    viewer_client.set_draw_range("bead", 1.0)
    settle(viewer_client)
    uv = np.array(viewer_page.evaluate(_TUBE_UV_INFO, "bead")["uv"]).reshape(-1, 2)
    assert uv[2 * 6 : 3 * 6, 0] == pytest.approx(arc[2], abs=1e-4)

    # The shared texture is released with the last bead that uses it.
    viewer_client.delete("bead")
    settle(viewer_client)
    assert viewer_page.evaluate("() => window.threejsViewer._tubeTextures.size") == 3
    viewer_client.delete("twin")
    settle(viewer_client)
    assert viewer_page.evaluate("() => window.threejsViewer._tubeTextures.size") == 0


@pytest.mark.browser
def test_parametric_tube_texture_uvs_survive_lod(viewer_client, viewer_page):
    """Under LOD the kept rings keep their FULL-resolution arc length, in both
    the main-thread first build and the worker rebuild, so the image does not
    swim as the reduction changes."""
    from conftest import settle

    t = np.linspace(0, 6 * np.pi, 400)
    helix = np.stack([40 * np.cos(t), 40 * np.sin(t), 2 * t], axis=1)
    # A collinear lead-out, which RDP thins at any camera distance.
    lead = helix[-1] + np.outer(np.linspace(0.5, 200, 400), [0.0, 1.0, 0.0])
    spine = np.concatenate([helix, lead]).astype(np.float32)
    n = len(spine)
    viewer_client.add_parametric_tube(
        "bead",
        spine,
        np.full(n, 4.0, dtype=np.float32),
        np.full(n, 2.0, dtype=np.float32),
        texture=_png_bytes(),
        lod={"threshold": 0},
        bead_ends="nozzle",
    )
    settle(viewer_client)
    arc = _arc(spine)

    def check():
        info = viewer_page.evaluate(_TUBE_UV_INFO, "bead")
        kept = np.array(info["kept"])
        assert len(kept) == info["nSpine"] < n
        uv = np.array(info["uv"]).reshape(-1, 2)
        assert len(uv) == info["nVerts"]
        assert uv[: len(kept) * 6 : 6, 0] == pytest.approx(arc[kept], rel=1e-5)
        return len(kept)

    first = check()
    # Zoom far out: the worker rebuilds a coarser tube.
    viewer_client.set_camera(position=[4000, -4000, 4000], target=[0, 0, 20])
    settle(viewer_client)
    # The LOD dispatch is armed by an orbit/zoom gesture, not by set_camera.
    viewer_page.evaluate("() => { window.threejsViewer._lodDirty = true; }")
    deadline = time.time() + 10
    while time.time() < deadline:
        time.sleep(0.3)  # 2 Hz tube-LOD throttle
        if viewer_page.evaluate(_TUBE_UV_INFO, "bead")["nSpine"] != first:
            break
    else:
        pytest.fail("LOD worker never rebuilt the tube")
    assert check() != first


@pytest.mark.browser
def test_parametric_tube_texture_u_wraps_on_long_bead(viewer_client, viewer_page):
    """A float32 arc length loses texel precision on a long bead, so u is
    stored wrapped to a whole number of tiles, in two phases whose wrap points
    never fall in the same segment; the shader samples the continuous one."""
    from conftest import settle

    # 3 km of bead in 10-unit segments, tile length 25: the period is 2048 tiles.
    n = 301
    x = np.arange(n, dtype=np.float64) * 10_000.0
    spine = np.stack([x, np.zeros(n), np.zeros(n)], axis=1).astype(np.float32)
    viewer_client.add_parametric_tube(
        "bead",
        spine,
        np.full(n, 4.0, dtype=np.float32),
        np.full(n, 2.0, dtype=np.float32),
        texture=_png_bytes(),
        lod=False,
        bead_ends="nozzle",
    )
    settle(viewer_client)
    info = viewer_page.evaluate(
        """() => {
            const o = window.threejsViewer._objects.get('bead');
            const uv = o.geometry.getAttribute('uv').array;
            const alt = o.geometry.getAttribute('uvAlt').array;
            const n = o.userData.tubeNumSpinePoints;
            const a = [], b = [];
            for (let i = 0; i < n; i++) { a.push(uv[i * 6 * 2]); b.push(alt[i * 6]); }
            return { a, b };
        }"""
    )
    period = 2048 * 25.0  # already more than four times the longest segment
    a, b = np.array(info["a"]), np.array(info["b"])
    assert np.abs(a).max() <= period / 2 and 0 <= b.min() and b.max() < period
    # Both phases are the arc length up to whole periods (so whole tiles).
    for wrapped in (a, b):
        turns = (x - wrapped) / period
        assert turns == pytest.approx(np.round(turns), abs=1e-6)
    # No segment has both phases wrapping.
    assert not ((np.abs(np.diff(a)) > 10_001) & (np.abs(np.diff(b)) > 10_001)).any()


@pytest.mark.browser
def test_parametric_tube_texture_fetch_aborts_on_delete(viewer_client, viewer_page):
    """Deleting a tube while its image is still loading aborts the shared
    texture fetch: no pending fetch is left, no cache entry survives, and
    nothing is reported as an error."""
    import time

    from conftest import settle

    messages = []
    viewer_page.on("console", lambda m: messages.append((m.type, m.text)))
    hits = []
    # Never answers, like a stalled sidecar.
    viewer_page.route("**/texture_*", lambda route: hits.append(route.request.url))

    spine = _bent_spine()
    n = len(spine)
    viewer_client.add_parametric_tube(
        "slow",
        spine,
        np.full(n, 4.0, dtype=np.float32),
        np.full(n, 2.0, dtype=np.float32),
        texture=_png_bytes(),
    )
    deadline = time.time() + 10
    while not hits and time.time() < deadline:
        viewer_page.wait_for_timeout(50)
    assert hits, "texture request never started"
    assert viewer_page.evaluate("window.threejsViewer._tubeTextures.size") == 1

    viewer_client.delete("slow")
    settle(viewer_client)
    assert viewer_page.evaluate("window.threejsViewer._tubeTextures.size") == 0
    assert not [m for m in messages if m[0] in ("error", "warning")], messages


@pytest.mark.browser
def test_parametric_tube_texture_color_defaults_to_white_in_viewer(
    viewer_client, viewer_page, monkeypatch
):
    """A textured tube whose message omits `color` (a direct handleMessage
    embedder) is white so the map is not tinted."""
    from conftest import settle

    send = viewer_client._send

    def send_without_color(msg, *a, **k):
        if msg.get("type") == "add_parametric_tube_binary":
            msg.pop("color", None)
        return send(msg, *a, **k)

    monkeypatch.setattr(viewer_client, "_send", send_without_color)
    spine = _bent_spine()
    n = len(spine)
    viewer_client.add_parametric_tube(
        "bare",
        spine,
        np.full(n, 4.0, dtype=np.float32),
        np.full(n, 2.0, dtype=np.float32),
        texture=_png_bytes(),
    )
    settle(viewer_client)
    info = viewer_page.evaluate(_TUBE_UV_INFO, "bare")
    assert info["hasMap"] and info["color"] == 0xFFFFFF


_RIBBON_CASES = {
    # Planar: the travel runs sideways from one ribbon's end to the next start.
    "planar": [
        [[-45, 0, 0], [-1, 0, 0], [0, 0, 0]],
        [[0, 1, 0], [0, 16, 0], [15, 16, 0]],
    ],
    # Raster: the return ribbon runs back, then turns 90 degrees.
    "reversing": [
        [[0, 0, 0], [50, 0, 0]],
        [[50, 30, 0], [30, 30, 0], [10, 30, 0], [10, 50, 0]],
    ],
    # A vertical ribbon after a horizontal one.
    "vertical": [
        [[0, 0, 0], [50, 0, 0]],
        [[80, 0, 0], [80, 0, 40]],
    ],
    # A ribbon starting with a duplicated point for a width change.
    "duplicate start": [
        [[0, 0, 0], [0, 30, 0]],
        [[10, 40, 0], [10, 40, 0], [60, 40, 0]],
    ],
}


@pytest.mark.browser
@pytest.mark.parametrize("joins", ["miter", "round"])
@pytest.mark.parametrize("case", list(_RIBBON_CASES))
def test_ribbons_across_a_break_match_each_ribbon_alone(
    viewer_client, viewer_page, joins, case
):
    """A travel break separates two ribbons completely: each one's strip rings
    are the rings of that ribbon drawn alone."""
    ribbons = [np.asarray(r, np.float32) * 0.001 for r in _RIBBON_CASES[case]]
    widths = [np.full(len(r), 0.02, np.float32) for r in ribbons]
    if case == "duplicate start":
        widths[1][1:] = 0.014
    read = """([id, n]) => Array.from(window.threejsViewer._objects.get(id)
        .geometry.attributes.position.array.slice(0, n * 18))"""

    def rings(name, spine, w, brk=None):
        viewer_client.add_parametric_tube(
            name,
            spine,
            w,
            np.full(len(spine), 0.004),
            anchor="top",
            lod=False,
            joins=joins,
            break_before=brk,
            bead_ends="nozzle",
        )
        _wait_for_object(viewer_page, name)
        got = viewer_page.evaluate(read, [name, len(spine)])
        return np.asarray(got).reshape(len(spine), 6, 3)

    n0 = len(ribbons[0])
    both = rings(
        "both",
        np.vstack(ribbons),
        np.concatenate(widths),
        [k == n0 for k in range(n0 + len(ribbons[1]))],
    )
    first = rings("first", ribbons[0], widths[0])
    second = rings("second", ribbons[1], widths[1])
    # The deposition bias, scaled over the whole path, accounts for microns.
    assert np.abs(both[:n0] - first).max() < 1e-4
    assert np.abs(both[n0:] - second).max() < 1e-4


def _drawn_volume_and_x_range(page, obj_id):
    """Enclosed volume and x range of the drawn triangles."""
    return page.evaluate(
        """(id) => {
            const g = window.threejsViewer._objects.get(id).geometry;
            const idx = g.getIndex().array, p = g.getAttribute('position').array;
            const end = Math.min(idx.length, g.drawRange.start + g.drawRange.count);
            let vol = 0, lo = Infinity, hi = -Infinity;
            for (let i = g.drawRange.start; i + 2 < end; i += 3) {
                const a = idx[i] * 3, b = idx[i + 1] * 3, c = idx[i + 2] * 3;
                vol += (p[a] * (p[b + 1] * p[c + 2] - p[b + 2] * p[c + 1])
                      - p[a + 1] * (p[b] * p[c + 2] - p[b + 2] * p[c])
                      + p[a + 2] * (p[b] * p[c + 1] - p[b + 1] * p[c])) / 6;
                for (const v of [a, b, c]) { lo = Math.min(lo, p[v]); hi = Math.max(hi, p[v]); }
            }
            return { vol: Math.abs(vol), lo, hi };
        }""",
        obj_id,
    )


@pytest.mark.browser
@pytest.mark.parametrize("joins", ["miter", "round"])
def test_volume_bead_ends_keep_the_path_material(viewer_client, viewer_page, joins):
    """With bead_ends="volume" a bead holds its path length times its section,
    and its two round ends reach equally far past its end points."""
    w, h = 1.0, 0.2
    res = {}
    for length in (0.1, 2.0, 4.0):
        n = 21
        x = np.linspace(0.0, length, n, dtype=np.float32)
        spine = np.column_stack([x, np.zeros(n, np.float32), np.zeros(n, np.float32)])
        oid = f"t{length}"
        viewer_client.add_parametric_tube(
            oid,
            spine=spine,
            widths=np.full(n, w, np.float32),
            heights=np.full(n, h, np.float32),
            lod=False,
            joins=joins,
            bead_ends="volume",
        )
        _wait_for_object(viewer_page, oid)
        res[length] = r = _drawn_volume_and_x_range(viewer_page, oid)
        # Within the per-index height bias that keeps retraced passes apart.
        assert r["hi"] - length == pytest.approx(-r["lo"], abs=5e-4), r
    # A long bead ends past its points, by less than the nozzle's w/2.
    assert 0 < -res[2.0]["lo"] < 0.2 * w, res
    section = (res[4.0]["vol"] - res[2.0]["vol"]) / 2
    for length in (0.1, 2.0):
        assert res[length]["vol"] == pytest.approx(section * length, rel=1e-2), res
    # A short bead is an ellipse shorter than its width.
    assert res[0.1]["hi"] - res[0.1]["lo"] < 0.2 * w, res


@pytest.mark.browser
def test_volume_bead_ends_reveal_grows_by_the_same_rule(viewer_client, viewer_page):
    """Once its start cap's worth is deposited, the revealed part of a bead
    has the shape of a bead that long."""
    w, n = 1.0, 21
    x = np.linspace(0.0, 10.0, n, dtype=np.float32)
    spine = np.column_stack([x, np.zeros(n, np.float32), np.zeros(n, np.float32)])
    viewer_client.add_parametric_tube(
        "tube",
        spine=spine,
        widths=np.full(n, w, np.float32),
        heights=np.full(n, 0.2, np.float32),
        lod=False,
        bead_ends="volume",
    )
    _wait_for_object(viewer_page, "tube")
    full = _drawn_volume_and_x_range(viewer_page, "tube")
    over = -full["lo"]  # how far each end reaches past its point
    for frac, hi in ((1.0, 10.0 + over), (0.5, 5.0 + over)):
        viewer_client.set_draw_range("tube", frac)
        settle(viewer_client)
        r = _drawn_volume_and_x_range(viewer_page, "tube")
        assert r["lo"] == pytest.approx(-over, abs=5e-4), (frac, r)
        assert r["hi"] == pytest.approx(hi, abs=5e-4), (frac, r)
    viewer_client.set_draw_range("tube", 1.0)
    settle(viewer_client)
    assert _drawn_volume_and_x_range(viewer_page, "tube")["vol"] == pytest.approx(
        full["vol"], rel=1e-4
    )


@pytest.mark.browser
def test_volume_bead_ends_survive_lod(viewer_client, viewer_page):
    """The LOD worker builds the same volume-preserving ends as the main thread."""
    n = 41
    x = np.linspace(0.0, 4.0, n, dtype=np.float32)
    spine = np.column_stack([x, np.zeros(n, np.float32), np.zeros(n, np.float32)])
    for oid, lod in (("full", False), ("lod", {"threshold": 0})):
        viewer_client.add_parametric_tube(
            oid,
            spine=spine,
            widths=np.full(n, 1.0, np.float32),
            heights=np.full(n, 0.2, np.float32),
            lod=lod,
            bead_ends="volume",
        )
        _wait_for_object(viewer_page, oid)
    viewer_page.wait_for_function(
        "() => !!window.threejsViewer._objects.get('lod').userData.tubeLOD?.keptIndices"
    )
    full = _drawn_volume_and_x_range(viewer_page, "full")
    red = _drawn_volume_and_x_range(viewer_page, "lod")
    assert red["lo"] == pytest.approx(full["lo"], abs=1e-4), (full, red)
    assert red["hi"] == pytest.approx(full["hi"], abs=1e-4), (full, red)
    assert red["vol"] == pytest.approx(full["vol"], rel=1e-3), (full, red)


def test_add_parametric_tube_bead_ends_keeps_positional_parameters():
    """bead_ends comes after the parameters that existed before it, so a
    positional call that reaches clip_cap still sets clip_cap."""
    import inspect

    c = _capture_client()
    spine, widths, heights = _simple_tube_args()
    params = list(inspect.signature(c.add_parametric_tube).parameters.values())
    names = [p.name for p in params]
    # A caller written before bead_ends existed passes everything up to clip_cap.
    args = [
        p.default for p in params[: names.index("clip_cap")] if p.name != "bead_ends"
    ]
    args[:4] = ["t", spine, widths, heights]
    c.add_parametric_tube(*args, True)
    header, _ = c._binary_messages[-1]
    assert header["clipCap"] is True


def _straight_tube(viewer_client, viewer_page, oid, x, widths, **kw):
    n = x.shape[0]
    spine = np.column_stack([x, np.zeros(n), np.zeros(n)]).astype(np.float32)
    viewer_client.add_parametric_tube(
        oid,
        spine=spine,
        widths=np.asarray(widths, np.float32),
        heights=np.full(n, 0.2, np.float32),
        lod=False,
        **kw,
    )
    _wait_for_object(viewer_page, oid)


def _section_area(w, h=0.2):
    c = min(w, h) / 2
    return w * h - 2 * c * c


@pytest.mark.browser
def test_volume_bead_ends_keep_a_widening_beads_material(viewer_client, viewer_page):
    """A bead that widens toward its end keeps its material and still reaches
    past its last point: the cap is sized from the strip it replaces."""
    x = np.linspace(0.0, 10.0, 11)
    w = np.ones(11)
    w[-1] = 5.0
    _straight_tube(viewer_client, viewer_page, "taper", x, w)
    r = _drawn_volume_and_x_range(viewer_page, "taper")
    want = 9 * _section_area(1.0) + (0.2 * 3.0 - 0.02)  # 2.20
    assert r["vol"] == pytest.approx(want, rel=1e-2), r
    assert r["hi"] > 10.0, r
    # The same holds for a bead that narrows toward its end.
    _straight_tube(viewer_client, viewer_page, "taper2", x, w[::-1])
    r = _drawn_volume_and_x_range(viewer_page, "taper2")
    assert r["vol"] == pytest.approx(want, rel=1e-2), r
    assert r["lo"] < 0.0, r


@pytest.mark.browser
def test_volume_reveal_starts_as_a_bead_of_the_deposited_length(
    viewer_client, viewer_page
):
    """While less than a cap's worth is deposited, both ends are sized from
    the deposited length: the drawn prefix matches a standalone bead."""
    x = np.linspace(0.0, 10.0, 101)
    _straight_tube(viewer_client, viewer_page, "tube", x, np.ones(101))
    _straight_tube(viewer_client, viewer_page, "alone", x[:2], np.ones(2))
    alone = _drawn_volume_and_x_range(viewer_page, "alone")
    viewer_client.set_draw_range("tube", 0.01)
    settle(viewer_client)
    r = _drawn_volume_and_x_range(viewer_page, "tube")
    assert r["vol"] == pytest.approx(alone["vol"], rel=1e-3), (r, alone)
    assert r["lo"] == pytest.approx(alone["lo"], abs=1e-4), (r, alone)
    assert r["hi"] == pytest.approx(alone["hi"], abs=1e-4), (r, alone)


@pytest.mark.browser
def test_volume_reveal_ignores_the_undrawn_part_of_the_bead(viewer_client, viewer_page):
    """The revealed prefix depends only on the deposited path: changing the
    width of the last, undrawn point leaves the half-revealed bead as is."""
    x = np.linspace(0.0, 10.0, 11)
    w = np.ones(11)
    _straight_tube(viewer_client, viewer_page, "a", x, w)
    w[-1] = 5.0
    _straight_tube(viewer_client, viewer_page, "b", x, w)
    ranges = []
    for oid in ("a", "b"):
        viewer_client.set_draw_range(oid, 0.5)
        settle(viewer_client)
        ranges.append(_drawn_volume_and_x_range(viewer_page, oid))
    assert ranges[1]["hi"] == pytest.approx(ranges[0]["hi"], abs=1e-4), ranges
    assert ranges[1]["vol"] == pytest.approx(ranges[0]["vol"], rel=1e-4), ranges


@pytest.mark.browser
def test_volume_bead_ends_keep_explicit_orientations(viewer_client, viewer_page):
    """An explicit section frame is kept at the inset ends: every ring of a
    straight bead with one constant quaternion has the same shape."""
    n = 11
    x = np.linspace(0.0, 10.0, n)
    spine = np.column_stack([x, np.zeros(n), np.zeros(n)]).astype(np.float32)
    # Section normal (local Z) rotated 45 deg about Y: halfway between X and Z.
    half = np.radians(45.0) / 2
    quat = np.array([0.0, np.sin(half), 0.0, np.cos(half)])
    viewer_client.add_parametric_tube(
        "tilt",
        spine=spine,
        widths=np.ones(n, np.float32),
        heights=np.full(n, 0.2, np.float32),
        orientations=np.tile(quat, (n, 1)).astype(np.float32),
        lod=False,
    )
    _wait_for_object(viewer_page, "tilt")
    rings = viewer_page.evaluate(
        """([id, n]) => {
            const p = window.threejsViewer._objects.get(id).geometry.getAttribute('position').array;
            const out = [];
            for (const r of [0, 5, n - 1]) {
                const v = [];
                for (let j = 0; j < 6; j++) for (let c = 0; c < 3; c++) v.push(p[(r * 6 + j) * 3 + c]);
                out.push(v);
            }
            return out;
        }""",
        ["tilt", n],
    )
    shape = [np.asarray(r).reshape(6, 3) for r in rings]
    shape = [s - s.mean(axis=0) for s in shape]
    # The middle ring really is tilted (not perpendicular to X).
    assert np.ptp(shape[1][:, 0]) > 0.05, shape[1]
    # Within the per-index height bias that keeps retraced passes apart.
    np.testing.assert_allclose(shape[0], shape[1], atol=1e-3)
    np.testing.assert_allclose(shape[2], shape[1], atol=1e-3)


@pytest.mark.browser
def test_volume_reveal_startup_after_a_round_break(viewer_client, viewer_page):
    """The startup rule also holds for a bead that starts after a travel break,
    whose start cap sits in the break's slot."""
    x = np.concatenate([np.linspace(0, 4, 41), np.linspace(10, 14, 41)])
    n = x.shape[0]
    mask = np.zeros(n, dtype=bool)
    mask[41] = True
    _straight_tube(
        viewer_client,
        viewer_page,
        "tube",
        x,
        np.ones(n),
        break_before=mask,
        joins="round",
    )
    _straight_tube(viewer_client, viewer_page, "alone", x[41:43], np.ones(2))
    pairs = n - 1
    viewer_client.set_draw_range("tube", 40.5 / pairs)  # on the travel move
    settle(viewer_client)
    first = _drawn_volume_and_x_range(viewer_page, "tube")
    viewer_client.set_draw_range("tube", 42.0 / pairs)  # 0.1 into the second bead
    settle(viewer_client)
    both = _drawn_volume_and_x_range(viewer_page, "tube")
    alone = _drawn_volume_and_x_range(viewer_page, "alone")
    assert both["vol"] - first["vol"] == pytest.approx(alone["vol"], rel=1e-2), (
        first,
        both,
        alone,
    )
    assert both["hi"] == pytest.approx(alone["hi"], abs=1e-3), (both, alone)


@pytest.mark.browser
def test_volume_reveal_cost_does_not_grow_with_the_deposited_length(
    viewer_client, viewer_page
):
    """Moving the frontier of a volume-ended bead costs the same on a long
    bead as on a short one: playback must not rescan the deposited path."""
    for oid, n in (("short", 2_001), ("long", 200_001)):
        _straight_tube(
            viewer_client, viewer_page, oid, np.linspace(0, n / 100, n), np.ones(n)
        )
    settle(viewer_client)
    per_call = viewer_page.evaluate(
        """() => {
            const v = window.threejsViewer, out = {};
            for (const id of ['short', 'long']) {
                let best = Infinity;
                for (let rep = 0; rep < 5; rep++) {
                    const t0 = performance.now();
                    for (let k = 0; k < 20; k++) v._setDrawRange(id, 0.9 + k * 1e-4);
                    best = Math.min(best, (performance.now() - t0) / 20);
                }
                out[id] = best;
            }
            return out;
        }"""
    )
    # Brute force scales with the deposited length (about 100x here).
    assert per_call["long"] < 8 * per_call["short"] + 0.05, per_call
