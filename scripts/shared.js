const assert = require("node:assert/strict");
const { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } = require("node:fs");
const path = require("node:path");
const { parseArgs } = require("node:util");
const { setup, deploy, Journal, writeJson } = require("./runtime");
const { abiFiles } = require("./abi-compatibility");
const { scenario, demoReplay, MODES, makeTerms, STATES } = require("./flow");
const { Documents, canonical, sha256, context, prepareDocuments, verifyProof, stubArtifact, stubManifest, batchMetadata, stubHash } = require("./documents");

async function examples() {
  const db = new Documents(":memory:");
  try {
    const root = "shared/examples";
    const dir = `${root}/packets`;
    mkdirSync(dir, { recursive: true });
    const domain = context(31337, "0x1111111111111111111111111111111111111111", 1n);
    const start = 1800000000;
    const replay = demoReplay(MODES.penalty);
    const terms = makeTerms(start - 100, stubHash);
    const metadataHash = db.put(batchMetadata(1, replay.age));
    const { packets, proofHash, featuresHash, proof } = prepareDocuments(db, domain, start, replay, terms, metadataHash);
    const documentFiles = [
      { file: "batch-metadata.json", hash: metadataHash },
      { file: "forecast-input.json", hash: featuresHash },
      { file: "proof.json", hash: proofHash },
      { file: "model-manifest.json", hash: db.put(stubManifest) },
      ...packets.map((packet, seq) => ({ file: `packets/${String(seq).padStart(2, "0")}.json`, hash: packet.packetHash })),
    ];
    for (const { file, hash } of documentFiles) writeFileSync(`${root}/${file}`, db.get(hash));
    writeFileSync(`${root}/stub-v1.json`, canonical(stubArtifact));
    documentFiles.push({ file: "stub-v1.json", hash: stubHash });
    const changed = Buffer.from(db.get(proofHash));
    const marker = Buffer.from('"breachSeconds":');
    const changedIndex = changed.indexOf(marker) + marker.length;
    changed[changedIndex] = changed[changedIndex] === 49 ? 50 : 49;
    const tampered = "proof-tampered.json";
    writeFileSync(`${root}/${tampered}`, changed);
    const evidence = { closed: true, proofHash, ...proof };
    await verifyProof(db, domain, { terms, startedAt: start }, evidence, seq => packets[seq]);
    await assert.rejects(verifyProof(db, domain, { terms, startedAt: start }, evidence, seq => packets[seq], changed), /INTEGRITY_MISMATCH/);
    writeJson(`${root}/expected.json`, {
      domain, startedAt: start, packetRootAfterEach: packets.map(packet => packet.packetsRoot),
      packetsRoot: proof.packetsRoot, documents: documentFiles,
      positive: { file: "proof.json", expectedHash: proofHash, outcome: "INTEGRITY_OK" },
      negative: { file: tampered, expectedHash: proofHash, actualHash: sha256(changed), outcome: "INTEGRITY_MISMATCH" },
    });
  } finally { db.close(); }
}

async function fixtures() {
  const ctx = await setup("localhost", true);
  await ctx.provider.send("evm_setNextBlockTimestamp", [1900000000]);
  const system = await deploy(ctx);
  const { escrow, telemetry, batches } = system;
  const db = new Documents(":memory:");
  const states = {};
  const output = {};
  const milestones = {
    normal: ["normal", "ShipmentEscrow.proposeSettlement", "TooEarly"],
    penalty: ["penalty", "ShipmentEscrow.proposeSettlement", "TooEarly"],
    missing_forecast: ["missing_forecast", "ShipmentEscrow.proposeSettlement", "InvalidState"],
    low_coverage: ["low_coverage", "ShipmentEscrow.proposeSettlement", "InvalidState"],
    forecast_conflict: ["forecast_conflict", "ShipmentEscrow.proposeSettlement", "InvalidState"],
    challenge: ["challenge", "ShipmentEscrow.challenge", "InvalidState"],
    cancelled: ["cancelled", "ShipmentEscrow.timeout.funded", "InvalidState"],
    settled: ["normal", "ShipmentEscrow.finalize", "InvalidState"],
    already_withdrawn: ["normal", "ShipmentEscrow.withdraw.carrier", "NothingToWithdraw"],
  };

  try {
    for (const mode of ["normal", "penalty", "missing_forecast", "low_coverage", "forecast_conflict", "challenge", "timeout", "cancelled"]) {
      const journal = new Journal(undefined, { mode });
      output[mode] = await scenario(ctx, system, journal, db, mode);
      states[mode] = journal.data;
    }
    for (const [label, [mode, step, expectedError]] of Object.entries(milestones)) {
      const journal = states[mode];
      const id = journal.shipmentId;
      const tx = journal.transactions[step];
      const at = { blockTag: Number(tx.block) };
      const shipment = await escrow.getShipment(id, at);
      const eventReceipt = await ctx.provider.getTransactionReceipt(tx.hash);
      const events = eventReceipt.logs.flatMap(log => {
        if (log.address.toLowerCase() !== escrow.target.toLowerCase()) return [];
        const event = escrow.interface.parseLog(log);
        return event ? [{ name: event.name, signature: event.signature, args: event.args.toObject(true), logIndex: log.index }] : [];
      });
      writeJson(`shared/fixtures/${label}.json`, {
        specVersion: "1.0", origin: "local-hardhat-snapshot", chainId: 31337, shipmentId: id,
        blockNumber: tx.block, transactionHash: tx.hash, blockHash: tx.blockHash,
        telemetryRegistry: telemetry.target, shipmentEscrow: escrow.target, batchRegistry: batches.target,
        state: STATES[Number(shipment.state)], shipment: shipment.toObject(true),
        batch: (await batches.getBatch(shipment.batchId, at)).toObject(true),
        evidence: (await telemetry.getEvidence(id, at)).toObject(true),
        activeShipmentForBatch: await escrow.activeShipmentForBatch(shipment.batchId, at),
        credits: { buyer: await escrow.credits(shipment.buyer, at), carrier: await escrow.credits(shipment.carrier, at) },
        events, expectedError,
      });
    }
    writeJson("docs/results/local-scenarios.json", {
      chainId: 31337, startingTimestamp: 1900000000, deployment: system.manifest,
      results: Object.fromEntries(Object.entries(output).map(([name, result]) => [name,
        { ...result, transactions: states[name].transactions }])),
    });
  } finally { db.close(); }
}

async function main() {
  const { values } = parseArgs({ options: { references: { type: "string" }, "abi-only": { type: "boolean" } } });
  if (values.references && !existsSync(values.references)) throw new Error("ABI reference directory does not exist");
  await abiFiles(values.references);
  if (!values["abi-only"]) {
    await examples();
    await fixtures();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
