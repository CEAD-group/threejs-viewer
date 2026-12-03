"""Exercise the actual VS Code preview wrapper with the standalone viewer."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.browser
@pytest.mark.parametrize("legacy_loader", [False, True])
def test_preview_stays_offline_and_accepts_binary_scene(page, tmp_path, legacy_loader):
    node = shutil.which("node")
    if not node:
        pytest.skip("Rendering the VS Code webview wrapper requires Node")
    root = Path(__file__).resolve().parents[1]
    html = tmp_path / "preview.html"
    source = root / "src/threejs_viewer/viewer.html"
    if legacy_loader:
        previous = source.read_text().replace("    if (nonce) map.nonce = nonce;\n", "")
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
