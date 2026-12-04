"""Exercise the actual VS Code preview wrapper with the standalone viewer."""

import shutil
import subprocess
from pathlib import Path

import pytest


def _open_preview(page, tmp_path, loader="current"):
    node = shutil.which("node")
    if not node:
        pytest.skip("Rendering the VS Code webview wrapper requires Node")
    root = Path(__file__).resolve().parents[1]
    html = tmp_path / "preview.html"
    source = root / "src/threejs_viewer/viewer.html"
    if loader != "current":
        previous = source.read_text()
        propagation = "    if (nonce) map.nonce = nonce;\n"
        assert propagation in previous
        previous = previous.replace(propagation, "")
        if loader == "0.0.84":
            # This release started a dynamically inserted inline module.
            bootstrap = "await import(URL.createObjectURL(new Blob([source], { type: 'text/javascript' })));"
            assert bootstrap in previous
            previous = previous.replace(
                bootstrap,
                """const main = document.createElement('script');
    main.type = 'module';
    main.textContent = source + "\\ndispatchEvent(new Event('threejs-viewer-ready'));";
    await new Promise(resolve => {
        addEventListener('threejs-viewer-ready', resolve, {once:true});
        document.body.append(main);
    });""",
            )
        source = tmp_path / "previous.html"
        source.write_text(previous)
    subprocess.run(
        [
            node,
            "-e",
            "const {viewerHtml}=require('./vscode-extension/webview_html');"
            "require('fs').writeFileSync(process.argv[1],viewerHtml(process.argv[2],true));",
            str(html),
            str(source),
        ],
        check=True,
        cwd=root,
    )
    sockets = []
    page.on("websocket", lambda socket: sockets.append(socket.url))
    page.add_init_script("""
        window.acquireVsCodeApi = () => ({postMessage: m => {
            if (m.type === 'ready') document.body.dataset.preview = 'ready';
            if (m.type === 'error') throw Error(m.text);
        }});
    """)
    page.goto(html.as_uri())
    page.locator('body[data-preview="ready"]').wait_for()
    return sockets


@pytest.mark.browser
@pytest.mark.parametrize("loader", ["current", "0.0.85", "0.0.84"])
def test_preview_stays_offline_and_accepts_binary_scene(page, tmp_path, loader):
    sockets = _open_preview(page, tmp_path, loader)
    assert page.evaluate("window.threejsViewer._connectStarted") is False
    ready = page.evaluate("""async () => {
        const dispatched = new Promise(resolve => window.addEventListener('message', resolve, {once:true}));
        window.postMessage({type:'applyScene', key:'cell', ids:['point'], frame:false, messages:[
            {type:'add_points_binary', id:'point', numPoints:1,
             bytes:new Uint8Array(new Float32Array([1,2,3]).buffer)}
        ]}, '*');
        await dispatched;
        return window.threejsViewer.whenObjectReady('point');
    }""")
    assert ready
    assert page.evaluate(
        "Array.from(window.threejsViewer.getObject('point').geometry.attributes.position.array)"
    ) == [1, 2, 3]
    assert sockets == []


@pytest.mark.browser
def test_clear_discards_inflight_and_queued_scenes(page, tmp_path):
    _open_preview(page, tmp_path)
    visible = page.evaluate("""async () => {
            const v = window.threejsViewer;
            const dispatch = data => window.dispatchEvent(new MessageEvent('message', {data}));
            const scene = id => ({type:'applyScene', key:id, ids:[id], messages:[{type:'add_group', id}]});
            let release, started, finished;
            const gate = new Promise(resolve => { release = resolve; });
            const running = new Promise(resolve => { started = resolve; });
            const done = new Promise(resolve => { finished = resolve; });
            const handle = v.handleMessage.bind(v);
            v.handleMessage = async data => {
                await handle(data);
                if (data.id === 'first') { started(); await gate; }
                if (data.id === 'fresh') finished();
            };
            const batch = scene('first');
            batch.messages.push({type:'add_group', id:'second'});
            dispatch(batch);
            await running;
            dispatch(scene('queued'));
            dispatch({type:'clearScene'});
            dispatch(scene('fresh'));
            release();
            await done;
            return ['first','second','queued','fresh'].filter(id => v.getObject(id));
        }""")
    assert visible == ["fresh"]
