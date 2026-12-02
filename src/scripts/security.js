const { spawnSync } = require("node:child_process");
const { mkdirSync, writeFileSync, existsSync, readFileSync } = require("node:fs");
const hre = require("hardhat");

async function main() {
  await hre.run("compile", { force: true });
  const dir = process.argv[2] || "docs/results";
  mkdirSync(dir, { recursive: true });
  const slither = "slither";
  const version = spawnSync(slither, ["--version"], { encoding: "utf8" });
  if (version.error || version.status !== 0) throw new Error("Install slither-analyzer==0.11.6 or use the CI Linux job");
  const args = [".", "--compile-force-framework", "hardhat", "--hardhat-ignore-compile", "--fail-none", "--json", "-"];
  const run = spawnSync(slither, args, { encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  if (run.error) throw run.error;
  const result = JSON.parse(run.stdout);
  if (!result.success || run.status !== 0) throw new Error(result.error || run.stderr || `Slither exit ${run.status}`);
  const report = JSON.stringify(result, (key, value) => key === "filename_absolute" ? undefined : value);
  writeFileSync(`${dir}/slither.json`, report + "\n");
  const detectors = result.results.detectors ?? [];
  const normalize = value => value.replace(/\\/g, "/").replace(/\s+/g, " ").trim();
  const keyOf = row => `${row.check}|${normalize(row.description)}`;
  const textReport = `Slither ${version.stdout.trim()}\nslither ${args.join(" ")}\n${run.stderr}\n` +
    detectors.map((row, i) => `\n${i + 1}. ${row.check} | ${row.impact} | ${row.confidence}\n${row.description}`).join("");
  writeFileSync(`${dir}/slither.txt`, textReport.replace(/[ \t]+$/gm, ""));
  const review = Object.fromEntries(
    (existsSync("docs/security-findings.json") ? JSON.parse(readFileSync("docs/security-findings.json", "utf8")) : [])
      .map(row => [row.findingKey, row]),
  );
  const findings = detectors.map((row, i) => {
    const location = row.description.split("\n")[0];
    const findingKey = keyOf(row);
    return { number: i + 1, findingKey, check: row.check, impact: row.impact, confidence: row.confidence,
      location, classification: review[findingKey]?.classification ?? null, rationale: review[findingKey]?.rationale ?? null };
  });
  writeFileSync(`${dir}/slither-findings.json`, JSON.stringify(findings, null, 2) + "\n");
  console.log(`Slither ${version.stdout.trim()} completed with ${findings.length} findings. Reports: ${dir}/slither.*`);
  if (findings.some(finding => !finding.classification || !finding.rationale)) {
    console.error(`${findings.filter(finding => !finding.classification).length} findings require review`);
    process.exitCode = 1;
  }
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
