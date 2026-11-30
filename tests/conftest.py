"""Shared fixtures for threejs-viewer tests."""

import time

import pytest

from threejs_viewer import ViewerClient

try:
    import pytest_playwright  # noqa: F401

    _has_playwright = True
except ImportError:
    _has_playwright = False


def pytest_collection_modifyitems(config, items):
    """Auto-skip browser-marked tests when pytest-playwright is not installed."""
    if _has_playwright:
        return
    skip = pytest.mark.skip(reason="pytest-playwright not installed")
    for item in items:
        if "browser" in item.keywords:
            item.add_marker(skip)


@pytest.fixture()
def viewer_client():
    """Start a ViewerClient on a random port (does not wait for browser).

    Both servers bind port 0 (the OS hands out a genuinely free port, no
    allocate-release-rebind window): under parallel/full-suite load the old
    `_free_port()`-then-bind dance intermittently lost the race and errored
    the whole test at setup with "Address already in use" (#95), and probing
    IPv4 alone said nothing about ::1, where the same number could be taken
    (#263). The viewer URL and blob URLs embed the ports actually bound.
    """
    client = ViewerClient(port=0, open_browser=False)
    client._start_servers(http_port=0)

    yield client

    client.disconnect()


_CDN_ORIGIN = "https://unpkg.com"
# One download per CDN module per test session: a few hundred page loads each
# fetching three.js made intermittent unpkg errors fail release runs.
_cdn_cache: dict[str, tuple[int, dict[str, str], bytes]] = {}


def _serve_cdn_module(route):
    url = route.request.url
    if url not in _cdn_cache:
        response = None
        for attempt in range(4):
            try:
                response = route.fetch(timeout=30_000)
            except Exception:
                response = None
            if response is not None and response.ok:
                break
            time.sleep(1 + 2 * attempt)
        if response is None or not response.ok:
            route.continue_()
            return
        headers = dict(response.headers)
        headers["access-control-allow-origin"] = "*"
        _cdn_cache[url] = (response.status, headers, response.body())
    status, headers, body = _cdn_cache[url]
    route.fulfill(status=status, headers=headers, body=body)


if _has_playwright:

    @pytest.fixture()
    def viewer_page(viewer_client, page):
        """Open the viewer in Playwright and wait for WebSocket connection.

        goto gets a generous timeout plus one retry: under full-suite machine
        load a file:// navigation occasionally exceeded the 30 s default and
        errored unrelated tests at setup (#95).
        """
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        # Attach before navigation: module/CDN failures can prevent the viewer
        # (and therefore the WebSocket) from ever being constructed.
        diagnostics = []
        page.on("pageerror", lambda error: diagnostics.append(f"pageerror: {error}"))
        page.on(
            "requestfailed",
            lambda request: diagnostics.append(
                f"requestfailed: {request.url}: {request.failure}"
            ),
        )
        page.on(
            "console",
            lambda message: (
                diagnostics.append(f"console: {message.text}")
                if message.type == "error"
                else None
            ),
        )
        page.route(f"{_CDN_ORIGIN}/**", _serve_cdn_module)
        viewer_path = viewer_client.viewer_path.resolve()
        # A local server answers at once, so keep #272's short handshake cutoff
        # here instead of the 65 s default meant for Firefox behind a proxy.
        url = f"{viewer_path.as_uri()}?ws_port={viewer_client.port}&handshake_timeout_ms=5000"
        try:
            page.goto(url, timeout=90_000)
        except PlaywrightTimeoutError:
            page.goto(url, timeout=90_000)

        # Wait for the browser to connect via WebSocket. The budget is
        # generous on purpose: this is a fixed deadline on a *loaded shared
        # runner*, not on the viewer doing anything slow — a cold Chromium
        # plus a file:// navigation plus the WS handshake normally lands in
        # well under a second, and 30 s once expired mid-release, failing an
        # unrelated test at setup and costing a re-run of the publish job.
        # Nothing is waiting on this number except a genuinely hung browser,
        # so trade a slower hard failure for not flaking.
        budget = 120
        # Pump Playwright while waiting so browser errors are delivered rather
        # than left queued behind a blocking threading.Event.wait().
        deadline = time.monotonic() + budget
        while (
            not viewer_client._connected_event.is_set() and time.monotonic() < deadline
        ):
            page.wait_for_timeout(50)
        connected = viewer_client._connected_event.is_set()
        state = None
        if not connected:
            state = page.evaluate(
                """() => ({
                    ready: document.readyState,
                    viewerCreated: !!window.threejsViewer,
                    socketState: window.threejsViewer?._ws?.readyState,
                    socketUrl: window.threejsViewer?._wsUrl,
                })"""
            )
        assert connected, (
            f"Browser did not connect to the WebSocket server within {budget}s "
            f"(url={url}, state={state}, errors={diagnostics[-20:]})"
        )

        yield page


def settle(client, timeout: float = 15.0):
    """Block until the viewer has finished everything sent so far.

    Two guarantees, and the reason this exists instead of ``time.sleep``:

    1. **WS barrier.** ``query_scene`` is a request/response round-trip over
       the same socket the ``add_*``/``set_*`` messages went out on. Frames on
       one WebSocket are ordered and the viewer's ``handleMessage`` switch is
       synchronous, so by the time the reply lands every message sent before
       the query has been handled. A ``page.evaluate`` read, by contrast,
       travels over CDP — a *different* channel with no ordering relative to
       the socket — which is exactly the race a fixed sleep was papering over.
    2. **Fetch drain.** Binary payloads (meshes, polylines, tubes, models,
       animations) load over the HTTP sidecar *after* their message is
       handled. Every such case bumps ``_pendingFetches`` synchronously at the
       top of the case and drops it in a ``finally`` after the object is
       registered, and the counter rides along on ``query_scene``'s
       ``meta.pending_fetches`` — so polling it to zero means the objects are
       actually in the scene graph, not merely requested.

    What it deliberately does **not** cover: work driven by the render loop
    rather than by a message — octree-LOD node streaming (whose fetches are
    dispatched from the per-frame traversal, so ``pending_fetches`` reads 0
    before they even start), the 2 Hz tube-LOD throttle, rAF-coalesced resize
    and hover, and animation playback advancing the clock. Those are genuine
    wall-clock waits; keep the sleep (or poll for the end state).
    """
    deadline = time.monotonic() + timeout
    while True:
        meta = client.query_scene()["meta"]
        if meta.get("pending_fetches", 0) == 0:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Viewer still had {meta['pending_fetches']} fetch(es) in "
                f"flight after {timeout}s"
            )
        time.sleep(0.01)


_FRAME_WAIT_JS = """(n) => new Promise((resolve) => {
    let i = 0;
    const tick = () => (++i >= n ? resolve(null) : requestAnimationFrame(tick));
    requestAnimationFrame(tick);
})"""


def frames(page, n: int = 2):
    """Block until the viewer has rendered *n* animation frames.

    The companion to :func:`settle` for the other half of the waiting the
    browser tests do. Anything driven by the render loop rather than by a
    WebSocket message — a ``_seekToTime`` applied on the next tick, a key
    press cycling the M/N debug modes, a camera move, a pixel readback — is
    ready after a frame or two, and ``requestAnimationFrame`` says exactly
    when that is. A ``time.sleep`` guesses, and guesses low on a loaded
    runner.

    Two frames by default: one to run the handler that was queued, one to
    render its result.
    """
    page.evaluate(_FRAME_WAIT_JS, n)
