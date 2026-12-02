// Execute the viewer's LOD worker script, which injects the array builder and
// every helper it needs, and build through the worker's buildGeometry.
const fs = require("node:fs");
const vm = require("node:vm");
const { performance } = require("node:perf_hooks");
const [source, input, output, repeats] = process.argv.slice(2);
const js = fs.readFileSync(source, "utf8");

const definition = (name) => {
  const start = js.search(new RegExp("^function " + name + "\\(", "m"));
  if (start < 0) throw new Error("Missing function " + name);
  return js.slice(start, js.indexOf("\n}", start) + 2);
};
// Top-level numeric constants, the values the worker template interpolates.
const values = {};
for (const m of js.matchAll(/^const (\w+) = ([^;\n]+);/gm)) {
  const n = Number(m[2]);
  if (Number.isFinite(n) && !(m[1] in values)) values[m[1]] = m[2];
}
const head = "const _LOD_WORKER_CODE = `";
const start = js.indexOf(head);
if (start < 0) throw new Error("Missing _LOD_WORKER_CODE");
const template = js.slice(start + head.length, js.indexOf("\n`;", start));
// One pass, so interpolations inside the injected functions stay untouched.
const worker = template.replace(/\$\{(\w+)(\.toString\(\))?\}/g, (_, name, fn) => {
  if (fn) return definition(name);
  if (!(name in values)) throw new Error("Missing constant " + name);
  return values[name];
});

// The main thread computes these before posting to the worker.
const context = { self: { postMessage() {} }, console };
vm.runInNewContext(
  [worker, definition("tubeJoinRingCount"), "const TUBE_JOIN_TOLERANCE = " + values.TUBE_JOIN_TOLERANCE + ";",
   // Nozzle ends: the swept candidates end each ribbon with the revolved section too.
   "self.build = (s,w,h,v,b) => buildGeometry(s,w,h,null,null,v,b,TUBE_JOIN_TOLERANCE,null," +
     "tubeJoinRingCount(TUBE_JOIN_TOLERANCE),TUBE_JOIN_BUDGET,false);"].join("\n"),
  context,
);
const run = context.self.build;

const data = fs.readFileSync(input);
const n = data.length / 21;
const floats = (offset, count) =>
  new Float32Array(data.buffer, data.byteOffset + offset * 4, count);
const spine = floats(0, 3 * n),
  widths = floats(3 * n, n),
  heights = floats(4 * n, n);
const breaks = new Uint8Array(data.buffer, data.byteOffset + 20 * n, n);
const offsets = heights.map((x) => -0.5 * x);
for (let i = 0; i < n; i++) {
  const scale = 1 + (0.001 * i) / (n - 1);
  widths[i] *= scale;
  heights[i] *= scale;
}
const build = () => run(spine, widths, heights, offsets, breaks);
let mesh = build();
const times = [];
for (let k = 0; k < Number(repeats); k++) {
  const t0 = performance.now();
  mesh = build();
  times.push(performance.now() - t0);
}
fs.writeFileSync(
  output,
  JSON.stringify({
    vertices: Array.from(mesh.positions),
    faces: Array.from(mesh.indices),
    times,
  }),
);
