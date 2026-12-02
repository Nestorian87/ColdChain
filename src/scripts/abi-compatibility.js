const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { Fragment } = require("ethers");
const solc = require("solc");
const { artifacts } = require("hardhat");
const { NAMES, writeJson } = require("./runtime");

const bundledReference = "docs/specification/ColdChain_LR2_Contract_v1";
const declarationPath = "shared/interfaces/ColdChainV1.sol";

function key(entry) {
  return `${entry.type} ${entry.type === "constructor" ? "constructor" : Fragment.from(entry).format("sighash")}`;
}

function compare(reference, implementation, description) {
  const available = new Map(implementation.map(entry => [key(entry), entry]));
  for (const entry of reference) {
    const signature = key(entry);
    assert.deepEqual(available.get(signature), entry, `${description}: ABI mismatch for ${signature}`);
    available.delete(signature);
  }
  return [...available.keys()].sort();
}

function enums(ast) {
  return Object.fromEntries(ast.nodes.filter(node => node.nodeType === "EnumDefinition")
    .map(node => [node.name, Object.fromEntries(node.members.map((member, index) => [member.name, index]))]));
}

function readArchive(directory) {
  const read = relativePath => readFileSync(path.join(directory, relativePath));
  const hashes = JSON.parse(read("SHA256SUMS.json"));
  const expectedFiles = ["README.md", "SPECIFICATION.md", declarationPath, ...NAMES.map(name => `shared/abi/${name}.json`)];
  assert.deepEqual(Object.keys(hashes).sort(), expectedFiles.sort(), "Archive checksum file coverage");
  for (const [file, hash] of Object.entries(hashes)) {
    assert.equal(createHash("sha256").update(read(file)).digest("hex"), hash, `Archive checksum for ${file}`);
  }
  const input = {
    language: "Solidity",
    sources: { [declarationPath]: { content: read(declarationPath).toString("utf8") } },
    settings: { outputSelection: { "*": { "*": ["abi"], "": ["ast"] } } },
  };
  const compiled = JSON.parse(solc.compile(JSON.stringify(input)));
  const errors = (compiled.errors ?? []).filter(error => error.severity === "error");
  assert.equal(errors.length, 0, errors.map(error => error.formattedMessage).join("\n"));
  return { compiled, hashes, read };
}

async function abiFiles(directory = bundledReference) {
  const { compiled, hashes, read } = readArchive(directory);
  assert.deepEqual(readFileSync(path.join("src", declarationPath)), read(declarationPath), "Shared Solidity must match the archived v1 declaration");
  const expectedEnums = enums(compiled.sources[declarationPath].ast);
  const report = [];
  const output = [];

  for (const name of NAMES) {
    const declarationName = `I${name}V1`;
    const reference = JSON.parse(read(`shared/abi/${name}.json`));
    const { abi: contract } = await artifacts.readArtifact(name);
    const { abi: declaration } = await artifacts.readArtifact(declarationName);
    const { output: build } = await artifacts.getBuildInfo(`contracts/${name}.sol:${name}`);
    assert.deepEqual(enums(build.sources[declarationPath].ast), expectedEnums, `${name}: enum order`);
    const archivedCompilerAbi = compiled.contracts[declarationPath][declarationName].abi;
    assert.deepEqual(compare(reference, archivedCompilerAbi, `${name} archived Solidity`), []);
    assert.deepEqual(compare(reference, declaration, `${name} shared Solidity`), []);
    const extensions = compare(reference, contract, name);
    const allowed = ["constructor constructor", "function supportsInterface(bytes4)"];
    if (name === "ShipmentEscrow") allowed.push("error ReentrancyGuardReentrantCall()", "function withdrawTo(address)");
    assert.deepEqual(extensions, allowed.sort(), `${name}: unexpected ABI extensions`);
    report.push({ contract: name, functions: reference.filter(e => e.type === "function").length,
      events: reference.filter(e => e.type === "event").length, errors: reference.filter(e => e.type === "error").length,
      referenceEntries: reference.length, matched: reference.length, extensions });
    output.push([name, contract, declaration]);
  }

  for (const [name, contract, declaration] of output) {
    writeJson(`shared/abi/${name}.json`, contract);
    writeJson(`shared/abi/I${name}.json`, declaration);
  }
  writeJson("docs/results/abi-compatibility.json", {
    compiler: solc.version(), reference: directory, sha256: hashes, enums: expectedEnums, results: report,
  });
  console.table(report.map(({ extensions, ...row }) => row));
}

module.exports = { abiFiles };
