const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { wrap, createRequire } = require('node:module');

test('public extension id, queued scene payload and clear lifecycle', () => {
    const dir = path.join(__dirname, '..');
    const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8'));
    assert.ok(fs.readFileSync(path.join(dir, 'README.md'), 'utf8')
        .includes(`getExtension('${manifest.publisher}.${manifest.name}')`));
    const commands = new Map(), sent = [], disposals = [];
    let configured = path.join(dir, 'missing.html');
    let receive = (_msg) => { throw Error('panel receiver missing'); };
    const event = () => ({dispose() {}});
    const editor = {
        commands: {registerCommand(name, fn) { commands.set(name, fn); return event(); }},
        workspace: {getConfiguration: () => ({get: () => configured}),
            onDidChangeTextDocument: event, createFileSystemWatcher: () => ({
                dispose() {}, onDidChange: event, onDidCreate: event, onDidDelete: event
            })},
        window: {tabGroups: {onDidChangeTabs: event}, registerCustomEditorProvider: event,
            showErrorMessage() {}, createWebviewPanel: () => ({
                webview: {onDidReceiveMessage(fn) { receive = fn; return event(); },
                    postMessage(msg) { sent.push(msg); }},
                onDidDispose(fn) { disposals.push(fn); }, onDidChangeViewState: event,
                reveal() {}, dispose() { disposals.splice(0).forEach(fn => fn()); }
            })},
        ViewColumn: {Beside: 2}, Uri: {file: x => x}, RelativePattern: class {}
    };
    const file = path.join(dir, 'extension.js'), localRequire = createRequire(file);
    const mod = {exports: {}};
    vm.runInThisContext(wrap(fs.readFileSync(file, 'utf8')), {filename: file})(
        mod.exports, id => id === 'vscode' ? editor : localRequire(id), mod, file, dir);
    const api = mod.exports.activate({subscriptions: []});
    assert.equal(api.apiVersion, 1);
    assert.equal(api.showScene('cell', {messages: []}), false);
    assert.equal(api.hasScene('cell'), false);
    configured = undefined;
    const source = Buffer.from([8, 2, 3, 9]).subarray(1, 3);
    const scene = {messages: [{type: 'add_model_binary', id: 'tool', bytes: source}]};
    assert.equal(api.showScene('cell', scene, {frame: false}).full, true);
    assert.equal(api.hasScene('cell'), true);
    receive({type:'ready'});
    const message = sent[0];
    assert.equal(message.frame, false);
    assert.deepEqual([...message.messages[0].bytes], [2, 3]);
    assert.equal(message.messages[0].bytes.buffer.byteLength, 2);
    assert.equal(api.showScene('cell', scene, {frame:false}).readded, 0);
    commands.get('threejsViewer.clearScene')();
    assert.equal(api.hasScene('cell'), false);
});

test('each rendered preview has its own script nonce', () => {
    const {viewerHtml} = require('../webview_html');
    const file = path.join(__dirname, '../../src/threejs_viewer/viewer.html');
    const nonceOf = html => {
        const policy = /script-src ([^;]+)/.exec(html)[1];
        assert.ok(!policy.includes("'unsafe-inline'"));
        return /'nonce-([^']+)'/.exec(policy)[1];
    };
    assert.notEqual(nonceOf(viewerHtml(file, true)), nonceOf(viewerHtml(file, true)));
});
