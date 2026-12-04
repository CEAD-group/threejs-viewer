const fs = require('fs');
const { randomBytes } = require('crypto');

// Waits for window.threejsViewerReady (viewer.html inserts its module once the inlined
// three.js is mapped); a viewer.html from before that already set window.threejsViewer.
// Re-applies on theme change (VS Code rewrites the --vscode-* vars on <html> and the
// theme class on <body>).
// It also loads models the extension posts: the bytes become a Blob URL fed to the
// viewer's public handleMessage, so no file:// or webview-resource access is needed.
const THEME_SCRIPT = `
<script type="module">
{
    const vscodeApi = acquireVsCodeApi();
    let viewer;
    try {
        viewer = window.threejsViewer ?? await window.threejsViewerReady;
    } catch (err) {
        // Without this the panel stays blank with no hint why (no WebGL, a module that failed).
        vscodeApi.postMessage({ type: 'error', text: \`Three.js viewer failed to start: \${err && err.message || err}\` });
        throw err;
    }
    const original = viewer.setBackground.bind(viewer);
    const themeBg = () => getComputedStyle(document.documentElement)
        .getPropertyValue('--vscode-editor-background').trim();
    // The theme wins over any background a client pushes.
    viewer.setBackground = (color) => original(themeBg() || color);
    const apply = () => viewer.setBackground();
    apply();
    const obs = new MutationObserver(apply);
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ['style'] });
    obs.observe(document.body, { attributes: true, attributeFilter: ['class'] });

    // Only the viewer's public API: handleMessage, getObject, getLoadState,
    // frameAll, setBackground. A failed model load is reported on the console
    // only, so the notification points there.
    let lastError = '';
    const CONSOLE_HINT = 'see Developer: Open Webview Developer Tools';
    const has = (id) => !!viewer.getObject(id);

    async function showModel(msg) {
        const url = URL.createObjectURL(new Blob([msg.bytes]));
        lastError = '';
        try {
            await viewer.handleMessage({
                type: 'add_object', id: msg.id,
                object: { model: url, format: msg.format, yUp: msg.yUp, cache: false },
            });
        } finally {
            URL.revokeObjectURL(url);
        }
        if (!has(msg.id)) {
            throw new Error(\`load failed, \${CONSOLE_HINT} (received \${msg.bytes.byteLength} of \${msg.size} bytes)\`);
        }
        if (msg.frame === 'all') viewer.frameAll();
        else if (msg.frame) await viewer.handleMessage({ type: 'frame_object', id: msg.id });
    }

    // Scenes another extension builds (see the exported showScene API):
    // key -> { roots: top-level ids it added, urls: id -> Blob URL it owns,
    // ids: every object id of the scene, failed: those that did not load }.
    const scenes = new Map();
    let sceneChain = Promise.resolve();
    let sceneGeneration = 0;

    function dropScene(key) {
        const old = scenes.get(key);
        if (!old) return;
        scenes.delete(key);
        for (const id of old.roots) viewer.handleMessage({ type: 'delete_object', id });
        for (const url of old.urls.values()) URL.revokeObjectURL(url);
    }

    // Viewer protocol messages, applied in order as the WebSocket would. A
    // message carrying \`bytes\` is a binary one: its payload becomes a Blob
    // URL in \`blob_url\`, revoked once its object is gone (the fetch runs
    // after handleMessage returns, so it cannot be revoked straight away).
    // Returns the number of messages that threw.
    async function applyMessages(entry, messages) {
        lastError = '';
        let failed = 0;
        for (const m of messages) {
            if (entry.generation !== sceneGeneration) break;
            let data = m;
            if (m.bytes) {
                const { bytes, ...header } = m;
                const url = URL.createObjectURL(new Blob([bytes]));
                if (entry.urls.has(m.id)) URL.revokeObjectURL(entry.urls.get(m.id));
                entry.urls.set(m.id, url);
                data = { ...header, blob_url: url };
            }
            try {
                await viewer.handleMessage(data);
            } catch (err) {
                failed++;
                lastError = String(err && err.message || err);
            }
        }
        // Binary models load after handleMessage returns; wait for them.
        while (entry.generation === sceneGeneration && viewer.getLoadState().pending) await new Promise((r) => setTimeout(r, 100));
        for (const [id, url] of entry.urls) {
            if (!has(id)) { URL.revokeObjectURL(url); entry.urls.delete(id); }
        }
        return failed;
    }

    function reportScene(msg, failed) {
        const missing = msg.messages.filter((m) => m.type === 'add_model_binary' && !has(m.id)).length;
        if (msg.frame) viewer.frameAll();
        if (failed || missing) {
            // The extension no longer knows what this scene shows, so its
            // next update is sent whole instead of as a patch.
            vscodeApi.postMessage({ type: 'sceneFailed', key: msg.key });
            vscodeApi.postMessage({ type: 'error', text:
                \`\${msg.title || msg.key}: \${missing} model(s) failed to load, \${failed} message(s) failed. Last error: \${lastError || CONSOLE_HINT}\` });
        }
    }

    // After an update: which of the scene's ids are there, so the next patch
    // can tell one that never became an object (a failed load, an add_menu)
    // from an object removed since.
    function recordObjects(entry, msg) {
        entry.ids = msg.ids || [];
        entry.failed = new Set(entry.ids.filter((id) => !has(id)));
    }

    async function applyScene(msg) {
        dropScene(msg.key);
        const entry = { generation: sceneGeneration, roots: [], urls: new Map(), ids: [], failed: new Set() };
        for (const m of msg.messages) {
            if (String(m.type).startsWith('add_') && m.id && !m.parent) entry.roots.push(m.id);
        }
        scenes.set(msg.key, entry);
        const failed = await applyMessages(entry, msg.messages);
        if (entry.generation !== sceneGeneration) return;
        recordObjects(entry, msg);
        reportScene(msg, failed);
    }

    // Update a shown scene in place; the extension computed the difference
    // (diffScene): deletes, re-adds of changed objects, and one batch_update
    // carrying every object whose transform changed. The rest stays as is.
    async function patchScene(msg) {
        const entry = scenes.get(msg.key);
        if (!entry) {
            // Dropped meanwhile (cleared viewer): ask for the whole scene.
            vscodeApi.postMessage({ type: 'sceneResync', key: msg.key });
            return;
        }
        // A patch assumes the webview still shows the scene the extension
        // last sent. A Python client's clear_scene or delete (or any other
        // client's) changes it behind the extension's back: then the
        // unchanged objects would stay missing. Every object of the scene that
        // loaded must still be there, else the scene is sent whole.
        if (entry.ids.some((id) => !entry.failed.has(id) && !has(id))) {
            dropScene(msg.key);
            vscodeApi.postMessage({ type: 'sceneResync', key: msg.key });
            return;
        }
        entry.roots = msg.roots;
        const failed = await applyMessages(entry, msg.messages);
        if (entry.generation !== sceneGeneration) return;
        recordObjects(entry, msg);
        reportScene(msg, failed);
    }

    const queueScene = (msg, apply, verb) => {
        // One at a time: a re-save mid-load must not interleave two updates.
        const generation = sceneGeneration;
        sceneChain = sceneChain.then(() => generation === sceneGeneration && apply(msg)).catch((err) => {
            if (generation !== sceneGeneration) return;
            vscodeApi.postMessage({ type: 'sceneFailed', key: msg.key });
            vscodeApi.postMessage({
                type: 'error', text: \`Cannot \${verb} \${msg.title || msg.key}: \${err && err.message || err}\` });
        });
    };

    window.addEventListener('message', (e) => {
        const msg = e.data;
        if (!msg) return;
        if (msg.type === 'clearScene') {
            sceneGeneration++;
            for (const key of [...scenes.keys()]) dropScene(key);
            viewer.handleMessage({ type: 'clear_scene' });
        } else if (msg.type === 'applyScene') {
            queueScene(msg, applyScene, 'show');
        } else if (msg.type === 'patchScene') {
            queueScene(msg, patchScene, 'update');
        } else if (msg.type === 'showModel') {
            showModel(msg).catch((err) => msg.quiet || vscodeApi.postMessage({
                type: 'error', text: \`Cannot show \${msg.id}: \${err && err.message || err}\` }));
        }
    });
    vscodeApi.postMessage({ type: 'ready' });
}
</script>`;

/**
 * The webview's Content-Security-Policy. Scripts: the page's own inline ones
 * and the Blob URLs its inlined three.js modules load from. Network: the
 * viewer's WebSocket and blob sidecar on this machine, and the Blob/data URLs
 * models arrive as. A viewer.html from before three.js was inlined pins it on
 * unpkg; `html` names that URL, which is then allowed too.
 * @param {string} html @param {string} nonce
 */
function contentSecurityPolicy(html, nonce) {
    const three = /https:\/\/unpkg\.com\/three@[^/"']+\//.exec(html);
    const cdn = three ? ` ${three[0]}` : '';
    const local = 'ws://localhost:* ws://127.0.0.1:* http://localhost:* http://127.0.0.1:*';
    return [
        "default-src 'none'",
        `script-src 'nonce-${nonce}' 'wasm-unsafe-eval' blob:${cdn}`,
        "worker-src blob:",
        "style-src 'unsafe-inline'",
        "img-src data: blob:",
        "font-src data:",
        "media-src data: blob:",
        `connect-src ${local}${cdn} blob: data:`,
    ].join('; ');
}

// `standalone` previews a single file: no WebSocket, so a running Python
// session cannot push its scene into (or clear) the preview. The viewer's
// bootstrap merges `window.threejsViewerOptions` into its constructor options.
function viewerHtml(file, standalone) {
    const html = fs.readFileSync(file, 'utf8');
    const nonce = randomBytes(18).toString('base64');
    const head = `<meta http-equiv="Content-Security-Policy" content="${contentSecurityPolicy(html, nonce)}">\n`
        + (standalone ? '<script>window.threejsViewerOptions = { autoConnect: false };</script>\n' : '');
    // Both releases insert an import map after inflation. 0.0.84 also
    // starts the viewer by inserting an inline module from the trusted file.
    const page = html.replace(/(const (map|main) = document\.createElement\('script'\);)(\s+\2\.type = '(?:importmap|module)';)/g,
        (_, create, name, type) => `${create} ${name}.nonce = '${nonce}';${type}`)
        .replace(/<head>/i, m => m + '\n' + head)
        .replace(/<\/body>/i, () => THEME_SCRIPT + '\n</body>');
    // These are the scripts in the trusted viewer file and our own wrappers.
    // Consume entire script elements so JS strings containing "<script" stay intact.
    return page.replace(/(<script\b)([^>]*>[\s\S]*?<\/script\s*>)/gi,
        (_, tag, rest) => `${tag} nonce="${nonce}"${rest}`);
}

module.exports = { viewerHtml };
