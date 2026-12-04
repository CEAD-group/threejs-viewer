"""Tests for ViewerClient."""

import json
import math
import socket
import threading
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest
from websockets.sync.client import connect as ws_connect

from threejs_viewer import Animation, Frame, ViewerClient


def test_client_instantiation():
    """The constructor defaults: localhost, port 5666, and opening a browser."""
    client = ViewerClient()
    assert client.host == "localhost"
    assert client.port == 5666
    assert client.open_browser is True


def test_heartbeat_during_blocked_menu_callback(bound_client):
    entered, release = threading.Event(), threading.Event()
    received = []

    def slow_action(event):
        if event["item"] == "next":
            release.set()
            return
        entered.set()
        received.extend(bound_client.list_objects(timeout=5))

    bound_client.on_menu_action(slow_action)
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        ws.send(json.dumps({"type": "hello", "viewer_version": "0.0.0-dev"}))
        hello = json.loads(ws.recv(timeout=5))
        assert hello["type"] == "hello" and hello["supports_ping"] is True
        ws.send(json.dumps({"type": "menu_action", "menu": "tools", "item": "run"}))
        assert entered.wait(5)
        query = json.loads(ws.recv(timeout=2))
        assert query["type"] == "list_objects"
        ws.send(json.dumps({"type": "menu_action", "menu": "tools", "item": "next"}))
        ws.send(json.dumps({"type": "ping"}))
        assert json.loads(ws.recv(timeout=2)) == {"type": "pong"}
        assert not release.is_set()
        ws.send(json.dumps({"requestId": query["requestId"], "objects": ["part"]}))
        assert release.wait(2)
        assert received == ["part"]


def test_slow_move_callback_skips_stale_drag_poses(bound_client):
    """A drag outrunning its callback neither blocks the reader nor queues every pose."""
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    seen = []

    def slow_move(move):
        seen.append((move["phase"], move["position"][0]))
        entered.set()
        if move["phase"] == "end":
            done.set()
        release.wait(5)

    bound_client.on_object_move(slow_move)
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        ws.send(json.dumps({"type": "hello", "viewer_version": "0.0.0-dev"}))
        while json.loads(ws.recv(timeout=5))["type"] != "hello":
            pass
        for i in range(200):
            phase = "end" if i == 199 else "move"
            ws.send(json.dumps({"type": "transform_gizmo", "id": "b", "phase": phase,
                                "position": [i, 0, 0]}))  # fmt: skip
        assert entered.wait(5)
        ws.send(json.dumps({"type": "ping"}))
        while json.loads(ws.recv(timeout=2))["type"] != "pong":
            pass
        release.set()
        assert done.wait(5)
    # The first move may already be merged before the worker takes it.
    assert seen[-2:] == [("move", 198), ("end", 199)] and len(seen) <= 3


def test_viewer_path():
    """Test that viewer_path points to existing file."""
    client = ViewerClient()
    path = client.viewer_path

    assert isinstance(path, Path)
    assert path.exists()
    assert path.name == "viewer.html"


def _params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlparse(url).query)


def test_viewer_url_default_has_only_ws_port():
    """No lighting kwargs → only ws_port in the query string."""
    client = ViewerClient(port=1234)
    params = _params(client.viewer_url)
    assert params == {"ws_port": ["1234"]}


def test_viewer_url_with_tone_mapping_exposure_zero():
    """0.0 must still be emitted (falsy float slipped through the old check)."""
    client = ViewerClient(tone_mapping_exposure=0.0)
    params = _params(client.viewer_url)
    assert params["tone_mapping_exposure"] == ["0.0"]


def test_viewer_url_with_all_lighting_overrides():
    """All four lighting kwargs round-trip through the URL."""
    client = ViewerClient(
        tone_mapping="AgX",  # upper/mixed case accepted, normalized to lowercase
        tone_mapping_exposure=2.3,
        environment_intensity=0.5,
        ambient_intensity=0.7,
    )
    params = _params(client.viewer_url)
    assert params["ws_port"] == ["5666"]
    assert params["tone_mapping"] == ["agx"]
    assert params["tone_mapping_exposure"] == ["2.3"]
    assert params["environment_intensity"] == ["0.5"]
    assert params["ambient_intensity"] == ["0.7"]


def test_viewer_url_partial_overrides():
    """Only the kwargs the caller supplied appear in the URL."""
    client = ViewerClient(environment_intensity=1.25)
    params = _params(client.viewer_url)
    assert set(params) == {"ws_port", "environment_intensity"}
    assert params["environment_intensity"] == ["1.25"]


def test_viewer_url_environment_map():
    """environment_map emits environment_map=false (the perf toggle) or true."""
    params = _params(ViewerClient(environment_map=False).viewer_url)
    assert set(params) == {"ws_port", "environment_map"}
    assert params["environment_map"] == ["false"]
    assert _params(ViewerClient(environment_map=True).viewer_url)[
        "environment_map"
    ] == ["true"]


def test_viewer_url_environment_background():
    """environment_background=True emits env_background=true; default omits it."""
    params = _params(ViewerClient(environment_background=True).viewer_url)
    assert params["env_background"] == ["true"]
    assert "env_background" not in _params(ViewerClient().viewer_url)


def test_viewer_url_with_fov():
    """An explicit fov round-trips through the URL."""
    client = ViewerClient(fov=35)
    params = _params(client.viewer_url)
    assert params["fov"] == ["35.0"]


@pytest.mark.parametrize("flag", [True, False])
def test_viewer_url_with_toolbar(flag):
    client = ViewerClient(toolbar=flag)
    params = _params(client.viewer_url)
    assert params["toolbar"] == ["true" if flag else "false"]


@pytest.mark.parametrize("bad", ["false", 0])
def test_viewer_client_rejects_non_bool_toolbar(bad):
    with pytest.raises(ValueError, match="toolbar must be a bool or None"):
        ViewerClient(toolbar=bad)


def test_set_toolbar_visible_records_state_for_reconnect():
    """The runtime toggle is retained so a browser refresh replays it."""
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.set_toolbar_visible(True)
    assert sent == [{"type": "set_toolbar", "visible": True}]
    assert client._toolbar_visible == {"type": "set_toolbar", "visible": True}
    client.set_toolbar_visible(False)
    assert client._toolbar_visible == {"type": "set_toolbar", "visible": False}


def test_viewer_url_view_helper_size():
    """view_helper_size rides the URL only when given (issue #233)."""
    assert "view_helper_size" not in _params(ViewerClient().viewer_url)
    params = _params(ViewerClient(view_helper_size=96).viewer_url)
    assert params["view_helper_size"] == ["96.0"]


@pytest.mark.parametrize("bad", [0, -80, float("nan"), float("inf")])
def test_viewer_client_rejects_bad_view_helper_size(bad):
    with pytest.raises(ValueError, match="view_helper_size must be"):
        ViewerClient(view_helper_size=bad)


def test_viewer_url_max_pixel_ratio():
    """max_pixel_ratio rides the URL only when given (issue #237)."""
    assert "max_pixel_ratio" not in _params(ViewerClient().viewer_url)
    params = _params(ViewerClient(max_pixel_ratio=1.5).viewer_url)
    assert params["max_pixel_ratio"] == ["1.5"]


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf")])
def test_viewer_client_rejects_bad_max_pixel_ratio(bad):
    with pytest.raises(ValueError, match="max_pixel_ratio must be"):
        ViewerClient(max_pixel_ratio=bad)


def test_viewer_client_rejects_invalid_tone_mapping():
    with pytest.raises(ValueError, match="tone_mapping must be one of"):
        ViewerClient(tone_mapping="bogus")


@pytest.mark.parametrize("bad", ["false", 0])
def test_viewer_client_rejects_non_bool_environment_map(bad):
    """A stray non-bool (e.g. "false") must raise, not silently coerce to
    environment_map=true via bool()."""
    with pytest.raises(ValueError, match="environment_map must be a bool or None"):
        ViewerClient(environment_map=bad)


@pytest.mark.parametrize("bad_fov", [0, 180])
def test_viewer_client_rejects_out_of_range_fov(bad_fov):
    with pytest.raises(ValueError, match=r"fov must be in the open interval"):
        ViewerClient(fov=bad_fov)


@pytest.mark.parametrize("bad_fov", [float("nan"), float("inf")])
def test_viewer_client_rejects_non_finite_fov(bad_fov):
    with pytest.raises(ValueError, match="fov must be a finite number"):
        ViewerClient(fov=bad_fov)


@pytest.mark.parametrize(
    "kwarg",
    ["tone_mapping_exposure", "environment_intensity", "ambient_intensity"],
)
def test_viewer_client_rejects_non_finite_floats(kwarg):
    with pytest.raises(ValueError, match="must be a finite number"):
        ViewerClient(**{kwarg: float("nan")})
    with pytest.raises(ValueError, match="must be a finite number"):
        ViewerClient(**{kwarg: float("inf")})


def test_enable_move_gizmo_payload():
    """enable_move_gizmo builds the wire payload (degrees → radians)."""
    client = ViewerClient()
    client.enable_move_gizmo(
        "box",
        mode="rotate",
        translate_snap=2.0,
        translate_snap_relative=True,
        rotate_snap_deg=30,
        click_select=False,
        snap_default=True,
    )
    g = client._move_gizmo
    assert g["type"] == "set_move_gizmo"
    assert g["enabled"] is True
    assert g["id"] == "box"
    assert g["mode"] == "rotate"
    assert g["translateSnap"] == 2.0
    assert g["translateSnapRelative"] is True
    assert g["snapDefault"] is True
    assert g["clickSelect"] is False
    assert g["rotateSnap"] == pytest.approx(math.radians(30))


def test_enable_move_gizmo_defaults():
    """No-arg enable uses translate / 1.0 grid / 15° snap / click-select on."""
    client = ViewerClient()
    client.enable_move_gizmo()
    g = client._move_gizmo
    assert g["id"] is None
    assert g["mode"] == "translate"
    assert g["translateSnap"] == 1.0
    assert g["translateSnapRelative"] is False
    assert g["snapDefault"] is False
    assert g["clickSelect"] is True
    assert g["rotateSnap"] == pytest.approx(math.radians(15))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "scale"},
        {"translate_snap": 0},
        {"translate_snap": -1},
        {"translate_snap": float("inf")},
        {"rotate_snap_deg": 0},
        {"rotate_snap_deg": float("nan")},
    ],
)
def test_enable_move_gizmo_rejects_bad_args(kwargs):
    client = ViewerClient()
    with pytest.raises(ValueError):
        client.enable_move_gizmo(**kwargs)


def test_set_gizmo_axes_payload_and_defaults():
    """set_gizmo_axes builds the wire payload; no-arg restores all axes."""
    client = ViewerClient()
    client.set_gizmo_axes(x=False, y=False, z=True)
    a = client._gizmo_axes
    assert a == {"type": "set_gizmo_axes", "x": False, "y": False, "z": True}
    client.set_gizmo_axes()
    assert client._gizmo_axes == {
        "type": "set_gizmo_axes",
        "x": True,
        "y": True,
        "z": True,
    }


def test_set_gizmo_axes_per_mode_masks():
    """translate/rotate masks ride along as explicit x/y/z dicts (issue #220);
    dict keys default to shown, and a 3-sequence maps to x, y, z."""
    client = ViewerClient()
    client.set_gizmo_axes(rotate={"z": False})
    assert client._gizmo_axes == {
        "type": "set_gizmo_axes",
        "x": True,
        "y": True,
        "z": True,
        "rotate": {"x": True, "y": True, "z": False},
    }
    client.set_gizmo_axes(translate=(True, True, False), rotate=[0, 0, 1])
    assert client._gizmo_axes["translate"] == {"x": True, "y": True, "z": False}
    assert client._gizmo_axes["rotate"] == {"x": False, "y": False, "z": True}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"rotate": {"c": False}},
        {"translate": (True, False)},
        {"rotate": "z"},
    ],
)
def test_set_gizmo_axes_rejects_bad_masks(kwargs):
    client = ViewerClient()
    with pytest.raises(ValueError):
        client.set_gizmo_axes(**kwargs)
    with pytest.raises(ValueError):
        client.add_gizmo("box", **kwargs)


def test_add_gizmo_per_mode_masks():
    client = ViewerClient()
    client.add_gizmo("tcp", rotate={"x": False, "y": False})
    spec = client._gizmos[0]
    assert "translate" not in spec
    assert spec["rotate"] == {"x": False, "y": False, "z": True}


def test_disable_move_gizmo_clears_axis_constraint():
    """Disabling the gizmo drops its state and any stored axis constraint (the
    viewer resets axes to all-true on detach, so the stale state must not replay)."""
    client = ViewerClient()
    client.enable_move_gizmo("box")
    client.set_gizmo_axes(x=True, y=False, z=False)
    client.disable_move_gizmo()
    assert client._move_gizmo is None
    assert client._gizmo_axes is None


def test_on_object_move_enables_and_dispatches():
    """Registering a callback enables the gizmo and receives moves."""
    client = ViewerClient()
    got = []
    client.on_object_move(got.append)
    assert client._move_gizmo is not None and client._move_gizmo["enabled"]
    client._dispatch_object_move(
        {
            "id": "box",
            "position": [1, 2, 3],
            "quaternion": [0, 0, 0, 1],
            "scale": [1, 1, 1],
            "matrix": list(range(16)),
            "positionStart": [0, 2, 3],
            "quaternionStart": [0, 0, 0, 1],
            "phase": "end",
        }
    )
    assert len(got) == 1
    assert got[0]["id"] == "box"
    assert got[0]["position"] == [1, 2, 3]
    assert got[0]["position_start"] == [0, 2, 3]
    assert got[0]["quaternion_start"] == [0, 0, 0, 1]
    assert got[0]["phase"] == "end"


def test_on_object_move_rejects_non_callable():
    client = ViewerClient()
    with pytest.raises(TypeError):
        client.on_object_move(42)


def test_add_gizmo_payload_and_accumulates():
    """add_gizmo builds a spec per call and accumulates them (multiple pinned
    gizmos), defaulting to all axes / translate / world space / free snap."""
    client = ViewerClient()
    client.add_gizmo("rail", x=False, y=False, z=True)
    client.add_gizmo("cube", space="local", mode="rotate", snap_default=True)
    assert client._gizmos == [
        {
            "type": "add_gizmo",
            "id": "rail",
            "x": False,
            "y": False,
            "z": True,
            "mode": "translate",
            "space": "world",
            "snapDefault": False,
            "scale": 1.0,
            "color": None,
            "hoverColor": None,
        },
        {
            "type": "add_gizmo",
            "id": "cube",
            "x": True,
            "y": True,
            "z": True,
            "mode": "rotate",
            "space": "local",
            "snapDefault": True,
            "scale": 1.0,
            "color": None,
            "hoverColor": None,
        },
    ]


@pytest.mark.parametrize(
    "kwargs", [{"mode": "spin"}, {"space": "object"}, {"space": "World"}]
)
def test_add_gizmo_rejects_bad_args(kwargs):
    client = ViewerClient()
    with pytest.raises(ValueError):
        client.add_gizmo("box", **kwargs)


def test_clear_gizmos_and_disable_reset_pinned_state():
    """clear_gizmos empties the pinned list; disable_move_gizmo also clears it
    (the viewer's disable() removes pinned gizmos too)."""
    client = ViewerClient()
    client.add_gizmo("a")
    client.add_gizmo("b")
    client.clear_gizmos()
    assert client._gizmos == []
    client.add_gizmo("c")
    client.disable_move_gizmo()
    assert client._gizmos == []


def test_on_object_move_skips_primary_when_pinned_present():
    """With a pinned gizmo already present, registering a move callback does not
    also turn on the click-select interactive gizmo (which would draw an extra)."""
    client = ViewerClient()
    client.add_gizmo("box", x=False, y=False, z=True)
    client.on_object_move(lambda m: None)
    assert client._move_gizmo is None  # primary not auto-enabled
    assert len(client._gizmos) == 1


def test_clear_scene_drops_pinned_gizmos():
    """A scene clear forgets pinned gizmos so a reconnect can't re-pin them to
    ids that no longer exist."""

    class _StubWS:
        def send(self, _data):
            pass

    client = ViewerClient()
    client.add_gizmo("box")
    client._ws = _StubWS()  # clear() always sends; give it a no-op socket
    client.clear()
    assert client._gizmos == []


def test_bind_clip_records_for_reconnect_and_clear_forgets():
    """A binding is declared once, so the client keeps it to re-declare on a
    fresh connection; unbind_clip and a scene clear forget it."""

    class _StubWS:
        def send(self, _data):
            pass

    client = ViewerClient()
    client._ws = _StubWS()
    client.bind_clip(
        "bellows_mesh",
        source_id="carriage",
        channel="translation.y",
        from_value=0.0,
        to_value=4.0,
    )
    client.bind_clip(
        "chain_mesh",
        source_id="carriage",
        channel="translation.y",
        from_value=4.0,
        to_value=0.0,
    )
    assert client._clip_bindings["bellows_mesh"] == {
        "type": "bind_clip",
        "id": "bellows_mesh",
        "source": {
            "id": "carriage",
            "channel": "translation.y",
            "from": 0.0,
            "to": 4.0,
        },
    }
    client.unbind_clip("bellows_mesh")
    assert set(client._clip_bindings) == {"chain_mesh"}
    client.clear()
    assert client._clip_bindings == {}


def _mini_animation():
    """Two-frame animation, just enough for load_animation's validation path."""
    return Animation(
        frames=[Frame(time=0, transforms={}), Frame(time=1, transforms={})],
        loop=True,
    )


@pytest.mark.parametrize("bad_loop", ["true", 0])
def test_load_animation_rejects_non_bool_loop(bad_loop):
    """loop must be a real bool — strings/ints/etc. are not coerced silently."""
    client = ViewerClient()
    with pytest.raises(ValueError, match="loop must be a bool or None"):
        client.load_animation(_mini_animation(), loop=bad_loop)


@pytest.mark.parametrize(
    "bad_time",
    [float("nan"), float("inf"), "start", [], True],
)
def test_load_animation_rejects_bad_initial_time(bad_time):
    """initial_time must be a finite number or the literal 'end'."""
    client = ViewerClient()
    with pytest.raises(ValueError, match="initial_time must be"):
        client.load_animation(_mini_animation(), initial_time=bad_time)


class TestVersion:
    """Version derivation (issue #183: hatch-vcs replaces the 0.0.0-dev placeholder)."""

    def test_version_is_pep440_and_not_the_old_placeholder(self):
        import threejs_viewer

        version = threejs_viewer.__version__
        assert isinstance(version, str) and version
        # The whole point of #183: an installed checkout no longer reports the
        # unsatisfiable 0.0.0 floor.
        assert not version.startswith("0.0.0")

    @pytest.mark.parametrize(
        "version",
        [
            "0.0.0-dev",
            "0.0.0.dev0",
            "0.0.51.dev3+ge8da667",
            "0.0.51+ge8da667",
            "unknown",
        ],
    )
    def test_dev_versions_suppress_mismatch_warning(self, version):
        from threejs_viewer.client import _is_dev_version

        assert _is_dev_version(version)

    @pytest.mark.parametrize("version", ["0.0.50", "1.2.3", "0.0.51a1"])
    def test_released_versions_still_compared(self, version):
        from threejs_viewer.client import _is_dev_version

        assert not _is_dev_version(version)


def test_enable_object_click_payload():
    """enable_object_click stores the replayable enable message (issue #178)."""
    client = ViewerClient()
    assert client._object_click is None
    client.enable_object_click()
    assert client._object_click == {"type": "set_object_click", "enabled": True}
    client.disable_object_click()
    assert client._object_click is None


def test_on_object_click_enables_and_dispatches():
    """Registering a callback enables the event and receives clicks, including
    the null-id empty-space click and a payload without modifiers."""
    client = ViewerClient()
    got = []
    client.on_object_click(got.append)
    assert client._object_click is not None and client._object_click["enabled"]
    client._dispatch_object_click(
        {
            "type": "object_clicked",
            "id": "box",
            "point": [1.0, 2.0, 3.0],
            "button": 2,
            "modifiers": {"shift": True, "ctrl": False, "alt": False, "meta": False},
        }
    )
    client._dispatch_object_click({"type": "object_clicked", "id": None, "point": None})
    assert got == [
        {
            "id": "box",
            "point": [1.0, 2.0, 3.0],
            "button": 2,
            "modifiers": {"shift": True, "ctrl": False, "alt": False, "meta": False},
        },
        {
            "id": None,
            "point": None,
            "button": 0,
            "modifiers": {"shift": False, "ctrl": False, "alt": False, "meta": False},
        },
    ]


def test_on_object_click_rejects_non_callable():
    client = ViewerClient()
    with pytest.raises(TypeError):
        client.on_object_click(42)
    assert client._object_click is None


def test_object_click_callback_error_does_not_break_dispatch():
    """A raising callback is logged and the remaining callbacks still run."""
    client = ViewerClient()
    got = []

    def bad(_click):
        raise RuntimeError("boom")

    client.on_object_click(bad)
    client.on_object_click(got.append)
    client._dispatch_object_click({"id": "a", "point": [0, 0, 0], "button": 0})
    assert [c["id"] for c in got] == ["a"]


# --- Sidecar reachability over both loopback families (issue #187) ---


def _ipv6_loopback_available() -> bool:
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


@pytest.fixture()
def bound_client():
    """A client with its servers bound on OS-chosen ports, no browser."""
    client = ViewerClient(port=0, open_browser=False)
    client._start_servers(http_port=0)
    try:
        yield client
    finally:
        client.disconnect()


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=5) as resp:
        assert resp.status == 200
        return resp.read()


@pytest.mark.parametrize("address", ["127.0.0.1", "[::1]"])
def test_servers_reachable_on_both_loopback_families(bound_client, address):
    """``localhost`` may resolve to ::1 in the browser; both families must serve.

    The WebSocket half opens a real connection with the ``websockets`` sync
    client, which runs the same handshake the browser does.
    """
    if address == "[::1]" and not _ipv6_loopback_available():
        pytest.skip("no IPv6 loopback on this machine")
    payload = b"\x01\x02\x03\x04"
    bound_client._blob_store["/blob_test"] = payload
    assert _fetch(f"http://{address}:{bound_client._http_port}/blob_test") == payload
    # A real WebSocket handshake, so a regression in serve(sock=...) shows up
    # here and not only in the browser suite.
    with ws_connect(f"ws://{address}:{bound_client.port}", open_timeout=5):
        assert bound_client._connected_event.wait(timeout=5)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "viewer.example", "::1"])
def test_blob_url_host_is_the_configured_host(host):
    """Blob URLs advertise ``host`` verbatim: one hostname in the page, or a
    file:// viewer page in Firefox refuses the sidecar fetch as cross-origin."""
    client = ViewerClient(host=host, port=5666, open_browser=False)
    client._ws = _CaptureWS()
    client.add_mesh(
        "m",
        np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32),
        np.array([[0, 1, 2]], dtype=np.uint32),
    )
    url = client._ws.messages[-1]["blob_url"]
    assert urlparse(url).hostname == host
    assert urlparse(url).port == 5667


def test_add_mesh_sends_depth_fields():
    """add_mesh carries depthWrite/polygonOffset only when asked (issue #227)."""
    client = ViewerClient(port=5666, open_browser=False)
    client._ws = _CaptureWS()
    tri = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    idx = np.array([[0, 1, 2]], dtype=np.uint32)
    client.add_mesh("plain", tri, idx)
    header = client._ws.messages[-1]
    assert "depthWrite" not in header and "polygonOffset" not in header
    client.add_mesh(
        "ov", tri, idx, depth_write=False, polygon_offset=0.0, polygon_offset_units=-2.0
    )
    header = client._ws.messages[-1]
    assert header["depthWrite"] is False
    assert header["polygonOffset"] is True
    assert header["polygonOffsetFactor"] == 0.0
    assert header["polygonOffsetUnits"] == -2.0


def test_add_mesh_sends_grazing_opacity_only_when_asked():
    """grazingOpacity/grazingPower ride the header only when set, and bad values raise."""
    client = ViewerClient(port=5666, open_browser=False)
    client._ws = _CaptureWS()
    tri = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], dtype=np.float32)
    idx = np.array([[0, 1, 2]], dtype=np.uint32)
    client.add_mesh("plain", tri, idx, opacity=0.3)
    header = client._ws.messages[-1]
    assert "grazingOpacity" not in header and "grazingPower" not in header
    client.add_mesh("g", tri, idx, opacity=0.3, grazing_opacity=0.85)
    header = client._ws.messages[-1]
    assert header["grazingOpacity"] == 0.85 and header["grazingPower"] == 2.0
    client.add_mesh("g3", tri, idx, opacity=0.3, grazing_opacity=1, grazing_power=3)
    assert client._ws.messages[-1]["grazingPower"] == 3.0
    for bad in (
        {"grazing_opacity": 1.5},
        {"grazing_opacity": float("nan")},
        {"grazing_opacity": 0.5, "grazing_power": 0},
    ):
        with pytest.raises(ValueError):
            client.add_mesh("bad", tri, idx, **bad)


def test_viewer_url_carries_ws_host_when_not_localhost():
    """The viewer defaults to ws://localhost; any other host rides along as
    ``ws_host`` so the WebSocket and the blob sidecar share one hostname."""
    assert "ws_host" not in _params(ViewerClient(port=1234).viewer_url)
    params = _params(ViewerClient(host="127.0.0.1", port=1234).viewer_url)
    assert params["ws_host"] == ["127.0.0.1"]
    assert _params(ViewerClient(host="::1", port=1).viewer_url)["ws_host"] == ["[::1]"]


class _CaptureWS:
    def __init__(self):
        self.messages = []

    def send(self, text):
        self.messages.append(json.loads(text))


def test_listen_sockets_raises_when_ipv6_port_is_taken():
    """A port in use on ::1 is a real failure, not a reason to go IPv4-only:
    the browser may still resolve localhost to ::1 and get nothing."""
    if not _ipv6_loopback_available():
        pytest.skip("no IPv6 loopback on this machine")
    from threejs_viewer.client import _listen_sockets

    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as taken:
        taken.bind(("::1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        with pytest.raises(OSError):
            _listen_sockets("localhost", port)
    # Nothing is left bound on the IPv4 side either.
    socks = _listen_sockets("localhost", port)
    assert {s.family for s in socks} == {socket.AF_INET, socket.AF_INET6}
    for s in socks:
        s.close()


class _FakeListener:
    """Stand-in for a bound socket: records the address, nothing else."""

    def __init__(self, address, port):
        self.address = (address, port)
        self.closed = False

    def getsockname(self):
        return self.address

    def close(self):
        self.closed = True


def _patch_create_server(monkeypatch, fail_second_bind_times):
    """Replace socket.create_server with a fake whose second bind per attempt
    raises EADDRINUSE ``fail_second_bind_times`` times; returns the fakes."""
    import errno

    from threejs_viewer import client as client_mod

    created = []
    state = {"next_port": 40000, "failures_left": fail_second_bind_times}

    def fake_create_server(address, family):
        host, port = address
        if host == "::1" and state["failures_left"] > 0:
            state["failures_left"] -= 1
            raise OSError(errno.EADDRINUSE, "Address already in use")
        if port == 0:
            state["next_port"] += 1
            port = state["next_port"]
        sock = _FakeListener(host, port)
        created.append(sock)
        return sock

    monkeypatch.setattr(client_mod.socket, "create_server", fake_create_server)
    monkeypatch.setattr(
        client_mod.socket,
        "getaddrinfo",
        lambda *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 0, 0, 0)),
        ],
    )
    return created


def test_listen_sockets_port0_repicks_when_second_address_is_taken(monkeypatch):
    """The OS only guarantees the port-0 pick free on the first address; a
    collision on the second one closes what was bound and picks again."""
    from threejs_viewer.client import _listen_sockets

    created = _patch_create_server(monkeypatch, fail_second_bind_times=1)
    socks = _listen_sockets("localhost", 0)
    assert [s.address[0] for s in socks] == ["127.0.0.1", "::1"]
    assert len({s.address[1] for s in socks}) == 1
    # The first pick's IPv4 socket was closed before the retry.
    assert len(created) == 3
    assert created[0].closed and created[0].address[1] != socks[0].address[1]
    assert not created[1].closed and not created[2].closed


def test_listen_sockets_port0_gives_up_after_attempt_bound(monkeypatch):
    from threejs_viewer.client import PORT_PICK_ATTEMPTS, _listen_sockets

    created = _patch_create_server(monkeypatch, fail_second_bind_times=10**6)
    with pytest.raises(OSError):
        _listen_sockets("localhost", 0)
    assert len(created) == PORT_PICK_ATTEMPTS
    assert all(s.closed for s in created)


def test_listen_sockets_explicit_port_does_not_retry(monkeypatch):
    """A caller-chosen port is a contract; a collision raises at once."""
    import errno

    from threejs_viewer.client import _listen_sockets

    created = _patch_create_server(monkeypatch, fail_second_bind_times=1)
    with pytest.raises(OSError) as info:
        _listen_sockets("localhost", 45678)
    assert info.value.errno == errno.EADDRINUSE
    assert len(created) == 1 and created[0].closed


def test_start_servers_port0_binds_ws_port_and_advertises_it():
    """ViewerClient(port=0) lets the OS pick the WebSocket port on every
    address at once, instead of probing IPv4 first and binding that number."""
    client = ViewerClient(port=0, open_browser=False)
    try:
        client._start_servers()
        assert client.port > 0
        assert client._http_port > 0
        assert f"ws_port={client.port}" in client.viewer_url
        assert {srv.socket.getsockname()[1] for srv in client._ws_servers} == {
            client.port
        }
    finally:
        client.disconnect()


def test_add_menu_validates_and_records_for_reconnect():
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.add_menu(
        "demo",
        label="Demo",
        items=[
            {"type": "label", "label": "Scene"},
            {"type": "eye", "id": "boxes", "label": "Boxes", "prefix": "box_"},
            {"id": "go", "label": "Go", "shortcut": "G", "bind_key": False},
            {"type": "select", "id": "size", "options": ["s", "m"], "value": "m"},
        ],
    )
    assert sent[0]["type"] == "add_menu"
    menu = sent[0]["menu"]
    assert menu["id"] == "demo" and menu["mode"] == "dropdown"
    assert menu["items"][2] == {
        "type": "button",
        "id": "go",
        "label": "Go",
        "shortcut": "G",
        "bindKey": False,
    }
    assert menu["items"][3]["options"] == [{"value": "s"}, {"value": "m"}]
    assert client._menus["demo"] is sent[0]

    client.update_menu_item("demo", "size", value="s")
    assert sent[-1] == {
        "type": "update_menu_item",
        "menu": "demo",
        "item": "size",
        "patch": {"value": "s"},
    }
    assert client._menus["demo"]["menu"]["items"][3]["value"] == "s"

    client.remove_menu("demo")
    assert "demo" not in client._menus


def test_add_menu_radio_item_payload():
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.add_menu(
        "demo",
        items=[
            {"type": "radio", "id": "c", "label": "C", "options": [1, 2], "value": 2}
        ],
    )
    assert sent[0]["menu"]["items"][0] == {
        "type": "radio",
        "id": "c",
        "label": "C",
        "value": 2,
        "options": [{"value": 1}, {"value": 2}],
    }


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"id": "viewer", "items": []}, "built-in menu id"),
        ({"id": "clip", "items": []}, "built-in menu id"),
        ({"id": "lighting", "items": []}, "built-in menu id"),
        ({"id": "m", "items": [], "mode": "rail"}, "mode must be"),
        ({"id": "m", "items": [{"type": "toggle"}]}, "needs an 'id'"),
        ({"id": "m", "items": [{"type": "slider", "id": "x"}]}, "item type must be"),
    ],
)
def test_add_menu_rejects_bad_specs(kwargs, match):
    client = ViewerClient()
    client._send = lambda m: None
    with pytest.raises(ValueError, match=match):
        client.add_menu(**kwargs)


def test_add_menu_collapsible_label_payload_and_update():
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.add_menu(
        "demo",
        items=[
            {"type": "label", "id": "sec", "label": "Scene", "collapsible": True},
            {"type": "toggle", "id": "t", "label": "T"},
            {"type": "label", "id": "sec2", "collapsible": True, "collapsed": True},
        ],
    )
    items = sent[0]["menu"]["items"]
    assert items[0] == {
        "type": "label",
        "id": "sec",
        "label": "Scene",
        "collapsible": True,
    }
    assert items[2]["collapsed"] is True
    client.update_menu_item("demo", "sec", collapsed=True)
    assert sent[-1]["patch"] == {"collapsed": True}
    assert client._menus["demo"]["menu"]["items"][0]["collapsed"] is True
    with pytest.raises(ValueError, match="must be a bool"):
        client.update_menu_item("demo", "sec", collapsed="yes")


@pytest.mark.parametrize(
    "item, match",
    [
        ({"type": "label", "collapsible": 1}, "must be a bool"),
        ({"type": "label", "collapsible": True, "collapsed": "no"}, "must be a bool"),
        ({"type": "toggle", "id": "t", "collapsible": True}, "'label' items only"),
    ],
)
def test_add_menu_rejects_bad_collapsible(item, match):
    client = ViewerClient()
    client._send = lambda m: None
    with pytest.raises(ValueError, match=match):
        client.add_menu("m", items=[item])


def test_update_menu_item_unknown_raises():
    client = ViewerClient()
    client._send = lambda m: None
    with pytest.raises(ValueError, match="no menu"):
        client.update_menu_item("nope", "x", label="y")


def test_add_gizmo_rejects_bad_scale():
    client = ViewerClient()
    for bad in (0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="scale"):
            client.add_gizmo("box", scale=bad)
    assert client._gizmos == []


def test_add_axis_control_payload_and_records_for_reconnect():
    """add_axis_control records its spec (replayed on reconnect) without a
    connected viewer, and a scene clear forgets it."""

    class _StubWS:
        def __init__(self):
            self.sent = []

        def send(self, data):
            self.sent.append(json.loads(data))

    client = ViewerClient()
    client.add_axis_control(
        "j1",
        target_id="mount",
        axis="z",
        kind="rotary",
        value=0.5,
        min=0,
        max=3.0,
        radius=2,
    )
    assert client._axis_controls["j1"] == {
        "type": "add_axis_control",
        "id": "j1",
        "target_id": "mount",
        "axis": "z",
        "kind": "rotary",
        "value": 0.5,
        "min": 0.0,
        "max": 3.0,
        "color": 0xFFFFFF,
        "hover_color": None,
        "radius": 2.0,
        "bbox_source_id": None,
        "window": 1.0,
        "pick_radius_px": None,
    }
    client.update_axis_control("j1", value=1.0, max=4.0, pick_radius_px=9)
    assert client._axis_controls["j1"]["value"] == 1.0
    assert client._axis_controls["j1"]["max"] == 4.0
    assert client._axis_controls["j1"]["pick_radius_px"] == 9.0

    ws = _StubWS()
    client._ws = ws
    client.update_axis_control("j1", value=2.0)
    assert ws.sent[-1]["type"] == "update_axis_control"
    assert ws.sent[-1]["value"] == 2.0
    assert ws.sent[-1]["pick_radius_px"] is None
    client.clear()
    assert client._axis_controls == {}


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"axis": "w"}, "axis"),
        ({"kind": "rotatory"}, "kind"),
        ({"kind": "linear", "min": None}, "min and max"),
        ({"kind": "linear", "min": 2.0, "max": 1.0}, "min must be <= max"),
        ({"value": float("nan")}, "value"),
        ({"radius": 0.0}, "radius"),
        ({"window": -1.0}, "window"),
        ({"max": float("inf")}, "max"),
        ({"pick_radius_px": 0.0}, "pick_radius_px"),
        ({"pick_radius_px": -3}, "pick_radius_px"),
        ({"pick_radius_px": float("nan")}, "pick_radius_px"),
    ],
)
def test_add_axis_control_validates(kwargs, match):
    client = ViewerClient()
    args = dict(
        target_id="mount", axis="x", kind="linear", value=0.0, min=-1.0, max=1.0
    )
    args.update(kwargs)
    with pytest.raises(ValueError, match=match):
        client.add_axis_control("c", **args)
    assert client._axis_controls == {}


def test_update_axis_control_validates():
    client = ViewerClient()
    with pytest.raises(ValueError, match="no axis control"):
        client.update_axis_control("missing", value=1.0)
    client.add_axis_control(
        "c", target_id="m", axis="x", kind="linear", value=0.0, min=-1.0, max=1.0
    )
    with pytest.raises(ValueError, match="min must be <= max"):
        client.update_axis_control("c", min=5.0)
    with pytest.raises(ValueError, match="value"):
        client.update_axis_control("c", value=float("nan"))
    with pytest.raises(ValueError, match="pick_radius_px"):
        client.update_axis_control("c", pick_radius_px=0)
    assert client._axis_controls["c"]["min"] == -1.0
    assert client._axis_controls["c"]["pick_radius_px"] is None


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"channel": "translation.w"}, "channel"),
        ({"channel": "position.x"}, "channel"),
        ({"from_value": float("nan")}, "from_value"),
        ({"to_value": float("inf")}, "to_value"),
        ({"from_value": 1.0, "to_value": 1.0}, "must differ"),
    ],
)
def test_bind_clip_validates(kwargs, match):
    client = ViewerClient()
    args = dict(source_id="s", channel="translation.x", from_value=0.0, to_value=1.0)
    args.update(kwargs)
    with pytest.raises(ValueError, match=match):
        client.bind_clip("c", **args)
    assert client._clip_bindings == {}


def test_enable_move_gizmo_scale_carries_forward_and_validates():
    """scale=None keeps the size from an earlier enable (so a reconnect replays
    it); a bad scale raises before any state changes."""
    client = ViewerClient()
    client.enable_move_gizmo(scale=2.0)
    client.enable_move_gizmo("box")
    assert client._move_gizmo["scale"] == 2.0
    for bad in (0, -1.0, float("nan")):
        with pytest.raises(ValueError, match="scale"):
            client.enable_move_gizmo(scale=bad)
    assert client._move_gizmo["scale"] == 2.0


def test_reconnect_replays_bindings_and_axis_controls(bound_client):
    """State recorded before any viewer connects is sent on connect."""
    bound_client.bind_clip(
        "bellows",
        source_id="carriage",
        channel="translation.y",
        from_value=0.0,
        to_value=4.0,
    )
    bound_client.add_axis_control(
        "j1", target_id="m", axis="z", kind="rotary_unlimited", value=0.0, radius=1.0
    )
    bound_client.enable_move_gizmo(scale=1.5)
    seen = {}
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        while not {"bind_clip", "add_axis_control", "set_move_gizmo"} <= set(seen):
            msg = json.loads(ws.recv(timeout=5))
            seen[msg["type"]] = msg
    assert seen["bind_clip"] == bound_client._clip_bindings["bellows"]
    assert seen["add_axis_control"]["id"] == "j1"
    assert seen["set_move_gizmo"]["scale"] == 1.5


def test_viewer_url_sun_params():
    """Sun kwargs ride the URL; the default omits every sun param."""
    params = _params(
        ViewerClient(
            sun=False, sun_intensity=3.5, sun_azimuth=120, sun_elevation=30
        ).viewer_url
    )
    assert params["sun"] == ["false"]
    assert params["sun_intensity"] == ["3.5"]
    assert params["sun_azimuth"] == ["120.0"]
    assert params["sun_elevation"] == ["30.0"]
    default = _params(ViewerClient().viewer_url)
    assert not {"sun", "sun_intensity", "sun_azimuth", "sun_elevation"} & set(default)


def test_viewer_url_display_quality():
    """display_quality rides the URL lowercased; the default omits it."""
    assert _params(ViewerClient(display_quality="Low").viewer_url)[
        "display_quality"
    ] == ["low"]
    assert "display_quality" not in _params(ViewerClient().viewer_url)
    with pytest.raises(ValueError):
        ViewerClient(display_quality="ultra")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"sun": 1},
        {"sun_intensity": -1},
        {"sun_intensity": float("nan")},
        {"sun_elevation": 91},
        {"sun_elevation": -1},
        {"sun_azimuth": float("inf")},
    ],
)
def test_viewer_sun_kwargs_validated(kwargs):
    with pytest.raises(ValueError):
        ViewerClient(**kwargs)


def test_reconnect_replays_runtime_lighting_state(bound_client):
    """set_sun, set_display_quality, set_environment_background and
    set_cubemap are recorded before any viewer connects and sent on connect."""
    bound_client.set_sun(enabled=True, azimuth=30)
    bound_client.set_display_quality("low")
    bound_client.set_environment_background(True)
    bound_client.set_cubemap("paul-lobe-haus")
    want = {
        "set_sun",
        "set_display_quality",
        "set_environment_background",
        "set_cubemap",
    }
    seen = {}
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        while not want <= set(seen):
            msg = json.loads(ws.recv(timeout=5))
            seen[msg["type"]] = msg
    assert seen["set_sun"] == {"type": "set_sun", "enabled": True, "azimuth": 30.0}
    assert seen["set_display_quality"]["quality"] == "low"
    assert seen["set_environment_background"]["enabled"] is True
    assert seen["set_cubemap"]["name"] == "paul-lobe-haus"


def test_reconnect_replays_navigation_mode(bound_client):
    """set_navigation calls merge into one state that is sent on connect."""
    bound_client.set_navigation(rotate=False)
    bound_client.set_navigation(left_button="pan")
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        while True:
            msg = json.loads(ws.recv(timeout=5))
            if msg["type"] == "set_navigation":
                break
    assert msg == {"type": "set_navigation", "rotate": False, "leftButton": "pan"}


def test_view_helper_frame_replays_last_valid_rotation(bound_client):
    bound_client.set_view_helper_frame([0, 0, 2, 0], label="G54")
    for bad in ([0] * 4, [1, 2], np.diag([2, 1, 1]), [np.nan, 0, 0, 1]):
        with pytest.raises(ValueError):
            bound_client.set_view_helper_frame(bad)
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        msg = json.loads(ws.recv(timeout=5))
        assert msg == {
            "type": "set_view_helper_frame",
            "rotation": [0, 0, 1, 0],
            "label": "G54",
        }
        bound_client.set_view_helper_frame()
        assert json.loads(ws.recv(timeout=5)) == {**msg, "rotation": None, "label": ""}


def test_dimension_specs_record_for_reconnect_and_survive_clear():
    """add_dimension normalises and records its spec without a connected
    viewer; clear() keeps dimensions, clear_dimensions() drops them."""
    client = ViewerClient()
    client.add_dimension(
        "d", p1=(0, 0, 0), p2=[1, 2, 3], draw_origin=[0, 1, 0], direction="zx"
    )
    assert client._dimensions["d"] == {
        "type": "add_dimension",
        "id": "d",
        "p1": [0.0, 0.0, 0.0],
        "p2": [1.0, 2.0, 3.0],
        "draw_origin": [0.0, 1.0, 0.0],
        "direction": "XZ",
        "color": None,
        "label": None,
    }
    client.set_dimension_display("in-view")
    client.set_dimension_format(unit_scale=1000, unit="mm")
    client.set_dimension_format(decimals=1)
    assert client._dimension_display == "in_view"
    assert client._dimension_format == {
        "type": "set_dimension_format",
        "unit_scale": 1000.0,
        "unit": "mm",
        "decimals": 1,
    }
    client._send = lambda data: None
    client.clear()
    assert "d" in client._dimensions
    client.remove_dimension("d")
    assert client._dimensions == {}


def test_add_dimension_takes_a_vector_direction_and_no_draw_origin():
    client = ViewerClient()
    client.add_dimension("v", p1=[0, 0, 0], p2=[1, 1, 0], direction=(1, 1, 0))
    client.add_dimension("n", p1=[0, 0, 0], p2=[1, 1, 0], direction=None)
    assert client._dimensions["v"]["direction"] == [1.0, 1.0, 0.0]
    assert client._dimensions["v"]["draw_origin"] is None
    assert client._dimensions["n"]["direction"] is None


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"direction": "W"}, "direction"),
        ({"direction": ""}, "direction"),
        ({"direction": [0, 0, 0]}, "direction"),
        ({"direction": [1, 0]}, "direction"),
        ({"draw_origin": [0, 1]}, "draw_origin"),
        ({"p1": [0, 0]}, "p1"),
        ({"p2": [0, float("nan"), 0]}, "p2"),
    ],
)
def test_add_dimension_validates(kwargs, match):
    client = ViewerClient()
    args = {"p1": [0, 0, 0], "p2": [1, 0, 0], "draw_origin": [0, 1, 0], **kwargs}
    with pytest.raises(ValueError, match=match):
        client.add_dimension("d", **args)
    assert client._dimensions == {}


def test_point_and_polyline_annotations_record_and_validate():
    """Points and polylines share the dimension store: recorded for reconnect,
    removed by remove_dimension, validated before anything is sent."""
    client = ViewerClient()
    client.add_point_annotation("p", position=(1, 2, 3), label="datum")
    client.add_polyline_annotation(
        "l", points=[(0, 0, 0), [1, 0, 0], [1, 1, 0]], closed=True
    )
    assert client._dimensions["p"] == {
        "type": "add_point_annotation",
        "id": "p",
        "position": [1.0, 2.0, 3.0],
        "color": None,
        "label": "datum",
    }
    assert client._dimensions["l"]["points"][2] == [1.0, 1.0, 0.0]
    assert client._dimensions["l"]["closed"] is True
    client._send = lambda data: None
    client.remove_dimension("p")
    assert list(client._dimensions) == ["l"]
    client.clear_dimensions()
    assert client._dimensions == {}
    with pytest.raises(ValueError, match="position"):
        client.add_point_annotation("p", position=[0, 0])
    with pytest.raises(ValueError, match="two or more"):
        client.add_polyline_annotation("l", points=[[0, 0, 0]])
    with pytest.raises(ValueError, match=r"points\[1\]"):
        client.add_polyline_annotation("l", points=[[0, 0, 0], [0, float("inf"), 0]])
    assert client._dimensions == {}


def test_dimension_display_and_format_validate():
    client = ViewerClient()
    with pytest.raises(ValueError, match="mode"):
        client.set_dimension_display("sometimes")
    with pytest.raises(ValueError, match="decimals"):
        client.set_dimension_format(decimals=9)
    with pytest.raises(ValueError, match="in_view_tolerance_deg"):
        client.set_dimension_format(in_view_tolerance_deg=0)
    with pytest.raises(ValueError, match="text_height"):
        client.set_dimension_format(text_height=0)
    client.set_dimension_format(text_height=0.15)
    assert client._dimension_format["text_height"] == 0.15


def test_dimension_tool_events_reach_callbacks():
    client = ViewerClient()
    events = []
    client.on_dimension_create(events.append)
    client._dispatch_dimension_event(
        {
            "type": "dimension_created",
            "p1": [0, 0, 0],
            "p2": [1, 0, 0],
            "draw_origin": [0, 1, 0],
            "direction": "X",
            "value": 1.0,
        }
    )
    client._dispatch_dimension_event({"type": "dimension_tool_cancelled"})
    assert events[0]["event"] == "created" and events[0]["direction"] == "X"
    assert events[1] == {"event": "cancelled"}


def test_set_clipping_caps_records_and_sends_when_connected():
    """set_clipping_caps records the switch and sends it once a viewer is
    connected (issue #259)."""
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.set_clipping_caps(True)
    assert sent == []  # no viewer yet: recorded only
    assert client._clip_caps_state is True
    client._ws = object()
    client.set_clipping_caps(False)
    assert sent == [{"type": "set_clipping_caps", "enabled": False}]
    assert client._clip_caps_state is False


def test_reconnect_replays_clipping_caps(bound_client):
    bound_client.set_clipping_caps(True)
    with ws_connect(f"ws://127.0.0.1:{bound_client.port}", open_timeout=5) as ws:
        while True:
            msg = json.loads(ws.recv(timeout=5))
            if msg["type"] == "set_clipping_caps":
                break
    assert msg == {"type": "set_clipping_caps", "enabled": True}


def test_primitive_clip_cap_override_rides_params():
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client.add_box("b", clip_cap=False)
    client.add_sphere("s", clip_cap=True)
    client.add_cylinder("c")
    client.add_capsule("p", clip_cap=True)
    params = [m["object"]["params"] for m in sent]
    assert params[0]["clipCap"] is False
    assert params[1]["clipCap"] is True
    assert "clipCap" not in params[2]
    assert params[3]["clipCap"] is True


def test_mesh_and_model_clip_cap_override_rides_header():
    """add_mesh, add_model and add_model_binary carry clipCap only when set."""
    client = ViewerClient()
    sent = []
    client._send = sent.append
    client._http_port = 1
    pos = np.zeros((3, 3), dtype=np.float32)
    idx = np.array([0, 1, 2], dtype=np.uint32)
    client.add_mesh("m", pos, idx, clip_cap=False)
    client.add_mesh("n", pos, idx)
    client.add_model("g", "a.glb", format="glb", clip_cap=True)
    client.add_model("h", "a.glb", format="glb")
    client.add_model_binary("b", b"glTF", format="glb", clip_cap=False)
    client.add_model_binary("c", b"glTF", format="glb")
    assert sent[0]["clipCap"] is False
    assert "clipCap" not in sent[1]
    assert sent[2]["object"]["clipCap"] is True
    assert "clipCap" not in sent[3]["object"]
    assert sent[4]["clipCap"] is False
    assert "clipCap" not in sent[5]
