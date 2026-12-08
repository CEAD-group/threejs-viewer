"""
Three.js Viewer Python Client

A lightweight client for controlling the Three.js viewer from Python/Jupyter.
Runs a WebSocket server that the browser connects to directly.
"""

import collections
import errno
import functools
import hashlib
import json
import logging
import math
import numbers
import socket
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple, Union

import numpy as np
from websockets.sync.server import serve as sync_serve

from . import kinematics, vector
from .points_lod import (
    DEFAULT_MAX_DEPTH,
    DEFAULT_NODE_CAPACITY,
    DEFAULT_POINT_BUDGET,
    DEFAULT_REFINE_PIXELS,
    build_points_octree,
    build_points_octree_grid,
    pack_node_payload,
)


_ALLOWED_TONE_MAPPING_MODES = frozenset(
    {"none", "linear", "reinhard", "cineon", "aces", "agx", "neutral"}
)

_ALLOWED_DISPLAY_QUALITIES = frozenset({"high", "low"})
_ALLOWED_DIMENSION_DIRECTIONS = frozenset({"X", "Y", "Z", "XY", "XZ", "YZ", "XYZ"})
_ALLOWED_DIMENSION_DISPLAYS = frozenset({"all", "in_view", "none"})

_ALLOWED_GIZMO_MODES = frozenset({"translate", "rotate"})
_ALLOWED_GIZMO_SPACES = frozenset({"world", "local"})
_ALLOWED_AXIS_CONTROL_AXES = frozenset({"x", "y", "z"})
_ALLOWED_CLIP_CHANNELS = frozenset(
    f"{prop}.{axis}"
    for prop in ("translation", "rotation", "scale")
    for axis in ("x", "y", "z")
)
_ALLOWED_AXIS_CONTROL_KINDS = frozenset(
    {"rotary", "rotary_unlimited", "linear", "linear_unlimited"}
)
_ALLOWED_HIGHLIGHT_STYLES = frozenset({"silhouette", "edges"})
_ALLOWED_MENU_ITEM_TYPES = frozenset(
    {"button", "toggle", "eye", "select", "segmented", "radio", "label", "divider"}
)
_ALLOWED_MENU_MODES = frozenset({"dropdown", "panel"})

_ALLOWED_VIEWS = frozenset(
    {"top", "bottom", "front", "back", "left", "right", "iso", "home"}
)


_ALLOWED_BILLBOARD_MODES = ("camera", "world_up", "aim", "hinge")

_AXIS_NAMES = {
    "+x": [1.0, 0.0, 0.0],
    "-x": [-1.0, 0.0, 0.0],
    "+y": [0.0, 1.0, 0.0],
    "-y": [0.0, -1.0, 0.0],
    "+z": [0.0, 0.0, 1.0],
    "-z": [0.0, 0.0, -1.0],
}


def _parse_axis(value, name: str) -> List[float]:
    """Resolve an axis name (``"+z"``, ``"-x"``, ``"z"``) or 3-vector to a vector.

    Axes are normalized here so the viewer receives one shape on the wire.
    """
    if isinstance(value, str):
        key = value.strip().lower()
        named = _AXIS_NAMES.get(key) or _AXIS_NAMES.get("+" + key)
        if named is None:
            raise ValueError(
                f"{name} must be one of {sorted(_AXIS_NAMES)} or a 3-vector, got {value!r}"
            )
        return list(named)
    vec = _parse_point(value, name)
    length = math.sqrt(sum(v * v for v in vec))
    if length == 0.0:
        raise ValueError(f"{name} must be non-zero, got {vec}")
    return [v / length for v in vec]


def _parse_point(value, name: str) -> List[float]:
    """Validate a finite 3-vector. Unlike an axis, zero is legal for a point."""
    try:
        vec = [float(v) for v in value]
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a 3-vector, got {value!r}") from None
    if len(vec) != 3:
        raise ValueError(f"{name} must be a 3-vector, got {vec}")
    if not all(math.isfinite(v) for v in vec):
        raise ValueError(f"{name} must be finite, got {vec}")
    return vec


def _billboard_option_payload(
    mode: str = "camera",
    face="+z",
    up="+y",
    world_up="+z",
    hinge="+y",
    hinge_world=None,
    pivot=None,
) -> dict:
    """Validate the shared `set_billboard` / `add_billboard` options.

    Everything is sent explicitly rather than relying on viewer-side defaults,
    so one message fully describes the property.
    """
    if mode not in _ALLOWED_BILLBOARD_MODES:
        raise ValueError(
            f"mode must be one of {list(_ALLOWED_BILLBOARD_MODES)}, got {mode!r}"
        )
    payload = {
        "mode": mode,
        "face": _parse_axis(face, "face"),
        "up": _parse_axis(up, "up"),
        "world_up": _parse_axis(world_up, "world_up"),
        "hinge": _parse_axis(hinge, "hinge"),
    }
    if hinge_world is not None:
        payload["hinge_world"] = _parse_axis(hinge_world, "hinge_world")
    if pivot is not None:
        payload["pivot"] = _parse_point(pivot, "pivot")
    return payload


def _is_dev_version(version: object) -> bool:
    """Is this a development build rather than a released version?

    The bundled ``viewer.html`` carries the ``0.0.0-dev`` placeholder that CI
    substitutes at tag time, while the Python package derives its version from
    the git tag (``0.0.51.dev3+g<sha>`` in a checkout). Those never match, so
    the handshake mismatch warning only means something between two *released*
    versions.
    """
    return (
        not isinstance(version, str)
        or "dev" in version
        or "+" in version
        or version == "unknown"
    )


def _validate_finite(name: str, value: Optional[float]) -> Optional[float]:
    """Reject NaN/Inf so they never leak into the query string."""
    if value is None:
        return None
    f = float(value)
    if not math.isfinite(f):
        raise ValueError(f"{name} must be a finite number (got {value!r})")
    return f


def _validate_pick_radius_px(value: Optional[float]) -> Optional[float]:
    """An axis-control pick radius: None (viewer default) or finite and > 0."""
    value = _validate_finite("pick_radius_px", value)
    if value is not None and value <= 0:
        raise ValueError(f"pick_radius_px must be > 0 (got {value!r})")
    return value


def _validate_point3(name: str, value) -> List[float]:
    """A finite ``[x, y, z]`` as floats."""
    try:
        pt = [float(c) for c in value]
    except TypeError:
        raise ValueError(
            f"{name} must be a sequence of 3 numbers (got {value!r})"
        ) from None
    if len(pt) != 3 or not all(math.isfinite(c) for c in pt):
        raise ValueError(f"{name} must be 3 finite numbers (got {value!r})")
    return pt


def _normalize_dimension_direction(direction) -> Union[str, List[float], None]:
    """Canonical axis order (``"yx"`` -> ``"XY"``), a finite non-zero vector as
    floats, or ``None``; raises on anything else."""
    if direction is None:
        return None
    if not isinstance(direction, str):
        vec = _validate_point3("direction", direction)
        if not any(vec):
            raise ValueError("direction vector must not be all zero")
        return vec
    raw = direction.upper()
    normalized = "".join(a for a in "XYZ" if a in raw)
    if set(raw) - set("XYZ") or normalized not in _ALLOWED_DIMENSION_DIRECTIONS:
        allowed = ", ".join(sorted(_ALLOWED_DIMENSION_DIRECTIONS))
        raise ValueError(f"direction must be one of: {allowed} (got {direction!r})")
    return normalized


def _validate_display_quality(quality: Optional[str]) -> Optional[str]:
    """Normalize a display quality to lowercase (``None`` passes through)."""
    if quality is None:
        return None
    normalized = str(quality).lower()
    if normalized not in _ALLOWED_DISPLAY_QUALITIES:
        raise ValueError(f"display_quality must be 'high' or 'low' (got {quality!r})")
    return normalized


def _validate_sun(
    intensity: Optional[float],
    azimuth: Optional[float],
    elevation: Optional[float],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Validate the sun's numeric fields (``None`` passes through)."""
    intensity = _validate_finite("sun intensity", intensity)
    azimuth = _validate_finite("sun azimuth", azimuth)
    elevation = _validate_finite("sun elevation", elevation)
    if intensity is not None and intensity < 0:
        raise ValueError(f"sun intensity must be >= 0 (got {intensity!r})")
    if elevation is not None and not 0 <= elevation <= 90:
        raise ValueError(f"sun elevation must be in [0, 90] (got {elevation!r})")
    return intensity, azimuth, elevation


GizmoAxisMask = Union[Dict[str, bool], Tuple[bool, bool, bool], List[bool]]


def _gizmo_axis_mask(name: str, mask: GizmoAxisMask) -> Dict[str, bool]:
    """Normalize a per-mode gizmo axis mask to explicit ``{x, y, z}`` bools.

    Accepts a dict with keys from ``x``/``y``/``z`` (an omitted key shows that
    axis) or a 3-sequence of bools in x, y, z order.
    """
    if isinstance(mask, dict):
        unknown = set(mask) - {"x", "y", "z"}
        if unknown:
            raise ValueError(
                f"{name} mask keys must be 'x', 'y', 'z' (got {sorted(unknown)!r})"
            )
        return {k: bool(mask.get(k, True)) for k in ("x", "y", "z")}
    if isinstance(mask, (list, tuple)) and len(mask) == 3:
        return dict(zip(("x", "y", "z"), (bool(v) for v in mask)))
    raise ValueError(
        f"{name} must be a dict of x/y/z flags or a 3-sequence of bools (got {mask!r})"
    )


def _gizmo_axes_fields(
    x: bool,
    y: bool,
    z: bool,
    translate: Optional[GizmoAxisMask],
    rotate: Optional[GizmoAxisMask],
) -> dict:
    """Wire fields for a gizmo axis constraint; per-mode keys only when given."""
    fields: dict = {"x": bool(x), "y": bool(y), "z": bool(z)}
    if translate is not None:
        fields["translate"] = _gizmo_axis_mask("translate", translate)
    if rotate is not None:
        fields["rotate"] = _gizmo_axis_mask("rotate", rotate)
    return fields


def _validate_fov(value: Optional[float]) -> Optional[float]:
    """Validate a perspective FOV (degrees): finite and within (0, 180)."""
    if value is None:
        return None
    f = _validate_finite("fov", value)
    assert f is not None  # for type-checkers; None handled above
    if not 0 < f < 180:
        raise ValueError(
            f"fov must be in the open interval (0, 180) degrees (got {value!r})"
        )
    return f


def _add_draw_order(
    header: dict, render_order: Optional[float], depth_offset: Optional[float]
) -> None:
    """Put the optional renderOrder and depthOffset of a line or tube on its header."""
    if render_order is not None:
        header["renderOrder"] = _validate_finite("render_order", render_order)
    if depth_offset is not None:
        header["depthOffset"] = _validate_finite("depth_offset", depth_offset)


_PROJECTIONS = ("perspective", "orthographic")


def _validate_projection(value: str) -> str:
    """Validate a camera projection name."""
    if value not in _PROJECTIONS:
        raise ValueError(f"projection must be one of {_PROJECTIONS} (got {value!r})")
    return value


# "Unbounded" sentinel for point-cloud time-window ends: NaN/±inf in
# birth_times/removal_times are mapped to ±FLT_MAX before packing, because
# NaN comparisons in GLSL are undefined and would make points flicker in or
# out arbitrarily per driver.
_TIME_UNBOUNDED = float(np.finfo(np.float32).max)


_ALLOWED_MATERIAL_SIDES = ("front", "back", "double")


def _apply_material_flags(
    params: dict,
    wireframe: bool,
    side: Optional[str],
    depth_write: Optional[bool],
    polygon_offset: Optional[float],
    polygon_offset_units: float,
    outline: bool = False,
    outline_opacity: float = 0.9,
) -> None:
    """Add the optional material flags of a primitive to its params (issue #207)."""
    if wireframe:
        params["wireframe"] = True
    if outline:
        params["outline"] = True
        params["outlineOpacity"] = float(outline_opacity)
    if side is not None:
        if side not in _ALLOWED_MATERIAL_SIDES:
            raise ValueError(
                f"side must be one of {_ALLOWED_MATERIAL_SIDES}, got {side!r}"
            )
        params["side"] = side
    if depth_write is not None:
        params["depthWrite"] = bool(depth_write)
    if polygon_offset is not None:
        # A non-zero factor/units pair pushes coplanar overlays apart in depth
        # instead of the caller nudging geometry by millimetres.
        params["polygonOffset"] = True
        params["polygonOffsetFactor"] = float(polygon_offset)
        params["polygonOffsetUnits"] = float(polygon_offset_units)


def _transform_header(
    position: Optional[List[float]],
    rotation: Optional[List[float]],
    scale: Optional[List[float]],
    matrix: Optional[List[float]],
) -> Optional[dict]:
    """Build the ``transform`` header field shared by the binary add_* methods.

    ``matrix`` wins over the loose form; returns ``None`` when nothing was
    given so the header stays byte-identical to an untransformed add.
    """
    if matrix:
        return {"matrix": matrix}
    transform = {}
    if position:
        transform["position"] = position
    if rotation:
        transform["rotation"] = rotation
    if scale:
        transform["scale"] = scale
    return transform or None


def _sanitize_point_times(values, name: str, n_points: int, nan_to: float):
    """Validate and pack a per-point time array for add_points.

    NaN maps to ``nan_to`` (−FLT_MAX for birth_times = "always existed",
    +FLT_MAX for removal_times = "never removed"); ±inf clamp to ±FLT_MAX.
    """
    arr = np.asarray(values, dtype=np.float64).reshape(-1)
    if arr.shape[0] != n_points:
        raise ValueError(
            f"{name} must have length {n_points} (one per point), got {arr.shape[0]}"
        )
    arr = np.nan_to_num(
        arr, nan=nan_to, posinf=_TIME_UNBOUNDED, neginf=-_TIME_UNBOUNDED
    )
    return np.clip(arr, -_TIME_UNBOUNDED, _TIME_UNBOUNDED).astype(np.float32)


_LOD_DEFAULT = object()  # sentinel: header "lod" key omitted

# add_parametric_tube(joins=...): the plain mitered strip (the viewer default)
# or round joins. The default tolerance and budget mirror TUBE_JOIN_TOLERANCE
# and TUBE_JOIN_BUDGET in viewer.js, so the header omits them unless changed.
_ALLOWED_TUBE_JOINS = frozenset({"round", "miter"})
_TUBE_JOIN_TOLERANCE_DEFAULT = 0.015
_TUBE_JOIN_BUDGET_DEFAULT = 1.0
# add_parametric_tube(bead_ends=...): "volume" (the viewer default) or "nozzle".
_ALLOWED_TUBE_BEAD_ENDS = frozenset({"nozzle", "volume"})
_LOD_ALLOWED_KEYS = {"epsilon_divisor", "threshold"}

# add_points(lod=...) option keys (distinct from the parametric-tube lod).
_POINTS_LOD_ALLOWED_KEYS = {
    "node_capacity",
    "point_budget",
    "refine_pixels",
    "max_depth",
    "seed",
    "size_boost_max",
    "grid",
}
_POINTS_LOD_GRID_ALLOWED_KEYS = {"spacing", "origin", "codes", "order", "n_bits"}

# How many append_points chunk blobs stay served. One add_* blob per object is
# bounded; a live stream produces one blob per update indefinitely, so the
# oldest are evicted. At a few updates per second this is minutes of grace for
# the browser to fetch — far longer than a fetch ever takes.
_APPEND_BLOB_HISTORY = 256


def _serialize_lod(lod):
    """Validate the ``lod`` kwarg and convert it to the wire payload.

    Returns the `_LOD_DEFAULT` sentinel to mean "omit the header key entirely",
    `False` to mean "disable LOD for this tube", or a camelCase dict for the
    viewer. Raises `ValueError` on any other shape (including `True`, which is
    ambiguous with the default).
    """
    if lod is None:
        return _LOD_DEFAULT
    if lod is False:
        return False
    if lod is True or not isinstance(lod, dict):
        raise ValueError(
            "lod must be None, False, or a dict with keys "
            f"{sorted(_LOD_ALLOWED_KEYS)} (got {lod!r})"
        )
    unknown = set(lod) - _LOD_ALLOWED_KEYS
    if unknown:
        raise ValueError(
            f"lod has unknown keys {sorted(unknown)}; "
            f"allowed: {sorted(_LOD_ALLOWED_KEYS)}"
        )
    out: Dict[str, float] = {}
    if "epsilon_divisor" in lod:
        div = lod["epsilon_divisor"]
        if isinstance(div, bool) or not isinstance(div, numbers.Real):
            raise ValueError(f"lod.epsilon_divisor must be a number (got {div!r})")
        div = float(div)
        if not math.isfinite(div) or div <= 0:
            raise ValueError(
                f"lod.epsilon_divisor must be a positive finite number (got {div!r})"
            )
        out["epsilonDivisor"] = div
    if "threshold" in lod:
        thr = lod["threshold"]
        # Integer-only: docstring says "non-negative integer" and silent
        # float→int truncation would be surprising (threshold=1.9 → 1).
        if isinstance(thr, bool) or not isinstance(thr, numbers.Integral):
            raise ValueError(f"lod.threshold must be an integer (got {thr!r})")
        thr = int(thr)
        if thr < 0:
            raise ValueError(
                f"lod.threshold must be a non-negative integer (got {thr!r})"
            )
        out["threshold"] = thr
    return out


_STRAND_COLLAPSE_ALLOWED_KEYS = {"max_snap_factor", "large_seg_factor"}


def _serialize_strand_collapse(sc):
    """Validate the ``strand_collapse`` kwarg and convert it to the wire payload.

    Returns `False` to mean "omit / no collapse", `True` to mean "collapse with
    defaults", or a camelCase dict (`{"maxSnapFactor": float}`) for tuned
    parameters. Raises `ValueError` on unknown keys or invalid value types.
    """
    if sc is None or sc is False:
        return False
    if sc is True:
        return True
    if not isinstance(sc, dict):
        raise ValueError(
            "strand_collapse must be a bool or a dict with keys "
            f"{sorted(_STRAND_COLLAPSE_ALLOWED_KEYS)} (got {sc!r})"
        )
    unknown = set(sc) - _STRAND_COLLAPSE_ALLOWED_KEYS
    if unknown:
        raise ValueError(
            f"strand_collapse has unknown keys {sorted(unknown)}; "
            f"allowed: {sorted(_STRAND_COLLAPSE_ALLOWED_KEYS)}"
        )
    out: Dict[str, float] = {}
    if "max_snap_factor" in sc:
        msf = sc["max_snap_factor"]
        if isinstance(msf, bool) or not isinstance(msf, numbers.Real):
            raise ValueError(
                f"strand_collapse.max_snap_factor must be a number (got {msf!r})"
            )
        msf = float(msf)
        if not math.isfinite(msf) or msf <= 0:
            raise ValueError(
                "strand_collapse.max_snap_factor must be a positive finite "
                f"number (got {msf!r})"
            )
        out["maxSnapFactor"] = msf
    if "large_seg_factor" in sc:
        lsf = sc["large_seg_factor"]
        if isinstance(lsf, bool) or not isinstance(lsf, numbers.Real):
            raise ValueError(
                f"strand_collapse.large_seg_factor must be a number (got {lsf!r})"
            )
        lsf = float(lsf)
        if not math.isfinite(lsf) or lsf < 0:
            raise ValueError(
                "strand_collapse.large_seg_factor must be a finite number "
                f">= 0 (got {lsf!r})"
            )
        out["largeSegFactor"] = lsf
    # Empty dict (or dict with no recognised settings) means "enabled with
    # defaults". Returning {} would be falsy at the caller and silently
    # disable collapse, which is the opposite of what the user asked for.
    return out or True


class _BlobHandler(BaseHTTPRequestHandler):
    """Serves binary blobs over HTTP for fast transfer to browser."""

    def do_GET(self):
        blob = self.server.blob_store.get(self.path)
        # LOD point-cloud nodes are registered as callables and synthesized
        # on demand (quantize + pack a slice), so the full per-node payload
        # set never has to be materialized up front.
        if callable(blob):
            try:
                blob = blob()
            except Exception:
                logging.getLogger(__name__).exception(
                    "blob provider for %s failed", self.path
                )
                blob = None
        if blob is not None:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(blob)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(blob)
        else:
            self.send_response(404)
            # CORS header on the error path too: without it a file:// viewer
            # page sees an opaque CORS failure instead of the 404 status, so
            # the browser-side fetch guard (issue #142) couldn't report the
            # real status code.
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

    def log_message(self, format, *args):
        pass  # Suppress HTTP request logging


class _BlobServer(HTTPServer):
    """HTTPServer over a socket bound by :func:`_listen_sockets`.

    ``HTTPServer`` binds exactly one address itself; taking a pre-bound
    socket lets the sidecar run one instance per address ``host`` resolves
    to, all serving the same blob store.
    """

    def __init__(self, sock: socket.socket, blob_store: dict):
        super().__init__(sock.getsockname()[:2], _BlobHandler, bind_and_activate=False)
        # TCPServer.__init__ opened an unbound AF_INET socket; swap in ours.
        self.socket.close()
        self.socket = sock
        self.server_address = sock.getsockname()
        self.blob_store = blob_store


# Bind errors that mean "this machine has no usable IPv6", the only case in
# which an IPv6 listener may be skipped. Anything else (EADDRINUSE, EACCES)
# is a real failure: skipping it would start an IPv4-only client while the
# browser may still resolve localhost to ::1.
_IPV6_UNAVAILABLE_ERRNOS = frozenset(
    getattr(errno, name)
    for name in ("EAFNOSUPPORT", "EADDRNOTAVAIL", "EPROTONOSUPPORT")
    if hasattr(errno, name)
)


# Fresh port-0 picks `_listen_sockets` makes before giving up when the port
# the OS handed out on the first address is taken on another one.
PORT_PICK_ATTEMPTS = 10


def _url_host(host: str) -> str:
    """``host`` as it goes into a URL: IPv6 literals need brackets."""
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def _listen_sockets(host: str, port: int) -> List[socket.socket]:
    """Bind one listening socket per address ``host`` resolves to (issue #187).

    ``localhost`` resolves to both 127.0.0.1 and ::1 on most machines and the
    browser may pick either, so a single IPv4 listener leaves every request
    over ::1 failing with a connection error. Binding ``::1`` dual-stack does
    not help (only the unspecified address ``::`` accepts both families), so
    the servers listen on every resolved address instead and the page keeps
    advertising ``host`` verbatim. IPv6 sockets are V6ONLY so the two
    families never overlap on a wildcard host. An IPv6 address is skipped
    only when the error says IPv6 is unavailable (``_IPV6_UNAVAILABLE_ERRNOS``);
    a port in use or a permission error raises like it always did. ``port=0``
    picks a free port on the first socket and reuses it for the rest; when
    that port is taken on another address every socket bound so far is
    closed and a fresh port is picked, up to ``PORT_PICK_ATTEMPTS`` times
    (issue #263). An explicit port never retries.
    """
    infos = socket.getaddrinfo(
        host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
    )
    addresses: List[tuple] = []
    for family, _, _, _, sockaddr in infos:
        if (family, sockaddr[:2]) not in addresses:
            addresses.append((family, sockaddr[:2]))
    log = logging.getLogger(__name__)
    attempts = PORT_PICK_ATTEMPTS if port == 0 else 1
    for _attempt in range(attempts):
        socks: List[socket.socket] = []
        retry = False
        error: Optional[OSError] = None
        for family, (address, _) in addresses:
            bound_port = socks[0].getsockname()[1] if socks else port
            try:
                socks.append(socket.create_server((address, bound_port), family=family))
            except OSError as exc:
                # The OS only guaranteed the picked port free on the first
                # address; a collision elsewhere means pick again.
                if socks and port == 0 and exc.errno == errno.EADDRINUSE:
                    log.debug(
                        "Port %s free on %s but in use on %s, picking another",
                        bound_port,
                        socks[0].getsockname()[0],
                        address,
                    )
                    retry = True
                    break
                if family == socket.AF_INET6 and exc.errno in _IPV6_UNAVAILABLE_ERRNOS:
                    log.warning(
                        "Not listening on [%s]:%s: %s", address, bound_port, exc
                    )
                    error = exc
                    continue
                for sock in socks:
                    sock.close()
                raise
        if retry:
            for sock in socks:
                sock.close()
            continue
        if not socks:
            raise error or OSError(f"no address to bind for host {host!r}")
        return socks
    raise OSError(f"could not bind a free port on every address of {host!r}")


class _CallbackQueue:
    """Unbounded FIFO of one connection's callback events; put never blocks.

    A queued drag ``move`` is replaced by the next move of the same target, so
    a slow callback skips stale poses instead of stalling the socket reader.
    """

    _COALESCED = ("transform_gizmo", "axis_control_change")

    def __init__(self):
        self._items = collections.deque()
        self._ready = threading.Condition()

    @classmethod
    def _move_key(cls, item):
        data = item[1] if item else None
        if data and data.get("type") in cls._COALESCED and data.get("phase") == "move":
            return data.get("type"), data.get("id")
        return None

    def put(self, item):
        with self._ready:
            key = self._move_key(item)
            if (
                key is not None
                and self._items
                and self._move_key(self._items[-1]) == key
            ):
                self._items[-1] = item
            else:
                self._items.append(item)
            self._ready.notify()

    def get(self):
        with self._ready:
            while not self._items:
                self._ready.wait()
            return self._items.popleft()


class ViewerClient:
    """
    Synchronous client for controlling the Three.js viewer.
    Runs a WebSocket server that the browser viewer connects to.
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 5666,
        open_browser: bool = True,
        tone_mapping_exposure: Optional[float] = None,
        environment_intensity: Optional[float] = None,
        environment_map: Optional[bool] = None,
        environment_background: bool = False,
        ambient_intensity: Optional[float] = None,
        tone_mapping: Optional[str] = None,
        sun: Optional[bool] = None,
        sun_intensity: Optional[float] = None,
        sun_azimuth: Optional[float] = None,
        sun_elevation: Optional[float] = None,
        display_quality: Optional[str] = None,
        fov: Optional[float] = None,
        toolbar: Optional[bool] = None,
        view_helper_size: Optional[float] = None,
        max_pixel_ratio: Optional[float] = None,
    ):
        """Create a viewer client.

        Args:
            host: Hostname the WebSocket / HTTP servers bind (every address
                it resolves to) and the viewer page uses to reach them: it is
                advertised verbatim in blob URLs and, when it is not
                ``"localhost"``, passed to the viewer as the ``ws_host`` query
                param so the WebSocket and the sidecar share one hostname.
            port: WebSocket port; the HTTP blob sidecar listens on ``port + 1``.
                ``0`` lets the OS pick a free port on every address ``host``
                resolves to, for the sidecar too: ``connect()`` then replaces
                ``self.port`` with the picked port, which ``viewer_url`` and
                the blob URLs advertise, and a later ``connect()`` after
                ``disconnect()`` rebinds that same port.
            open_browser: Open the viewer in the system browser on ``connect()``.
            tone_mapping_exposure: Override the renderer's ``toneMappingExposure``
                (default ``1.0``). Must be finite; ``NaN``/``Inf`` raise
                ``ValueError``.
            environment_intensity: Override ``scene.environmentIntensity``
                (default ``2.0``). Must be finite.
            environment_map: Enable the IBL environment map / cube reflections
                (default ``True``). Pass ``False`` for a flatter, uglier, but
                faster render (drops the per-pixel PBR reflection lookups).
                Toggleable at runtime from the browser Lighting panel.
            environment_background: Show the environment cubemap as the
                scene background instead of the flat colour (default
                ``False``; a debug view of the IBL).
            ambient_intensity: Override the ambient light's ``intensity``
                (default ``1.5``). Must be finite.
            sun: Shadow-casting sun (directional light) on/off (default
                ``True``). ``sun_intensity`` (default ``2.0``), ``sun_azimuth``
                (degrees in the XY plane from +X toward +Y, default ``-80``)
                and ``sun_elevation`` (degrees above the XY plane, default
                ``50``, range ``[0, 90]``) set its strength and direction.
                Like the other lighting kwargs these ride the viewer URL and
                win over the Lighting panel's localStorage; change them at
                runtime with :meth:`set_sun`.
            display_quality: ``"high"`` (default) or ``"low"``. Low puts one
                matte clay material on every opaque lit mesh and swaps the IBL,
                sun and shadows for a hemisphere light plus a camera headlight.
                Rides the URL; change it at runtime with
                :meth:`set_display_quality`.
            tone_mapping: Tone-mapping mode, one of ``"none"``, ``"linear"``,
                ``"reinhard"``, ``"cineon"``, ``"aces"`` (default), ``"agx"``,
                ``"neutral"``. Case-insensitive; stored lowercase. Invalid
                values raise ``ValueError``.
            fov: Perspective camera vertical field-of-view in degrees (default
                ``40``). Narrower values (e.g. ``35``) read flatter and more
                CAD-like; wider values exaggerate perspective. Must be finite
                and within the open interval ``(0, 180)``; other values raise
                ``ValueError``.
            toolbar: Show the View menu on the right rail at launch (default
                ``False``). Its Tools toggles remember the Clipping and Lighting
                tabs on the left rail. Keyboard shortcuts and clipping calls
                can also reveal those tabs for the current viewer. The menu lists the advanced options (clipping,
                lighting, orbit mode, projection, wireframe, shading debug,
                depth cues, framing) with their keyboard shortcuts, which
                keep working either way. Toggle at runtime with
                :meth:`set_toolbar_visible`.
            view_helper_size: Size of the corner view gimbal in CSS pixels.
                ``None`` (default) lets the viewer pick: 128, or 80 when the
                canvas' shorter side is under 500 px (phones). Must be finite
                and positive; the viewer clamps it to 32-512.
            max_pixel_ratio: Upper bound on the renderer's pixel ratio, applied
                as ``min(devicePixelRatio, max_pixel_ratio)``. ``None``
                (default) renders at the full device pixel ratio. Lower it
                (e.g. ``1.5``) to cut GPU load on high-density phone screens.
                Must be finite and positive; the viewer clamps it to >= 0.5.

        The lighting kwargs, ``fov``, ``toolbar``, ``view_helper_size`` and
        ``max_pixel_ratio`` are forwarded to the viewer as
        snake-case query parameters on ``viewer_url``. They act as authoritative
        initial values — the lighting ones win over any value the user
        previously persisted via the in-browser Lighting panel. Leave them as
        ``None`` to let the viewer pick its default (or, for lighting, restore
        the panel's last ``localStorage`` value).

        Precedence for initial lighting values in the browser:
        URL param > ``ThreeJSViewer`` option > ``localStorage`` > hard default.
        FOV has no in-viewer panel, so its precedence is simply
        URL param > ``ThreeJSViewer`` option > hard default.
        """
        self.host = host
        self.port = port
        self.open_browser = open_browser
        # Lighting overrides — forwarded to the viewer via query string on launch.
        # `None` means "not specified" (let the viewer pick its default or
        # localStorage value). An explicit float (including 0.0) is authoritative
        # and wins over localStorage in the browser. Floats are validated eagerly
        # so we never serialize NaN/Inf into the URL.
        self.tone_mapping_exposure = _validate_finite(
            "tone_mapping_exposure", tone_mapping_exposure
        )
        self.environment_intensity = _validate_finite(
            "environment_intensity", environment_intensity
        )
        # Environment map on/off. `None` means "not specified" (viewer default /
        # localStorage). Validated as a real bool (not just truthy) so a stray
        # `"false"` can't silently serialize to `environment_map=true`.
        if environment_map is not None and not isinstance(environment_map, bool):
            raise ValueError(
                f"environment_map must be a bool or None, got {environment_map!r}"
            )
        self.environment_map = environment_map
        if not isinstance(environment_background, bool):
            raise ValueError(
                f"environment_background must be a bool, got {environment_background!r}"
            )
        self.environment_background = environment_background
        self.ambient_intensity = _validate_finite(
            "ambient_intensity", ambient_intensity
        )
        if sun is not None and not isinstance(sun, bool):
            raise ValueError(f"sun must be a bool or None, got {sun!r}")
        self.sun = sun
        self.sun_intensity, self.sun_azimuth, self.sun_elevation = _validate_sun(
            sun_intensity, sun_azimuth, sun_elevation
        )
        # Validate tone_mapping (case-insensitive, stored lowercase).  Matches
        # the seven Three.js modes exposed in the viewer's lighting panel.
        if tone_mapping is not None:
            normalized = tone_mapping.lower()
            if normalized not in _ALLOWED_TONE_MAPPING_MODES:
                allowed = ", ".join(sorted(_ALLOWED_TONE_MAPPING_MODES))
                raise ValueError(
                    f"tone_mapping must be one of: {allowed} (got {tone_mapping!r})"
                )
            self.tone_mapping = normalized
        else:
            self.tone_mapping = None
        self.display_quality = _validate_display_quality(display_quality)
        # Perspective camera FOV (degrees). `None` means "use the viewer default".
        self.fov = _validate_fov(fov)
        if toolbar is not None and not isinstance(toolbar, bool):
            raise ValueError(f"toolbar must be a bool or None, got {toolbar!r}")
        self.toolbar = toolbar
        self.view_helper_size = _validate_finite("view_helper_size", view_helper_size)
        if self.view_helper_size is not None and self.view_helper_size <= 0:
            raise ValueError(
                f"view_helper_size must be positive (got {view_helper_size!r})"
            )
        self.max_pixel_ratio = _validate_finite("max_pixel_ratio", max_pixel_ratio)
        if self.max_pixel_ratio is not None and self.max_pixel_ratio <= 0:
            raise ValueError(
                f"max_pixel_ratio must be positive (got {max_pixel_ratio!r})"
            )
        # Runtime toolbar visibility set via set_toolbar_visible; re-sent on
        # reconnect so a browser refresh keeps the menu the script asked for.
        self._toolbar_visible: Optional[dict] = None
        # Navigation mode set via set_navigation, merged; re-sent on reconnect.
        self._navigation: Optional[dict] = None
        self._view_helper_frame: Optional[dict] = None
        # Accumulated set_sun fields, re-sent on reconnect.
        self._sun_state: Dict[str, Any] = {}
        # Runtime set_display_quality value, re-sent on reconnect.
        self._display_quality_state: Optional[str] = None
        # Runtime set_clipping_caps value, re-sent on reconnect.
        self._clip_caps_state: Optional[bool] = None
        # Runtime set_environment_background / set_cubemap values, re-sent on
        # reconnect (the browser remembers the cubemap in localStorage, but a
        # different profile or a cleared one would not).
        self._environment_background_state: Optional[bool] = None
        self._cubemap_state: Optional[str] = None
        # Client-defined menus (add_menu): id -> the add_menu message, kept
        # current through update_menu_item so a reconnect replays the latest
        # state; plus the callbacks fed by the viewer's menu_action messages.
        self._menus: Dict[str, dict] = {}
        self._menu_callbacks: List = []
        self._ws = None
        # One WebSocket server and one blob sidecar per address ``host``
        # resolves to (issue #187); both lists are filled by _start_servers.
        self._ws_servers: list = []
        self._http_servers: List[_BlobServer] = []
        self._connected_event = threading.Event()
        self._assets_loaded_event = threading.Event()
        self._pending_responses: Dict[str, threading.Event] = {}
        self._responses: Dict[str, dict] = {}
        self._send_lock = threading.Lock()
        self._current_animation = None  # Stored for re-sending on reconnect
        self._blob_store: Dict[str, bytes] = {}
        # HTTP sidecar port; _start_servers overwrites it with the port it
        # actually bound. Set here too so URL construction (e.g. add_points
        # lod headers) works before/without connect().
        self._http_port = port + 1
        # LOD point clouds: id -> blob-store key prefix (hierarchy + lazy
        # per-node payload providers live under it). Released on replace,
        # delete(id), and clear().
        self._points_lod: Dict[str, str] = {}
        # Flat point clouds: id -> the state append_points needs (point count,
        # whether the cloud carries per-point colours, the colormap + the
        # cmin/cmax fixed at add_points time, whether it has a time window).
        # Dropped on replace-by-LOD, delete(id), and clear().
        self._points_flat: Dict[str, dict] = {}
        # add_usda groups: id -> child object ids currently in the viewer, so
        # a reload replaces them in place and deletes the ones that vanished.
        # Dropped on delete(id) and clear().
        self._usd_children: Dict[str, List[str]] = {}
        # Blob keys of appends already handed to the viewer, oldest first.
        # Unlike an add_* blob (one per object) a stream produces one per
        # update forever, so they are evicted after the browser has had ample
        # time to fetch them — otherwise an hours-long stream keeps every
        # point it ever sent alive in this process.
        # (cloud id, blob key) in send order — id-tagged so delete()/clear()
        # can evict a stream's blobs instead of waiting for the global cap.
        self._append_blob_keys: List[Tuple[str, str]] = []
        # Polyline picking: callbacks invoked when the user clicks a point on a
        # polyline in the viewer, and the desired enable state (re-sent on
        # reconnect so picking survives a browser refresh).
        self._pick_callbacks: List = []
        self._polyline_picking: Optional[dict] = None
        # Object click (issue #178): callbacks for ``object_clicked`` messages
        # and the enable state, re-sent on reconnect like polyline picking. The
        # viewer only raycasts a click while this is enabled, so a producer that
        # never listens never pays for it.
        self._click_callbacks: List = []
        self._object_click: Optional[dict] = None
        # Move/rotate gizmo: callbacks invoked when the user drags an object in
        # the viewer, and the desired enable state (re-sent on reconnect so the
        # gizmo survives a browser refresh).
        self._move_callbacks: List = []
        self._move_gizmo: Optional[dict] = None
        # Per-axis constraint for the move gizmo (e.g. Z-only rail). Re-sent on
        # reconnect after the gizmo-enable message so it re-applies to the
        # freshly-enabled gizmo. Cleared when the gizmo is disabled (the viewer
        # resets axes to all-true on detach).
        self._gizmo_axes: Optional[dict] = None
        # Rotary/linear axis-control widgets added with add_axis_control — id ->
        # its latest add_axis_control spec, so a reconnect re-adds each one (the
        # viewer holds none of this state across a fresh WS connection).
        self._axis_controls: Dict[str, dict] = {}
        self._axis_control_callbacks: List = []
        # Dimension annotations (id -> its add_dimension message), plus the
        # display mode and label format, all replayed on reconnect. Not scene
        # objects, so clear() leaves them; clear_dimensions() drops them.
        self._dimensions: Dict[str, dict] = {}
        self._dimension_display: Optional[str] = None
        self._dimension_format: Optional[dict] = None
        self._dimension_callbacks: List = []
        # Clip bindings declared with bind_clip — id -> its bind_clip message, so
        # a reconnect re-declares each one (the viewer resolves them per frame
        # but holds none of them across a fresh WS connection).
        self._clip_bindings: Dict[str, dict] = {}
        # Kinematic chains and their static poses (set_kinematic_chain /
        # set_joints), id -> message, replayed on reconnect in that order.
        self._kinematic_chains: Dict[str, dict] = {}
        self._joint_poses: Dict[str, dict] = {}
        # Pinned (persistent) gizmos added with add_gizmo — a list of
        # {type:'add_gizmo', id, x, y, z, mode} specs. Independent of the single
        # interactive gizmo above; any number can be active at once, each with its
        # own axis constraint. Re-sent on reconnect so they survive a refresh.
        self._gizmos: List[dict] = []
        # Vector-entity linetypes and layers (set_linetype / set_layer),
        # name -> merged message, replayed on reconnect (linetypes first).
        self._vector_linetypes: Dict[str, dict] = {}
        self._vector_layers: Dict[str, dict] = {}

    def connect(self, timeout: float = 30.0):
        """Start WebSocket server and wait for browser to connect.

        Args:
            timeout: Maximum seconds to wait for a browser connection.
        """
        if timeout < 0:
            raise ValueError("timeout must be non-negative")
        self._start_servers()

        print(f"Waiting for viewer to connect on ws://{self.host}:{self.port} ...")
        deadline = time.monotonic() + timeout

        # Give an existing browser tab time to reconnect before opening a new
        # one.  The browser's reconnect cycle (500ms onclose + up to 1000ms
        # probe retry) means worst-case ~1.5s, so 2.5s covers foreground tabs
        # with margin.
        if self.open_browser and timeout > 0:
            grace = min(2.5, timeout)
            if not self._connected_event.wait(timeout=grace):
                self._open_viewer_in_browser()
        else:
            print(f"Open viewer: {self.viewer_url}")

        remaining = deadline - time.monotonic()
        if remaining > 0:
            self._connected_event.wait(timeout=remaining)

        if not self._connected_event.is_set():
            self.disconnect()
            raise TimeoutError(
                f"No viewer connected within {timeout}s. "
                f"Open the HTML viewer in a browser: {self.viewer_url}"
            )
        print("Viewer connected!")
        return self

    def _open_viewer_in_browser(self):
        """Open the viewer HTML in the default browser."""
        url = self.viewer_url
        try:
            print("No existing viewer found, opening browser...")
            if not webbrowser.open(url):
                print(f"Could not open browser. Open manually: {url}")
        except (OSError, webbrowser.Error):
            print(f"Could not open browser. Open manually: {url}")

    @property
    def viewer_path(self) -> Path:
        """Path to the viewer.html file."""
        return Path(__file__).parent / "viewer.html"

    @property
    def viewer_url(self) -> str:
        """Full file:// URL to the viewer.

        Always includes `ws_port`; adds `ws_host` when ``host`` is not
        ``"localhost"`` (the viewer's default). Appends `tone_mapping`,
        `tone_mapping_exposure`, `environment_intensity`, `environment_map`,
        `env_background`,
        `ambient_intensity`, `sun`, `sun_intensity`, `sun_azimuth`,
        `sun_elevation`, `display_quality`, `fov`, `toolbar`, `view_helper_size`,
        and/or `max_pixel_ratio` query params when the caller passed
        explicit overrides —
        those act as authoritative defaults in the browser (the lighting ones
        win over the panel's localStorage on reload).
        """
        params: list[tuple[str, str]] = [("ws_port", str(self.port))]
        if self.host != "localhost":
            params.append(("ws_host", _url_host(self.host)))
        if self.tone_mapping is not None:
            params.append(("tone_mapping", self.tone_mapping))
        if self.tone_mapping_exposure is not None:
            params.append(("tone_mapping_exposure", str(self.tone_mapping_exposure)))
        if self.environment_intensity is not None:
            params.append(("environment_intensity", str(self.environment_intensity)))
        if self.environment_map is not None:
            params.append(
                ("environment_map", "true" if self.environment_map else "false")
            )
        if self.environment_background:
            params.append(("env_background", "true"))
        if self.ambient_intensity is not None:
            params.append(("ambient_intensity", str(self.ambient_intensity)))
        if self.sun is not None:
            params.append(("sun", "true" if self.sun else "false"))
        for name in ("sun_intensity", "sun_azimuth", "sun_elevation"):
            value = getattr(self, name)
            if value is not None:
                params.append((name, str(value)))
        if self.display_quality is not None:
            params.append(("display_quality", self.display_quality))
        if self.fov is not None:
            params.append(("fov", str(self.fov)))
        if self.toolbar is not None:
            params.append(("toolbar", "true" if self.toolbar else "false"))
        if self.view_helper_size is not None:
            params.append(("view_helper_size", str(self.view_helper_size)))
        if self.max_pixel_ratio is not None:
            params.append(("max_pixel_ratio", str(self.max_pixel_ratio)))
        return f"{self.viewer_path.resolve().as_uri()}?{urllib.parse.urlencode(params)}"

    def _start_servers(self, http_port: Optional[int] = None) -> None:
        """Bind the WebSocket server and the HTTP blob sidecar.

        Both listen on every address ``host`` resolves to (issue #187). The
        sidecar port defaults to ``port + 1``; tests pass ``0`` to let the OS
        pick a free one, and blob URLs embed whatever was actually bound.
        ``port=0`` on the client itself does the same for the WebSocket
        server: ``self.port`` is set to the bound port, so the viewer URL
        advertises it (issue #263).
        """
        ws_logger = logging.getLogger("websockets.server")
        ws_logger.setLevel(logging.CRITICAL)
        # Sockets bound but not yet owned by a running server; closed on the
        # error path so a failure halfway through leaks no listener.
        pending: List[socket.socket] = []
        try:
            if http_port is None:
                http_port = self.port + 1 if self.port else 0
            pending = _listen_sockets(self.host, http_port)
            self._http_port = pending[0].getsockname()[1]
            while pending:
                server = _BlobServer(pending[0], self._blob_store)
                # shutdown() blocks one poll interval per server; keep it short
                # so disconnect() stays fast with several listeners.
                threading.Thread(
                    target=server.serve_forever, args=(0.05,), daemon=True
                ).start()
                # Listed only once its thread runs: HTTPServer.shutdown() waits
                # for serve_forever to be entered, so an unstarted server in the
                # list would deadlock disconnect().
                self._http_servers.append(server)
                pending.pop(0)
            pending = _listen_sockets(self.host, self.port)
            self.port = pending[0].getsockname()[1]
            while pending:
                server = sync_serve(
                    self._handle_connection,
                    sock=pending[0],
                    max_size=256 * 1024 * 1024,
                    logger=ws_logger,
                )
                self._ws_servers.append(server)
                pending.pop(0)
                threading.Thread(target=server.serve_forever, daemon=True).start()
        except Exception:
            for sock in pending:
                sock.close()
            self.disconnect()
            raise

    def _handle_connection(self, websocket):
        """Handle incoming WebSocket connection from browser."""
        self._ws = websocket
        self._assets_loaded_event.clear()
        self._connected_event.set()

        # Re-send animation if one was loaded (browser may have refreshed)
        if self._current_animation is not None:
            try:
                websocket.send(
                    json.dumps(
                        {
                            "type": "load_animation",
                            "animation": self._current_animation,
                        }
                    )
                )
            except Exception:
                pass

        # Re-apply a runtime toolbar toggle (the launch kwarg rides the URL
        # and survives a refresh on its own).
        if self._toolbar_visible is not None:
            try:
                websocket.send(json.dumps(self._toolbar_visible))
            except Exception:
                pass

        # Re-apply the navigation mode (set_navigation).
        if self._navigation is not None:
            try:
                websocket.send(json.dumps(self._navigation))
            except Exception:
                pass

        if self._view_helper_frame is not None:
            try:
                websocket.send(json.dumps(self._view_helper_frame))
            except Exception:
                pass

        # Re-apply runtime sun changes (set_sun).
        if self._sun_state:
            try:
                websocket.send(json.dumps({"type": "set_sun", **self._sun_state}))
            except Exception:
                pass

        # Re-apply the clip-cap switch (set_clipping_caps).
        if self._clip_caps_state is not None:
            try:
                websocket.send(
                    json.dumps(
                        {"type": "set_clipping_caps", "enabled": self._clip_caps_state}
                    )
                )
            except Exception:
                pass

        # Re-apply a runtime display quality (set_display_quality).
        if self._display_quality_state is not None:
            try:
                websocket.send(
                    json.dumps(
                        {
                            "type": "set_display_quality",
                            "quality": self._display_quality_state,
                        }
                    )
                )
            except Exception:
                pass

        # Re-apply the runtime environment background and cubemap choice.
        if self._environment_background_state is not None:
            try:
                websocket.send(
                    json.dumps(
                        {
                            "type": "set_environment_background",
                            "enabled": self._environment_background_state,
                        }
                    )
                )
            except Exception:
                pass
        if self._cubemap_state is not None:
            try:
                websocket.send(
                    json.dumps({"type": "set_cubemap", "name": self._cubemap_state})
                )
            except Exception:
                pass

        # Re-add client menus (the viewer forgets across a refresh).
        for menu_msg in self._menus.values():
            try:
                websocket.send(json.dumps(menu_msg))
            except Exception:
                pass

        # Re-enable polyline picking if it was on (the viewer forgets across a
        # refresh; the polyline itself is re-added by the user's script).
        if self._polyline_picking is not None:
            try:
                websocket.send(json.dumps(self._polyline_picking))
            except Exception:
                pass

        # Re-enable the object-click event if it was on (same reasoning).
        if self._object_click is not None:
            try:
                websocket.send(json.dumps(self._object_click))
            except Exception:
                pass

        # Re-enable the move/rotate gizmo if it was on (same reasoning).
        if self._move_gizmo is not None:
            try:
                websocket.send(json.dumps(self._move_gizmo))
            except Exception:
                pass

        # Re-apply any gizmo axis constraint after the enable above (detach on
        # the viewer side reset it to all-true).
        if self._gizmo_axes is not None:
            try:
                websocket.send(json.dumps(self._gizmo_axes))
            except Exception:
                pass

        # Re-pin any persistent gizmos (add_gizmo); each message re-activates the
        # gizmo subsystem on the viewer side, so no separate enable is needed.
        for spec in self._gizmos:
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Re-add any axis-control widgets (the viewer's own state is gone on a
        # fresh WS connection, same as pinned gizmos above).
        for spec in self._axis_controls.values():
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Re-declare clip bindings. Objects are not replayed; the viewer resolves
        # a binding once both ids exist, whenever they arrive.
        for spec in self._clip_bindings.values():
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Re-declare kinematic chains, then their static poses. Like clip
        # bindings, a chain poses its objects whenever they arrive.
        for spec in [*self._kinematic_chains.values(), *self._joint_poses.values()]:
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Re-add dimension annotations with their display mode and format.
        dimension_msgs = list(self._dimensions.values())
        if self._dimension_format is not None:
            dimension_msgs.insert(0, self._dimension_format)
        if self._dimension_display is not None:
            dimension_msgs.append(
                {"type": "set_dimension_display", "mode": self._dimension_display}
            )
        for spec in dimension_msgs:
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Re-declare vector linetypes, then the layers that may use them.
        for spec in [*self._vector_linetypes.values(), *self._vector_layers.values()]:
            try:
                websocket.send(json.dumps(spec))
            except Exception:
                pass

        # Dispatch user callbacks in order. The reader never blocks, so it keeps
        # answering probes and replies to queries a running callback makes.
        events = _CallbackQueue()
        handlers = {
            "polyline_pick": self._dispatch_polyline_pick,
            "object_clicked": self._dispatch_object_click,
            "menu_action": self._dispatch_menu_action,
            "transform_gizmo": self._dispatch_object_move,
            "axis_control_change": self._dispatch_axis_control_change,
            "dimension_created": self._dispatch_dimension_event,
            "dimension_tool_cancelled": self._dispatch_dimension_event,
        }

        def dispatch_events():
            for handler, data in iter(events.get, None):
                try:
                    handler(data)
                except Exception:
                    logging.getLogger(__name__).exception("Invalid viewer event")

        worker = threading.Thread(
            target=dispatch_events, name="viewer-ws-events", daemon=True
        )
        worker.start()
        try:
            for message in websocket:
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if not isinstance(data, dict):
                    continue
                msg_type = data.get("type")
                if msg_type == "ping":
                    websocket.send('{"type":"pong"}')
                elif msg_type == "hello":
                    self._handle_hello(websocket, data)
                elif msg_type == "assets_loaded":
                    self._assets_loaded_event.set()
                elif msg_type in handlers:
                    events.put((handlers[msg_type], data))
                else:
                    request_id = data.get("requestId")
                    event = self._pending_responses.get(request_id)
                    if event is not None:
                        self._responses[request_id] = data
                        event.set()
        except Exception:
            pass
        finally:
            events.put(None)
            worker.join()
            # disconnect() may already have handed _ws to a newer connection;
            # only the handler that still owns this socket clears the state.
            if self._ws is websocket:
                self._ws = None
                self._connected_event.clear()

    def _handle_hello(self, websocket, data):
        """Handle version handshake from viewer."""
        from . import __version__

        viewer_version = data.get("viewer_version", "unknown")
        logger = logging.getLogger(__name__)
        logger.info("Viewer v%s connected", viewer_version)
        if viewer_version != __version__ and not (
            _is_dev_version(viewer_version) or _is_dev_version(__version__)
        ):
            print(
                f"WARNING: Version mismatch — client v{__version__}, "
                f"viewer v{viewer_version}. "
                f"Close the browser tab and re-open viewer.html."
            )
        # Send our version back so the viewer can also check
        try:
            websocket.send(
                json.dumps(
                    {
                        "type": "hello",
                        "client_version": __version__,
                        "supports_ping": True,
                    }
                )
            )
        except Exception:
            pass

    def wait_for_assets(
        self, timeout: float | None = None, disconnect: bool = True
    ) -> None:
        """Block until the browser has fetched all binary assets.

        The browser sends an ``assets_loaded`` message over WebSocket once all
        pending HTTP fetches (animation, meshes, polylines, models) have
        completed.

        Args:
            timeout: Maximum seconds to wait.  ``None`` waits indefinitely.
            disconnect: If ``True`` (default), shut the server down after
                assets load so the script can exit cleanly.  Pass ``False``
                to keep the connection alive for subsequent streaming updates
                (e.g. ``batch_update``).

        Raises:
            TimeoutError: If the browser does not confirm asset loading within
                *timeout* seconds.
        """
        self._assets_loaded_event.clear()
        self._send({"type": "mark_assets_complete"})
        loaded = self._assets_loaded_event.wait(timeout=timeout)
        if not loaded:
            raise TimeoutError(
                "Timed out waiting for browser to finish loading assets."
            )
        if disconnect:
            self.disconnect()

    def disconnect(self):
        """Disconnect and stop server."""
        for server in self._http_servers:
            server.shutdown()
            server.server_close()
        self._http_servers = []
        for server in self._ws_servers:
            server.shutdown()
        self._ws_servers = []
        # shutdown() stops accepting but leaves the open connection alive, so
        # close it: the viewer then sees onclose and starts reconnecting.
        ws = self._ws
        self._ws = None
        # Cleared here, not in the handler's finally, so a connect() right
        # after disconnect() waits for a new browser connection.
        self._connected_event.clear()
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def __enter__(self):
        return self.connect()

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()

    def _send(self, data: dict) -> None:
        """Send a message to the viewer."""
        ws = self._ws
        if not ws:
            raise RuntimeError("No viewer connected.")
        try:
            with self._send_lock:
                ws.send(json.dumps(data))
        except Exception as e:
            print(f"Send error: {e}")
            raise

    # === Object Management ===

    def add_group(
        self,
        id: str,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """
        Add an empty group to the scene. Objects added with parent=id
        will inherit this group's transform.

        Args:
            id: Unique identifier for the group
            parent: Optional parent group id
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            visible: Initial visibility
            pickable: When False, click-to-pivot, object clicks and
                double-click framing pass through this group and everything
                under it (issues #215, #287).
        """
        msg: dict = {"type": "add_group", "id": id}
        if parent:
            msg["parent"] = parent
        transform = {}
        if position:
            transform["position"] = position
        if rotation:
            transform["rotation"] = rotation
        if scale:
            transform["scale"] = scale
        if transform:
            msg["transform"] = transform
        if not visible:
            msg["visible"] = False
        if not pickable:
            msg["pickable"] = False
        self._send(msg)

    def add_box(
        self,
        id: str,
        width: float = 1,
        height: float = 1,
        depth: float = 1,
        color: int = 0x4A90D9,
        opacity: float = 1.0,
        roughness: Optional[float] = None,
        metalness: Optional[float] = None,
        wireframe: bool = False,
        outline: bool = False,
        outline_opacity: float = 0.9,
        side: Optional[str] = None,
        depth_write: Optional[bool] = None,
        polygon_offset: Optional[float] = None,
        polygon_offset_units: float = 1.0,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Add a box primitive to the scene.

        ``side`` (``"front"``/``"back"``/``"double"``) defaults to double while
        ``opacity < 1`` so a translucent body shows its far walls.
        ``depth_write`` overrides the default (depth only when opaque) and then
        survives ``set_opacity``/``set_color``. ``polygon_offset`` (with
        ``polygon_offset_units``) separates coplanar overlays.
        ``clip_cap`` overrides :meth:`set_clipping_caps` for this object.
        """
        params = {
            "width": width,
            "height": height,
            "depth": depth,
            "color": color,
            "opacity": opacity,
        }
        if roughness is not None:
            params["roughness"] = roughness
        if metalness is not None:
            params["metalness"] = metalness
        _apply_material_flags(
            params,
            wireframe,
            side,
            depth_write,
            polygon_offset,
            polygon_offset_units,
            outline=outline,
            outline_opacity=outline_opacity,
        )
        self._add_primitive(
            id,
            "box",
            params,
            position,
            rotation,
            scale,
            parent,
            visible=visible,
            clip_cap=clip_cap,
        )

    def add_sphere(
        self,
        id: str,
        radius: float = 0.5,
        color: int = 0x4A90D9,
        opacity: float = 1.0,
        roughness: Optional[float] = None,
        metalness: Optional[float] = None,
        wireframe: bool = False,
        outline: bool = False,
        outline_opacity: float = 0.9,
        side: Optional[str] = None,
        depth_write: Optional[bool] = None,
        polygon_offset: Optional[float] = None,
        polygon_offset_units: float = 1.0,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Add a sphere primitive to the scene.

        ``side`` (``"front"``/``"back"``/``"double"``) defaults to double while
        ``opacity < 1`` so a translucent body shows its far walls.
        ``depth_write`` overrides the default (depth only when opaque) and then
        survives ``set_opacity``/``set_color``. ``polygon_offset`` (with
        ``polygon_offset_units``) separates coplanar overlays.
        ``clip_cap`` overrides :meth:`set_clipping_caps` for this object.
        """
        params = {"radius": radius, "color": color, "opacity": opacity}
        if roughness is not None:
            params["roughness"] = roughness
        if metalness is not None:
            params["metalness"] = metalness
        _apply_material_flags(
            params,
            wireframe,
            side,
            depth_write,
            polygon_offset,
            polygon_offset_units,
            outline=outline,
            outline_opacity=outline_opacity,
        )
        self._add_primitive(
            id,
            "sphere",
            params,
            position,
            rotation,
            scale,
            parent,
            visible=visible,
            clip_cap=clip_cap,
        )

    def add_cylinder(
        self,
        id: str,
        radius_top: float = 0.5,
        radius_bottom: float = 0.5,
        height: float = 1,
        color: int = 0x4A90D9,
        opacity: float = 1.0,
        roughness: Optional[float] = None,
        metalness: Optional[float] = None,
        wireframe: bool = False,
        side: Optional[str] = None,
        depth_write: Optional[bool] = None,
        polygon_offset: Optional[float] = None,
        polygon_offset_units: float = 1.0,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Add a cylinder primitive to the scene.

        ``side`` (``"front"``/``"back"``/``"double"``) defaults to double while
        ``opacity < 1`` so a translucent body shows its far walls.
        ``depth_write`` overrides the default (depth only when opaque) and then
        survives ``set_opacity``/``set_color``. ``polygon_offset`` (with
        ``polygon_offset_units``) separates coplanar overlays.
        ``clip_cap`` overrides :meth:`set_clipping_caps` for this object.
        """
        params = {
            "radiusTop": radius_top,
            "radiusBottom": radius_bottom,
            "height": height,
            "color": color,
            "opacity": opacity,
        }
        if roughness is not None:
            params["roughness"] = roughness
        if metalness is not None:
            params["metalness"] = metalness
        _apply_material_flags(
            params, wireframe, side, depth_write, polygon_offset, polygon_offset_units
        )
        self._add_primitive(
            id,
            "cylinder",
            params,
            position,
            rotation,
            scale,
            parent,
            visible=visible,
            clip_cap=clip_cap,
        )

    def add_capsule(
        self,
        id: str,
        radius: float = 0.25,
        length: float = 0.5,
        color: int = 0x4A90D9,
        opacity: float = 1.0,
        roughness: Optional[float] = None,
        metalness: Optional[float] = None,
        wireframe: bool = False,
        side: Optional[str] = None,
        depth_write: Optional[bool] = None,
        polygon_offset: Optional[float] = None,
        polygon_offset_units: float = 1.0,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Add a capsule (pill) primitive to the scene.

        ``side`` (``"front"``/``"back"``/``"double"``) defaults to double while
        ``opacity < 1`` so a translucent body shows its far walls.
        ``depth_write`` overrides the default (depth only when opaque) and then
        survives ``set_opacity``/``set_color``. ``polygon_offset`` (with
        ``polygon_offset_units``) separates coplanar overlays.
        ``clip_cap`` overrides :meth:`set_clipping_caps` for this object.
        """
        params = {
            "radius": radius,
            "length": length,
            "color": color,
            "opacity": opacity,
        }
        if roughness is not None:
            params["roughness"] = roughness
        if metalness is not None:
            params["metalness"] = metalness
        _apply_material_flags(
            params, wireframe, side, depth_write, polygon_offset, polygon_offset_units
        )
        self._add_primitive(
            id,
            "capsule",
            params,
            position,
            rotation,
            scale,
            parent,
            visible=visible,
            clip_cap=clip_cap,
        )

    def add_grid(
        self,
        id: str,
        cell_size: float = 1.0,
        extent: float = 100.0,
        line_width: float = 1.5,
        color: int = 0x555555,
        center_color: Optional[int] = None,
        background_color: Optional[int] = None,
        background_opacity: float = 0.0,
        fade_start: float = 0.5,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
    ) -> None:
        """Add a shader floor grid: an anti-aliased, distance-faded grid plane.

        Unlike :meth:`show_grid` (a fixed ``THREE.GridHelper`` toggle) this is
        a first-class tracked object: it has an id, can be deleted, moved,
        parented, and hidden, and multiple grids can coexist. The grid is
        rendered as a single plane with a shader — crisp anti-aliased lines
        whose width is screen-space stable (in pixels, not world units), an
        optional distinct colour for the two axis lines through the local
        origin, and a radial alpha fade toward the plane edge so the finite plane reads
        as an infinite floor. Where cells shrink below a few pixels (grazing
        angles, far distance) the grid thins out instead of collapsing into
        a solid sheet.

        The plane spans ``extent`` x ``extent`` in its local XY plane (Z-up
        floor at z=0 by default); use ``position``/``rotation`` to place it.
        The grid never counts toward camera framing / scene bounds and is
        never a pick target.

        Args:
            id: Unique identifier for the object
            cell_size: Grid cell spacing in world units.
            extent: Side length of the grid plane in world units.
            line_width: Grid line width in screen pixels.
            color: Grid line colour (0xRRGGBB).
            center_color: Colour of the two axis lines through the local
                origin, drawn at the same width as the other lines. ``None``
                (default) draws them as ordinary grid lines.
            background_color: Fill colour of the plane between the lines.
                Only visible with ``background_opacity > 0``.
            background_opacity: Opacity of the plane fill in [0, 1].
                Default 0 (fully transparent between lines).
            fade_start: Fraction of the half-extent radius where the radial
                fade-out begins, in [0, 1]. Lower fades earlier; 1.0 fades
                only right at the edge.
            position: Optional [x, y, z] position.
            rotation: Optional [x, y, z] Euler rotation (radians).
            scale: Optional [x, y, z] scale.
            parent: Optional parent object id.
        """
        if not (cell_size > 0):
            raise ValueError(f"cell_size must be > 0, got {cell_size}")
        if not (extent > 0):
            raise ValueError(f"extent must be > 0, got {extent}")
        if not (line_width > 0):
            raise ValueError(f"line_width must be > 0, got {line_width}")
        if not (0.0 <= background_opacity <= 1.0):
            raise ValueError(
                f"background_opacity must be in [0, 1], got {background_opacity}"
            )
        if not (0.0 <= fade_start <= 1.0):
            raise ValueError(f"fade_start must be in [0, 1], got {fade_start}")

        transform = {}
        if position:
            transform["position"] = position
        if rotation:
            transform["rotation"] = rotation
        if scale:
            transform["scale"] = scale

        msg: dict = {
            "type": "add_grid",
            "id": id,
            "cellSize": float(cell_size),
            "extent": float(extent),
            "lineWidth": float(line_width),
            "color": color,
            "backgroundOpacity": float(background_opacity),
            "fadeStart": float(fade_start),
        }
        if center_color is not None:
            msg["centerColor"] = center_color
        if background_color is not None:
            msg["backgroundColor"] = background_color
        if transform:
            msg["transform"] = transform
        if parent:
            msg["parent"] = parent
        if not visible:
            msg["visible"] = False
        self._send(msg)

    def add_billboard(
        self,
        id: str,
        width: float = 1.0,
        height: float = 1.0,
        color: int = 0xFFFFFF,
        opacity: float = 1.0,
        lit: bool = False,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        **billboard_options,
    ) -> None:
        """Add a plane that faces the camera.

        Sugar for a flat plane plus :meth:`set_billboard`: the plane spans
        ``width`` x ``height`` in its local XY plane (so its normal is local
        ``+z``, the default ``face``) and every ``set_billboard`` option is
        accepted here and applied at add time.

        With no options this is a screen-aligned billboard (``mode="camera"``)
        — the classic label that stays parallel to the view plane.

        Args:
            id: Unique identifier for the object.
            width: Plane width in world units.
            height: Plane height in world units.
            color: Fill colour (0xRRGGBB).
            opacity: Opacity in [0, 1].
            lit: ``True`` renders with a lit PBR material; the default
                (unlit) keeps the billboard evenly shaded from any angle.
            position: Optional [x, y, z] position.
            rotation: Optional [rx, ry, rz] Euler rotation (radians). This is
                the object's *own* rotation — see :meth:`set_billboard` for
                which modes preserve it and which override it.
            scale: Optional [x, y, z] scale.
            parent: Optional parent object id.
            visible: Initial visibility.
            **billboard_options: ``mode``, ``face``, ``up``, ``world_up``,
                ``hinge``, ``hinge_world``, ``pivot`` — see
                :meth:`set_billboard`.
        """
        if not (width > 0):
            raise ValueError(f"width must be > 0, got {width}")
        if not (height > 0):
            raise ValueError(f"height must be > 0, got {height}")
        if not (0.0 <= opacity <= 1.0):
            raise ValueError(f"opacity must be in [0, 1], got {opacity}")

        msg: dict = {
            "type": "add_billboard",
            "id": id,
            "width": float(width),
            "height": float(height),
            "color": color,
            "opacity": float(opacity),
        }
        if lit:
            msg["materialType"] = "standard"
        msg.update(_billboard_option_payload(**billboard_options))
        transform = {}
        if position:
            transform["position"] = position
        if rotation:
            transform["rotation"] = rotation
        if scale:
            transform["scale"] = scale
        if transform:
            msg["transform"] = transform
        if parent:
            msg["parent"] = parent
        if not visible:
            msg["visible"] = False
        self._send(msg)

    def set_billboard(
        self,
        id: str,
        enabled: bool = True,
        *,
        mode: str = "camera",
        face: Union[str, List[float]] = "+z",
        up: Union[str, List[float]] = "+y",
        world_up: Union[str, List[float]] = "+z",
        hinge: Union[str, List[float]] = "+y",
        hinge_world: Optional[Union[str, List[float]]] = None,
        pivot: Optional[List[float]] = None,
    ) -> None:
        """Make an object orient itself toward the viewer, every frame.

        Works on **any** object — primitive, mesh, loaded model or group — not
        just the plane from :meth:`add_billboard`.

        Every mode is one composition::

            R_final = R_aim · R_own

        where ``R_own`` is the object's own rotation (whatever you set with
        ``rotation=``/:meth:`set_matrix`, or an animation ``transforms``
        channel is driving) and ``R_aim`` is what the viewer computes. The own
        rotation acts **first, in the object's local frame** — which is what
        lets a wheel keep spinning about its own axle while the axle points at
        the camera: a spin about an axis leaves that axis fixed, so it never
        fights the aim.

        ``mode`` chooses how many degrees of freedom the viewer takes:

        - ``"camera"`` (default) — 3 DOF, **own rotation overridden**. Copies
          the camera's orientation, so the object stays parallel to the view
          plane and does not swing as it moves off-axis. Screen-aligned labels.
        - ``"world_up"`` — 3 DOF, **own rotation overridden**. Aims ``face`` at
          the camera's actual position and takes roll from ``world_up``, so the
          object stays upright even if the camera rolls.
        - ``"aim"`` — 2 DOF, **own rotation kept as the roll**. The minimal
          rotation putting ``face`` on the camera. This is the wheel case, and
          the only mode that always preserves the object's own rotation.
        - ``"hinge"`` — 1 DOF. Spins about ``hinge`` only, turning to aim
          ``face`` as well as it can. The cylindrical billboard.

        A wrinkle worth knowing in ``"hinge"``: **with ``hinge_world`` set, the
        own rotation is absorbed entirely.** Aligning the hinge onto
        ``hinge_world`` and then solving the spin fixes every degree of
        freedom, so the pose is a function of (``hinge_world``, ``face``,
        camera) alone and rotating the object changes nothing. Leave
        ``hinge_world`` as ``None`` and the own rotation is what decides where
        the hinge points, so it does matter.

        **Axes are read in the object's own coordinate frame** — ``face`` is
        whichever axis of *your* geometry should point at the viewer, ``hinge``
        is whichever axis is the hinge. Give them as an axis name (``"+z"``,
        ``"-x"``) or a 3-vector. The one exception is ``hinge_world``: a hinge
        needs both *which local axis is the hinge* and *which way it points in
        the world*, and ``hinge_world`` is that world direction. Leave it
        ``None`` and the hinge stays wherever the object's own rotation puts it.

        ``pivot`` is the rotation origin: a point in the object's local
        coordinates that stays put while the object re-orients. The default
        ``[0, 0, 0]`` is the object's origin, which leaves its position
        untouched; a pivot at the foot of a sign makes it swing about its base
        instead of its centre.

        ``enabled=False`` turns the property off and restores the pose you last
        set, exactly.

        Options that do not apply to the chosen ``mode`` are accepted and
        ignored (as with :meth:`set_highlight`'s per-style options).

        **Caveat:** while a move gizmo is dragging the object the drag owns the
        transform (otherwise the aim would fight the handle and report a
        camera-derived pose back to you); the drag's final pose becomes the new
        base on release. A *rotate* drag on a billboard is therefore pointless —
        the aim overwrites it on the next frame.

        Transient viewer state like :meth:`set_color` (not replayed on
        reconnect).
        """
        msg: dict = {"type": "set_billboard", "id": id, "enabled": bool(enabled)}
        if enabled:
            msg.update(
                _billboard_option_payload(
                    mode=mode,
                    face=face,
                    up=up,
                    world_up=world_up,
                    hinge=hinge,
                    hinge_world=hinge_world,
                    pivot=pivot,
                )
            )
        self._send(msg)

    def add_model(
        self,
        id: str,
        url: str,
        format: str = "gltf",
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        y_up: bool = False,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """
        Add a 3D model to the scene.

        Args:
            id: Unique identifier for the object
            url: URL or file path of the model
            format: Model format (gltf, glb, obj, fbx, dae, stl, ply, 3ds)
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            parent: Optional parent group id
            y_up: If True, apply Rx(+90°) correction to convert Y-up GLB/GLTF
                  models to the Z-up viewer convention. Default False (no correction).
                  Use True for standard Blender/Sketchfab exports; leave False for
                  Z-up CAD exports.
            visible: Initial visibility
            clip_cap: Override :meth:`set_clipping_caps` for every mesh of
                this model (``False`` keeps its cut open).

        The viewer caches the parsed model by URL for the page session, so
        adding the same URL again skips the fetch and the decode. Give a
        file whose contents changed a new URL (e.g. a ``?v=<hash>`` query).
        """
        transform = {}
        if position:
            transform["position"] = position
        if rotation:
            transform["rotation"] = rotation
        if scale:
            transform["scale"] = scale

        obj_data: dict = {
            "model": url,
            "format": format,
            "transform": transform if transform else None,
        }
        if y_up:
            obj_data["yUp"] = True
        if not visible:
            obj_data["visible"] = False
        if clip_cap is not None:
            obj_data["clipCap"] = bool(clip_cap)

        msg = {
            "type": "add_object",
            "id": id,
            "object": obj_data,
        }
        if parent:
            msg["parent"] = parent
        if not visible:
            msg["visible"] = False
        self._send(msg)

    def _send_binary(self, header_dict: dict, payload: bytes) -> str:
        """Send binary data via HTTP blob + JSON notification over WebSocket.

        Returns the blob-store key, so callers that produce blobs
        open-endedly (:meth:`append_points`) can evict their old ones.
        """
        blob_key = f"/blob_{uuid.uuid4().hex}"
        self._blob_store[blob_key] = payload
        header_dict["blob_url"] = (
            f"http://{_url_host(self.host)}:{self._http_port}{blob_key}"
        )
        self._send(header_dict)
        return blob_key

    def add_model_binary(
        self,
        id: str,
        path_or_bytes: Union[str, Path, bytes],
        format: str = "stl",
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        parent: Optional[str] = None,
        y_up: bool = False,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """
        Add a 3D model to the scene by sending file bytes over WebSocket.

        Args:
            id: Unique identifier for the object
            path_or_bytes: Path to mesh file, or raw mesh bytes
            format: Model format (stl, gltf, glb, obj, fbx, dae, ply, 3ds)
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            matrix: Column-major 4x4 transform matrix (overrides position/rotation/scale)
            parent: Optional parent group id
            y_up: If True, apply Rx(+90°) correction to convert Y-up GLB/GLTF
                  models to the Z-up viewer convention. Default False (no correction).
                  Use True for standard Blender/Sketchfab exports; leave False for
                  Z-up CAD exports.
            visible: Initial visibility
            clip_cap: Override :meth:`set_clipping_caps` for every mesh of
                this model (``False`` keeps its cut open).
        """
        if isinstance(path_or_bytes, bytes):
            mesh_bytes = path_or_bytes
        else:
            path = Path(path_or_bytes)
            if not path.exists():
                raise FileNotFoundError(f"Mesh file not found: {path}")
            mesh_bytes = path.read_bytes()

        # Each push gets a fresh blob URL, so a viewer cache entry for it
        # could never be hit again.
        header = {
            "type": "add_model_binary",
            "id": id,
            "format": format,
            "cache": False,
        }
        if parent:
            header["parent"] = parent
        if y_up:
            header["yUp"] = True
        if not visible:
            header["visible"] = False
        if clip_cap is not None:
            header["clipCap"] = bool(clip_cap)
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform

        self._send_binary(header, mesh_bytes)

    def add_polyline(
        self,
        id: str,
        points: np.ndarray,
        color: int = 0xFFFFFF,
        colors: np.ndarray = None,
        colormap: str = "viridis",
        cmin: float = None,
        cmax: float = None,
        line_width: int = 2,
        parent: Optional[str] = None,
        fat: bool = True,
        pickable: bool = True,
        segments: bool = False,
        visible: bool = True,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        exact_colors: bool = False,
        render_order: Optional[float] = None,
        depth_offset: Optional[float] = None,
    ) -> None:
        """
        Add a polyline to the scene using binary transfer.

        Args:
            id: Unique identifier for the polyline
            points: numpy array of shape (N, 3)
            color: Line color (hex) - used if colors is None
            colors: Per-vertex colors (scalar or RGB)
            colormap: Colormap name for scalar values
            cmin: Min value for colormap scaling
            cmax: Max value for colormap scaling
            line_width: Width of the line in pixels (``fat=True`` only)
            parent: Optional parent group id
            fat: ``True`` (default) renders fat lines (``Line2``) honoring
                ``line_width``. ``False`` renders a native ``THREE.Line`` —
                one vertex per point, ~1px, one draw call. The native path is
                far lighter for very large toolpaths (millions of points) but
                WebGL clamps native line width to 1px, so ``line_width`` is
                ignored; the fog and eye-dome-lighting depth cues
                (``set_depth_cue``) still apply. Per-vertex ``colors`` work in
                both.
            pickable: When ``True`` (default), this polyline participates in
                interactive picking (see :meth:`enable_polyline_picking`) once
                picking is enabled. Pass ``False`` to exclude this line
                entirely — it won't be hit, won't show the hover marker, and
                carries no per-hover cost (the viewer keeps no pick data for
                it). Picking is still globally gated by
                :meth:`enable_polyline_picking`; ``pickable`` only narrows
                *which* objects participate. ``False`` also makes
                click-to-pivot, object clicks and double-click framing pass
                through the line.
            segments: When ``True``, render disjoint line *segments* instead
                of one connected polyline: consecutive point pairs
                ``(0,1), (2,3), ...`` each draw an independent edge
                (``THREE.LineSegments``) — many separate episodes (e.g. the
                travel moves of a toolpath) in a single object/draw call with
                no false connectors between them. Requires an even point
                count. Works on both paths: ``fat=True`` renders
                ``LineSegments2`` (honors ``line_width``), ``fat=False``
                renders ``THREE.LineSegments``. Per-vertex ``colors``,
                ``set_draw_range`` (leading ``frac*N`` points, whole edges)
                and ``update_polyline_colors`` work as usual. Segment soups
                have no arc length, so the viewer never arc-length picks
                them; ``pickable`` still governs click-to-pivot and object
                clicks.
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            matrix: Column-major 4x4 transform matrix (overrides position/rotation/scale)
            exact_colors: When ``True``, the line renders the colours as given
                (sRGB, e.g. palette or CSS legend colours): the viewer decodes
                the bytes from sRGB and skips tone mapping. The default keeps
                the historical look, where colours come out lighter. Fog and
                eye-dome lighting still darken the line with depth.
            render_order: Draw order among objects that do not settle it
                by depth (transparent or depth-ignoring ones); THREE's
                ``renderOrder``.
            depth_offset: Depth bias toward the camera, in world units of
                view distance (negative: away), applied in the shader without
                moving the object on screen. Orders coplanar paths, such as a
                planned and a measured one, on any line or tube.
        """
        if not isinstance(exact_colors, bool):
            raise ValueError(f"exact_colors must be a bool, got {exact_colors!r}")
        points = np.asarray(points, dtype=np.float32)
        if len(points.shape) == 2:
            n_points = points.shape[0]
            points = points.flatten()
        else:
            n_points = len(points) // 3
        if segments:
            if n_points % 2 != 0:
                raise ValueError(
                    f"segments=True needs an even point count "
                    f"(pairs of edge endpoints), got {n_points}"
                )

        # Process colors if provided
        color_bytes = b""
        has_vertex_colors = False
        if colors is not None:
            colors = np.asarray(colors)
            if len(colors.shape) == 1:
                if cmin is None:
                    cmin = float(colors.min())
                if cmax is None:
                    cmax = float(colors.max())
                colors_rgb = self._apply_colormap(colors, colormap, cmin, cmax)
            else:
                colors_rgb = colors
            colors_rgb = (np.clip(colors_rgb, 0, 1) * 255).astype(np.uint8)
            color_bytes = colors_rgb.tobytes()
            has_vertex_colors = True

        raw_bytes = points.tobytes() + color_bytes

        header = {
            "type": "add_polyline_binary",
            "id": id,
            "color": color,
            "lineWidth": line_width,
            "hasVertexColors": has_vertex_colors,
            "numPoints": n_points,
            "fat": bool(fat),
            "pickable": bool(pickable),
        }
        if segments:
            header["segments"] = True
        if exact_colors:
            header["exactColors"] = True
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform
        _add_draw_order(header, render_order, depth_offset)
        self._send_binary(header, raw_bytes)

    # === Vector entities ===

    def add_vector_entities(
        self,
        id: str,
        entities: List[dict],
        *,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        blocks: Optional[Dict[str, List[dict]]] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add (or replace) one object holding any number of vector entities.

        Entities are exact curves built with :mod:`threejs_viewer.vector`
        (``point``, ``points``, ``line``, ``polyline`` with DXF bulges,
        ``circle``, ``arc``, ``ellipse``, ``spline``). The viewer keeps their
        definitions and re-tessellates them as the camera moves, so curves
        stay within about half a pixel of their true shape at any zoom.

        Styling follows DXF: each entity sits on a layer (default ``"0"``),
        and colour, linetype and line width fall back to the layer's settings
        from :meth:`set_layer`. ``layer``, ``color``, ``linetype``,
        ``line_width`` and ``linetype_scale`` given here apply to entities
        that don't set their own. ``line_width`` is in screen pixels.

        ``blocks`` maps a block name to a list of entities, drawn wherever a
        :func:`threejs_viewer.vector.insert` places it (DXF ``BLOCK`` and
        ``INSERT``). A block is tessellated once per detail level and its
        placements are transformed copies, so a pattern of thousands of
        identical holes costs about as much as one hole to refine.

        Entities sharing a layer, linetype and width draw as one batch, so
        thousands of entities in one call stay cheap. An invalid entity that
        reaches the viewer is skipped with a console warning; the rest draw.

        Args:
            id: Object id; replaces an existing object with the same id.
            entities: Entity dicts from :mod:`threejs_viewer.vector`.
            parent: Optional parent group id.
            position, rotation, scale: Object transform (Euler radians).
            matrix: Column-major 4x4 transform instead of position/rotation/scale.
            visible: Initial visibility.
            pickable: When False, clicks pass through the object.
        """
        ents = list(entities)
        for i, e in enumerate(ents):
            if not isinstance(e, dict) or not isinstance(e.get("type"), str):
                raise ValueError(f"entities[{i}] must be an entity dict with a 'type'")
        spec: dict = vector._style(
            {"entities": ents}, layer, color, linetype, line_width, linetype_scale
        )
        vector.check_blocks(ents, blocks or {})
        if blocks:
            spec["blocks"] = {name: list(b) for name, b in blocks.items()}
        if not pickable:
            spec["pickable"] = False
        transform: dict = {}
        if matrix is not None:
            m = np.asarray(matrix, dtype=float).reshape(-1)
            if m.shape != (16,) or not np.all(np.isfinite(m)):
                raise ValueError("matrix must be 16 finite numbers")
            transform["matrix"] = m.tolist()
        else:
            if position is not None:
                transform["position"] = vector._vec3("position", position)
            if rotation is not None:
                transform["rotation"] = vector._vec3("rotation", rotation)
            if scale is not None:
                transform["scale"] = vector._vec3("scale", scale)
        msg: dict = {
            "type": "add_object",
            "id": id,
            "object": {"vector": spec, "transform": transform or None},
        }
        if parent:
            msg["parent"] = parent
        if not visible:
            msg["visible"] = False
            msg["object"]["visible"] = False
        self._send(msg)

    def add_line(
        self,
        id: str,
        start: List[float],
        end: List[float],
        *,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add a straight vector line. See :meth:`add_vector_entities` for
        styling and for the ``parent``/``position``/``rotation``/``scale``/
        ``matrix``/``visible``/``pickable`` placement keywords."""
        entity = vector.line(
            start,
            end,
            layer=layer,
            color=color,
            linetype=linetype,
            line_width=line_width,
            linetype_scale=linetype_scale,
        )
        self.add_vector_entities(
            id,
            [entity],
            parent=parent,
            position=position,
            rotation=rotation,
            scale=scale,
            matrix=matrix,
            visible=visible,
            pickable=pickable,
        )

    def add_circle(
        self,
        id: str,
        center: List[float] = (0.0, 0.0, 0.0),
        radius: float = 1.0,
        *,
        normal: Optional[List[float]] = None,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add a circle that stays smooth at any zoom.

        The circle lies in the plane through ``center`` perpendicular to
        ``normal`` (default +Z). See :meth:`add_vector_entities` for styling
        and the placement keywords.
        """
        entity = vector.circle(
            center,
            radius,
            normal=normal,
            layer=layer,
            color=color,
            linetype=linetype,
            line_width=line_width,
            linetype_scale=linetype_scale,
        )
        self.add_vector_entities(
            id,
            [entity],
            parent=parent,
            position=position,
            rotation=rotation,
            scale=scale,
            matrix=matrix,
            visible=visible,
            pickable=pickable,
        )

    def add_arc(
        self,
        id: str,
        center: List[float],
        radius: float,
        start_angle: float,
        end_angle: float,
        *,
        normal: Optional[List[float]] = None,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add a circular arc, counter-clockwise about ``normal`` from
        ``start_angle`` to ``end_angle`` (radians, DXF ``ARC`` convention).
        See :meth:`add_vector_entities` for styling and placement."""
        entity = vector.arc(
            center,
            radius,
            start_angle,
            end_angle,
            normal=normal,
            layer=layer,
            color=color,
            linetype=linetype,
            line_width=line_width,
            linetype_scale=linetype_scale,
        )
        self.add_vector_entities(
            id,
            [entity],
            parent=parent,
            position=position,
            rotation=rotation,
            scale=scale,
            matrix=matrix,
            visible=visible,
            pickable=pickable,
        )

    def add_ellipse(
        self,
        id: str,
        center: List[float],
        major_axis: List[float],
        ratio: float,
        *,
        start_param: float = 0.0,
        end_param: float = 2 * math.pi,
        normal: Optional[List[float]] = None,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add an ellipse or elliptical arc (DXF ``ELLIPSE``); see
        :func:`threejs_viewer.vector.ellipse` for the parameters and
        :meth:`add_vector_entities` for styling and placement."""
        entity = vector.ellipse(
            center,
            major_axis,
            ratio,
            start_param=start_param,
            end_param=end_param,
            normal=normal,
            layer=layer,
            color=color,
            linetype=linetype,
            line_width=line_width,
            linetype_scale=linetype_scale,
        )
        self.add_vector_entities(
            id,
            [entity],
            parent=parent,
            position=position,
            rotation=rotation,
            scale=scale,
            matrix=matrix,
            visible=visible,
            pickable=pickable,
        )

    def add_spline(
        self,
        id: str,
        control_points,
        *,
        degree: int = 3,
        knots: Optional[List[float]] = None,
        weights: Optional[List[float]] = None,
        closed: bool = False,
        layer: Optional[str] = None,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        linetype_scale: Optional[float] = None,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
        visible: bool = True,
        pickable: bool = True,
    ) -> None:
        """Add a NURBS curve (DXF ``SPLINE``); see
        :func:`threejs_viewer.vector.spline` for the parameters and
        :meth:`add_vector_entities` for styling and placement."""
        entity = vector.spline(
            control_points,
            degree=degree,
            knots=knots,
            weights=weights,
            closed=closed,
            layer=layer,
            color=color,
            linetype=linetype,
            line_width=line_width,
            linetype_scale=linetype_scale,
        )
        self.add_vector_entities(
            id,
            [entity],
            parent=parent,
            position=position,
            rotation=rotation,
            scale=scale,
            matrix=matrix,
            visible=visible,
            pickable=pickable,
        )

    def set_layer(
        self,
        name: str,
        *,
        color: Optional[int] = None,
        linetype: Optional[str] = None,
        line_width: Optional[float] = None,
        visible: Optional[bool] = None,
        reset: Sequence[str] = (),
    ) -> None:
        """Create or update a vector-entity layer (DXF ``LAYER``).

        Entities that don't set their own colour, linetype or line width use
        the layer's. ``visible=False`` hides the layer in every vector
        object. Omitted arguments keep their current value; ``reset`` names
        the ones to return to their default (any of ``"color"``,
        ``"linetype"``, ``"line_width"``, ``"visible"``). Layers are viewer
        settings, not scene objects, and shared by every vector object,
        including those loaded from glTF files: :meth:`clear` leaves them and
        a reconnect replays them.
        """
        if not isinstance(name, str) or not name:
            raise ValueError("layer name must be a non-empty string")
        fields = {
            "color": "color",
            "linetype": "linetype",
            "line_width": "lineWidth",
            "visible": "visible",
        }
        given = {
            "color": color,
            "linetype": linetype,
            "line_width": line_width,
            "visible": visible,
        }
        for key in reset:
            if key not in fields:
                raise ValueError(f"reset: unknown layer attribute {key!r}")
            if given[key] is not None:
                raise ValueError(f"{key} is both set and reset")
        msg: dict = {"type": "set_vector_layer", "name": name}
        if color is not None:
            msg["color"] = vector._color(color)
        if linetype is not None:
            msg["linetype"] = str(linetype)
        if line_width is not None:
            if not vector._finite("line_width", line_width) > 0:
                raise ValueError("line_width must be positive")
            msg["lineWidth"] = float(line_width)
        if visible is not None:
            msg["visible"] = bool(visible)
        stored = self._vector_layers.setdefault(
            name, {"type": "set_vector_layer", "name": name}
        )
        stored.update(msg)
        for key in reset:
            # The viewer reads null as "back to the default"; the replay
            # simply no longer carries the attribute.
            stored.pop(fields[key], None)
            msg[fields[key]] = None
        if self._ws is not None:
            self._send(msg)

    def set_linetype(self, name: str, pattern: List[float]) -> None:
        """Define (or redefine) a linetype (DXF ``LTYPE``).

        ``pattern`` lists up to 12 lengths in scene units: positive draws a
        dash, negative leaves a gap and ``0`` draws a dot. The pattern
        restarts at the start of each entity and scales with the entity's
        ``linetype_scale``. Names are case-insensitive. Built in, with
        acadiso.lin lengths in metres: ``CONTINUOUS``, ``DASHED``, ``HIDDEN``,
        ``CENTER``, ``PHANTOM``, ``DOT``, ``DASHDOT``, ``BORDER``, ``DIVIDE``.
        Replayed on reconnect.
        """
        if not isinstance(name, str) or not name:
            raise ValueError("linetype name must be a non-empty string")
        values = [float(x) for x in np.asarray(pattern, dtype=float).reshape(-1)]
        if not all(math.isfinite(x) for x in values):
            raise ValueError("pattern must be finite")
        if len(values) > 12:
            raise ValueError("pattern supports at most 12 elements")
        msg = {"type": "set_vector_linetype", "name": name.upper(), "pattern": values}
        self._vector_linetypes[name.upper()] = msg
        if self._ws is not None:
            self._send(msg)

    def add_mesh(
        self,
        id: str,
        positions: np.ndarray,
        indices: np.ndarray,
        normals: np.ndarray = None,
        colors: np.ndarray = None,
        color: int = 0x7AB8CC,
        opacity: float = 1.0,
        metalness: float = 0.1,
        roughness: float = 0.8,
        transparent: bool = False,
        render_order: Optional[int] = None,
        parent: Optional[str] = None,
        position: Optional[list] = None,
        rotation: Optional[list] = None,
        scale: Optional[list] = None,
        matrix: Optional[list] = None,
        visible: bool = True,
        pickable: bool = True,
        depth_write: Optional[bool] = None,
        polygon_offset: Optional[float] = None,
        polygon_offset_units: float = 1.0,
        grazing_opacity: Optional[float] = None,
        grazing_power: float = 2.0,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """
        Add a pre-built triangle mesh to the scene.

        Args:
            id: Unique identifier
            positions: (N, 3) float32 vertex positions
            indices: (M,) uint32 flat index array (3 per triangle)
            normals: optional (N, 3) float32 vertex normals
            colors: optional (N, 3 / 4) float32 per-vertex RGB/RGBA colors (0-1)
            color: Material color (hex), ignored when colors is provided
            opacity: Material opacity (0.0 = invisible, 1.0 = fully opaque)
            metalness: PBR metalness (0-1)
            roughness: PBR roughness (0-1)
            parent: Optional parent group id
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            matrix: Column-major 4x4 transform matrix (overrides position/rotation/scale)
            visible: Initial visibility
            pickable: When False, click-to-pivot, object clicks and
                double-click framing pass through this mesh (a translucent
                volume such as a workzone fill), so they land on what sits
                behind it (issues #215, #287).
            depth_write: Overrides the default (depth only when opaque) and
                survives ``set_opacity``/``set_color``.
            polygon_offset: With ``polygon_offset_units``, separates coplanar
                overlays in depth (issue #227).
            grazing_opacity: Opacity (0-1) the surface reaches where it is
                seen edge-on. Per fragment the alpha becomes
                ``mix(alpha, grazing_opacity, (1 - |n.v|) ** grazing_power)``,
                with ``n`` the surface normal and ``v`` the view direction, so
                a translucent solid stays faint head-on and thickens toward
                its silhouette. Only visible while the mesh is translucent;
                ``transparent`` and the depth-write rule are unchanged, and
                it survives ``set_opacity``. ``None`` (default) keeps constant
                alpha.
            grazing_power: Falloff exponent (> 0) of ``grazing_opacity``;
                higher keeps the head-on alpha over more of the surface.
            clip_cap: Override :meth:`set_clipping_caps` for this mesh
                (``False`` keeps its cut open).

        Per-vertex alpha: pass ``colors`` as (N, 4); the header then carries
        ``vertexColorComponents: 4`` with RGBA interleaved per vertex.
        """
        positions = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1)
        indices = np.ascontiguousarray(indices, dtype=np.uint32).reshape(-1)
        num_vertices = len(positions) // 3

        has_normals = normals is not None
        has_vertex_colors = colors is not None
        vertex_color_components = 3
        parts = [positions.tobytes()]
        if has_normals:
            normals = np.ascontiguousarray(normals, dtype=np.float32).reshape(-1)
            parts.append(normals.tobytes())
        if has_vertex_colors:
            colors_arr = np.ascontiguousarray(colors, dtype=np.float32)
            if colors_arr.ndim == 2:
                if colors_arr.shape[0] != num_vertices:
                    raise ValueError(
                        f"colors must have {num_vertices} rows matching vertex count, got {colors_arr.shape[0]}"
                    )
                if colors_arr.shape[1] == 4:
                    vertex_color_components = 4
                elif colors_arr.shape[1] == 3:
                    vertex_color_components = 3
                else:
                    raise ValueError(
                        f"colors must have shape (N, 3) or (N, 4), got {colors_arr.shape}"
                    )
            elif colors_arr.ndim == 1:
                if colors_arr.size == num_vertices * 4:
                    vertex_color_components = 4
                elif colors_arr.size == num_vertices * 3:
                    vertex_color_components = 3
                else:
                    raise ValueError(
                        f"colors array size ({colors_arr.size}) does not match "
                        f"num_vertices ({num_vertices}) for 3 or 4 components"
                    )
            else:
                raise ValueError(
                    f"colors must have shape (N, 3) or (N, 4), got shape {colors_arr.shape}"
                )
            colors_flat = colors_arr.reshape(-1)
            parts.append(colors_flat.tobytes())
        parts.append(indices.tobytes())

        header = {
            "type": "add_mesh_binary",
            "id": id,
            "numVertices": num_vertices,
            "numIndices": len(indices),
            "hasNormals": has_normals,
            "hasVertexColors": has_vertex_colors,
            "vertexColorComponents": vertex_color_components,
            "color": color,
            "opacity": opacity,
            "metalness": metalness,
            "roughness": roughness,
        }
        if transparent:
            header["transparent"] = True
        if render_order is not None:
            header["renderOrder"] = int(render_order)
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        if not pickable:
            header["pickable"] = False
        if clip_cap is not None:
            header["clipCap"] = bool(clip_cap)
        _apply_material_flags(
            header, False, None, depth_write, polygon_offset, polygon_offset_units
        )
        if grazing_opacity is not None:
            grazing_opacity = float(grazing_opacity)
            grazing_power = float(grazing_power)
            if not (0.0 <= grazing_opacity <= 1.0):
                raise ValueError(
                    f"grazing_opacity must be in [0, 1], got {grazing_opacity}"
                )
            if not math.isfinite(grazing_power) or grazing_power <= 0:
                raise ValueError(
                    f"grazing_power must be finite and > 0, got {grazing_power}"
                )
            header["grazingOpacity"] = grazing_opacity
            header["grazingPower"] = grazing_power
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform
        self._send_binary(header, b"".join(parts))

    def add_usda(
        self,
        source,
        id: Optional[str] = None,
        *,
        color: int = 0x7C9CC4,
        opacity: float = 1.0,
        metalness: float = 0.1,
        roughness: float = 0.55,
        edges: bool = True,
        edge_color: int = 0x10151D,
        edge_width: float = 1.5,
        surface_angle: float = 10.0,
        curve_angle: float = 10.0,
        chord_height: float = 0.0,
        y_up: bool = False,
        parent: Optional[str] = None,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        visible: bool = True,
    ) -> str:
        """
        Add USD BRep geometry to the scene: shaded faces plus BRep edges.

        Needs the optional ``usd_brep`` package, which tessellates the exact
        geometry. Calling it again with the same ``id`` replaces the geometry
        in place, which is how a watched file is reloaded.

        Args:
            source: A ``.usda``/``.usdc``/``.usd`` file path (every BrepArray
                prim, or its Mesh prims when the file holds no BReps), a
                ``usd_brep.Brep``, a ``usd_brep.PolyBrep``, or a list of those.
            id: Group id the bodies are added under. Defaults to the file
                stem for a path, otherwise ``"usd"``.
            color: Face color (hex)
            opacity: Face opacity (0.0 = invisible, 1.0 = fully opaque)
            metalness: PBR metalness (0-1)
            roughness: PBR roughness (0-1)
            edges: Draw the BRep edges over the faces
            edge_color: Edge color (hex)
            edge_width: Edge width in pixels
            surface_angle: Surface angular tolerance in degrees; smaller is finer
            curve_angle: Curve angular tolerance in degrees; smaller is finer
            chord_height: Max distance between mesh and true surface in
                modeling units; ``0`` disables the criterion
            y_up: Convert Y-up geometry to the viewer's Z-up
            parent: Optional parent group id
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            visible: Initial visibility

        Returns:
            The group id. Bodies live under it as ``{id}/body{i}`` and
            ``{id}/body{i}/edges``.

        ``parent``, the transform and ``visible`` apply when the group is
        first added; a reload keeps the existing group.
        """
        from .usd import is_usd_path, load_bodies

        if id is None:
            id = Path(source).stem if is_usd_path(source) else "usd"
        bodies = load_bodies(
            source,
            surface_angle=surface_angle,
            curve_angle=curve_angle,
            chord_height=chord_height,
        )

        def to_viewer(points):
            if not y_up:
                return points
            return np.stack([points[:, 0], -points[:, 2], points[:, 1]], axis=1)

        previous = self._usd_children.get(id)
        if previous is None:
            self.add_group(
                id,
                parent=parent,
                position=position,
                rotation=rotation,
                scale=scale,
                visible=visible,
            )
        children: List[str] = []
        for i, body in enumerate(bodies):
            mesh_id = f"{id}/body{i}"
            self.add_mesh(
                mesh_id,
                to_viewer(body.positions),
                body.indices,
                normals=to_viewer(body.normals),
                color=color,
                opacity=opacity,
                metalness=metalness,
                roughness=roughness,
                parent=id,
                # Push the faces back so the edges on them don't z-fight.
                polygon_offset=1.0 if edges else None,
            )
            children.append(mesh_id)
            if edges and len(body.edges):
                edge_id = f"{mesh_id}/edges"
                self.add_polyline(
                    edge_id,
                    to_viewer(body.edges),
                    color=edge_color,
                    line_width=edge_width,
                    parent=id,
                    segments=True,
                )
                children.append(edge_id)
        for stale in set(previous or ()) - set(children):
            self.delete(stale)
        self._usd_children[id] = children
        return id

    def add_points(
        self,
        id: str,
        positions: np.ndarray,
        colors: np.ndarray = None,
        colormap: str = "viridis",
        cmin: float = None,
        cmax: float = None,
        color: int = 0xFFFFFF,
        size: float = 2.0,
        size_attenuation: bool = True,
        birth_times: Optional[np.ndarray] = None,
        removal_times: Optional[np.ndarray] = None,
        lod: Optional[Union[bool, dict]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        matrix: Optional[List[float]] = None,
    ) -> None:
        """
        Add a GPU point cloud (``THREE.Points``) using binary transfer.

        The whole cloud renders in a single draw call, so this comfortably
        handles multi-million-point clouds (voxel fields, metrology/deviation
        clouds, LiDAR scans) where one box/sphere per point would be far too
        heavy and ``add_polyline`` would connect points that should stay
        unconnected.

        Args:
            id: Unique identifier for the point cloud.
            positions: numpy array of shape (N, 3).
            colors: Per-point colors. Either a scalar array of shape (N,)
                (mapped through ``colormap``/``cmin``/``cmax`` — e.g. a signed
                deviation field as a heatmap) or an (N, 3) RGB float array in
                0..1. When ``None``, every point uses ``color``.
            colormap: Colormap name for scalar ``colors`` (viridis/plasma/turbo).
            cmin: Min value for colormap scaling (auto from ``colors`` if None).
            cmax: Max value for colormap scaling (auto from ``colors`` if None).
            color: Flat point color (hex) — used when ``colors`` is None.
            size: Base point size. With ``size_attenuation`` ON (default)
                points shrink with camera distance like world geometry
                (``∝ 1/depth``) and ``size`` acts as an *approximate*
                world-space extent — the exact pixel footprint also scales
                with viewport height, so treat it as a relative knob; roughly
                the point spacing is a good starting value. With attenuation
                OFF it is a constant size in **screen pixels**.
            size_attenuation: When ``True`` (default), points shrink with
                distance (perspective, viewport-aware). When ``False``, every
                point is drawn at a constant pixel size (``size`` in px)
                regardless of depth.
            birth_times: Optional (N,) per-point times: a point becomes
                visible once the cloud's scrub time ``t`` reaches its birth
                time (``birth_time <= t``). NaN/-inf = always existed.
            removal_times: Optional (N,) per-point times: a point disappears
                once ``t`` reaches its removal time (``t < removal_time``
                keeps it visible). NaN/+inf = never removed.
            lod: Opt-in octree LOD for clouds too large for one draw call
                (see ``plans/points-octree-lod.md``). ``True`` enables with
                defaults; a dict tunes ``node_capacity`` (points per octree
                node sample, default 15000), ``point_budget`` (max points
                drawn per frame, default 1.5M), ``refine_pixels`` (projected
                node size in px below which children are not refined,
                default 12), ``max_depth`` and ``seed``. The cloud is
                reordered into an additive sampled octree Python-side and
                the browser streams nodes on demand as the camera moves —
                the Python process must stay alive to serve refinement.
                LOD clouds ignore ``set_draw_range`` (buffer order is
                per-node Morton, so a prefix is spatially meaningless);
                use the time window instead. Node samples are
                time-stratified over ``birth_times`` (falling back to
                ``removal_times``) so time filtering thins every LOD level
                uniformly.

                **Grid fast-path.** When the points are voxel centres on a
                regular lattice (mill-sim's carve view), pass
                ``grid={"spacing": pitch}`` (``pitch`` scalar or 3-vector;
                optional ``"origin"``) to build the octree with integer Morton
                arithmetic instead of the general float builder — ~2-3× faster
                and flat as N grows, so 30M–70M+ clouds build in seconds rather
                than a minute+. The result is structurally identical (same
                sampled octree and shuffled-Morton vertex order; wire format
                unchanged), but node samples are plain strided *spatial*
                subsamples rather than time-stratified — carve removal times
                are spatially correlated so a spatial sample stays honest
                under the scrub, and skipping the time sort keeps the build
                bit-reproducible for external producers. Only declare it for genuinely
                lattice-aligned clouds; for arbitrary clouds omit it (the float
                builder makes no grid assumption). An external producer (e.g.
                mill-sim's Rust kernel) can additionally supply
                ``"codes"``/``"order"``/``"n_bits"`` — precomputed global
                Morton codes and their ascending sort permutation per
                ``docs/points-lod-grid-api.md`` — and the builder skips its
                quantise and sort stages (~55-60% of the build).
            parent: Optional parent group id.
            position: [x, y, z] position
            rotation: [x, y, z] Euler rotation in radians
            scale: [x, y, z] scale
            matrix: Column-major 4x4 transform matrix (overrides position/rotation/scale)

        Reveal a cloud progressively (e.g. a cheap material-removal animation)
        with :meth:`set_draw_range` or the ``draw_ranges`` animation channel —
        the fraction maps onto the leading ``frac * N`` points of the buffer.

        For out-of-order appearance/removal (issue #79: material removal is
        not a buffer prefix), pass ``birth_times``/``removal_times`` and
        drive the scrub time with :meth:`set_points_time` or an animation's
        ``point_times`` channel (``Animation.set_point_time_data``) — the
        filter runs per point in the vertex shader, independent of buffer
        order. The scrub time starts at ``0.0`` when the cloud is created.
        """
        # reshape(-1, 3) enforces (N, 3) or a 1D multiple of 3 — a stray length
        # would otherwise be silently truncated by // 3.
        positions3 = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1, 3)
        n_points = positions3.shape[0]

        colors_rgb_u8 = None
        if colors is not None:
            colors = np.asarray(colors)
            if colors.ndim == 0 or colors.shape[0] != n_points:
                raise ValueError(
                    f"colors must have length {n_points} (one per point), "
                    f"got shape {colors.shape}"
                )
            if colors.ndim == 1:
                if cmin is None:
                    cmin = float(colors.min())
                if cmax is None:
                    cmax = float(colors.max())
                colors_rgb = self._apply_colormap(colors, colormap, cmin, cmax)
            elif colors.ndim == 2 and colors.shape[1] == 3:
                colors_rgb = colors
            else:
                raise ValueError(
                    f"colors must be (N,) scalar or (N, 3) RGB float, got shape {colors.shape}"
                )
            colors_rgb_u8 = (np.clip(colors_rgb, 0, 1) * 255).astype(np.uint8)

        birth_arr = None
        if birth_times is not None:
            birth_arr = _sanitize_point_times(
                birth_times, "birth_times", n_points, nan_to=-_TIME_UNBOUNDED
            )
        removal_arr = None
        if removal_times is not None:
            removal_arr = _sanitize_point_times(
                removal_times, "removal_times", n_points, nan_to=_TIME_UNBOUNDED
            )

        # Explicit None/False check: `lod={}` is a legitimate "all defaults"
        # opt-in and must not fall through to the flat path via truthiness.
        if lod is not None and lod is not False:
            self._points_flat.pop(id, None)
            self._add_points_lod(
                id,
                positions3,
                colors_rgb_u8,
                birth_arr,
                removal_arr,
                color=color,
                size=size,
                size_attenuation=size_attenuation,
                parent=parent,
                lod=lod,
                visible=visible,
                transform=_transform_header(position, rotation, scale, matrix),
            )
            return

        color_bytes = colors_rgb_u8.tobytes() if colors_rgb_u8 is not None else b""
        time_bytes = b""
        if birth_arr is not None:
            time_bytes += birth_arr.tobytes()
        if removal_arr is not None:
            time_bytes += removal_arr.tobytes()

        raw_bytes = positions3.reshape(-1).tobytes() + color_bytes + time_bytes

        header = {
            "type": "add_points_binary",
            "id": id,
            "color": color,
            "size": float(size),
            "sizeAttenuation": bool(size_attenuation),
            "hasVertexColors": colors_rgb_u8 is not None,
            "numPoints": n_points,
        }
        if birth_arr is not None:
            header["hasBirthTimes"] = True
        if removal_arr is not None:
            header["hasRemovalTimes"] = True
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform
        self._send_binary(header, raw_bytes)
        # Remember what append_points needs to keep a later chunk consistent
        # with this one (colour mode, and the colormap range frozen here).
        self._points_flat[id] = {
            "has_colors": colors_rgb_u8 is not None,
            "colormap": colormap,
            "cmin": cmin,
            "cmax": cmax,
            "has_times": birth_arr is not None or removal_arr is not None,
        }

    def append_points(
        self,
        id: str,
        positions: np.ndarray,
        colors: np.ndarray = None,
    ) -> None:
        """
        Append points to a flat cloud created by :meth:`add_points`.

        Both this call and the browser-side update cost **O(len(positions))**,
        not O(total): only the new points travel over the binary channel, and
        the viewer writes them into spare capacity at the tail of the existing
        GPU buffers (`addUpdateRange` → a `bufferSubData` of the new points
        alone), doubling capacity when it runs out. That makes this the way to
        drive a *live* cloud — a tracker streaming at 1 kHz flushed a few times
        a second, growing to millions of points over an hours-long run — where
        re-sending the whole cloud with :meth:`add_points` is quadratic in the
        total and stalls the browser well before a million points.

        Args:
            id: Id of a cloud previously created by :meth:`add_points`
                (without ``lod=``).
            positions: numpy array of shape (M, 3) — the new points, appended
                after everything already in the cloud (so ``set_draw_range``
                keeps revealing the buffer prefix in send order).
            colors: Per-point colors for the new points: a scalar (M,) array
                (mapped through the cloud's colormap, see below) or an (M, 3)
                RGB float array. What is enforced is only whether the cloud
                has per-point colours at all — required when it does, rejected
                when it does not (one colour mode for the whole buffer).
                Within that, the two forms are interchangeable per append: a
                cloud seeded with scalars accepts an (M, 3) chunk and vice
                versa, since both end up as the same RGB bytes on the wire.

        **Colour range is fixed at add time.** Scalar ``colors`` map through
        the ``colormap``/``cmin``/``cmax`` that :meth:`add_points` was called
        with — including the auto-derived min/max of that first chunk. A later
        chunk that runs past that range clamps at the ramp ends; it never
        rescales, because re-scaling would mean re-colouring (and therefore
        re-uploading) every point already in the cloud, which is exactly the
        O(total) cost this method exists to avoid. Pass explicit ``cmin``/
        ``cmax`` to :meth:`add_points` when the full range is known up front.

        Raises:
            ValueError: If ``id`` is not a flat point cloud created by
                :meth:`add_points` in this session (an append has nothing to
                append to, and a silent no-op would lose stream data), if the
                colour mode does not match the cloud, or if the cloud was
                created with ``birth_times``/``removal_times`` (appending to a
                time-windowed cloud is not supported).

        Note:
            Like every other object message this is fire-and-forget state in
            the browser: the client does not retain the cloud, so a **browser
            reload/reconnect mid-stream does not replay it** — the cloud is
            gone from the viewer, and subsequent appends land on nothing (the
            viewer warns per append). Re-seed with :meth:`add_points` after a
            reconnect if that matters.
        """
        state = self._points_flat.get(id)
        if state is None:
            if id in self._points_lod:
                raise ValueError(
                    f"append_points: '{id}' is an octree-LOD point cloud — "
                    f"appending is only supported for flat clouds "
                    f"(add_points without lod=)"
                )
            raise ValueError(
                f"append_points: no point cloud '{id}' — create it with "
                f"add_points() first (known clouds: "
                f"{sorted(self._points_flat) or 'none'})"
            )
        if state["has_times"]:
            raise ValueError(
                f"append_points: '{id}' was created with birth_times/"
                f"removal_times — appending to a time-windowed cloud is not "
                f"supported"
            )

        positions3 = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1, 3)
        n_new = positions3.shape[0]

        if colors is None and state["has_colors"]:
            raise ValueError(
                f"append_points: '{id}' has per-point colors — pass colors "
                f"for the appended points too"
            )
        if colors is not None and not state["has_colors"]:
            raise ValueError(
                f"append_points: '{id}' was created without per-point colors "
                f"(flat color) — appended points cannot introduce them"
            )

        colors_rgb_u8 = None
        if colors is not None:
            colors = np.asarray(colors)
            if colors.ndim == 0 or colors.shape[0] != n_new:
                raise ValueError(
                    f"colors must have length {n_new} (one per appended point), "
                    f"got shape {colors.shape}"
                )
            if colors.ndim == 1:
                colors_rgb = self._apply_colormap(
                    colors, state["colormap"], state["cmin"], state["cmax"]
                )
            elif colors.ndim == 2 and colors.shape[1] == 3:
                colors_rgb = colors
            else:
                raise ValueError(
                    f"colors must be (M,) scalar or (M, 3) RGB float, got shape {colors.shape}"
                )
            colors_rgb_u8 = (np.clip(colors_rgb, 0, 1) * 255).astype(np.uint8)

        if n_new == 0:
            return

        raw_bytes = positions3.reshape(-1).tobytes()
        if colors_rgb_u8 is not None:
            raw_bytes += colors_rgb_u8.tobytes()

        header = {
            "type": "append_points_binary",
            "id": id,
            "numPoints": n_new,
            "hasVertexColors": colors_rgb_u8 is not None,
        }
        blob_key = self._send_binary(header, raw_bytes)
        if blob_key:
            self._retain_append_blob(id, blob_key)

    def _retain_append_blob(self, id: str, blob_key: str) -> None:
        """Keep the last :data:`_APPEND_BLOB_HISTORY` append blobs alive and
        drop older ones — a stream would otherwise accumulate every chunk it
        ever sent in this process' memory. Well past the window the browser
        needs to fetch one; if a fetch ever did arrive that late, the viewer's
        HTTP-status guard logs a clean 404 and skips."""
        self._append_blob_keys.append((id, blob_key))
        while len(self._append_blob_keys) > _APPEND_BLOB_HISTORY:
            self._blob_store.pop(self._append_blob_keys.pop(0)[1], None)

    def _drop_append_blobs(self, id: Optional[str] = None) -> None:
        """Evict retained append blobs for one cloud, or all of them when
        ``id`` is None. The global :data:`_APPEND_BLOB_HISTORY` cap bounds a
        *running* stream, but a cloud that is deleted (or a scene that is
        cleared) will never be appended to again under that id, so its
        remaining chunks would sit in ``_blob_store`` for the life of the
        process — several MB for a stream that stopped under the cap."""
        kept = []
        for entry in self._append_blob_keys:
            if id is None or entry[0] == id:
                self._blob_store.pop(entry[1], None)
            else:
                kept.append(entry)
        self._append_blob_keys = kept

    def _add_points_lod(
        self,
        id: str,
        positions3: np.ndarray,
        colors_u8: Optional[np.ndarray],
        birth: Optional[np.ndarray],
        removal: Optional[np.ndarray],
        *,
        color: int,
        size: float,
        size_attenuation: bool,
        parent: Optional[str],
        lod: Union[bool, dict],
        visible: bool = True,
        transform: Optional[dict] = None,
    ) -> None:
        """Build the sampled octree, register lazy node providers on the
        blob store, and send the add_points_lod header (see
        plans/points-octree-lod.md D5–D8)."""
        opts = {} if lod is True else dict(lod)
        unknown = set(opts) - _POINTS_LOD_ALLOWED_KEYS
        if unknown:
            raise ValueError(
                f"Unknown lod option(s) {sorted(unknown)}; "
                f"allowed: {sorted(_POINTS_LOD_ALLOWED_KEYS)}"
            )
        node_capacity = int(opts.get("node_capacity", DEFAULT_NODE_CAPACITY))
        point_budget = int(opts.get("point_budget", DEFAULT_POINT_BUDGET))
        refine_pixels = float(opts.get("refine_pixels", DEFAULT_REFINE_PIXELS))
        max_depth = int(opts.get("max_depth", DEFAULT_MAX_DEPTH))
        seed = int(opts.get("seed", 0))
        size_boost_max = float(opts.get("size_boost_max", 2.0))
        if size_boost_max < 1.0:
            raise ValueError(
                f"size_boost_max must be >= 1.0 (1.0 = no coarse-node fattening), "
                f"got {size_boost_max}"
            )
        if node_capacity < 1:
            raise ValueError(f"node_capacity must be >= 1 (got {node_capacity})")
        if point_budget < node_capacity:
            raise ValueError(
                f"point_budget ({point_budget}) must be >= node_capacity "
                f"({node_capacity}) or nothing can ever be drawn"
            )

        # Stratify node samples over birth times (or removal as fallback) so
        # the time filter thins each LOD level uniformly.
        strat = birth if birth is not None else removal
        grid = opts.get("grid")
        if grid is not None:
            # Grid fast-path: caller promises voxel-centres on a regular
            # lattice, so the octree is built with integer Morton arithmetic
            # (~2-3x faster, flat in N). See points_lod.build_points_octree_grid.
            gopts = {} if grid is True else dict(grid)
            gunknown = set(gopts) - _POINTS_LOD_GRID_ALLOWED_KEYS
            if gunknown:
                raise ValueError(
                    f"Unknown lod['grid'] key(s) {sorted(gunknown)}; "
                    f"allowed: {sorted(_POINTS_LOD_GRID_ALLOWED_KEYS)}"
                )
            if "spacing" not in gopts:
                raise ValueError("lod['grid'] requires a 'spacing' (lattice pitch)")
            octree = build_points_octree_grid(
                positions3,
                spacing=gopts["spacing"],
                strat_times=strat,
                origin=gopts.get("origin"),
                node_capacity=node_capacity,
                max_depth=max_depth,
                seed=seed,
                codes=gopts.get("codes"),
                order=gopts.get("order"),
                n_bits=gopts.get("n_bits"),
            )
        else:
            octree = build_points_octree(
                positions3,
                strat_times=strat,
                node_capacity=node_capacity,
                max_depth=max_depth,
                seed=seed,
            )
        order = octree.order
        pos_r = positions3[order]
        colors_r = colors_u8[order] if colors_u8 is not None else None
        birth_r = birth[order] if birth is not None else None
        removal_r = removal[order] if removal is not None else None

        self._release_points_lod(id)
        key_base = f"/points_lod_{uuid.uuid4().hex}"
        self._blob_store[f"{key_base}/hierarchy"] = octree.pack_hierarchy(
            birth_r, removal_r
        )

        def node_payload(i: int) -> bytes:
            lo = int(octree.offsets[i])
            hi = lo + int(octree.counts[i])
            return pack_node_payload(
                pos_r[lo:hi],
                colors_r[lo:hi] if colors_r is not None else None,
                birth_r[lo:hi] if birth_r is not None else None,
                removal_r[lo:hi] if removal_r is not None else None,
                octree.centers[i],
                float(octree.half_sizes[i]),
            )

        for i in range(octree.n_nodes):
            self._blob_store[f"{key_base}/{i}"] = functools.partial(node_payload, i)
        self._points_lod[id] = key_base

        base_url = f"http://{_url_host(self.host)}:{self._http_port}{key_base}"
        header = {
            "type": "add_points_lod",
            "id": id,
            "numPoints": int(len(pos_r)),
            "nodeCount": int(octree.n_nodes),
            "maxLevel": int(octree.max_level),
            "color": color,
            "size": float(size),
            "sizeAttenuation": bool(size_attenuation),
            "hasVertexColors": colors_r is not None,
            "pointBudget": point_budget,
            "refinePixels": refine_pixels,
            "sizeBoostMax": size_boost_max,
            "hierarchy_url": f"{base_url}/hierarchy",
            "node_url_base": f"{base_url}/",
        }
        if birth_r is not None:
            header["hasBirthTimes"] = True
        if removal_r is not None:
            header["hasRemovalTimes"] = True
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        if transform:
            header["transform"] = transform
        self._send(header)

    def _release_points_lod(self, id: str) -> None:
        """Drop the blob-store entries (hierarchy + node providers) held for
        a LOD cloud, freeing the reordered arrays they close over."""
        key_base = self._points_lod.pop(id, None)
        if not key_base:
            return
        for k in [k for k in self._blob_store if k.startswith(key_base)]:
            del self._blob_store[k]

    def add_parametric_tube(
        self,
        id: str,
        spine: np.ndarray,
        widths: np.ndarray,
        heights: np.ndarray,
        orientations: Optional[np.ndarray] = None,
        up_vector: Optional[list] = None,
        colors: Optional[np.ndarray] = None,
        color: Optional[int] = None,
        opacity: float = 1.0,
        metalness: float = 0.1,
        roughness: float = 0.8,
        anchor: str = "center",
        parent: Optional[str] = None,
        position: Optional[list] = None,
        rotation: Optional[list] = None,
        scale: Optional[list] = None,
        matrix: Optional[list] = None,
        lod: Optional[Union[bool, dict]] = None,
        strand_collapse: Union[bool, dict] = False,
        pickable: bool = True,
        bias_index_offset: int = 0,
        bias_index_total: Optional[int] = None,
        break_before: Optional[np.ndarray] = None,
        visible: bool = True,
        texture: Optional[Union[str, Path, bytes]] = None,
        texture_length: float = 25.0,
        normal_map: Optional[Union[str, Path, bytes]] = None,
        roughness_map: Optional[Union[str, Path, bytes]] = None,
        joins: Optional[str] = None,
        join_tolerance: float = 0.015,
        join_budget: Optional[float] = 1.0,
        clip_cap: Optional[bool] = None,
        render_order: Optional[float] = None,
        depth_offset: Optional[float] = None,
        bead_ends: str = "volume",
        exact_colors: bool = False,
    ) -> None:
        """Add a variable-cross-section extruded tube built from per-spine-point
        parameters.

        Geometry is built on the client from a packed bundle of parameter
        arrays (spine + widths + heights + optional orientations + optional
        colors) so the wire transfer stays O(N) instead of O(N * nCs). The
        cross-section is a chamfered hexagon (6 vertices).

        Args:
            id: Unique identifier.
            spine: (N, 3) float32 polyline, N >= 2.
            widths: (N,) float32 bead widths (same units as spine).
            heights: (N,) float32 bead heights.
            orientations: Optional (N, 4) float32 quaternions (x, y, z, w).
                Per-spine-point frame override for non-planar toolpaths.
            up_vector: [x, y, z] constant up direction for frame derivation.
                Defaults to [0, 0, 1] (Z-up). Ignored when orientations
                are provided. The height axis always points as close to
                this direction as possible.
            colors: Optional (N,) uint32 packed 0x00RRGGBB per spine point.
                Each ring is painted a single color. Use
                ``update_parametric_tube_colors`` for cheap color-mode swaps.
            color: Fallback color when ``colors`` is not provided. Defaults
                to ``0x7AB8CC``, or to white for a textured tube (the color
                multiplies the texture). With ``colors`` it is ignored, unless
                ``exact_colors`` is set: then it multiplies the ring colours
                as ``set_color`` does, and defaults to white.
            opacity, metalness, roughness: Standard material properties.
            anchor: Cross-section anchor point. ``"center"`` (default) centers
                the bead on the spine. ``"top"`` places the spine at the top
                surface so the bead extends downward.
            parent: Optional parent group id.
            position/rotation/scale/matrix: Optional local transform.
            lod: Per-tube LOD (level-of-detail) configuration.

                - ``None`` (default): LOD engages when ``len(spine) >= 25000``
                  with ``epsilon = camera_distance / 2500``.
                - ``False``: disable LOD entirely for this tube regardless
                  of spine length (use for inspection beads where every
                  original point matters).
                - ``dict`` with optional keys ``epsilon_divisor`` (positive
                  number; higher → more points kept, finer detail) and
                  ``threshold`` (non-negative integer; spine length at which
                  LOD activates). Pass ``threshold=0`` to force LOD on for
                  short spines.

                Example::

                    v.add_parametric_tube("bead", spine, w, h, lod=False)
                    v.add_parametric_tube(
                        "hires", spine, w, h,
                        lod={"epsilon_divisor": 10000},
                    )
            strand_collapse: When True, the viewer detects fold targets
                on every per-cross-section-vertex strand polyline (cells
                of the 3D seg-seg shortest-line-distance grid that are
                local minima below 4% of ``max(width, height)``) and
                snaps the rings inside each fold range to the closest-
                pair midpoint. Folds that arise where ``κ·W/2 > 1`` on
                tight inside corners turn into clean creases instead of
                self-intersecting triangle fans, with the top-view bead
                footprint preserved (only inside-of-bend strands fold,
                so the outside-bend silhouette never moves). The pass
                runs on the LOD worker after the mesh is created — the
                main thread never blocks — and is re-applied on every
                reduced-spine rebuild for LOD-enabled tubes, so creases
                stay crisp at every camera distance.

                Accepts a dict for tuned parameters:

                    add_parametric_tube(
                        "bead", spine, w, h,
                        strand_collapse={"max_snap_factor": 1.0},
                    )

                ``max_snap_factor`` (default ``0.5``) bounds how far a
                ring may be displaced from its mitered baseline by the
                snap pass, measured in units of ``max(width, height)``.
                The full-bead-width reach (``1.0``) over-snaps a *tight*
                fold — inside-bend rings pile onto an apex beyond the
                surface and render as a spiky fin at the cusp plus a
                z-fighting sawtooth. Dropping too far (``0.25``) under-
                shoots real wide-bead corners, leaving the strands short
                of the apex as a protruding wedge. ``0.5`` reaches the
                apex on real corners identically to ``1.0`` while staying
                gentle enough to avoid the tight-fold fin. The far-field
                outliers on real toolpaths (neighbouring passes whose
                offset strands come within tolerance in 3D) are handled
                by ``large_seg_factor`` (below), the primary such guard.

                ``large_seg_factor`` (default ``1.0``) exempts rings on
                open straights from the snap pass entirely: a ring whose
                shorter adjacent spine segment is at least this many
                bead-widths long is treated as outside any wipe-loop fold
                and is never moved, no matter what the fold detector
                claims. This confines collapse to genuinely dense regions
                (consecutive short segments — the actual wipe-loop class)
                and removes false snaps triggered by degenerate tangents
                at nearby micro-segments or breaks. Pass ``0`` to disable
                the exemption (legacy behaviour).
                The current bead can be toggled in the live viewer
                with the ``S`` key, or via
                ``set_strand_collapse_enabled``.
            joins: ``"miter"`` (the default) renders the plain mitered
                strip (bevel past 120 degrees). ``"round"`` turns the bead
                section about every corner in a fan of rings, which is the
                shape a nozzle leaves when it turns on the spot, and ends
                the strip where the two legs meet on the inside of the
                turn. A sharp corner, an S-jog or a hairpin renders as one
                closed surface without folds, fins or overlapping faces.
                The viewer keeps the shared mitered ring through gentle
                turns and only adds a fan where the miter would deviate
                from the round corner by more than ``join_tolerance``, so
                a smooth path costs nothing extra.
                The joints follow LOD: the tolerance is raised to the LOD
                epsilon, so corners too small to see cost no triangles.
                ``strand_collapse`` works on the mitered strip only and is
                rejected with ``joins="round"``.
            join_tolerance: Maximum deviation of a miter from the round
                join before the corner gets a fan, as a fraction of the
                bead half-extent, in (0, 1). It also sets the fan's step
                (chord error of the rounded corner). Smaller values round
                more corners at more triangles each.
            join_budget: Fan triangles the viewer may add with
                ``joins="round"``, as a fraction of the mitered strip's
                triangles (default 1.0). When the corners need more, the
                tolerance is raised for the whole tube, so every fan gets
                coarser alike and equal corners keep equal joins. A tube
                always gets 64 half turns' worth of fan steps, so a short
                path is never starved. The cap keeps a noisy path, where
                every vertex turns sharply, at twice the strip's cost
                instead of eleven times it. ``None`` lifts the cap.
            pickable: When True (default), this tube participates in
                polyline/tube picking once picking is enabled (see
                ``enable_polyline_picking`` / ``on_polyline_pick``) — a click
                resolves a point on its full-resolution spine and reports
                ``kind="tube"``. Pass ``pickable=False`` to exclude this tube
                from picking (it is then never hit-tested, at zero cost);
                click-to-pivot, object clicks and double-click framing then
                pass through it too.
            clip_cap: Override :meth:`set_clipping_caps` for this tube (also
                accepted by :meth:`add_toolpath`).
            render_order: Draw order among objects that do not settle it
                by depth (transparent or depth-ignoring ones); THREE's
                ``renderOrder``.
            depth_offset: Depth bias toward the camera, in world units of
                view distance (negative: away), applied in the shader without
                moving the object on screen. Orders coplanar paths, such as a
                planned and a measured one, on any line or tube.
            bias_index_offset / bias_index_total: Deposition-order bias ramp
                continuation for tubes that are segments of one logical
                toolpath (used by :meth:`add_toolpath` when splitting at
                travel moves). The viewer scales ring ``i`` up by
                ``1 + 1e-3 * (offset + i) / (total - 1)`` so a retrace that
                crosses a travel split still nests deterministically
                (later-deposited outside). Leave at the defaults for a
                standalone tube (ramp over its own spine).
            break_before: Optional (N,) mask (bool or uint8, non-zero = break).
                A non-zero entry at index ``i`` **breaks the ribbon before
                spine point i**: the ring pair ``(i-1, i)`` is not stitched, so
                a genuine interior discontinuity (a rapid/travel hop between two
                separate parts, or an end-wipe across empty space) renders as
                two disconnected strips instead of a stray cone bridging the
                gap. With ``joins="miter"`` each break's two open ends are
                closed with a flat cap at the spine points. With
                ``joins="round"`` they get the same round cap as the tube's
                own start and end, shaped by ``bead_ends``. With
                ``bead_ends="nozzle"`` it reaches half the bead width past
                each spine point into the gap; leave at least the bead width
                between two beads that must not touch. With the default
                ``"volume"`` it reaches less far (see ``bead_ends``). ``break_before[0]``
                has no pair before it and is ignored. Breaks survive LOD
                simplification: both spine points around a break are kept,
                so the reveal passes the travel move at every LOD level.
                ``None`` (default) → the
                current fully-connected tube, byte-identical on the wire.
            texture: Optional image (path, or encoded PNG/JPEG/WebP bytes)
                wrapped around the bead and repeated endlessly along it. The
                image's horizontal axis runs along the bead: texture
                coordinate ``u`` is the arc length of the spine, so the image
                follows the toolpath through every curve and corner, and its
                left edge should match its right edge. The vertical axis runs
                across the bead from one side over the top to the other, and
                the bottom half of the bead mirrors the top, so there is no
                seam. Multiplied by ``colors``/``color``. Tubes that name the
                same image share one texture in the viewer.
            texture_length: Length of bead, in spine units, that one repeat of
                the image covers (default 25). Shared by all three maps.
            normal_map: Optional tangent-space normal map (OpenGL convention,
                +Y up) laid out like ``texture``: surface relief without extra
                geometry. Usable with or without ``texture``.
            roughness_map: Optional grayscale roughness map laid out like
                ``texture``. The viewer multiplies it by ``roughness``, so pass
                ``roughness=1.0`` to use the map's values as they are.
                ``examples/tools/bead_texture_maker.py`` generates a matching set.
            bead_ends: Shape of the round ends of each bead: the start and
                end of the tube, and with ``joins="round"`` both sides of
                every ``break_before``. ``"volume"`` (default) keeps the
                material of the path: the strip stops short of the point
                and the rounded end replaces exactly what it removed, so a
                long bead five times as wide as high ends about 0.15 of its
                width past the point, and a bead shorter than about 0.7 of
                its width becomes an ellipse shorter than its width. The progressive reveal follows the
                same rule. ``"nozzle"`` adds the footprint of a nozzle
                standing still: a half disc reaching half the bead width
                past the path point.
            exact_colors: When ``True``, the tube shows ``colors`` as given
                (sRGB, e.g. a colour map and its legend): the viewer decodes
                the bytes from sRGB, skips tone mapping and leaves out the
                environment lighting for this tube. The sun and ambient light
                still shade it. The default keeps the historical look, where
                colours come out lighter and less saturated.
        """
        lod_header = _serialize_lod(lod)

        spine_arr = np.ascontiguousarray(spine, dtype=np.float32).reshape(-1, 3)
        n = spine_arr.shape[0]
        if n < 2:
            raise ValueError(f"parametric_tube needs >= 2 spine points, got {n}")

        # The viewer multiplies widths/heights by 1 + BIAS*(offset+i)/(total-1);
        # a negative offset would scale rings *down* (or negative), and a total
        # smaller than offset+n would mean the ramp overshoots its own range.
        if bias_index_offset < 0:
            raise ValueError(f"bias_index_offset must be >= 0, got {bias_index_offset}")
        if bias_index_total is not None and bias_index_total < bias_index_offset + n:
            raise ValueError(
                f"bias_index_total ({bias_index_total}) must be >= "
                f"bias_index_offset + n_spine_points ({bias_index_offset} + {n})"
            )

        widths_arr = np.ascontiguousarray(widths, dtype=np.float32).reshape(-1)
        heights_arr = np.ascontiguousarray(heights, dtype=np.float32).reshape(-1)
        if widths_arr.shape[0] != n or heights_arr.shape[0] != n:
            raise ValueError(
                f"widths/heights must have length {n}, got "
                f"{widths_arr.shape[0]}/{heights_arr.shape[0]}"
            )
        if not np.all(np.isfinite(widths_arr)) or np.any(widths_arr < 0):
            raise ValueError("widths must be finite and >= 0 at every spine point")
        if not np.all(np.isfinite(heights_arr)) or np.any(heights_arr < 0):
            raise ValueError("heights must be finite and >= 0 at every spine point")
        if joins is None:
            joins = "miter"
        if joins not in _ALLOWED_TUBE_JOINS:
            raise ValueError(
                f"joins must be one of {sorted(_ALLOWED_TUBE_JOINS)}, got {joins!r}"
            )
        if bead_ends not in _ALLOWED_TUBE_BEAD_ENDS:
            raise ValueError(
                f"bead_ends must be one of {sorted(_ALLOWED_TUBE_BEAD_ENDS)}, "
                f"got {bead_ends!r}"
            )
        if joins == "round" and strand_collapse:
            raise ValueError(
                "strand_collapse snaps the rings of the mitered strip and does not "
                'combine with joins="round"; pass joins="miter" or drop strand_collapse'
            )
        if not isinstance(
            join_tolerance, (int, float, np.integer, np.floating)
        ) or isinstance(join_tolerance, bool):
            raise ValueError(
                f"join_tolerance must be a number, got {type(join_tolerance).__name__}"
            )
        join_tolerance = float(join_tolerance)
        if not (math.isfinite(join_tolerance) and 0 < join_tolerance < 1):
            raise ValueError(f"join_tolerance must be in (0, 1), got {join_tolerance}")
        if join_budget is not None:
            if not isinstance(
                join_budget, (int, float, np.integer, np.floating)
            ) or isinstance(join_budget, bool):
                raise ValueError(
                    f"join_budget must be a number or None, got {type(join_budget).__name__}"
                )
            join_budget = float(join_budget)
            if not (math.isfinite(join_budget) and join_budget > 0):
                raise ValueError(f"join_budget must be > 0 or None, got {join_budget}")

        color_arr_in: Optional[np.ndarray] = None
        if colors is not None:
            color_arr_in = np.ascontiguousarray(colors, dtype=np.uint32).reshape(-1)
            if color_arr_in.shape[0] != n:
                raise ValueError(
                    f"colors must have length {n}, got {color_arr_in.shape[0]}"
                )
        parts = [
            spine_arr.tobytes(),
            widths_arr.tobytes(),
            heights_arr.tobytes(),
        ]
        has_orientations = orientations is not None
        if has_orientations:
            orient_arr = np.ascontiguousarray(orientations, dtype=np.float32).reshape(
                -1, 4
            )
            if orient_arr.shape[0] != n:
                raise ValueError(
                    f"orientations must have length {n}, got {orient_arr.shape[0]}"
                )
            parts.append(orient_arr.tobytes())

        has_colors = color_arr_in is not None
        if has_colors:
            parts.append(color_arr_in.tobytes())

        # Optional break-mask: a trailing uint8 block (len n), appended past the
        # colour block. The viewer reads it when hasBreakMask is set (and also
        # auto-detects a bare trailing block for producers that append without
        # the flag). Omitted entirely when there are no breaks so the default
        # blob stays byte-identical.
        has_break_mask = False
        if break_before is not None:
            break_arr = np.ascontiguousarray(break_before).reshape(-1)
            if break_arr.shape[0] != n:
                raise ValueError(
                    f"break_before must have length {n}, got {break_arr.shape[0]}"
                )
            break_u8 = (break_arr != 0).astype(np.uint8)
            if break_u8.any():
                has_break_mask = True
                parts.append(break_u8.tobytes())

        if not (math.isfinite(texture_length) and texture_length > 0):
            raise ValueError(
                f"texture_length must be finite and > 0, got {texture_length}"
            )
        if not isinstance(exact_colors, bool):
            raise ValueError(f"exact_colors must be a bool, got {exact_colors!r}")
        if color is None:
            white = texture is not None or (exact_colors and has_colors)
            color = 0xFFFFFF if white else 0x7AB8CC

        header = {
            "type": "add_parametric_tube_binary",
            "id": id,
            "numSpinePoints": n,
            "hasOrientations": has_orientations,
            "hasColors": has_colors,
            "hasBreakMask": has_break_mask,
            "color": color,
            "opacity": opacity,
            "metalness": metalness,
            "roughness": roughness,
            "pickable": bool(pickable),
        }
        if clip_cap is not None:
            header["clipCap"] = bool(clip_cap)
        # The mitered strip at the default tolerance and budget is the
        # viewer's own default, so the header carries the keys only when
        # they differ; a null budget lifts the cap.
        if joins == "round":
            header["joins"] = joins
        if join_tolerance != _TUBE_JOIN_TOLERANCE_DEFAULT:
            header["joinTolerance"] = join_tolerance
        if join_budget is None or not math.isclose(
            join_budget, _TUBE_JOIN_BUDGET_DEFAULT, rel_tol=1e-6
        ):
            header["joinBudget"] = join_budget
        if bead_ends != "volume":
            header["beadEnds"] = bead_ends
        if exact_colors:
            header["exactColors"] = True
        sc_header = _serialize_strand_collapse(strand_collapse)
        if sc_header:
            header["strandCollapse"] = sc_header
        if lod_header is not _LOD_DEFAULT:
            header["lod"] = lod_header
        if bias_index_offset:
            header["biasIndexOffset"] = int(bias_index_offset)
        if bias_index_total is not None:
            header["biasIndexTotal"] = int(bias_index_total)
        # The viewer applies heightOffset as a *shift* to section cv values,
        # where +cv is the "up" direction (anchored to up_vector, default +Z).
        # anchor="top" means spine at top of bead → bead extends down → subtract h/2.
        anchor_offsets = {"center": 0.0, "top": -0.5}
        if anchor not in anchor_offsets:
            raise ValueError(
                f"anchor must be one of {sorted(anchor_offsets)}, got {anchor!r}"
            )
        if anchor_offsets[anchor]:
            header["heightOffset"] = anchor_offsets[anchor]
        if up_vector is not None:
            header["upVector"] = [
                float(up_vector[0]),
                float(up_vector[1]),
                float(up_vector[2]),
            ]
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        maps = {"url": texture, "normalUrl": normal_map, "roughnessUrl": roughness_map}
        if any(m is not None for m in maps.values()):
            header["texture"] = {
                key: self._texture_url(image)
                for key, image in maps.items()
                if image is not None
            }
            header["texture"]["length"] = float(texture_length)
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform
        _add_draw_order(header, render_order, depth_offset)
        self._send_binary(header, b"".join(parts))

    def _texture_url(self, image: Union[str, Path, bytes]) -> str:
        """Put an encoded image in the blob store and return its sidecar URL.

        The key is a content hash, so the same image always gets the same URL
        and the viewer loads it once however many tubes use it (a toolpath
        split at travel moves sends one tube per extrusion run).
        """
        data = image if isinstance(image, bytes) else Path(image).read_bytes()
        blob_key = f"/texture_{hashlib.sha1(data).hexdigest()}"
        self._blob_store[blob_key] = data
        return f"http://{_url_host(self.host)}:{self._http_port}{blob_key}"

    def update_parametric_tube_colors(
        self,
        id: str,
        colors: Optional[np.ndarray],
        base_color: Optional[int] = None,
        exact_colors: Optional[bool] = None,
    ) -> None:
        """Swap the per-ring colors on an existing parametric_tube without
        rebuilding its geometry. Typical use: interactive color-mode switching
        in a toolpath preview (layer → feed rate → curvature → ...).

        ``colors=None`` resets the tube to a plain material colour with no
        blob transfer: the vertex colours are dropped and the material is set
        to ``base_color`` (default: the add path's colour, ``0x7AB8CC``, or
        white for a tube wearing a colour map, since the map is multiplied by
        the material colour). A colour update still in flight when the reset
        arrives is discarded. With LOD, later rebuilds stay uncoloured.

        Args:
            id: Target parametric_tube id.
            colors: (N,) uint32 packed 0x00RRGGBB, one value per spine point.
                Length must match the tube's spine length. ``None`` resets.
            base_color: Hex colour applied on a reset. Ignored when ``colors``
                is given.
            exact_colors: ``True``/``False`` switches the tube's exact-colour
                mode (see ``add_parametric_tube``); ``None`` keeps the mode the
                tube has.
        """
        if exact_colors is not None and not isinstance(exact_colors, bool):
            raise ValueError(
                f"exact_colors must be a bool or None, got {exact_colors!r}"
            )
        if colors is None:
            header: dict = {
                "type": "update_parametric_tube_colors",
                "id": id,
                "numSpinePoints": 0,
                "blob_url": None,
            }
            if base_color is not None:
                header["baseColor"] = int(base_color)
            if exact_colors is not None:
                header["exactColors"] = exact_colors
            self._send(header)
            return
        color_arr = np.ascontiguousarray(colors, dtype=np.uint32).reshape(-1)
        header = {
            "type": "update_parametric_tube_colors",
            "id": id,
            "numSpinePoints": int(color_arr.shape[0]),
        }
        if exact_colors is not None:
            header["exactColors"] = exact_colors
        self._send_binary(header, color_arr.tobytes())

    def add_swept_tool(
        self,
        id: str,
        positions: np.ndarray,
        axes: np.ndarray,
        profile: np.ndarray,
        colors: Optional[np.ndarray] = None,
        sections: int = 16,
        color: int = 0x9AA0A6,
        opacity: float = 1.0,
        metalness: float = 0.3,
        roughness: float = 0.6,
        parent: Optional[str] = None,
        position: Optional[list] = None,
        rotation: Optional[list] = None,
        scale: Optional[list] = None,
        matrix: Optional[list] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Add a swept *oriented* tool-body tube for 5-axis toolpaths.

        Unlike :meth:`add_parametric_tube` — whose cross-section is always
        perpendicular to the spine tangent — this primitive **decouples the
        extrusion axis from the path tangent**: at every station ``k`` a
        surface-of-revolution profile is lofted about the *tool axis*
        ``axes[k]`` (generally NOT the path tangent), centred at
        ``positions[k]``, and consecutive stations are connected into a
        swept surface. This visualizes the swept **shank/holder** of a
        tilting 5-axis tool — revealing tool-axis reorientation rate
        ("wrist speed") and tool-body collisions that the cutting-tip
        envelope can't show.

        The profile (a ``(height_along_axis, radius)`` silhouette) is
        revolved about ``axes[k]`` and lofted along the path; a stepped
        ``[[0, R_ball], [R_ball, rs], [R_ball + L, rs]]`` profile gives a
        ball + shank + holder in one call. Straight runs of the silhouette
        are densified on the client so a sparse profile still sweeps a
        continuous wall.

        Args:
            id: Unique identifier.
            positions: (N, 3) float32 tool reference point per station
                (TCP / tip / ball centre), N >= 2.
            axes: (N, 3) float32 unit tool axis per station (tip -> holder).
                Normalized on the client; a zero axis is an error.
            profile: (M, 2) float32 ``(height_along_axis, radius)`` pairs,
                M >= 2, non-decreasing in height (equal heights = a vertical
                step in the silhouette). Radii must be >= 0.
            colors: Optional (N,) uint32 packed ``0x00RRGGBB``, one color per
                station (e.g. reorientation rate or shank clearance mapped to
                a heatmap). Linearly interpolated along the path.
            sections: Cross-section facets per ring (>= 3). Default 16.
            color: Fallback color when ``colors`` is not provided.
            opacity: Material opacity; ``< 1`` makes the tool translucent so
                the part shows through for collision reads.
            metalness, roughness: Standard PBR material properties.
            parent: Optional parent group id.
            position/rotation/scale/matrix: Optional local transform.
            clip_cap: Override :meth:`set_clipping_caps` for this body.

        Reveal the swept body progressively along the path with
        :meth:`set_draw_range` or the ``draw_ranges`` animation channel.

        Note:
            The linear loft between consecutive oriented rings can pinch /
            self-intersect on the inside of a sharp tool-axis swing — a
            faithful-enough swept surface, not a boolean solid. Tool-body
            picking and LOD are not wired for this primitive.
        """
        pos_arr = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1, 3)
        n = pos_arr.shape[0]
        if n < 2:
            raise ValueError(f"add_swept_tool needs >= 2 stations, got {n}")

        axes_arr = np.ascontiguousarray(axes, dtype=np.float32).reshape(-1, 3)
        if axes_arr.shape[0] != n:
            raise ValueError(f"axes must have length {n}, got {axes_arr.shape[0]}")
        norms = np.linalg.norm(axes_arr, axis=1)
        if not np.all(np.isfinite(axes_arr)) or np.any(norms == 0):
            raise ValueError("axes must be finite, non-zero vectors at every station")
        axes_arr = (axes_arr / norms[:, np.newaxis]).astype(np.float32)

        profile_arr = np.ascontiguousarray(profile, dtype=np.float32).reshape(-1, 2)
        m = profile_arr.shape[0]
        if m < 2:
            raise ValueError(f"profile needs >= 2 (height, radius) rows, got {m}")
        if not np.all(np.isfinite(profile_arr)) or np.any(profile_arr[:, 1] < 0):
            raise ValueError("profile heights/radii must be finite and radii >= 0")
        # Heights must be non-decreasing (equal is allowed — a vertical step in
        # the silhouette, e.g. a shank shoulder). Out-of-order heights would loft
        # a backwards/self-crossing sweep.
        if np.any(np.diff(profile_arr[:, 0]) < 0):
            raise ValueError("profile heights must be non-decreasing (tip -> holder)")

        sections = int(sections)
        if sections < 3:
            raise ValueError(f"sections must be >= 3, got {sections}")

        color_arr_in: Optional[np.ndarray] = None
        if colors is not None:
            color_arr_in = np.ascontiguousarray(colors, dtype=np.uint32).reshape(-1)
            if color_arr_in.shape[0] != n:
                raise ValueError(
                    f"colors must have length {n}, got {color_arr_in.shape[0]}"
                )

        parts = [
            pos_arr.tobytes(),
            axes_arr.tobytes(),
            profile_arr.tobytes(),
        ]
        has_colors = color_arr_in is not None
        if has_colors:
            parts.append(color_arr_in.tobytes())

        header = {
            "type": "add_swept_tool_binary",
            "id": id,
            "numStations": n,
            "numProfile": m,
            "sections": sections,
            "hasColors": has_colors,
            "color": color,
            "opacity": opacity,
            "metalness": metalness,
            "roughness": roughness,
        }
        if clip_cap is not None:
            header["clipCap"] = bool(clip_cap)
        if parent:
            header["parent"] = parent
        if not visible:
            header["visible"] = False
        transform = _transform_header(position, rotation, scale, matrix)
        if transform:
            header["transform"] = transform
        self._send_binary(header, b"".join(parts))

    def update_polyline_colors(
        self,
        id: str,
        colors: np.ndarray,
        colormap: str = "viridis",
        cmin: Optional[float] = None,
        cmax: Optional[float] = None,
        exact_colors: Optional[bool] = None,
    ) -> None:
        """Swap per-vertex colors on an existing polyline without rebuilding it.

        Works on any polyline. If the original was created with a flat color
        (no `colors=` arg on `add_polyline`), the line material is auto-flipped
        into vertex-color mode so the new colors actually take effect.

        Args:
            id: Target polyline id.
            colors: Either a scalar array of shape (N,) (mapped via `colormap`/
                `cmin`/`cmax`) or an (N, 3) RGB float array in 0..1.
                Length must match the polyline's vertex count.
            colormap: Colormap name when `colors` is scalar.
            cmin, cmax: Colormap range. Auto-computed from `colors` if None.
            exact_colors: ``True``/``False`` switches the line's exact-colour
                mode (see :meth:`add_polyline`); ``None`` keeps the mode the
                line was added with.
        """
        if exact_colors is not None and not isinstance(exact_colors, bool):
            raise ValueError(
                f"exact_colors must be a bool or None, got {exact_colors!r}"
            )
        colors = np.asarray(colors)
        if colors.ndim == 1:
            if cmin is None:
                cmin = float(colors.min())
            if cmax is None:
                cmax = float(colors.max())
            colors_rgb = self._apply_colormap(colors, colormap, cmin, cmax)
        elif colors.ndim == 2 and colors.shape[1] == 3:
            colors_rgb = colors
        else:
            raise ValueError(
                f"colors must be (N,) scalar or (N, 3) RGB float, got shape {colors.shape}"
            )
        colors_rgb = (np.clip(colors_rgb, 0, 1) * 255).astype(np.uint8)
        n_points = int(colors_rgb.shape[0])
        header = {
            "type": "update_polyline_colors",
            "id": id,
            "numPoints": n_points,
        }
        if exact_colors is not None:
            header["exactColors"] = exact_colors
        self._send_binary(header, colors_rgb.tobytes())

    def add_toolpath(
        self,
        id: str,
        toolpath,
        travel: Optional[str] = None,
        travel_color: int = 0x666666,
        visible: bool = True,
        **kwargs,
    ) -> None:
        """Add a Toolpath as one or more parametric tubes.

        When the toolpath has zero-width travel segments, it is split into
        separate extrusion segments — each rendered as its own parametric
        tube with proper revolution end caps.  A single
        ``set_draw_range(id, frac)`` on the group distributes the fraction
        to the child segments automatically.

        Extrusion runs of a **single point** (travel in, one deposit,
        travel out) have no drawable bead — a parametric tube needs at
        least 2 spine points — and are skipped rather than raising; with
        ``travel="line"`` the skipped point remains covered by the travel
        line (both edges flanking it are travel edges).  A toolpath whose
        extrusion runs are *all* single points degrades gracefully: with
        ``travel="line"`` it renders a travel-only group (no beads),
        otherwise the call is a no-op.

        Args:
            id: Unique object identifier.
            toolpath: A :class:`Toolpath` instance.
            travel: Pass ``"line"`` to also draw the travel moves themselves
                — the thin hop lines every slicer preview shows. The travel
                edges (every spine edge not interior to an extrusion run, so
                each hop runs from the last extruded point through the
                zero-width points to the next extruded point) render as
                **one** native line-segments object (a single draw call for
                any number of disjoint travel episodes, no false connectors
                between them), wired into the group's draw-range
                distribution: ``set_draw_range(id, frac)`` and the
                ``draw_ranges`` channel reveal travel hops in exact lockstep
                with the beads by global spine fraction — a contract, not
                the draw-a-line-under-the-bead occlusion trick (which breaks
                under ``opacity < 1`` and LOD thinning). No-op when the
                toolpath has no travel stretches.
            travel_color: Flat color (hex) of the travel line
                (``travel="line"`` only).
            **kwargs: Forwarded to :meth:`add_parametric_tube` (e.g.
                ``roughness``, ``metalness``, ``opacity``, ``parent``).
        """
        if travel not in (None, False, "line"):
            raise ValueError(f"travel must be None or 'line' (got {travel!r})")
        want_travel = travel == "line"
        kwargs["visible"] = visible
        if "colors" not in kwargs:
            packed = toolpath.packed_colors
            if packed is not None:
                kwargs["colors"] = packed

        widths = toolpath.widths
        heights = toolpath.heights
        has_travel = np.any((widths == 0) | (heights == 0))

        if not has_travel:
            # Single continuous extrusion — simple path
            self.add_parametric_tube(
                id,
                spine=toolpath.points,
                widths=widths,
                heights=heights,
                **kwargs,
            )
            return

        # Find contiguous extrusion segments (runs where w>0 and h>0)
        extruding = (widths > 0) & (heights > 0)
        segments = []
        in_seg = False
        seg_start = 0
        for i in range(len(extruding)):
            if extruding[i] and not in_seg:
                seg_start = i
                in_seg = True
            elif not extruding[i] and in_seg:
                segments.append((seg_start, i))  # exclusive end
                in_seg = False
        if in_seg:
            segments.append((seg_start, len(extruding)))

        # Travel edges: every spine edge NOT interior to an extrusion run —
        # each hop spans from the last extruded point through the zero-width
        # points to the next extruded point, so the line meets the bead ends.
        travel_edge_idx = np.flatnonzero(~(extruding[:-1] & extruding[1:]))

        # Single-point runs (travel in → one extruding point → travel out,
        # issue #103) have no drawable bead — a parametric tube needs >= 2
        # spine points — so skip them instead of crashing. Both edges
        # flanking an isolated extruding point are travel edges (a run needs
        # two consecutive extruding points to own an interior edge), so with
        # travel="line" the skipped point stays covered by the travel line.
        # segmentRanges keep global spine indices, so the remaining
        # fractions stay monotonic and in lockstep with travelEndFracs.
        segments = [(s, e) for (s, e) in segments if e - s >= 2]

        if not segments and not (want_travel and len(travel_edge_idx) > 0):
            # Nothing drawable (no extrusion runs, or every run is a single
            # point) and no travel line requested — clear no-op.
            return

        use_group = len(segments) != 1 or (want_travel and len(travel_edge_idx) > 0)

        if not use_group:
            s, e = segments[0]
            colors = kwargs.pop("colors", None)
            seg_colors = colors[s:e] if colors is not None else None
            self.add_parametric_tube(
                id,
                spine=toolpath.points[s:e],
                widths=widths[s:e],
                heights=heights[s:e],
                bias_index_offset=s,
                bias_index_total=len(toolpath),
                **({"colors": seg_colors} if seg_colors is not None else {}),
                **kwargs,
            )
            return

        # Multiple segments — create group + child tubes
        parent = kwargs.pop("parent", None)
        visible_val = kwargs.get("visible", True)
        # Local-transform kwargs go on the GROUP (one transform node), not on
        # each child: children stay in local coordinates, so the beads AND
        # the travel line move together. Forwarding them per-child looked the
        # same for tubes but silently left the travel line untransformed
        # (add_polyline has no transform args).
        xform = {
            k: v
            for k in ("position", "rotation", "scale")
            if (v := kwargs.pop(k, None)) is not None
        }
        matrix = kwargs.pop("matrix", None)
        self.add_group(id, parent=parent, visible=visible_val, **xform)
        if matrix is not None:
            self.set_matrix(id, matrix)
        colors = kwargs.pop("colors", None)

        n_total = len(toolpath)
        seg_ids = []
        # (start_frac, end_frac) per segment, in the draw_range value
        # convention: value = fractional_point_index / (n_total - 1).
        # Dividing by n_total instead skewed the recovered frontier index by
        # exactly `value` points — up to one full G-code segment at the end
        # of the path, i.e. hundreds of mm on long raster moves (the
        # nozzle-vs-frontier desync).
        seg_ranges = []
        denom = float(n_total - 1)

        for i, (s, e) in enumerate(segments):
            seg_id = f"{id}_seg_{i}"
            seg_ids.append(seg_id)
            seg_ranges.append([s / denom, (e - 1) / denom])
            seg_colors = colors[s:e] if colors is not None else None
            # Thread the deposition-order bias ramp across the whole toolpath
            # (global spine index, not per-segment) so a retrace that crosses
            # a travel split still nests later-deposited-outside.
            self.add_parametric_tube(
                seg_id,
                spine=toolpath.points[s:e],
                widths=widths[s:e],
                heights=heights[s:e],
                parent=id,
                bias_index_offset=s,
                bias_index_total=n_total,
                **({"colors": seg_colors} if seg_colors is not None else {}),
                **kwargs,
            )

        # The travel line: one LineSegments object over all travel edges,
        # revealed edge-by-edge in lockstep with the beads (an edge shows
        # once the global spine fraction passes its END point, matching the
        # segmentRanges convention above).
        msg = {
            "type": "register_toolpath_group",
            "id": id,
            "segmentIds": seg_ids,
            "segmentRanges": seg_ranges,
        }
        if want_travel and len(travel_edge_idx) > 0:
            pts = np.asarray(toolpath.points, dtype=np.float32).reshape(-1, 3)
            pairs = np.empty((2 * len(travel_edge_idx), 3), dtype=np.float32)
            pairs[0::2] = pts[travel_edge_idx]
            pairs[1::2] = pts[travel_edge_idx + 1]
            travel_id = f"{id}_travel"
            self.add_polyline(
                travel_id,
                pairs,
                color=travel_color,
                fat=False,
                segments=True,
                parent=id,
                visible=visible_val,
            )
            msg["travelId"] = travel_id
            msg["travelEndFracs"] = (
                (travel_edge_idx + 1).astype(np.float64) / denom
            ).tolist()
        self._send(msg)

    def _apply_colormap(
        self, values: np.ndarray, colormap: str, cmin: float, cmax: float
    ) -> np.ndarray:
        """Apply a colormap to scalar values.

        Uses the exact 256-entry reference tables (`_colormap_data`), linearly
        interpolated between entries — not an approximation.
        """
        from threejs_viewer._colormap_data import TABLES

        if cmax == cmin:
            normalized = np.zeros_like(values)
        else:
            normalized = (values - cmin) / (cmax - cmin)
        # float32 keeps the interpolation math single-precision to match the
        # float32 tables (the result is float32 anyway).
        normalized = np.clip(normalized, 0, 1).astype(np.float32)

        cmap_arr = TABLES.get(colormap, TABLES["viridis"])
        n_colors = len(cmap_arr)

        indices = normalized * (n_colors - 1)
        lower = np.floor(indices).astype(int)
        upper = np.minimum(lower + 1, n_colors - 1)
        frac = indices - lower

        result = (
            cmap_arr[lower] * (1 - frac[:, np.newaxis])
            + cmap_arr[upper] * frac[:, np.newaxis]
        )
        return result.astype(np.float32)

    def _add_primitive(
        self,
        id: str,
        primitive: str,
        params: dict,
        position: Optional[List[float]] = None,
        rotation: Optional[List[float]] = None,
        scale: Optional[List[float]] = None,
        parent: Optional[str] = None,
        visible: bool = True,
        clip_cap: Optional[bool] = None,
    ) -> None:
        """Internal method to add a primitive."""
        if clip_cap is not None:
            params["clipCap"] = bool(clip_cap)
        transform = {}
        if position:
            transform["position"] = position
        if rotation:
            transform["rotation"] = rotation
        if scale:
            transform["scale"] = scale

        msg = {
            "type": "add_object",
            "id": id,
            "object": {
                "primitive": primitive,
                "params": params,
                "transform": transform if transform else None,
            },
        }
        if parent:
            msg["parent"] = parent
        if not visible:
            msg["visible"] = False
            msg["object"]["visible"] = False
        self._send(msg)

    # === Transform Updates ===

    def set_matrix(self, id: str, matrix: List[float]):
        """Set object transform via 4x4 matrix (column-major order)."""
        self._send(
            {"type": "update_transform", "id": id, "transform": {"matrix": matrix}}
        )

    def batch_update(self, transforms: Dict[str, dict]):
        """
        Update multiple object transforms in a single message.
        Optimized for high-frequency updates (60fps).
        """
        self._send({"type": "batch_update", "transforms": transforms})

    # === Object Operations ===

    def delete(self, id: str) -> None:
        """Delete an object from the scene."""
        self._release_points_lod(id)
        self._points_flat.pop(id, None)
        self._usd_children.pop(id, None)
        self._drop_append_blobs(id)
        self._send({"type": "delete_object", "id": id})

    def set_visible(self, id: str, visible: bool = True):
        """Set object visibility."""
        self._send({"type": "set_visibility", "id": id, "visible": visible})

    def set_scene_visibility(self, visibility: dict[str, bool]):
        """Set visibility for multiple objects atomically. Also updates animation baseline."""
        self._send({"type": "set_scene_visibility", "visibility": visibility})

    def set_color(self, id: str, color: int, opacity: Optional[float] = None):
        """Set object material color, and optionally opacity (0.0-1.0)."""
        msg = {"type": "set_color", "id": id, "color": color}
        if opacity is not None:
            msg["opacity"] = float(opacity)
        self._send(msg)

    def set_opacity(self, id: str, opacity: float):
        """Set object material opacity (0.0 = invisible, 1.0 = fully opaque)."""
        self._send({"type": "set_opacity", "id": id, "opacity": float(opacity)})

    def set_highlight(
        self,
        id: str,
        enabled: bool = True,
        color: Optional[Union[int, str]] = None,
        style: Optional[str] = None,
        width_px: Optional[float] = None,
        threshold_deg: Optional[float] = None,
    ):
        """Toggle a persistent selection outline on an object.

        Outlines every mesh in the object — including all descendants of a
        GLB/model group — without touching the object's own materials, so
        turning it off restores the original appearance exactly. Idempotent:
        enabling twice never stacks a second outline (new options re-tint and
        rebuild the existing one in place).

        ``color`` is a hex int (e.g. ``0xFFAA00``) or CSS colour string;
        omit it for the default selection orange.

        ``style`` picks the outline kind:

        - ``"silhouette"`` (default) — a true contour around the mesh, drawn
          as an inverted hull extruded ``width_px`` screen pixels along the
          normals. Legible on dense CAD meshes and on smooth analytic
          surfaces alike, at any zoom. Depth-tested, so it is hidden by
          objects in front of it.
        - ``"edges"`` — feature edges (sharp creases), drawn always on top so
          the selection shows through occluders. Use it when the interior
          structure of the selection matters.

        ``width_px`` is the silhouette thickness in screen pixels (default 3,
        must be > 0); ``threshold_deg`` is the ``"edges"`` threshold angle
        (default 30°, in [0, 180]) — an edge is drawn only where the two faces
        meeting at it differ by more than this, so a higher value keeps only
        the hardest creases and a lower one (e.g. 1°) draws every tessellation
        edge. Each option applies to its own style and is ignored by the other.

        **Translucent objects fall back to** ``"edges"``. The silhouette is a
        back-face hull culled by the object's own depth, and a translucent
        mesh cannot supply that depth: three.js draws the whole opaque pass
        before the transparent one, so the hull would be drawn first, against
        an empty depth buffer, and would cover the object in a solid shell of
        the selection colour. Any mesh with ``transparent`` set or
        ``depthWrite`` cleared — i.e. anything with ``opacity < 1``, whether
        from :meth:`set_opacity` or an add-time ``opacity=`` — is outlined
        with ``"edges"`` instead, whatever ``style`` asks for. The same
        fallback covers geometry with no vertex normals. A skinned mesh gets
        a silhouette that follows its bones, and no outline where it would
        otherwise get ``"edges"``, because the edge outline is drawn in the
        bind pose.

        **Known limitation:** that leaves one combination with no visible
        highlight — a *smooth* translucent body (a sphere, a fillet), where
        the fallback draws feature edges but the surface has no crease above
        ``threshold_deg`` to draw. Lower ``threshold_deg`` to pull out
        tessellation edges if you need a marker there, or make the object
        opaque while it is selected. Prismatic translucent parts are
        unaffected — they have creases, and outline normally.

        Transient viewer state like :meth:`set_color` (not replayed on
        reconnect).
        """
        msg = {"type": "set_highlight", "id": id, "enabled": bool(enabled)}
        if color is not None:
            msg["color"] = color
        if style is not None:
            if style not in _ALLOWED_HIGHLIGHT_STYLES:
                raise ValueError(
                    f"style must be one of {sorted(_ALLOWED_HIGHLIGHT_STYLES)}, "
                    f"got {style!r}"
                )
            msg["style"] = style
        if width_px is not None:
            width_px = float(width_px)
            if not math.isfinite(width_px) or width_px <= 0:
                raise ValueError(f"width_px must be finite and > 0, got {width_px}")
            msg["width_px"] = width_px
        if threshold_deg is not None:
            threshold_deg = float(threshold_deg)
            if not math.isfinite(threshold_deg) or not (0.0 <= threshold_deg <= 180.0):
                raise ValueError(
                    f"threshold_deg must be a finite angle in [0, 180], "
                    f"got {threshold_deg}"
                )
            msg["threshold_deg"] = threshold_deg
        self._send(msg)

    def set_clip_time(self, id: str, time: float):
        """Seek embedded GLTF/GLB animation clips to a specific time (seconds)."""
        self._send({"type": "set_clip_time", "id": id, "time": time})

    def set_clip_progress(self, id: str, t: float):
        """Seek embedded GLTF/GLB animation clips by normalized progress.

        ``t`` is clamped to [0, 1] on the viewer side and maps to
        ``t * duration`` per clip (each clip uses its own duration), so a
        caller can drive a baked clip straight from an axis fraction without
        knowing the clip length in seconds. No-op (with a one-time console
        warning) on objects without animation clips. The model holds its
        authored bind pose until the first clip-drive message arrives.
        """
        t = float(t)
        if not math.isfinite(t):
            raise ValueError(f"t must be a finite number (got {t!r})")
        self._send({"type": "set_clip_progress", "id": id, "t": t})

    def bind_clip(
        self,
        id: str,
        *,
        source_id: str,
        channel: Literal[
            "translation.x",
            "translation.y",
            "translation.z",
            "rotation.x",
            "rotation.y",
            "rotation.z",
            "scale.x",
            "scale.y",
            "scale.z",
        ],
        from_value: float,
        to_value: float,
    ) -> None:
        """Declare that ``id``'s embedded clip mixer time tracks another
        object's own live local transform, instead of being pushed here on
        every tick.

        ``source_id`` is the object whose local transform drives the clip —
        typically the same object a drag gizmo or a streamed transform
        message already moves (a jog, a `set_follow_path`, an in-flight
        gizmo drag all compose with this automatically, since the viewer
        just reads that object's current local transform every render
        frame). ``channel`` picks one local-space component of it;
        ``from_value``/``to_value`` are that channel's values at clip time 0
        and 1 respectively.

        This exists because :meth:`set_clip_time` pushed once per tick rides
        the same latest-wins coalesced WS dispatch as everything else — a
        fast jog or drag can produce transform updates faster than they're
        dispatched, so intermediate pushes get dropped and the clip visibly
        skips. A binding needs no per-frame message at all: the viewer
        resolves ``source_id``'s live transform itself every frame, so
        there is nothing to coalesce away.

        Call once (e.g. on cell load / cell switch), not per-tick — this
        replaces the imperative push for the life of the binding. Call
        :meth:`unbind_clip` (or :meth:`bind_clip` again, with a different
        ``source_id``) to change or remove it; the plain :meth:`set_clip_time`
        / :meth:`set_clip_progress` push path is still there for objects with
        no natural geometric parent to bind to. Either side of the binding
        may not exist yet when this is called — it just resolves once both
        ``id``'s clip mixer and ``source_id`` are in the scene. The binding
        survives a delete and re-add of either id; :meth:`clear` drops it.

        Values outside ``from_value``..``to_value`` hold the clip's end pose.
        The source is read from its local transform, including one written
        by an animation channel or :meth:`set_follow_path`. A ``rotation.*``
        channel reads an XYZ Euler angle, which wraps at ±π; bind a rotary
        source only over a range that stays inside one half-turn either side
        of zero.

        Raises:
            ValueError: For an unknown ``channel``, a non-finite value, or
                ``from_value == to_value``.
        """
        if channel not in _ALLOWED_CLIP_CHANNELS:
            allowed = ", ".join(sorted(_ALLOWED_CLIP_CHANNELS))
            raise ValueError(f"channel must be one of: {allowed} (got {channel!r})")
        from_value = _validate_finite("from_value", from_value)
        to_value = _validate_finite("to_value", to_value)
        if from_value == to_value:
            raise ValueError("from_value and to_value must differ")
        spec = {
            "type": "bind_clip",
            "id": id,
            "source": {
                "id": source_id,
                "channel": channel,
                "from": from_value,
                "to": to_value,
            },
        }
        self._clip_bindings[id] = spec
        if self._ws is not None:
            self._send(spec)

    def unbind_clip(self, id: str) -> None:
        """Remove a :meth:`bind_clip` binding, restoring the plain
        :meth:`set_clip_time` / :meth:`set_clip_progress` push path. A no-op
        if ``id`` has no binding."""
        self._clip_bindings.pop(id, None)
        if self._ws is not None:
            self._send({"type": "unbind_clip", "id": id})

    def set_kinematic_chain(
        self,
        id: str,
        description,
        object_ids: Dict[str, Optional[str]],
        object_scale: Optional[Dict[str, float]] = None,
    ) -> None:
        """Declare a kinematic chain whose joint values pose scene objects.

        ``description`` is a ``threejs_viewer.kinematic_chain`` version 1
        description (a dict, or an object with ``to_dict()``), specified in
        :mod:`threejs_viewer.kinematics`: ``axes``, ``solved`` and a
        parent-first list of ``links``, each a row-major 4x4 ``origin`` on its
        parent and at most one revolute, prismatic, solved or aim joint. Each
        link's world matrix is ``(parent @ origin) @ motion``; the viewer runs
        that forward kinematics itself, so an animation needs only the axis
        values per keyframe (:meth:`Animation.set_joint_data`) and the links
        stay consistent between keyframes. :func:`threejs_viewer.kinematics.compose`
        is the reference the viewer's FK is tested against.

        ``object_ids`` maps a link name to the scene object it poses; a link
        missing from it, or mapped to None, is a frame only. Every key must be
        a link name, so a renamed link fails here instead of silently posing
        nothing. ``object_scale`` gives a uniform
        scale for a link's object, applied on its rotation. The object gets its
        link's world matrix, or the matrix relative to its parent when it is
        parented. A posed object ignores a ``transforms`` channel for its id.

        Send it once per cell and again after a tool or device change; a
        resend keeps the :meth:`set_joints` pose when the axis count is
        unchanged. Objects may arrive after the chain. Replayed on reconnect;
        :meth:`clear` drops it.

        Raises:
            ValueError: For a description that breaks the format (see
                :func:`threejs_viewer.kinematics.validate`), or an
                ``object_ids``/``object_scale`` key that is not a link name.
        """
        description = kinematics.validate(description)
        if not isinstance(object_ids, dict):
            raise ValueError("object_ids must map link names to object ids")
        names = {link["name"] for link in description["links"]}
        unknown = (set(object_ids) | set(object_scale or {})) - names
        if unknown:
            raise ValueError(f"not links of the description: {sorted(unknown)}")
        spec = {
            "type": "set_kinematic_chain",
            "id": id,
            "description": description,
            "object_ids": dict(object_ids),
        }
        if object_scale:
            spec["object_scale"] = {
                k: _validate_finite(f"object_scale[{k!r}]", v)
                for k, v in object_scale.items()
            }
        pose = self._joint_poses.get(id)
        if pose is not None and (
            len(pose["values"]) != len(description["axes"])
            or len(pose["solved"]) != len(description.get("solved") or [])
        ):
            # The viewer drops a pose that no longer fits the chain too.
            del self._joint_poses[id]
        self._kinematic_chains[id] = spec
        if self._ws is not None:
            self._send(spec)

    def remove_kinematic_chain(self, id: str) -> None:
        """Forget chain ``id``; its objects keep their last pose."""
        self._kinematic_chains.pop(id, None)
        self._joint_poses.pop(id, None)
        if self._ws is not None:
            self._send({"type": "remove_kinematic_chain", "id": id})

    def set_joints(self, id: str, values, solved=None) -> None:
        """Pose chain ``id`` from axis values, without an animation.

        ``values`` follows the description's axes order (degrees rotary, metres
        linear) and ``solved`` its solved links (degrees). The pose is also what
        the chain returns to after :meth:`unload_animation`, and is replayed on
        reconnect.

        Raises:
            ValueError: For an unknown chain, a wrong value count, or a
                non-finite value.
        """
        chain = self._kinematic_chains.get(id)
        if chain is None:
            raise ValueError(
                f"no kinematic chain {id!r}; call set_kinematic_chain first"
            )
        desc = chain["description"]
        values = [_validate_finite("values", v) for v in values]
        solved = [_validate_finite("solved", v) for v in (solved or [])]
        if len(values) != len(desc["axes"]):
            raise ValueError(f"expected {len(desc['axes'])} values, got {len(values)}")
        if len(solved) != len(desc.get("solved") or []):
            raise ValueError(
                f"expected {len(desc.get('solved') or [])} solved values, got {len(solved)}"
            )
        spec = {"type": "set_joints", "id": id, "values": values, "solved": solved}
        self._joint_poses[id] = spec
        if self._ws is not None:
            self._send(spec)

    def query_kinematic_chain(
        self, id: str, values=None, solved=None, timeout: float = 5.0
    ) -> dict:
        """Ask the viewer what its forward kinematics computes for chain ``id``.

        This is the check that the viewer's FK agrees with the producer's own
        (or with :func:`threejs_viewer.kinematics.compose`) on a real
        description, rather than on fixtures that may age.

        With ``values`` (``(n_poses, n_axes)``, plus ``(n_poses, n_solved)``
        ``solved`` for descriptions with solved links) the viewer evaluates
        each pose without moving anything and the result is ``{"names": [...],
        "world": (n_poses, n_links, 4, 4) float64}``, exact to the viewer's
        float64 arithmetic. Without ``values`` it reports the current pose:
        ``"world"`` is ``(1, n_links, 4, 4)`` (None before any pose),
        ``"posed"``, ``"object_ids"`` (link name to object id) and
        ``"objects"`` (object id to its actual ``(4, 4)`` world matrix, which
        also covers the object mapping, ``object_scale`` and parenting, at the
        float32 precision three.js stores).

        Raises:
            ValueError: For an unknown chain or a pose with the wrong width.
            TimeoutError: When the viewer does not answer.
        """
        msg = {"type": "query_kinematic_chain", "id": id}
        if values is not None:
            q = np.atleast_2d(np.asarray(values, dtype=np.float64))
            s = (
                np.zeros((len(q), 0))
                if solved is None
                else np.atleast_2d(np.asarray(solved, dtype=np.float64))
            )
            if not (np.isfinite(q).all() and np.isfinite(s).all()):
                raise ValueError("values and solved must be finite")
            msg["values"] = q.tolist()
            msg["solved"] = s.tolist()
        request_id = str(uuid.uuid4())
        msg["requestId"] = request_id
        event = threading.Event()
        self._pending_responses[request_id] = event
        self._send(msg)
        if not event.wait(timeout=timeout):
            self._pending_responses.pop(request_id, None)
            raise TimeoutError("No response from viewer")
        response = self._responses.pop(request_id, {})
        self._pending_responses.pop(request_id, None)
        if response.get("error"):
            raise ValueError(response["error"])
        world = response.get("world")
        out = {
            "names": response.get("names", []),
            "world": None
            if world is None
            else np.asarray(world, dtype=np.float64).reshape(len(world), -1, 4, 4),
        }
        if values is None:
            out["posed"] = response.get("posed", False)
            out["object_ids"] = response.get("object_ids", {})
            out["objects"] = {
                k: np.asarray(v, dtype=np.float64).reshape(4, 4)
                for k, v in response.get("objects", {}).items()
            }
        return out

    def set_follow_path(self, id: str, times, positions, axes) -> None:
        """Attach a follow-path track: object ``id`` rides the timed 5-axis
        path — per render tick the viewer computes the pose from the REAL
        path at the current animation time (tip lerp, axis nlerp, minimal
        rotation of the object's local +z onto the axis). Use for a 1:1 tool
        body: animation frames may sample a long timeline coarsely, but the
        tracked object still follows every path point exactly.

        Args:
            id: Object to drive (its local +z is aligned to the axis).
            times: (K,) seconds, non-decreasing (the animation clock).
            positions: (K, 3) tip positions.
            axes: (K, 3) unit tool-axis vectors.
        """
        t = np.asarray(times, np.float64).reshape(-1)
        P = np.asarray(positions, np.float32).reshape(-1, 3)
        A = np.asarray(axes, np.float32).reshape(-1, 3)
        if not (len(t) == len(P) == len(A)) or len(t) < 2:
            raise ValueError(
                f"follow path needs K>=2 matching rows: times {t.shape}, "
                f"positions {P.shape}, axes {A.shape}"
            )
        if np.any(np.diff(t) < 0):
            raise ValueError("follow-path times must be non-decreasing")
        # Times ship as float64: float32's time resolution degrades with
        # magnitude (~4 ms ulp at t=40,000 s, ~16 ms at 160,000 s), which on
        # hours-long timelines turns into visible nozzle jitter and frontier
        # desync — and collapses sub-ulp-spaced keys to dt=0. Positions/axes
        # stay float32 (mm-scale geometry is fine at ~1e-5 mm resolution).
        # Layout: (K,) f64 times, then (K, 6) f32 [px, py, pz, ax, ay, az].
        payload = t.tobytes() + np.column_stack([P, A]).astype(np.float32).tobytes()
        self._send_binary(
            {"type": "set_follow_path", "id": id, "count": int(len(t))}, payload
        )

    def set_draw_range(self, id: str, value: float) -> None:
        """Set how much of a polyline or mesh is visible (0.0 = nothing, 1.0 = all)."""
        self._send({"type": "set_draw_range", "id": id, "value": float(value)})

    @staticmethod
    def _check_fill(fill: Optional[float]) -> Optional[float]:
        if fill is None:
            return None
        fill = float(fill)
        if not (math.isfinite(fill) and 0.0 < fill <= 1.0):
            raise ValueError(f"fill must be in (0, 1], got {fill!r}")
        return fill

    def frame_object(self, id: str, fill: Optional[float] = None) -> None:
        """Fit the camera to an object (the programmatic equivalent of
        double-clicking it in the viewer), by the world box of each visible
        descendant mesh, keeping the view direction.

        Args:
            id: Object id.
            fill: Share of the view, on the tighter screen axis, that the
                object spans, in (0, 1]. ``None`` uses the viewer default
                0.9 (5% free on each side).
        """
        msg: dict = {"type": "frame_object", "id": id}
        fill = self._check_fill(fill)
        if fill is not None:
            msg["fill"] = fill
        self._send(msg)

    def frame_points(self, points, fill: Optional[float] = None) -> None:
        """Fit the camera to world-space points, keeping the view direction.

        Args:
            points: ``(N, 3)`` array-like of finite coordinates, N >= 1.
            fill: As for :meth:`frame_object`.
        """
        pts = np.asarray(points, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 3 or len(pts) == 0:
            raise ValueError(
                f"points must have shape (N, 3) with N >= 1, got {pts.shape}"
            )
        if not np.isfinite(pts).all():
            raise ValueError("points must be finite")
        msg: dict = {"type": "frame_points", "points": pts.tolist()}
        fill = self._check_fill(fill)
        if fill is not None:
            msg["fill"] = fill
        self._send(msg)

    def set_view_helper_frame(self, rotation=None, label: str = "") -> None:
        """Set the corner gizmo's axes and the side views its bubbles select.

        Supply a local-to-world quaternion [x, y, z, w] or a row-major
        orthonormal 3-by-3 matrix whose columns are the frame axes in world
        coordinates. A matrix may represent a reflected frame. The optional
        label names the frame beside the gizmo. Pass None to restore world
        axes and hide the label. Replayed on reconnect.
        """
        if not isinstance(label, str):
            raise ValueError("label must be a string")
        if rotation is not None:
            r = np.asarray(rotation, dtype=np.float64)
            if not np.isfinite(r).all():
                raise ValueError("rotation must be finite")
            if r.shape == (4,):
                scale = np.max(np.abs(r))
                if scale == 0:
                    raise ValueError("quaternion must have nonzero length")
                r = r / scale
                r /= np.linalg.norm(r)
            elif r.shape != (3, 3) or not np.allclose(
                r.T @ r, np.eye(3), rtol=0, atol=1e-6
            ):
                raise ValueError(
                    "rotation must be a quaternion or orthonormal 3x3 matrix"
                )
            rotation = r.tolist()
        msg = {
            "type": "set_view_helper_frame",
            "rotation": rotation,
            "label": label if rotation is not None else "",
        }
        self._view_helper_frame = msg
        if self._ws is not None:
            self._send(msg)

    def set_view(self, name: str, animate: bool = True) -> None:
        """Snap the camera to a pre-defined view.

        Args:
            name: One of ``"top"``, ``"bottom"``, ``"front"``, ``"back"``,
                ``"left"``, ``"right"``, ``"iso"``, or ``"home"``. The scene
                is Z-up: ``top`` looks straight down -Z (floor-plan view),
                ``front`` looks along +Y, ``iso`` is the classic (1,-1,1)
                direction. ``home`` is the full reset (isometric direction
                *and* re-framed to fit the scene, like the F key); all other
                views keep the current orbit target and distance and only
                reorient the camera, with an axis-appropriate up vector.
            animate: Tween the reorientation smoothly (default). ``False``
                jumps to the view immediately.

        The six orthogonal views are also clickable in the browser (the corner
        gimbal's axis bubbles); ``"iso"`` has no button and is reached through
        this call or ``viewer.setView('iso')``. Works with both perspective
        and ortho cameras.
        """
        if name not in _ALLOWED_VIEWS:
            raise ValueError(
                f"view must be one of {sorted(_ALLOWED_VIEWS)} (got {name!r})"
            )
        msg: dict = {"type": "set_view", "name": name}
        if not animate:
            msg["animate"] = False
        self._send(msg)

    def set_toolbar_visible(self, visible: bool = True) -> None:
        """Show or hide the viewer's "View" menu tab on the right-edge rail.

        The Tools toggles remember which panels appear on the left rail.
        Keyboard shortcuts and clipping calls can reveal a panel for this
        viewer even when the View menu is hidden.

        The viewer opens without it unless ``ViewerClient(toolbar=True)`` was
        passed. The menu lists the advanced options with their keyboard
        shortcuts (clipping plane ``C``, lighting ``E``, orbit mode ``R``,
        camera tracking ``T``, projection ``O``, wireframe ``M``, shading
        debug ``N``, distance fog ``D``, eye-dome lighting ``Shift+D``, frame
        all ``F``); the shortcuts work whether or not the menu is shown.
        Re-sent on reconnect so a browser refresh keeps the requested state.
        """
        self._toolbar_visible = {"type": "set_toolbar", "visible": bool(visible)}
        self._send(self._toolbar_visible)

    # === Client menus ===

    def add_menu(
        self,
        id: str,
        items: List[dict],
        label: Optional[str] = None,
        mode: str = "dropdown",
        storage_key: Optional[str] = None,
        title: Optional[str] = None,
        body_width: Optional[str] = None,
    ) -> None:
        """Add a menu to the viewer whose contents you define.

        The viewer provides the mechanism, styling and layout (the same as its
        own options menu); this call provides the items. Interactions come
        back through :meth:`on_menu_action`.

        Args:
            id: Menu id (``"viewer"``, ``"clip"`` and ``"lighting"`` are reserved
                for the built-in menus).
                Re-using an id replaces the menu.
            items: Ordered item dicts. ``type`` is one of ``"button"``,
                ``"toggle"``, ``"eye"``, ``"select"``, ``"segmented"``,
                ``"radio"``, ``"label"``, ``"divider"`` (default ``"button"``). Every
                interactive item needs an ``id``. Common keys: ``label``,
                ``hint`` (tooltip), ``shortcut`` (a user-defined keyboard
                shortcut such as ``"G"`` or ``"Shift+G"``: shown as a key chip
                and bound in the viewer, so pressing it triggers the item;
                keys the viewer itself uses are refused with a console
                warning; pass ``bind_key=False`` to only show the chip),
                ``disabled``, ``state`` (small grey text).
                ``toggle`` takes ``checked``; ``eye`` takes ``ids`` and/or
                ``prefix`` naming the viewer objects it shows/hides
                (``checked`` defaults to ``True``); ``select``,
                ``segmented`` and ``radio`` take ``options`` (a list of values
                or of ``{"value", "label"}`` dicts) and ``value``; ``radio``
                always lists one row per option. A ``label``
                with ``collapsible=True`` heads a foldable section: the rows
                after it, up to the next ``divider`` or collapsible label,
                hide while it is folded (``collapsed``, default ``False``).
                A fold toggle is reported as a ``"label"`` action whose
                ``value`` is the new collapsed state.
            label: The tab text. Every menu is a vertical tab folded against
                the viewer's right edge; clicking it slides the body out.
            mode: ``"dropdown"`` (default: starts folded, an outside click
                folds it back) or ``"panel"`` (starts open and stays open
                across outside clicks, for a legend).
            storage_key: Persist toggle/eye/select/segmented/radio values and
                section fold state in the browser's localStorage under this key.
            title: Tooltip on the tab.
            body_width: CSS width of the body (default ``"190px"``).

        Menus are re-added on reconnect with their latest item state.
        """
        if id in ("viewer", "clip", "lighting"):
            raise ValueError(f"'{id}' is a built-in menu id")
        if mode not in _ALLOWED_MENU_MODES:
            raise ValueError(
                f"mode must be one of {sorted(_ALLOWED_MENU_MODES)} (got {mode!r})"
            )
        wire_items = [self._validate_menu_item(it) for it in items]
        menu: dict = {"id": id, "mode": mode, "items": wire_items}
        if label is not None:
            menu["label"] = label
        if title is not None:
            menu["title"] = title
        if body_width is not None:
            menu["bodyWidth"] = body_width
        if storage_key is not None:
            menu["storageKey"] = storage_key
        msg = {"type": "add_menu", "menu": menu}
        self._menus[id] = msg
        self._send(msg)

    @staticmethod
    def _validate_menu_item(item: dict) -> dict:
        if not isinstance(item, dict):
            raise ValueError(f"menu items must be dicts, got {item!r}")
        kind = item.get("type", "button")
        if kind not in _ALLOWED_MENU_ITEM_TYPES:
            raise ValueError(
                f"item type must be one of {sorted(_ALLOWED_MENU_ITEM_TYPES)} "
                f"(got {kind!r})"
            )
        if kind not in ("label", "divider") and not item.get("id"):
            raise ValueError(f"menu item of type {kind!r} needs an 'id': {item!r}")
        out = {"type": kind}
        for key in (
            "id",
            "label",
            "hint",
            "shortcut",
            "state",
            "checked",
            "value",
            "ids",
            "prefix",
            "disabled",
            "hidden",
        ):
            if key in item:
                out[key] = item[key]
        if "bind_key" in item:
            out["bindKey"] = bool(item["bind_key"])
        for key in ("collapsible", "collapsed"):
            if key in item:
                if kind != "label":
                    raise ValueError(f"{key!r} applies to 'label' items only: {item!r}")
                if not isinstance(item[key], bool):
                    raise ValueError(f"{key!r} must be a bool (got {item[key]!r})")
                out[key] = item[key]
        if "options" in item:
            out["options"] = [
                o if isinstance(o, dict) else {"value": o} for o in item["options"]
            ]
        return out

    def update_menu_item(self, menu: str, item: str, **patch) -> None:
        """Patch one item of a menu added with :meth:`add_menu`.

        Accepts the item keys of :meth:`add_menu` (``label``, ``state``,
        ``checked``, ``value``, ``options``, ``disabled``, ``hidden``,
        ``hint``, ``collapsed``). The stored menu is updated too, so a reconnect replays the
        patched state.
        """
        msg = self._menus.get(menu)
        if msg is None:
            raise ValueError(f"no menu {menu!r} (add it with add_menu first)")
        if "options" in patch:
            patch["options"] = [
                o if isinstance(o, dict) else {"value": o} for o in patch["options"]
            ]
        for key in ("collapsible", "collapsed"):
            if key in patch and not isinstance(patch[key], bool):
                raise ValueError(f"{key!r} must be a bool (got {patch[key]!r})")
        for it in msg["menu"]["items"]:
            if it.get("id") == item:
                it.update(patch)
                break
        else:
            raise ValueError(f"no item {item!r} in menu {menu!r}")
        self._send(
            {"type": "update_menu_item", "menu": menu, "item": item, "patch": patch}
        )

    def remove_menu(self, id: str) -> None:
        """Remove a menu added with :meth:`add_menu`."""
        self._menus.pop(id, None)
        self._send({"type": "remove_menu", "id": id})

    def on_menu_action(self, callback) -> None:
        """Register a callback for interactions with menus from :meth:`add_menu`.

        The callback receives a dict ``{"menu", "item", "type", "value"}``:
        ``value`` is the new value for toggles, eyes, selects, segmented
        and radio controls, and absent for buttons. It runs on the client's WebSocket
        thread, so keep it short and hand real work to your own thread.
        """
        self._menu_callbacks.append(callback)

    def _dispatch_menu_action(self, data: dict) -> None:
        action = {
            "menu": data.get("menu"),
            "item": data.get("item"),
            "type": data.get("itemType", "button"),
        }
        if "value" in data:
            action["value"] = data["value"]
        for cb in list(self._menu_callbacks):
            try:
                cb(action)
            except Exception:
                import traceback

                traceback.print_exc()

    def set_points_time(self, id: str, time: float) -> None:
        """Set the time-window scrub time for a point cloud.

        Only affects point clouds created with ``birth_times`` and/or
        ``removal_times``: the vertex shader shows points whose window
        contains the scrub time (``birth_time <= time < removal_time``).
        Silently no-ops on objects without a time window. For pre-computed
        playback, drive the same value from the animation slider via the
        ``point_times`` channel (:meth:`Animation.set_point_time_data`).
        """
        t = float(time)
        if not math.isfinite(t):
            raise ValueError(f"time must be a finite number (got {time!r})")
        self._send({"type": "set_points_time", "id": id, "time": t})

    def set_points_lod_options(
        self,
        id: str,
        point_budget: Optional[int] = None,
        refine_pixels: Optional[float] = None,
        size_boost_max: Optional[float] = None,
    ) -> None:
        """Tune a streamed-LOD point cloud's traversal at runtime — no
        re-upload, no octree rebuild.

        Only affects clouds created with ``add_points(..., lod=...)``; the
        viewer warns and ignores the message for other objects. Fields left
        ``None`` are unchanged. ``point_budget`` and ``refine_pixels`` are
        read fresh by every traversal frame, so the density change is
        immediate; ``size_boost_max`` also re-derives the point size on
        every already-streamed node. The values are transient viewer state
        (like :meth:`set_camera`) — a browser refresh reverts to the
        ``lod=`` options the cloud was added with.

        Args:
            id: Id of a LOD point cloud.
            point_budget: Max points drawn per frame (>= 1).
            refine_pixels: Projected node size in px below which children
                are not refined (> 0; lower = denser).
            size_boost_max: Cap on the coarse-node point-size boost
                (>= 1.0; 1.0 disables the boost).
        """
        msg: dict = {"type": "set_points_lod_options", "id": id}
        if point_budget is not None:
            pb = int(point_budget)
            if pb < 1:
                raise ValueError(f"point_budget must be >= 1 (got {point_budget!r})")
            msg["pointBudget"] = pb
        if refine_pixels is not None:
            rp = float(refine_pixels)
            if not math.isfinite(rp) or rp <= 0:
                raise ValueError(
                    f"refine_pixels must be a finite number > 0 (got {refine_pixels!r})"
                )
            msg["refinePixels"] = rp
        if size_boost_max is not None:
            sb = float(size_boost_max)
            if not math.isfinite(sb) or sb < 1.0:
                raise ValueError(
                    f"size_boost_max must be a finite number >= 1.0 "
                    f"(got {size_boost_max!r})"
                )
            msg["sizeBoostMax"] = sb
        if len(msg) == 2:
            raise ValueError(
                "set_points_lod_options: provide at least one of point_budget, "
                "refine_pixels, size_boost_max"
            )
        self._send(msg)

    def get_camera(self, timeout: float = 5.0) -> dict:
        """Read the viewer's current camera pose (round-trip over the socket).

        Returns ``{"position": [x, y, z], "target": [x, y, z],
        "up": [x, y, z], "fov": float | None, "zoom": float}``. ``fov`` is
        ``None`` while the orthographic camera is active; ``zoom`` matters
        for the ortho camera (perspective keeps it at 1.0).

        Workflow: orbit to a view you like in the browser, call this, and
        paste the result into :meth:`set_camera` to pin that view as a
        script's configured default.
        """
        request_id = str(uuid.uuid4())
        event = threading.Event()
        self._pending_responses[request_id] = event
        self._send({"type": "get_camera", "requestId": request_id})
        if not event.wait(timeout=timeout):
            self._pending_responses.pop(request_id, None)
            raise TimeoutError("No response from viewer")
        response = self._responses.pop(request_id, {})
        self._pending_responses.pop(request_id, None)
        return {
            k: response.get(k)
            for k in ("position", "target", "up", "fov", "zoom", "projection")
        }

    def set_camera(
        self,
        position: Optional[List[float]] = None,
        target: Optional[List[float]] = None,
        up: Optional[List[float]] = None,
        fov: Optional[float] = None,
        zoom: Optional[float] = None,
        projection: Optional[str] = None,
    ) -> None:
        """Set the viewer camera pose. Omitted fields are left unchanged.

        Args:
            position: Camera position, 3-vector.
            target: Orbit target (the point the camera looks at), 3-vector.
                The viewer re-orients the camera toward the target whenever
                position/target/up change.
            up: Camera up vector, 3-vector.
            fov: Perspective vertical field-of-view in degrees, within
                (0, 180). Ignored while the orthographic camera is active.
            zoom: Camera zoom factor (> 0) — the framing control for the
                orthographic camera.
            projection: ``"perspective"`` or ``"orthographic"``. Applied
                before the other fields, so the pose and the projection land
                in the same frame (see :meth:`set_projection`).

        Pair with :meth:`get_camera` to capture a hand-tuned view and replay
        it from a script.
        """

        def _vec3(name, v):
            vals = [float(x) for x in v]
            if len(vals) != 3:
                raise ValueError(f"{name} must be a 3-vector (got {len(vals)} values)")
            for x in vals:
                _validate_finite(name, x)
            return vals

        msg: dict = {"type": "set_camera"}
        if position is not None:
            msg["position"] = _vec3("position", position)
        if target is not None:
            msg["target"] = _vec3("target", target)
        if up is not None:
            msg["up"] = _vec3("up", up)
        if fov is not None:
            msg["fov"] = _validate_fov(fov)
        if zoom is not None:
            z = _validate_finite("zoom", zoom)
            if z is not None and z <= 0:
                raise ValueError(f"zoom must be > 0 (got {zoom!r})")
            msg["zoom"] = z
        if projection is not None:
            msg["projection"] = _validate_projection(projection)
        self._send(msg)

    def set_navigation(
        self,
        rotate: Optional[bool] = None,
        pan: Optional[bool] = None,
        zoom: Optional[bool] = None,
        left_button: Optional[str] = None,
    ) -> None:
        """Choose which gestures move the camera. Omitted fields are unchanged.

        A plan view that pans and zooms but never rotates is
        ``set_navigation(rotate=False, left_button="pan")``. While rotation is
        off a click does not move the orbit pivot; the gimbal's axis bubbles,
        the projection key, button and menu item, and the V key do nothing;
        and Home, F and a double click on empty space frame the scene without
        reorienting it. Polyline and tube picking keep the plain left click,
        also when the left button pans. :meth:`set_projection` and
        :meth:`set_camera` still change the view. Re-sent on reconnect.

        Args:
            rotate: Orbit with the left drag (or one finger).
            pan: Pan with the right drag, Shift+left drag and two fingers.
            zoom: Zoom with the wheel and a pinch.
            left_button: ``"rotate"`` (default) or ``"pan"``: what a plain
                left drag does.
        """
        msg: dict = {"type": "set_navigation"}
        for key, value in (("rotate", rotate), ("pan", pan), ("zoom", zoom)):
            if value is not None:
                msg[key] = bool(value)
        if left_button is not None:
            if left_button not in ("rotate", "pan"):
                raise ValueError(
                    f"left_button must be 'rotate' or 'pan' (got {left_button!r})"
                )
            msg["leftButton"] = left_button
        self._navigation = {**(self._navigation or {}), **msg}
        if self._ws is not None:
            self._send(msg)

    def set_projection(self, mode: str) -> None:
        """Switch the camera projection, as the toolbar button and the O key do.

        The view direction, target and apparent scale are kept.
        :meth:`get_camera` reports the active projection.

        Args:
            mode: ``"perspective"`` or ``"orthographic"``.
        """
        self._send({"type": "set_projection", "mode": _validate_projection(mode)})

    def set_strand_collapse_enabled(self, id: str, enabled: bool) -> None:
        """Toggle strand_collapse on a parametric_tube without re-uploading geometry.

        The viewer keeps both pre- and post-collapse position buffers alive for
        tubes created with ``strand_collapse=True`` (or a dict), so the swap is
        an O(N) buffer copy. Silently no-ops on tubes without strand_collapse
        or whose ``collapseOnly`` worker pass has not yet completed.

        Also bound to the ``S`` key in the live viewer (toggles every eligible
        tube globally; the key is gated on clipping being off so
        the existing clip-S slab-mode shortcut still works).
        """
        self._send(
            {
                "type": "set_strand_collapse_enabled",
                "id": id,
                "enabled": bool(enabled),
            }
        )

    def set_clipping_plane(
        self,
        normal: list[float] | None = None,
        distance: float = 0.0,
        show_helper: bool = True,
        panel: bool = True,
    ) -> None:
        """
        Enable a clipping plane that cuts through the scene.

        Args:
            normal: [x, y, z] plane normal direction (e.g. [1,0,0] for X+).
                    If None, uses the viewer's current axis selection.
            distance: Distance along the normal to place the plane.
            show_helper: Whether to show the visual plane helper.
            panel: Whether turning clipping on unfolds the Clipping panel. False
                    for a plane the page owns, cut without showing its controls.
        """
        msg: dict = {
            "type": "set_clipping_plane",
            "distance": float(distance),
            "show_helper": show_helper,
        }
        if not panel:
            msg["panel"] = False
        if normal is not None:
            msg["normal"] = list(normal)
        self._send(msg)

    def set_clipping_slab(
        self,
        normal: list[float] | None = None,
        center: float = 0.0,
        thickness: float = 2.0,
        show_helper: bool = True,
        panel: bool = True,
    ) -> None:
        """
        Enable a clipping slab (two parallel clipping planes) to see only a slice.

        Args:
            normal: [x, y, z] plane normal direction (e.g. [0,0,1] for Z).
                    If None, uses the viewer's current axis selection.
            center: Position of the slab center along the normal.
            thickness: Distance between the two clipping planes.
            show_helper: Whether to show the visual plane helpers.
            panel: Whether turning clipping on unfolds the Clipping panel. False
                    for a slab the page owns.
        """
        msg: dict = {
            "type": "set_clipping_slab",
            "center": float(center),
            "thickness": float(thickness),
            "show_helper": show_helper,
        }
        if not panel:
            msg["panel"] = False
        if normal is not None:
            msg["normal"] = list(normal)
        self._send(msg)

    def disable_clipping_plane(self) -> None:
        """Disable the clipping plane."""
        self._send({"type": "disable_clipping_plane"})

    def set_clipping_defaults(
        self,
        normal: list[float],
        distance: float = 0.0,
    ) -> None:
        """
        Set default clipping plane axis and position for when the user
        first opens the Clipping rail tab (C key).

        Args:
            normal: [x, y, z] plane normal direction (e.g. [0, 0, -1] for Z-).
            distance: Default position along the normal.
        """
        self._send(
            {
                "type": "set_clipping_defaults",
                "normal": list(normal),
                "distance": float(distance),
            }
        )

    def set_clipping_caps(self, enabled: bool = True) -> None:
        """Cap the cut of clipped solids the viewer builds itself.

        With caps on, a clipping plane or slab closes the cut through
        primitives (box, sphere, cylinder, capsule), swept tool bodies
        (:meth:`add_swept_tool`), parametric tubes
        (:meth:`add_parametric_tube`, :meth:`add_toolpath`), meshes
        (:meth:`add_mesh`) and loaded models (:meth:`add_model`,
        :meth:`add_model_binary`) with a flat face in the object's colour,
        so a solid no longer reads as a hollow shell. Per-vertex colours are
        interpolated along the cut; on a textured mesh each filled region
        takes the colour map's average along its cut loop. Meshes are judged
        per connected part after welding: a part is capped when every
        boundary loop is small next to the part and its boundary is a small
        share of its edges, so nearly closed game assets (a hose with open
        ends, a body with a small hole) are capped while sheets and short
        open pipes stay open. Parts are joined only across edges shared by
        exactly two triangles, so a sheet touching a body at a corner does not
        open it. The cost of that leniency: a part with small holes is filled
        as if it were solid, so a long open single-surface tube (a straw, a
        hose modelled as one wall) is capped like a solid rod, and a cut
        through a hole itself does not close and leaves that loop open. A
        solid split across several
        meshes, skinned and morphing meshes, translucent and wireframe
        objects stay open. A per-object ``clip_cap=`` on the add
        call overrides this switch. Off by default; also toggled by the "Cap
        cut solids" box in the clipping panel (``C``).

        Recorded and re-sent on reconnect; may be called before a viewer
        connects.
        """
        self._clip_caps_state = bool(enabled)
        if self._ws is not None:
            self._send({"type": "set_clipping_caps", "enabled": bool(enabled)})

    def show_grid(
        self,
        visible: bool = True,
        size: float | None = None,
        divisions: int | None = None,
    ) -> None:
        """Show or hide the ground grid, optionally resizing it.

        Args:
            visible: Whether the grid is visible.
            size: Grid size (side length). Applied when both size and
                divisions are provided.
            divisions: Number of grid divisions. Applied when both size
                and divisions are provided.
        """
        msg: dict = {"type": "show_grid", "visible": visible}
        if size is not None and divisions is not None:
            msg["size"] = size
            msg["divisions"] = divisions
        self._send(msg)

    def set_background(self, color: int | str | None) -> None:
        """Set the scene background colour.

        Transient viewer state like :meth:`set_color` (not replayed on
        reconnect).

        Args:
            color: Hex int (``0x1C2128``) or a CSS colour string
                (``"#1c2128"``). ``None`` restores the viewer default.
        """
        self._send({"type": "set_background", "color": color})

    def set_grid_color(
        self, color: int | str | None, center_color: int | str | None = None
    ) -> None:
        """Override the line colour of every shader floor grid (:meth:`add_grid`).

        The override also applies to grids added later, so it survives a grid
        being re-pushed with its own ``color``. Transient viewer state like
        :meth:`set_color` (not replayed on reconnect).

        Args:
            color: Hex int or CSS colour string. ``None`` drops the override for
                grids added from now on; existing grids keep their colour.
            center_color: Axis-line colour. ``None`` keeps each grid's own.
        """
        msg: dict = {"type": "set_grid_color", "color": color}
        if center_color is not None:
            msg["center_color"] = center_color
        self._send(msg)

    def set_sun(
        self,
        enabled: Optional[bool] = None,
        intensity: Optional[float] = None,
        azimuth: Optional[float] = None,
        elevation: Optional[float] = None,
    ) -> None:
        """Change the sun (shadow-casting directional light) at runtime.

        The programmatic twin of the Lighting panel's Sun section (``E``).
        The sun aims at the centre of the scene content and its shadow map
        is fitted to the content bounds, so it works at any scene scale.
        Opaque meshes cast and receive shadows; translucent ones only
        receive; lines, point clouds and floor grids do neither.

        Args:
            enabled: On/off. ``None`` leaves it unchanged.
            intensity: Light intensity (default ``2.0``), ``>= 0``.
            azimuth: Degrees in the XY plane from +X toward +Y (default
                ``-80``).
            elevation: Degrees above the XY plane (default ``50``), in
                ``[0, 90]``; the sun never lights from below the horizon.

        Fields left ``None`` are unchanged. Recorded and re-sent on
        reconnect, so a browser refresh keeps the requested sun; may be called
        before a viewer connects.
        """
        intensity, azimuth, elevation = _validate_sun(intensity, azimuth, elevation)
        msg: Dict[str, Any] = {}
        if enabled is not None:
            msg["enabled"] = bool(enabled)
        if intensity is not None:
            msg["intensity"] = intensity
        if azimuth is not None:
            msg["azimuth"] = azimuth
        if elevation is not None:
            msg["elevation"] = elevation
        self._sun_state.update(msg)
        if self._ws is not None:
            self._send({"type": "set_sun", **msg})

    def set_display_quality(self, quality: str) -> None:
        """Switch render quality at runtime.

        ``"low"`` puts one shared matte clay material on every opaque lit mesh
        (translucent, vertex-coloured and polygon-offset overlays keep theirs)
        and replaces the IBL, sun and shadows with a hemisphere light plus a
        camera headlight. ``"high"`` restores materials and lighting; the sun
        and environment settings are kept throughout, only suppressed.

        Recorded and re-sent on reconnect, so a browser refresh keeps the
        requested quality; may be called before a viewer connects.
        """
        normalized = _validate_display_quality(quality)
        if normalized is None:
            raise ValueError("display_quality must be 'high' or 'low' (got None)")
        self._display_quality_state = normalized
        if self._ws is not None:
            self._send({"type": "set_display_quality", "quality": normalized})

    def set_environment_background(self, enabled: bool = True) -> None:
        """Show the environment cubemap as the scene background at runtime.

        The runtime twin of ``ViewerClient(environment_background=True)``:
        ``True`` replaces the flat background colour with the raw HDR cube (a
        debug view of the image-based lighting), ``False`` restores the flat
        colour (:meth:`set_background`). Takes effect once the cubemap has
        loaded if sent earlier.

        Recorded and re-sent on reconnect, so a browser refresh keeps the
        requested background; may be called before a viewer connects.
        """
        if not isinstance(enabled, bool):
            raise ValueError(f"enabled must be a bool, got {enabled!r}")
        self._environment_background_state = enabled
        if self._ws is not None:
            self._send({"type": "set_environment_background", "enabled": enabled})

    def set_cubemap(self, name: str) -> None:
        """Switch the environment cubemap to a named set at runtime.

        ``name`` is a folder under the viewer's ``static/cubemaps/`` (the
        Lighting panel's Cubemap picker lists the same names; only
        ``"paul-lobe-haus"`` ships today). The viewer keeps its current set
        and logs a console warning for a name it does not have: Python
        cannot see the browser's list, so no validation beyond a non-empty
        string happens here. The browser also persists the choice in
        localStorage like a panel pick.

        Recorded and re-sent on reconnect, so a browser refresh keeps the
        requested set; may be called before a viewer connects.
        """
        if not isinstance(name, str) or not name:
            raise ValueError(f"cubemap name must be a non-empty string, got {name!r}")
        self._cubemap_state = name
        if self._ws is not None:
            self._send({"type": "set_cubemap", "name": name})

    def set_depth_cue(
        self,
        fog: bool | None = None,
        edl: bool | None = None,
        edl_strength: float | None = None,
        edl_radius: float | None = None,
    ) -> None:
        """Toggle the viewer's depth cues for flat line drawings and point clouds.

        The programmatic equivalent of the ``D`` (fog) and ``Shift+D`` (eye-dome
        lighting) viewer keys. Depth cues apply to every polyline *and point
        cloud* in the scene and restore a sense of depth to otherwise-flat line
        bundles / point sheets. The two compose: fog dims distant geometry
        globally, EDL sculpts local crossings and surfaces.

        Both cues are scoped to polyline and point geometry only — meshes
        (primitives, custom meshes, parametric tubes, loaded models) render
        exactly as with the cues off, so the cell/fixtures stay as a clean
        spatial reference while only the toolpath / cloud is sculpted for depth.

        EDL is switched on automatically the first time a point cloud is added
        (dense unlit point quads read as a flat, washed-out sheet without it).
        Passing ``edl`` here pins the state and overrides that auto-behaviour,
        so ``set_depth_cue(edl=False)`` keeps EDL off even for point clouds.

        Args:
            fog: Distance fog (CAD depth cueing) on/off. ``None`` leaves it
                unchanged.
            edl: Eye-dome lighting on/off. ``None`` leaves it unchanged (but any
                ``edl_strength``/``edl_radius`` are still applied live).
            edl_strength: EDL darkening gain (default 40). Higher = deeper
                shading on occluded crossings. ``None`` leaves it unchanged.
            edl_radius: EDL neighbour-sampling radius in pixels (default 1.6).
                Larger fattens the shaded outlines. ``None`` leaves it unchanged.
        """
        msg: dict = {"type": "set_depth_cue"}
        if fog is not None:
            msg["fog"] = bool(fog)
        if edl is not None:
            msg["edl"] = bool(edl)
        if edl_strength is not None:
            msg["edlStrength"] = float(edl_strength)
        if edl_radius is not None:
            msg["edlRadius"] = float(edl_radius)
        self._send(msg)

    def set_edl(
        self,
        enabled: bool = True,
        strength: float | None = None,
        radius: float | None = None,
    ) -> None:
        """Enable/disable eye-dome lighting programmatically (the ``Shift+D`` key).

        EDL is a screen-space post-process that darkens fragments sitting behind
        their neighbours, sculpting flat, unlit geometry into legible 3D. It is
        scoped to **polyline and point-cloud** geometry (they render into a
        dedicated depth layer); meshes and the background pass through untouched,
        so the cell/fixtures stay a clean reference. It auto-enables the first
        time a point cloud is added; calling this pins the state, so
        ``set_edl(False)`` keeps it off even for point clouds.

        This is the focused equivalent of :meth:`set_depth_cue` for the EDL cue
        alone — convenient when a script just wants to switch on depth shading
        for a point cloud instead of asking the user to press ``Shift+D``.

        Args:
            enabled: Turn EDL on (default) or off. Pins the state against the
                point-cloud auto-enable.
            strength: EDL darkening gain (default 40). Higher = deeper shading
                on occluded crossings/surfaces. ``None`` leaves it unchanged.
            radius: EDL neighbour-sampling radius in pixels (default 1.6).
                Larger fattens the shaded outlines. ``None`` leaves it unchanged.
        """
        msg: dict = {"type": "set_edl", "enabled": bool(enabled)}
        if strength is not None:
            msg["strength"] = float(strength)
        if radius is not None:
            msg["radius"] = float(radius)
        self._send(msg)

    # === Polyline picking ===

    def enable_polyline_picking(
        self,
        marker_color: int = 0x00E5FF,
        threshold_px: float = 14.0,
        max_pick_points: int = 0,
        occlusion: bool = True,
    ) -> None:
        """Enable interactive picking of points *along* polylines and parametric
        tubes (beads) in the viewer.

        Once enabled, hovering the cursor near any polyline or tube shows a
        marker at the closest point on its spine and a small readout of the
        arc-length fraction; a click (as opposed to an orbit drag) sends the
        picked location back to Python, where it is delivered to every callback
        registered with :meth:`on_polyline_pick`. For a tube the click resolves
        a point on its full-resolution spine, so ``segment`` indexes the spine
        1:1 with the per-spine-point arrays you passed to
        :meth:`add_parametric_tube` (independent of LOD simplification) — handy
        for looking up other per-point data dimensions at the picked point.

        Picking is opt-in: when disabled (the default) the viewer does no
        per-hover raycasting, so there is zero cost until you turn it on. The
        enabled state is re-sent automatically if the browser reconnects.

        Args:
            marker_color: Hover-marker color (hex ``0xRRGGBB``).
            threshold_px: How close (in screen pixels) the cursor must be to a
                line for it to register as a hover. Larger values make thin
                lines easier to grab.
            max_pick_points: Cap on the number of spine nodes visited in the
                coarse per-hover scan. ``0`` (default) scans every node — exact
                but O(N) per mouse move, which dominates the frame budget on
                multi-million-point toolpaths. Set e.g. ``50_000`` to decimate
                the coarse pass to ~that many nodes and refine the nearest hit
                at full resolution locally, making a hover O(max_pick_points)
                instead of O(N). The picked ``segment``/``fraction`` stay exact
                (the refine runs on the true spine); only nearest-segment
                *selection* is approximate on sub-stride wiggles. Values below 2
                disable decimation.
            occlusion: When true (default), a candidate behind a tube bead
                that the cursor ray passes through first is skipped, so the
                pick lands on the visible wall instead of a spine behind it.
                ``False`` restores plain screen-nearest selection. Either way,
                the part of a line or tube past its draw range, objects under a
                hidden parent, and points on the clipped side of the clipping
                plane are never picked. Other meshes do not occlude.

        Notes:
            Each pick is delivered as a dict with keys:

            - ``id`` — the picked object's id.
            - ``kind`` — ``"line"`` for a polyline, ``"tube"`` for a
              parametric tube.
            - ``fraction`` — position along the spine as a fraction of its
              total arc length, in ``[0, 1]``.
            - ``point`` — ``[x, y, z]`` world-space coordinate of the picked
              point (exactly on the line).
            - ``local_point`` — ``[x, y, z]`` in the polyline's local frame
              (differs from ``point`` only when the polyline has a transform
              or a parent).
            - ``segment`` — index of the spine segment the point lies on.
            - ``t`` — interpolation parameter within that segment, in
              ``[0, 1]``.
        """
        # Normalize like the viewer does: fewer than 2 nodes can't form a
        # coarse segment, so treat that (and negatives) as "off" here too,
        # keeping the stored/replayed state consistent with viewer behavior.
        max_pick_points = int(max_pick_points)
        if max_pick_points < 2:
            max_pick_points = 0
        self._polyline_picking = {
            "type": "set_polyline_picking",
            "enabled": True,
            "markerColor": int(marker_color),
            "thresholdPx": float(threshold_px),
            "maxPickPoints": max_pick_points,
        }
        if not occlusion:
            self._polyline_picking["occlusion"] = False
        # Send now if connected; otherwise the connect handler replays it.
        if self._ws is not None:
            self._send(self._polyline_picking)

    def disable_polyline_picking(self) -> None:
        """Turn off polyline picking and hide the hover marker in the viewer.

        Registered callbacks are left in place; call again via
        :meth:`enable_polyline_picking` (or :meth:`on_polyline_pick`) to resume.
        """
        self._polyline_picking = None
        if self._ws is not None:
            self._send({"type": "set_polyline_picking", "enabled": False})

    def on_polyline_pick(self, callback) -> None:
        """Register a callback invoked whenever the user picks a point on a
        polyline in the viewer, and enable picking if it isn't already.

        The callback receives a single dict argument (see
        :meth:`enable_polyline_picking` for its keys). It runs on the client's
        WebSocket callback thread, so keep it short; it is safe to call other
        viewer methods (e.g. :meth:`add_sphere`) from within it.

        Args:
            callback: A callable ``callback(pick: dict) -> None``.

        Example::

            def on_pick(pick):
                print(f"{pick['fraction']:.1%} at {pick['point']}")
                v.add_sphere("hit", radius=0.1, position=pick["point"])

            v.on_polyline_pick(on_pick)
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._pick_callbacks.append(callback)
        if self._polyline_picking is None:
            self.enable_polyline_picking()

    def _dispatch_polyline_pick(self, data: dict) -> None:
        """Deliver an incoming ``polyline_pick`` message to registered callbacks."""
        pick = {
            "id": data.get("id"),
            "kind": data.get("kind", "line"),
            "fraction": data.get("fraction"),
            "point": data.get("point"),
            "local_point": data.get("localPoint"),
            "segment": data.get("segment"),
            "t": data.get("t"),
        }
        for cb in list(self._pick_callbacks):
            try:
                cb(pick)
            except Exception:
                logging.getLogger(__name__).exception("Error in polyline pick callback")

    # === Object click ===

    def enable_object_click(self) -> None:
        """Enable the ``object_clicked`` event: a stationary single click on
        the canvas reports the object under the cursor back to Python.

        Each click is delivered to every callback registered with
        :meth:`on_object_click` as a dict with keys:

        - ``id``: the top-level id of the clicked object (a sub-mesh of a
          loaded model resolves to the model's id), or ``None`` for a click
          on empty space. Empty-space clicks are reported so a consumer can
          deselect on them.
        - ``point``: ``[x, y, z]`` world-space hit point, or ``None`` on an
          empty-space click.
        - ``button``: the mouse button (``0`` left, ``1`` middle, ``2``
          right), so a right-click context menu can be built on it.
        - ``modifiers``: ``{"shift", "ctrl", "alt", "meta"}`` booleans held
          at release, for shift-click multi-select.

        The viewer owns the gesture: a release after the pointer travelled
        more than a few pixels (an orbit or pan), a press or release on a
        move-gizmo handle, or a click on a view-gimbal bubble does not
        report. Both halves of a double-click do report; the built-in
        double-click framing is separately switchable with the viewer's
        ``dblclickFrame`` option. The hit test is the same raycast the
        double-click framing uses (visible top-level objects, lines and
        point clouds included), and it runs only while this is enabled, so
        nothing is raycast for a producer that never listens. The enabled
        state is re-sent automatically if the browser reconnects.
        """
        self._object_click = {"type": "set_object_click", "enabled": True}
        # Send now if connected; otherwise the connect handler replays it.
        if self._ws is not None:
            self._send(self._object_click)

    def disable_object_click(self) -> None:
        """Turn off the ``object_clicked`` event. Registered callbacks are left
        in place; :meth:`enable_object_click` resumes delivery."""
        self._object_click = None
        if self._ws is not None:
            self._send({"type": "set_object_click", "enabled": False})

    def on_object_click(self, callback) -> None:
        """Register a callback invoked on every single click on the canvas,
        and enable the event if it isn't already.

        The callback receives a single dict argument (see
        :meth:`enable_object_click` for its keys). It runs on the client's
        WebSocket callback thread, so keep it short; it is safe to call other
        viewer methods (e.g. :meth:`set_highlight`) from within it.

        Args:
            callback: A callable ``callback(click: dict) -> None``.

        Example::

            def on_click(click):
                if click["id"] is not None:
                    v.set_highlight(click["id"], True)

            v.on_object_click(on_click)
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._click_callbacks.append(callback)
        if self._object_click is None:
            self.enable_object_click()

    def _dispatch_object_click(self, data: dict) -> None:
        """Deliver an incoming ``object_clicked`` message to registered callbacks."""
        click = {
            "id": data.get("id"),
            "point": data.get("point"),
            "button": data.get("button", 0),
            "modifiers": data.get("modifiers")
            or {"shift": False, "ctrl": False, "alt": False, "meta": False},
        }
        for cb in list(self._click_callbacks):
            try:
                cb(click)
            except Exception:
                logging.getLogger(__name__).exception("Error in object click callback")

    # === Move / rotate gizmo ===

    def enable_move_gizmo(
        self,
        id: Optional[str] = None,
        *,
        mode: str = "translate",
        translate_snap: float = 1.0,
        translate_snap_relative: bool = False,
        rotate_snap_deg: float = 15.0,
        click_select: bool = True,
        snap_default: bool = False,
        color: Optional[int] = None,
        hover_color: Optional[int] = None,
        scale: Optional[float] = None,
    ) -> None:
        """Show an interactive move/rotate gizmo for transforming objects.

        The gizmo is built on three.js ``TransformControls``. Once enabled,
        **hold the rotate key** while dragging to rotate (otherwise it
        translates), and **hold the snap key** to snap — translations to a
        ``translate_snap`` grid, rotations to ``rotate_snap_deg`` increments.
        The rotate key is Alt and the snap key Shift, except on Windows, where
        they are Shift and Ctrl (a bare Alt press there moves focus to the
        browser's menu bar). Snapping is sampled live, so the snap key can be
        toggled mid-drag.

        With ``translate_snap_relative=True`` the translation snap quantises the
        drag *delta* from the grab-time position (so an item at ``347`` nudged a
        step lands at ``447``, not on the nearest absolute grid line), and is
        applied on every drag frame rather than only while the snap key is held. The
        native absolute Shift-to-snap grid is suppressed in this mode. The step is
        applied in the target's *local* frame (its parent's axes); for a target
        whose parent is identity or translation-only — the common case — that is
        the world grid.

        Selection (which object the gizmo manipulates):

        - Pass ``id`` to attach the gizmo to that object immediately.
        - With ``click_select=True`` (default), clicking any object in the
          viewer attaches the gizmo to it.

        As the user drags, the object's new transform is sent back to every
        callback registered with :meth:`on_object_move` (throttled while
        dragging, plus a final report on release). The enabled state is re-sent
        automatically if the browser reconnects.

        Args:
            id: Object id to attach to immediately, or ``None`` to wait for a
                click (when ``click_select`` is on).
            mode: Initial mode, ``"translate"`` (default) or ``"rotate"``.
                The rotate key overrides this live while held.
            translate_snap: Grid size (world units) used while the snap key is held
                (or always, when ``translate_snap_relative`` is set). Must be a
                positive, finite number.
            translate_snap_relative: When ``True``, snap the drag delta relative
                to the grab-time position instead of an absolute world grid, and
                apply it on every drag frame (not only while the snap key is held).
            rotate_snap_deg: Rotation increment in degrees used while the snap
                key is held. Must be a positive, finite number.
            click_select: When ``True`` (default), clicking an object attaches
                the gizmo to it.
            snap_default: When ``True``, snap is the resting state and holding
                the snap key moves freely (the inverse of the default free / key-to-snap).
            color: Override the gizmo's per-axis palette with one colour for
                every axis/plane. ``None`` (default) keeps the distinct X/Y/Z
                palette (matching the corner view gimbal).
            hover_color: Override the colour a handle turns while
                hovered/dragging. ``None`` (default) auto-derives a lightened
                variant of its base colour.
            scale: Multiplier on the gizmo's constant on-screen size (handles
                and pick areas scale together). ``None`` keeps the current
                size (``1.0`` initially).

        Raises:
            ValueError: For an unknown ``mode`` or non-positive / non-finite
                snap or scale values.
        """
        if mode not in _ALLOWED_GIZMO_MODES:
            allowed = ", ".join(sorted(_ALLOWED_GIZMO_MODES))
            raise ValueError(f"mode must be one of: {allowed} (got {mode!r})")
        ts = _validate_finite("translate_snap", translate_snap)
        rs = _validate_finite("rotate_snap_deg", rotate_snap_deg)
        if ts is None or ts <= 0:
            raise ValueError(
                f"translate_snap must be a positive number (got {translate_snap!r})"
            )
        if rs is None or rs <= 0:
            raise ValueError(
                f"rotate_snap_deg must be a positive number (got {rotate_snap_deg!r})"
            )
        if scale is None:
            # Keep the size from an earlier enable, so a reconnect replays it.
            scale = (self._move_gizmo or {}).get("scale")
        else:
            scale = _validate_finite("scale", scale)
            if scale <= 0:
                raise ValueError(f"scale must be > 0 (got {scale!r})")
        self._move_gizmo = {
            "type": "set_move_gizmo",
            "enabled": True,
            "id": id,
            "mode": mode,
            "translateSnap": ts,
            "translateSnapRelative": bool(translate_snap_relative),
            "rotateSnap": math.radians(rs),
            "clickSelect": bool(click_select),
            "snapDefault": bool(snap_default),
            "color": color,
            "hoverColor": hover_color,
        }
        if scale is not None:
            self._move_gizmo["scale"] = scale
        if self._ws is not None:
            self._send(self._move_gizmo)

    def disable_move_gizmo(self) -> None:
        """Turn off the whole move/rotate gizmo subsystem.

        Detaches the interactive gizmo and removes any pinned gizmos (added with
        :meth:`add_gizmo`). Registered callbacks are left in place; call
        :meth:`enable_move_gizmo`, :meth:`add_gizmo`, or :meth:`on_object_move`
        again to resume.
        """
        self._move_gizmo = None
        self._gizmo_axes = None  # viewer resets axes to all-true on detach
        self._gizmos = []  # the viewer's disable() also clears pinned gizmos
        if self._ws is not None:
            self._send({"type": "set_move_gizmo", "enabled": False})

    def add_gizmo(
        self,
        id: str,
        *,
        x: bool = True,
        y: bool = True,
        z: bool = True,
        translate: Optional[GizmoAxisMask] = None,
        rotate: Optional[GizmoAxisMask] = None,
        mode: str = "translate",
        space: str = "world",
        snap_default: bool = False,
        color: Optional[int] = None,
        hover_color: Optional[int] = None,
        scale: float = 1.0,
    ) -> None:
        """Pin a persistent move/rotate gizmo to object ``id``.

        Unlike :meth:`enable_move_gizmo` (a single interactive gizmo you attach by
        clicking or by ``id``), every call here adds *another* gizmo, so several
        objects can each carry their own manipulator at once — for example a
        1-axis rail, an in-plane slider, and a free gizmo on three different
        objects. The ``x``/``y``/``z`` flags constrain which axes the gizmo
        exposes (same meaning as :meth:`set_gizmo_axes`):

        - ``x=False, y=False, z=True`` → a single Z-axis arrow (1-DOF rail).
        - ``x=True, y=True, z=False`` → X and Y arrows plus the XY plane chip
          (2-DOF in-plane drag).
        - all ``True`` (default) → the full 3-DOF gizmo.

        As with the interactive gizmo, dragging reports the new transform to every
        callback registered with :meth:`on_object_move`, holding the rotate key rotates, and a
        translucent ghost marks the start pose until release. By default the gizmo
        moves freely and holding the snap key snaps; pass ``snap_default=True`` to flip
        that — snap becomes the resting state and holding the key releases it for free
        placement. Pinned gizmos are re-created automatically if the browser
        reconnects, and are removed by :meth:`clear_gizmos`,
        :meth:`disable_move_gizmo`, or clearing the scene.

        The snap *step* (and rotation increment) come from the interactive gizmo's
        configuration, so call :meth:`enable_move_gizmo` with ``translate_snap`` /
        ``rotate_snap_deg`` to size the grid; ``snap_default`` only controls whether
        snapping is on by default for this gizmo.

        Args:
            id: Object id to attach the gizmo to (must already exist in the scene).
            x: Expose the X axis handle (default ``True``).
            y: Expose the Y axis handle (default ``True``).
            z: Expose the Z axis handle (default ``True``).
            translate: Optional axis mask for the translate arrows only,
                replacing ``x``/``y``/``z`` in translate mode (see
                :meth:`set_gizmo_axes`).
            rotate: Optional axis mask for the rotate rings only, replacing
                ``x``/``y``/``z`` in rotate mode.
            mode: Base mode, ``"translate"`` (default) or ``"rotate"``. The
                rotate key overrides this live while held.
            space: Handle orientation, ``"world"`` (default — axes stay aligned
                to the world) or ``"local"`` (the gizmo turns with the object's
                own rotation, so the arrows follow a tilted object).
            snap_default: When ``True``, snap is the resting state (and the snap key
                moves freely) instead of the default free-with-key-to-snap.
            color: Override this gizmo's per-axis palette with one colour for
                every axis/plane (see :meth:`enable_move_gizmo`).
            hover_color: Override the colour this gizmo's handles turn while
                hovered/dragging (see :meth:`enable_move_gizmo`).
            scale: Multiplier on the gizmo's constant on-screen size (handles
                and pick areas scale together). ``1.0`` (default) is the
                standard size.

        Raises:
            ValueError: For an unknown ``mode`` or ``space``, a malformed
                ``translate``/``rotate`` mask, or a ``scale`` that is not a
                finite number above zero.
        """
        if mode not in _ALLOWED_GIZMO_MODES:
            allowed = ", ".join(sorted(_ALLOWED_GIZMO_MODES))
            raise ValueError(f"mode must be one of: {allowed} (got {mode!r})")
        if space not in _ALLOWED_GIZMO_SPACES:
            allowed = ", ".join(sorted(_ALLOWED_GIZMO_SPACES))
            raise ValueError(f"space must be one of: {allowed} (got {space!r})")
        scale = _validate_finite("scale", scale)
        if scale <= 0:
            raise ValueError(f"scale must be > 0 (got {scale!r})")
        spec = {
            "type": "add_gizmo",
            "id": id,
            **_gizmo_axes_fields(x, y, z, translate, rotate),
            "mode": mode,
            "space": space,
            "snapDefault": bool(snap_default),
            "scale": scale,
            "color": color,
            "hoverColor": hover_color,
        }
        self._gizmos.append(spec)
        if self._ws is not None:
            self._send(spec)

    def clear_gizmos(self) -> None:
        """Remove every pinned gizmo added with :meth:`add_gizmo`.

        The interactive gizmo (:meth:`enable_move_gizmo`) is unaffected.
        """
        self._gizmos = []
        if self._ws is not None:
            self._send({"type": "clear_gizmos"})

    def set_gizmo_axes(
        self,
        *,
        x: bool = True,
        y: bool = True,
        z: bool = True,
        translate: Optional[GizmoAxisMask] = None,
        rotate: Optional[GizmoAxisMask] = None,
    ) -> None:
        """Constrain which axes the move gizmo exposes (translate arrows / rotate
        rings).

        Useful for single-axis manipulators — e.g. ``set_gizmo_axes(x=False,
        y=False, z=True)`` for a vertical rail. An axis passed ``False`` is
        hidden; the default (all ``True``) shows every axis, so calling
        :meth:`set_gizmo_axes` with no arguments restores the full gizmo.

        ``x``/``y``/``z`` govern the translate arrows and the rotate rings
        together. To constrain one mode alone, pass ``translate`` or ``rotate``:
        that mask replaces ``x``/``y``/``z`` for its mode. For example
        ``set_gizmo_axes(rotate={"z": False})`` keeps all three arrows and the
        X/Y rings but hides the Z ring, for a rotation that is derived rather
        than dragged. The mask follows the live mode, so it also holds while the
        rotate key switches the gizmo to rotate.

        The constraint applies to whichever object the gizmo is (or becomes)
        attached to, and is re-sent automatically if the browser reconnects. The
        viewer resets to all-axes whenever the gizmo detaches (target deleted,
        scene cleared, or :meth:`disable_move_gizmo`), so re-apply it after a new
        attach if needed.

        Args:
            x: Show the X axis handle (default ``True``).
            y: Show the Y axis handle (default ``True``).
            z: Show the Z axis handle (default ``True``).
            translate: Optional mask for translate mode only: a dict of
                ``x``/``y``/``z`` flags (an omitted key shows that axis) or a
                3-sequence of bools.
            rotate: Optional mask for rotate mode only, same forms as
                ``translate``.

        Raises:
            ValueError: For a malformed ``translate``/``rotate`` mask.
        """
        self._gizmo_axes = {
            "type": "set_gizmo_axes",
            **_gizmo_axes_fields(x, y, z, translate, rotate),
        }
        if self._ws is not None:
            self._send(self._gizmo_axes)

    def on_object_move(self, callback) -> None:
        """Register a callback fired while the user drags an object with the
        gizmo.

        If no gizmo is configured yet — neither the interactive gizmo
        (:meth:`enable_move_gizmo`) nor any pinned gizmo (:meth:`add_gizmo`) — this
        also turns on the interactive click-select gizmo so there is something to
        drag. When pinned gizmos are already present, it just registers the
        callback (those gizmos report through it).

        The callback receives one dict argument with keys:

        - ``id`` — id of the moved object.
        - ``position`` — ``[x, y, z]`` local position.
        - ``quaternion`` — ``[x, y, z, w]`` local rotation.
        - ``scale`` — ``[x, y, z]`` local scale.
        - ``matrix`` — the object's 16-element local matrix (column-major).
        - ``position_start`` — ``[x, y, z]`` local position captured at
          drag-start (the grab-time pose).
        - ``quaternion_start`` — ``[x, y, z, w]`` local rotation at drag-start.
        - ``mode`` — the *effective* mode of this drag: ``"translate"``,
          ``"rotate"`` or ``"scale"``. Read off the live control, so a
          momentary rotate-key override reports ``"rotate"`` even though
          the gizmo's base mode is still translate — branch on this (not on
          the mode you configured) when interpreting the drag.
        - ``phase`` — ``"move"`` during a drag, ``"end"`` on release, or ``"cancel"``
          with the restored grab-time pose after an interrupted drag.

        It runs on the client's WebSocket callback thread, so keep it short; it
        is safe to call other viewer methods from within it.

        Args:
            callback: A callable ``callback(move: dict) -> None``.
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._move_callbacks.append(callback)
        if self._move_gizmo is None and not self._gizmos:
            self.enable_move_gizmo()

    def _dispatch_object_move(self, data: dict) -> None:
        """Deliver an incoming ``transform_gizmo`` message to registered callbacks."""
        move = {
            "id": data.get("id"),
            "position": data.get("position"),
            "quaternion": data.get("quaternion"),
            "scale": data.get("scale"),
            "matrix": data.get("matrix"),
            "position_start": data.get("positionStart"),
            "quaternion_start": data.get("quaternionStart"),
            "mode": data.get("mode"),
            "phase": data.get("phase"),
        }
        for cb in list(self._move_callbacks):
            try:
                cb(move)
            except Exception:
                logging.getLogger(__name__).exception("Error in object move callback")

    def add_axis_control(
        self,
        id: str,
        *,
        target_id: str,
        axis: Literal["x", "y", "z"],
        kind: Literal["rotary", "rotary_unlimited", "linear", "linear_unlimited"],
        value: float,
        min: Optional[float] = None,
        max: Optional[float] = None,
        color: int = 0xFFFFFF,
        hover_color: Optional[int] = None,
        radius: Optional[float] = None,
        bbox_source_id: Optional[str] = None,
        window: float = 1.0,
        pick_radius_px: Optional[float] = None,
    ) -> None:
        """Show a rotary or linear range control: a line spanning the axis's
        range of motion with a short, 4x-thicker section of the same line
        marking the current value (a small arc for rotary, a short segment
        for linear). The handle and the guide line always share one colour
        pair; only the handle is draggable/hoverable.

        The handle is hit-tested in screen pixels: a press counts when it lands
        within ``pick_radius_px`` CSS pixels of the drawn handle, so the hit
        area stays the size of the handle at any zoom. The default is half the
        handle's width plus 5 px (14 px for a touch press). Where a move-gizmo
        handle is under the pointer the gizmo takes the press and the hover.

        Anchored every render frame at ``target_id``'s live world pivot,
        oriented along its local ``axis`` — a moving target (a jog, a drag)
        carries the control with it for free, the same "read the live
        transform, don't push a pose" approach as :meth:`bind_clip`.

        ``kind``:

        - ``"rotary"`` — an arc from ``min`` to ``max`` radians, at ``radius``.
          A range of a full turn or more draws one closed circle; the value
          still spans (and is clamped to) the whole range.
        - ``"rotary_unlimited"`` — a full circle at ``radius``; ``min``/``max``
          are ignored, and dragging can turn past ±180° (the value keeps
          accumulating rather than wrapping).
        - ``"linear"`` — a segment from ``min`` to ``max`` metres along the axis.
        - ``"linear_unlimited"`` — a segment spanning ``value - window`` to
          ``value + window``, which re-centres on every value change so the
          visible window always follows the handle; ``min``/``max`` are ignored.

        ``radius`` (rotary only) is required unless ``bbox_source_id`` is
        given, in which case it defaults to half the world-space diagonal of
        that object's bounding box, projected onto the plane perpendicular to
        ``axis`` (dropping the along-axis extent) — a size that scales with
        whatever component the control is drawn around.

        ``hover_color`` overrides the tint used while hovering/dragging;
        omit it to auto-derive a lightened variant of ``color``.

        Dragging the handle reports ``{id, value, phase}`` to every callback
        registered with :meth:`on_axis_control_change`, throttled during the
        drag (``"move"``) with a final unthrottled report on release
        (``"end"``) — same shape as :meth:`on_object_move`. The new value is
        applied locally by the viewer immediately (optimistic, like the move
        gizmo); call :meth:`update_axis_control` to correct it from Python if
        the caller's own model disagrees (e.g. a value outside a coupled
        joint's real range).

        Raises:
            ValueError: For an unknown ``axis`` or ``kind``, a non-finite
                number, a bounded ``kind`` without ``min``/``max`` or with
                ``min > max``, or a ``radius``/``window``/``pick_radius_px``
                that is not above zero.
        """
        if axis not in _ALLOWED_AXIS_CONTROL_AXES:
            allowed = ", ".join(sorted(_ALLOWED_AXIS_CONTROL_AXES))
            raise ValueError(f"axis must be one of: {allowed} (got {axis!r})")
        if kind not in _ALLOWED_AXIS_CONTROL_KINDS:
            allowed = ", ".join(sorted(_ALLOWED_AXIS_CONTROL_KINDS))
            raise ValueError(f"kind must be one of: {allowed} (got {kind!r})")
        value = _validate_finite("value", value)
        min = _validate_finite("min", min)
        max = _validate_finite("max", max)
        if kind in ("rotary", "linear"):
            if min is None or max is None:
                raise ValueError(f"kind={kind!r} needs both min and max")
            if min > max:
                raise ValueError(f"min must be <= max (got {min} > {max})")
        radius = _validate_finite("radius", radius)
        if radius is not None and radius <= 0:
            raise ValueError(f"radius must be > 0 (got {radius!r})")
        window = _validate_finite("window", window)
        if window <= 0:
            raise ValueError(f"window must be > 0 (got {window!r})")
        pick_radius_px = _validate_pick_radius_px(pick_radius_px)
        spec = {
            "type": "add_axis_control",
            "id": id,
            "target_id": target_id,
            "axis": axis,
            "kind": kind,
            "value": value,
            "min": min,
            "max": max,
            "color": color,
            "hover_color": hover_color,
            "radius": radius,
            "bbox_source_id": bbox_source_id,
            "window": window,
            "pick_radius_px": pick_radius_px,
        }
        self._axis_controls[id] = spec
        if self._ws is not None:
            self._send(spec)

    def update_axis_control(
        self,
        id: str,
        *,
        value: Optional[float] = None,
        min: Optional[float] = None,
        max: Optional[float] = None,
        color: Optional[int] = None,
        hover_color: Optional[int] = None,
        pick_radius_px: Optional[float] = None,
    ) -> None:
        """Update a control added with :meth:`add_axis_control` — its value,
        range, colour and/or pick radius. Only the given fields change; the rest keep
        their last value. Passing ``color`` without ``hover_color``
        re-derives the hover tint from the new ``color``.

        Raises:
            ValueError: If ``id`` was never added with :meth:`add_axis_control`.
            ValueError: For a non-finite number, a resulting ``min > max``, or
                a ``pick_radius_px`` that is not above zero.
        """
        spec = self._axis_controls.get(id)
        if spec is None:
            raise ValueError(f"no axis control {id!r}")
        pick_radius_px = _validate_pick_radius_px(pick_radius_px)
        value = _validate_finite("value", value)
        min = _validate_finite("min", min)
        max = _validate_finite("max", max)
        new_min = spec["min"] if min is None else min
        new_max = spec["max"] if max is None else max
        if new_min is not None and new_max is not None and new_min > new_max:
            raise ValueError(f"min must be <= max (got {new_min} > {new_max})")
        if value is not None:
            spec["value"] = value
        if min is not None:
            spec["min"] = min
        if max is not None:
            spec["max"] = max
        if color is not None:
            spec["color"] = color
        if hover_color is not None:
            spec["hover_color"] = hover_color
        if pick_radius_px is not None:
            spec["pick_radius_px"] = pick_radius_px
        if self._ws is not None:
            self._send(
                {
                    "type": "update_axis_control",
                    "id": id,
                    "value": value,
                    "min": min,
                    "max": max,
                    "color": color,
                    "hover_color": hover_color,
                    "pick_radius_px": pick_radius_px,
                }
            )

    def remove_axis_control(self, id: str) -> None:
        """Remove a control added with :meth:`add_axis_control`. A no-op if
        ``id`` doesn't exist."""
        self._axis_controls.pop(id, None)
        if self._ws is not None:
            self._send({"type": "remove_axis_control", "id": id})

    # === Dimension annotations ===

    def add_dimension(
        self,
        id: str,
        *,
        p1: List[float],
        p2: List[float],
        draw_origin: Optional[List[float]] = None,
        direction: Union[str, List[float], None] = "XYZ",
        color: Optional[int] = None,
        label: Optional[str] = None,
    ) -> None:
        """Add (or replace) a linear dimension between ``p1`` and ``p2``.

        ``direction`` names the measured axes: ``"X"``, ``"Y"``, ``"Z"``,
        ``"XY"``, ``"XZ"``, ``"YZ"`` or ``"XYZ"``. The value is the length of
        ``p2 - p1`` with the other components zeroed, so ``"X"`` is ``|dx|``
        and ``"XYZ"`` the true distance. A vector ``[x, y, z]`` measures along
        it instead, and ``None`` is the true distance. The dimension line runs
        along that direction through ``draw_origin``, where the label sits, and
        the extension lines, arrowheads and label all lie on the plane through
        the three points. Without ``draw_origin`` the line runs through the
        midpoint of the points on the plane that faces the camera best. Lines, arrows and label keep a constant screen size and
        draw over the scene. ``label`` replaces the formatted value.

        Dimensions are annotations, not scene objects: :meth:`clear` leaves
        them, :meth:`clear_dimensions` removes them, and a reconnect re-adds
        them.

        Raises:
            ValueError: For a point that is not 3 finite numbers or an unknown
                ``direction`` (a vector must be 3 finite numbers, not all zero).
        """
        spec = {
            "type": "add_dimension",
            "id": id,
            "p1": _validate_point3("p1", p1),
            "p2": _validate_point3("p2", p2),
            "draw_origin": None
            if draw_origin is None
            else _validate_point3("draw_origin", draw_origin),
            "direction": _normalize_dimension_direction(direction),
            "color": color,
            "label": label,
        }
        self._dimensions[id] = spec
        if self._ws is not None:
            self._send(spec)

    def add_point_annotation(
        self,
        id: str,
        *,
        position: List[float],
        color: Optional[int] = None,
        label: Optional[str] = None,
    ) -> None:
        """Add (or replace) a point annotation: a fixed-size marker at
        ``position`` with an optional ``label`` beside it.

        Points share the dimension layer: :meth:`remove_dimension`,
        :meth:`clear_dimensions` and :meth:`set_dimension_display` apply to
        them (``"in_view"`` always draws a point), and a reconnect re-adds them.

        Raises:
            ValueError: For a position that is not 3 finite numbers.
        """
        spec = {
            "type": "add_point_annotation",
            "id": id,
            "position": _validate_point3("position", position),
            "color": color,
            "label": label,
        }
        self._dimensions[id] = spec
        if self._ws is not None:
            self._send(spec)

    def add_polyline_annotation(
        self,
        id: str,
        *,
        points: List[List[float]],
        closed: bool = False,
        color: Optional[int] = None,
    ) -> None:
        """Add (or replace) a polyline annotation through ``points`` (two or
        more), joined back to the first when ``closed``. Drawn at a constant
        screen width over the scene.

        Polylines share the dimension layer like points do; under
        ``"in_view"`` a planar polyline draws only while its plane faces the
        camera.

        Raises:
            ValueError: For fewer than two points or a point that is not 3
                finite numbers.
        """
        pts = [_validate_point3(f"points[{i}]", p) for i, p in enumerate(points)]
        if len(pts) < 2:
            raise ValueError(f"points must hold two or more points (got {len(pts)})")
        spec = {
            "type": "add_polyline_annotation",
            "id": id,
            "points": pts,
            "closed": bool(closed),
            "color": color,
        }
        self._dimensions[id] = spec
        if self._ws is not None:
            self._send(spec)

    def remove_dimension(self, id: str) -> None:
        """Remove a dimension, point or polyline annotation. A no-op if
        ``id`` doesn't exist."""
        self._dimensions.pop(id, None)
        if self._ws is not None:
            self._send({"type": "remove_dimension", "id": id})

    def clear_dimensions(self) -> None:
        """Remove every annotation: dimensions, points and polylines."""
        self._dimensions = {}
        if self._ws is not None:
            self._send({"type": "clear_dimensions"})

    def set_dimension_display(self, mode: str) -> None:
        """Which dimensions draw: ``"all"``, ``"in_view"`` (only those whose
        plane faces the camera, within the in-view tolerance) or ``"none"``.
        Re-sent on reconnect."""
        normalized = str(mode).lower().replace("-", "_")
        if normalized not in _ALLOWED_DIMENSION_DISPLAYS:
            allowed = ", ".join(sorted(_ALLOWED_DIMENSION_DISPLAYS))
            raise ValueError(f"mode must be one of: {allowed} (got {mode!r})")
        self._dimension_display = normalized
        if self._ws is not None:
            self._send({"type": "set_dimension_display", "mode": normalized})

    def set_dimension_format(
        self,
        *,
        unit_scale: Optional[float] = None,
        decimals: Optional[int] = None,
        unit: Optional[str] = None,
        in_view_tolerance_deg: Optional[float] = None,
        text_height: Optional[float] = None,
    ) -> None:
        """Label format for every dimension: the scene-unit value times
        ``unit_scale`` (``1000`` shows metres as mm), with ``decimals`` places
        and a ``unit`` suffix. ``in_view_tolerance_deg`` is the angle between
        the view direction and a dimension's plane normal that ``"in_view"``
        still draws (default 10). ``text_height`` is the dimension glyph height
        in scene units (default 0.1): a dimension is a world-space object, so
        its label, arrowheads and gaps scale with the view like geometry.
        Omitted fields keep their current value.
        Re-sent on reconnect."""
        unit_scale = _validate_finite("unit_scale", unit_scale)
        tol = _validate_finite("in_view_tolerance_deg", in_view_tolerance_deg)
        if tol is not None and tol <= 0:
            raise ValueError(f"in_view_tolerance_deg must be > 0 (got {tol!r})")
        text_height = _validate_finite("text_height", text_height)
        if text_height is not None and text_height <= 0:
            raise ValueError(f"text_height must be > 0 (got {text_height!r})")
        if decimals is not None and (
            int(decimals) != decimals or not 0 <= decimals <= 6
        ):
            raise ValueError(f"decimals must be an integer in 0..6 (got {decimals!r})")
        msg = dict(self._dimension_format or {"type": "set_dimension_format"})
        for key, value in (
            ("unit_scale", unit_scale),
            ("decimals", decimals),
            ("unit", unit),
            ("in_view_tolerance_deg", tol),
            ("text_height", text_height),
        ):
            if value is not None:
                msg[key] = value
        self._dimension_format = msg
        if self._ws is not None:
            self._send(msg)

    def start_dimension_tool(
        self, *, plane_origin: Optional[List[float]] = None, color: Optional[int] = None
    ) -> None:
        """Start the interactive dimension tool in the browser: click the first
        point, click the second, then move to place the label and click. Points
        land on the camera-facing plane through ``plane_origin`` (default the
        world origin); the second point snaps onto an axis line through the
        first. Esc cancels.

        The result goes to every :meth:`on_dimension_create` callback; the tool
        does not add it, so call :meth:`add_dimension` to keep it."""
        msg: dict = {"type": "start_dimension_tool", "color": color}
        if plane_origin is not None:
            msg["plane_origin"] = _validate_point3("plane_origin", plane_origin)
        self._send(msg)

    def cancel_dimension_tool(self) -> None:
        """End an active dimension tool without creating anything."""
        self._send({"type": "cancel_dimension_tool"})

    def on_dimension_create(self, callback) -> None:
        """Register a callback for the dimension tool.

        It receives one dict: ``{"event": "created", "p1", "p2",
        "draw_origin", "direction", "value"}`` when the operator places a
        dimension, or ``{"event": "cancelled"}`` when the tool ends without
        one. Runs on the client's WebSocket callback thread.
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._dimension_callbacks.append(callback)

    def _dispatch_dimension_event(self, data: dict) -> None:
        if data.get("type") == "dimension_created":
            event = {
                "event": "created",
                "p1": data.get("p1"),
                "p2": data.get("p2"),
                "draw_origin": data.get("draw_origin"),
                "direction": data.get("direction"),
                "value": data.get("value"),
            }
        else:
            event = {"event": "cancelled"}
        for cb in list(self._dimension_callbacks):
            try:
                cb(event)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Error in dimension tool callback"
                )

    def on_axis_control_change(self, callback) -> None:
        """Register a callback fired while the user drags an axis control's
        sphere.

        The callback receives one dict argument with keys ``id``, ``value``
        and ``phase`` (``"move"`` mid-drag, ``"end"`` on release) — see
        :meth:`add_axis_control`. It runs on the client's WebSocket receive
        thread, so keep it short.

        Args:
            callback: A callable ``callback(change: dict) -> None``.
        """
        if not callable(callback):
            raise TypeError("callback must be callable")
        self._axis_control_callbacks.append(callback)

    def _dispatch_axis_control_change(self, data: dict) -> None:
        """Deliver an incoming ``axis_control_change`` message to registered
        callbacks, and keep the stored spec's value in sync so a reconnect
        re-adds the control at wherever the user last dragged it to."""
        spec = self._axis_controls.get(data.get("id"))
        if spec is not None and data.get("value") is not None:
            spec["value"] = data["value"]
        change = {
            "id": data.get("id"),
            "value": data.get("value"),
            "phase": data.get("phase"),
        }
        for cb in list(self._axis_control_callbacks):
            try:
                cb(change)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Error in axis control change callback"
                )

    def clear(self) -> None:
        """Clear all objects from the scene."""
        # Pinned gizmos target now-removed objects; the viewer drops them on a
        # scene clear, so forget them here too (else a reconnect would re-pin them
        # to ids that no longer exist).
        self._gizmos = []
        # Axis controls and clip bindings likewise target now-removed objects.
        self._axis_controls = {}
        self._clip_bindings = {}
        self._kinematic_chains = {}
        self._joint_poses = {}
        for cloud_id in list(self._points_lod):
            self._release_points_lod(cloud_id)
        # Flat clouds are gone from the viewer too, so an append after a
        # clear must raise rather than land on nothing — and their retained
        # append blobs can never be fetched again, so drop them with the state.
        self._points_flat.clear()
        self._usd_children.clear()
        self._drop_append_blobs()
        self._send({"type": "clear_scene"})

    # === Animation ===

    def load_animation(
        self,
        animation,
        *,
        restart: bool = False,
        autoplay: bool = True,
        initial_time: Optional[Union[float, Literal["end"]]] = None,
        loop: Optional[bool] = None,
    ) -> None:
        """
        Load an animation for playback in the viewer.

        Uses binary transfer for bulk channels (transforms, draw_ranges,
        colors, visibility, etc.) with JSON for sparse per-frame metadata
        (clip_times, or any channel without a binary version).

        First load (no animation currently loaded) sets the playhead to
        t=0 — or ``initial_time`` if provided — and installs camera-tracking
        from the new animation's metadata; whether playback starts
        immediately is governed by ``autoplay`` (default ``True``).
        Subsequent loads (an animation is already loaded) preserve the
        current playhead time (clamped to the new duration), play state,
        and camera-tracking — only the underlying frame data is swapped.
        Pass ``restart=True`` to force the first-load behavior on a swap;
        ``autoplay`` still controls play/paused on restart, and
        ``initial_time`` is applied as the restart playhead.

        Args:
            animation: Animation object with pre-computed frames
            restart: If True, reset to t=0 and re-install camera-tracking
                from the animation's metadata, even when an animation is
                already loaded. Play/paused state on restart is governed
                by ``autoplay``.
            autoplay: Controls whether playback starts immediately or the
                animation loads paused on first-load and on a restart.
                Has no effect on a swap without ``restart`` (the prior
                play state is preserved regardless).
            initial_time: Playhead position (seconds) on first load or
                restart. Pass a number to land at a specific time
                (clamped to ``[0, duration]``), or the string ``"end"``
                to land at ``duration``. Combine with ``autoplay=False``
                for "paused at completion". Ignored on a swap (a load
                while an animation is already loaded, without ``restart``).
            loop: If provided, overrides the animation's baked-in
                ``loop`` flag for this load. ``True`` enables looping;
                ``False`` disables (playback holds at ``duration`` when
                it reaches the end). Omit (or pass ``None``) to use
                ``animation.loop``.

        Example:
            frames = []
            for t in np.linspace(0, 10, 300):
                frames.append(Frame(
                    time=t,
                    transforms=model.get_transforms(compute_joints(t)),
                    colors=compute_colors(t),
                ))
            animation = Animation(frames=frames, loop=True)
            viewer.load_animation(animation)

            # Land at completion, paused, non-looping (simulated toolpath).
            viewer.load_animation(
                animation, autoplay=False, initial_time="end", loop=False
            )
        """
        if initial_time is not None and not (
            initial_time == "end"
            or (
                isinstance(initial_time, (int, float))
                and not isinstance(initial_time, bool)
                and math.isfinite(initial_time)
            )
        ):
            raise ValueError(
                f"initial_time must be a finite number or the string 'end', "
                f"got {initial_time!r}"
            )
        if loop is not None and not isinstance(loop, bool):
            raise ValueError(f"loop must be a bool or None, got {loop!r}")
        # Determine frame count and times
        if animation._frame_times is not None:
            n_frames = len(animation._frame_times)
            frame_times = animation._frame_times.tolist()
        else:
            n_frames = len(animation.frames)
            frame_times = [f.time for f in animation.frames]

        # Collect channels — copy list so we don't mutate the Animation object
        channels = list(animation._channels)
        binary_channel_names = {ch.name for ch in channels}

        # If frames have transforms but no binary transforms channel, build one
        if "transforms" not in binary_channel_names and animation.frames:
            all_ids = (
                list(animation.frames[0].transforms.keys()) if n_frames > 0 else []
            )
            id_set = set(all_ids)
            for frame in animation.frames[1:]:
                for obj_id in frame.transforms:
                    if obj_id not in id_set:
                        all_ids.append(obj_id)
                        id_set.add(obj_id)

            n_objects = len(all_ids)

            # Fast path: uniform keys across all frames
            first_keys = (
                list(animation.frames[0].transforms.keys()) if n_frames > 0 else []
            )
            uniform = len(first_keys) == n_objects and all(
                list(f.transforms.keys()) == first_keys for f in animation.frames
            )

            if uniform:
                transform_data = np.array(
                    [list(f.transforms.values()) for f in animation.frames],
                    dtype=np.float32,
                )
            else:
                identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
                id_to_idx = {obj_id: i for i, obj_id in enumerate(all_ids)}
                transform_data = np.tile(
                    np.array(identity, dtype=np.float32), (n_frames, n_objects, 1)
                )
                for fi, frame in enumerate(animation.frames):
                    for obj_id, matrix in frame.transforms.items():
                        transform_data[fi, id_to_idx[obj_id], :] = matrix

            from .animation import AnimationChannel

            channels.append(
                AnimationChannel(
                    name="transforms",
                    ids=list(all_ids),
                    data=transform_data,
                    dtype="float32",
                    stride=16,
                    metadata=None,
                )
            )
            binary_channel_names.add("transforms")

        # Build sparse channel metadata from Frame objects (skip binary channels)
        frames_meta = []
        for fi, frame in enumerate(animation.frames):
            meta = {}
            if frame.colors and "colors" not in binary_channel_names:
                meta["colors"] = frame.colors
            if frame.visibility and "visibility" not in binary_channel_names:
                meta["visibility"] = frame.visibility
            if frame.opacity and "opacity" not in binary_channel_names:
                meta["opacity"] = frame.opacity
            if frame.clip_times and "clip_times" not in binary_channel_names:
                meta["clip_times"] = frame.clip_times
            if frame.draw_ranges and "draw_ranges" not in binary_channel_names:
                meta["draw_ranges"] = frame.draw_ranges
            if frame.point_times and "point_times" not in binary_channel_names:
                meta["point_times"] = frame.point_times
            if meta:
                meta["index"] = fi
                frames_meta.append(meta)

        # Warn if large JSON frames_meta could be replaced by binary channels
        meta_entry_count = sum(
            sum(len(v) for k, v in meta.items() if k != "index" and isinstance(v, dict))
            for meta in frames_meta
        )
        if meta_entry_count > 10_000:
            logger = logging.getLogger(__name__)
            logger.info(
                "Animation has %d JSON per-frame entries in frames_meta. "
                "Consider using animation.add_channel() for colors/visibility/"
                "opacity/draw_ranges/clip_times for much faster serialization.",
                meta_entry_count,
            )

        # Build binary payload from channels
        # Sort by dtype byte size descending (float64 first, then
        # float32/uint32, uint8 last) so every channel's byte offset is a
        # multiple of its element size — Float64Array views require 8-byte
        # alignment in the browser.
        dtype_bytes = {"float64": 8, "float32": 4, "uint32": 4, "uint8": 1}
        sorted_channels = sorted(channels, key=lambda ch: -dtype_bytes[ch.dtype])
        np_dtypes = {
            "float64": np.float64,
            "float32": np.float32,
            "uint32": np.uint32,
            "uint8": np.uint8,
        }

        binary_parts = []
        channel_manifest = []
        for ch in sorted_channels:
            packed = np.ascontiguousarray(ch.data, dtype=np_dtypes[ch.dtype]).tobytes()
            binary_parts.append(packed)
            entry = {
                "name": ch.name,
                "ids": ch.ids,
                "dtype": ch.dtype,
                "stride": ch.stride,
            }
            if ch.metadata:
                entry.update(ch.metadata)
            # Per-channel interpolation, set explicitly on the Python side.
            # Overwrites any stray metadata key so wire semantics stay
            # authoritative.
            entry["interpolation"] = ch.interpolation
            channel_manifest.append(entry)

        binary_payload = b"".join(binary_parts)

        # Serve binary via HTTP (fast native transfer) instead of WebSocket
        # Clear old animation blobs in-place (keep object blobs like polylines/meshes)
        for k in [k for k in self._blob_store if k.startswith("/animation_")]:
            del self._blob_store[k]
        blob_key = f"/animation_{uuid.uuid4().hex}"
        self._blob_store[blob_key] = binary_payload
        blob_url = f"http://{_url_host(self.host)}:{self._http_port}{blob_key}"

        # Binary-channel animations skip reconnect replay — storing hundreds of MB
        # of typed arrays for re-send isn't worthwhile; the user re-runs the script.
        # Frame-based (JSON) animations are small enough to store and replay.
        if channels:
            self._current_animation = None
        elif animation.frames:
            self._current_animation = animation.to_dict()
        else:
            self._current_animation = None

        # Send small JSON message over WS telling browser to fetch binary via HTTP
        header = {
            "type": "load_animation_http",
            "blob_url": blob_url,
            "frame_count": n_frames,
            "frame_times": frame_times,
            "duration": animation.duration,
            "fps": animation.fps,
            "loop": animation.loop if loop is None else bool(loop),
            "markers": [
                {"time": m.time, "label": m.label, "color": m.color}
                for m in animation.markers
            ],
            "channels": channel_manifest,
            "frames_meta": frames_meta,
        }
        if animation.camera_follow is not None:
            header["camera_follow"] = animation.camera_follow
        if animation.camera_lookat is not None:
            header["camera_lookat"] = animation.camera_lookat
        if restart:
            header["restart"] = True
        if not autoplay:
            header["autoplay"] = False
        if initial_time is not None:
            header["initial_time"] = initial_time
        self._send(header)

    def unload_animation(self, *, restore_visibility: bool = True) -> None:
        """Exit animation mode and return to real-time control.

        Re-enables matrixAutoUpdate on every object (animation pins it off
        so its 4x4 channel writes aren't clobbered), resets every draw
        range to 1.0, optionally restores the visibility state captured
        when the animation was loaded, and hides the animation controls.

        This is not a pause — for that, use ``pause_animation()``.

        Args:
            restore_visibility: If True (default), restore each object's
                visibility to the value it had when the animation was
                loaded. If False, leave current visibility as-is (useful
                when the animation's final visibility state is what you
                want to keep).
        """
        self._current_animation = None
        self._send(
            {
                "type": "unload_animation",
                "restore_visibility": restore_visibility,
            }
        )

    def pause_animation(self) -> None:
        """Pause animation playback at the current playhead position.

        No-op if no animation is loaded. Resume with ``resume_animation()``.
        """
        self._send({"type": "pause_animation"})

    def resume_animation(self) -> None:
        """Resume paused animation playback from the current playhead position.

        No-op if no animation is loaded.
        """
        self._send({"type": "resume_animation"})

    def list_objects(self, timeout: float = 5.0) -> List[str]:
        """Get list of object IDs currently in the viewer."""
        request_id = str(uuid.uuid4())
        event = threading.Event()
        self._pending_responses[request_id] = event

        self._send({"type": "list_objects", "requestId": request_id})

        if not event.wait(timeout=timeout):
            self._pending_responses.pop(request_id, None)
            raise TimeoutError("No response from viewer")

        response = self._responses.pop(request_id, {})
        self._pending_responses.pop(request_id, None)
        return response.get("objects", [])

    def query_scene(self, timeout: float = 5.0) -> dict:
        """Query the viewer's scene graph.

        Returns ``{"objects": {id: {...}}, "meta": {...}}``:

        - ``objects`` — dict of object IDs to
          ``{type, parent, children, visible, drawRange}``
        - ``meta`` — ``{animation: {playing}, grid: {visible},
          pending_fetches: int}``
        """
        request_id = str(uuid.uuid4())
        event = threading.Event()
        self._pending_responses[request_id] = event

        self._send({"type": "query_scene", "requestId": request_id})

        if not event.wait(timeout=timeout):
            self._pending_responses.pop(request_id, None)
            raise TimeoutError("No response from viewer")

        response = self._responses.pop(request_id, {})
        self._pending_responses.pop(request_id, None)
        return {
            "objects": response.get("tree", {}),
            "meta": response.get("meta", {}),
        }


def viewer(
    host: str = "localhost", port: int = 5666, open_browser: bool = True
) -> ViewerClient:
    """Create and connect a viewer client (starts WebSocket server)."""
    return ViewerClient(host, port, open_browser=open_browser).connect()
