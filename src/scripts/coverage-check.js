const { existsSync, readFileSync, renameSync, writeFileSync } = require("node:fs");
const { relative } = require("node:path");
const { writeJson } = require("./runtime");

const output = process.argv[2] || "docs/results";
if (existsSync("src/coverage.json")) renameSync("src/coverage.json", "coverage.json");
const input = JSON.parse(readFileSync("coverage.json", "utf8"));
const targets = ["BatchRegistry", "TelemetryRegistry", "ShipmentEscrow"];
const result = {};
const totals = { lines: [0, 0], branches: [0, 0] };
const count = hits => [hits.filter(hit => hit > 0).length, hits.length];
const percent = ([covered, total]) => total === 0 ? 100 : Number((covered * 100 / total).toFixed(2));

for (const [path, file] of Object.entries(input)) {
  const name = path.split(/[/\\]/).pop().replace(".sol", "");
  if (!targets.includes(name) && name !== "ColdChainAccess") continue;
  const lines = {};
  for (const [id, statement] of Object.entries(file.statementMap)) {
    const line = statement.start.line;
    lines[line] = Math.max(lines[line] ?? 0, file.s[id]);
  }
  const metrics = { lines: count(Object.values(lines)), branches: count(Object.values(file.b).flat()) };
  result[name] = metrics;
  for (const [key, values] of Object.entries(metrics)) {
    totals[key][0] += values[0];
    totals[key][1] += values[1];
  }
}
for (const name of [...targets, "ColdChainAccess"]) {
  if (!result[name]) throw new Error(`Missing production coverage for ${name}`);
}
result["All production contracts"] = totals;
const table = Object.fromEntries(Object.entries(result).map(([name, metrics]) => [name,
  Object.fromEntries(Object.entries(metrics).map(([key, counts]) =>
    [key, { covered: counts[0], total: counts[1], percent: percent(counts) }]))]));
writeJson(`${output}/coverage-summary.json`, table);
const lcov = readFileSync("coverage/lcov.info", "utf8").replace(/^SF:([^\r\n]+)/gm,
  (_, source) => `SF:${relative(process.cwd(), source).replace(/\\/g, "/")}`);
writeFileSync(`${output}/coverage.lcov`, lcov);
console.table(Object.fromEntries(Object.entries(table).map(([name, metrics]) =>
  [name, { lines: metrics.lines.percent, branches: metrics.branches.percent }])));
if ([...targets, "All production contracts"].some(name => table[name].lines.percent < 85 || table[name].branches.percent < 85)) {
  process.exitCode = 1;
}
