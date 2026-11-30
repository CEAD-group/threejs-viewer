// Execute the same array builder used by the main thread and the LOD worker.
const fs = require("node:fs");
const vm = require("node:vm");
const { performance } = require("node:perf_hooks");
const [source, input, output, repeats] = process.argv.slice(2);
const js = fs.readFileSync(source, "utf8");
const names = [
  "buildTubeArrays",
  "sampleChamferedRect",
  "computeMiterFrames",
  "writeRingVerts",
  "writeCapRingVerts",
  "orientTubeTriangles",
  "computeSectionNormals",
  "writeAnalyticCapNormals",
  "fillRGBBlock",
  "markTubeJoins",
  "tubeJoinRingCount",
];
const defs = names.map((name) => {
  const start = js.indexOf("function " + name + "(");
  if (start < 0) throw new Error("Missing builder dependency " + name);
  return js.slice(start, js.indexOf("\n}", start) + 2);
});
const constants = [
  ...js.matchAll(/^const (?:N_CROSS_SECTION|TUBE_\w+) = [\d.e+-]+;/gm),
];
const run = vm.runInNewContext(
  [
    ...constants.map((x) => x[0]),
    ...defs,
    "(s,w,h,v,b)=>buildTubeArrays(s,w,h,null,null,null,v,b,TUBE_JOIN_TOLERANCE,null," +
      "tubeJoinRingCount(TUBE_JOIN_TOLERANCE),TUBE_JOIN_BUDGET)",
  ].join("\n"),
);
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
  const start = performance.now();
  mesh = build();
  times.push(performance.now() - start);
}
fs.writeFileSync(
  output,
  JSON.stringify({
    vertices: Array.from(mesh.positions),
    faces: Array.from(mesh.indices),
    times,
  }),
);
