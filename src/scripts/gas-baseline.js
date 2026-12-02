const solc = require("solc");
const { artifacts } = require("hardhat");

function replace(source, oldText, newText) {
  if (!source.includes(oldText)) throw new Error(`Gas baseline no longer applies: ${oldText}`);
  return source.replace(oldText, newText);
}

async function baselineFactories() {
  const name = "contracts/ShipmentEscrow.sol:ShipmentEscrow";
  const build = await artifacts.getBuildInfo(name);
  if (!build || build.solcVersion !== "0.8.28") throw new Error("Run npm run compile before benchmarking");
  const input = structuredClone(build.input);
  const escrow = input.sources["contracts/ShipmentEscrow.sol"];
  const telemetry = input.sources["contracts/TelemetryRegistry.sol"];
  if (!telemetry) throw new Error("Expected both contracts in the compiler input");

  // Reference A stores the authorized fee twice, using the public struct as-is.
  escrow.content = replace(escrow.content, "shipment.terms = Terms(0,", "shipment.terms = Terms(terms.agreedFee,");
  escrow.content = replace(escrow.content, "        shipment.terms.agreedFee = shipment.fee;\n", "");
  // Reference B stores one cursor per shipment in a separate mapping.
  telemetry.content = replace(telemetry.content, "        uint64 nextPacket;\n", "");
  telemetry.content = replace(telemetry.content, "    mapping(uint256 => TelemetryRecord) private _records;",
    "    mapping(uint256 => TelemetryRecord) private _records;\n    mapping(uint256 => uint64) private _nextPackets;");
  telemetry.content = telemetry.content.replaceAll("record.nextPacket", "_nextPackets[shipmentId]");
  telemetry.content = replace(telemetry.content, "return _records[shipmentId].nextPacket;", "return _nextPackets[shipmentId];");
  telemetry.content = replace(telemetry.content, "return _nextPackets[shipmentId] == 0 ? _initialRoot(id)", "return _nextPackets[id] == 0 ? _initialRoot(id)");

  // Native Hardhat settings, source paths, optimizer and EVM target match the released build.
  const result = JSON.parse(solc.compile(JSON.stringify(input)));
  const errors = (result.errors ?? []).filter(error => error.severity === "error");
  if (errors.length) throw new Error(errors.map(error => error.formattedMessage).join("\n"));
  const factories = {};
  for (const contract of ["BatchRegistry", "TelemetryRegistry", "ShipmentEscrow"]) {
    const output = result.contracts[`contracts/${contract}.sol`][contract];
    factories[contract] = { abi: output.abi, bytecode: "0x" + output.evm.bytecode.object };
  }
  return factories;
}

module.exports = { baselineFactories };
