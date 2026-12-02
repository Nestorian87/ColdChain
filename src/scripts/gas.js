const assert = require("node:assert/strict");
const { writeFileSync } = require("node:fs");
const { formatEther, id } = require("ethers");
const { setup, deploy, Journal, writeJson, reach, NAMES } = require("./runtime");
const { Documents } = require("./documents");
const { scenario, seed, makeTerms, hashTerms } = require("./flow");
const { baselineFactories } = require("./gas-baseline");

const OUT = "docs/results";
const initialTimestamp = 1900000000;
const resultRows = (group, transactions) =>
  Object.entries(transactions).map(([action, receipt]) => ({
    group, action, gasUsed: Number(receipt.gasUsed), measurement: "receipt", transactionHash: receipt.hash,
  }));
const sumGas = rows => rows.reduce((total, row) => total + row.gasUsed, 0);

async function benchmark(ctx, db, factories, runAdditional = false) {
  await ctx.provider.send("evm_setNextBlockTimestamp", [initialTimestamp]);
  const system = await deploy(ctx, undefined, factories);
  const { batches, telemetry, escrow } = system;
  const journal = new Journal(undefined, { mode: "normal" });
  const result = await scenario(ctx, system, journal, db, "normal");
  const evidence = await telemetry.getEvidence(result.shipmentId);
  const rows = [
    ...resultRows("deployment", system.manifest.transactions),
    ...resultRows("normal", journal.data.transactions),
  ];
  if (!runAdditional) return { rows, result, root: evidence.packetsRoot, proof: evidence.proofHash };

  const create = journal.data.transactions["ShipmentEscrow.createShipment"].hash;
  const trace = await ctx.provider.send("debug_traceTransaction", [create, { disableMemory: true, disableStorage: true }]);
  const b = BigInt(batches.target);
  const enterIndex = trace.structLogs.findIndex(op => op.depth === 1 && op.op === "CALL" &&
    BigInt("0x" + op.stack.at(-2).replace(/^0x/, "")) === b);
  const returned = trace.structLogs.slice(enterIndex + 1).find(op => op.depth === 1);
  if (enterIndex < 0 || !returned) throw new Error("consumeShipmentAuthorization trace was not found");
  rows.push({
    group: "nested", action: "BatchRegistry.consumeShipmentAuthorization", measurement: "gross-call-trace",
    gasUsed: trace.structLogs[enterIndex].gas - returned.gas, transactionHash: create,
  });

  for (const mode of ["penalty", "forecast_conflict", "challenge", "timeout", "cancelled"]) {
    const extra = new Journal(undefined, { mode });
    await scenario(ctx, system, extra, db, mode);
    rows.push(...resultRows(mode, extra.data.transactions));
  }

  const redirect = new Journal(undefined, { mode: "cancelled" });
  const refundId = await seed(ctx, system, redirect, db, "cancelled");
  const refund = await escrow.getShipment(refundId);
  await reach(ctx, Number(refund.terms.startBy) + 1);
  await redirect.transact("ShipmentEscrow.timeout.funded", ctx.provider, () => escrow.timeout(refundId));
  await redirect.transact("ShipmentEscrow.withdrawTo", ctx.provider,
    () => escrow.connect(ctx.roles.buyer).withdrawTo(ctx.roles.supplier.address));
  rows.push(...resultRows("redirect", redirect.data.transactions));

  const admin = new Journal(undefined, {});
  const record = (label, fn) => admin.transact(label, ctx.provider, fn);
  const { supplier, buyer, carrier } = ctx.roles;
  const batchReceipt = await record("BatchRegistry.registerBatch.adminSetup", () => batches.connect(supplier).registerBatch(id("admin setup batch")));
  const batchId = batches.interface.parseLog(batchReceipt.logs[0]).args.batchId;
  const terms = makeTerms(initialTimestamp);
  await record("BatchRegistry.authorizeShipment.adminSetup", () => batches.connect(supplier).authorizeShipment(batchId, buyer.address, carrier.address, hashTerms(terms)));
  await record("BatchRegistry.revokeShipmentAuthorization", () => batches.connect(supplier).revokeShipmentAuthorization(batchId));
  for (const [name, contract] of NAMES.map((name, i) => [name, [batches, escrow, telemetry][i]])) {
    const role = id(`DEMO_ROLE_${name}`);
    await record(`${name}.pause`, () => contract.pause());
    await record(`${name}.grantRole`, () => contract.grantRole(role, buyer.address));
    await record(`${name}.revokeRole`, () => contract.revokeRole(role, buyer.address));
    await record(`${name}.grantRole.renounceSetup`, () => contract.grantRole(role, buyer.address));
    await record(`${name}.renounceRole`, () => contract.connect(buyer).renounceRole(role, buyer.address));
    if (name === "TelemetryRegistry") {
      await record(`${name}.replaceOracle`, () => contract.replaceOracle(buyer.address));
    }
    await record(`${name}.unpause`, () => contract.unpause());
  }
  rows.push(...resultRows("admin", admin.data.transactions));
  return { rows, result, root: evidence.packetsRoot, proof: evidence.proofHash };
}

function summarize(rows) {
  const groups = {};
  for (const row of rows) {
    const [contract, method, variant] = row.action.split(".");
    const action = contract === "deploy" ? row.action : contract === "configure" ? row.action.slice(10) :
      `${contract}.${method}${method === "timeout" ? "." + variant : ""}`;
    const group = groups[action] ??= [];
    group.push(row.gasUsed);
  }
  return Object.entries(groups).map(([action, measures]) => ({
    action, count: measures.length, min: Math.min(...measures), max: Math.max(...measures),
    mean: Number((sumGas(measures.map(gasUsed => ({ gasUsed }))) / measures.length).toFixed(2)),
    measurement: action.endsWith(".consumeShipmentAuthorization") ? "gross-call-trace" : "receipt",
  })).sort((a, b) => a.action.localeCompare(b.action));
}

async function main() {
  const ctx = await setup("localhost", true);
  const baseline = await baselineFactories();
  const start = await ctx.provider.send("evm_snapshot", []);
  const db = new Documents(":memory:");
  try {
    const before = await benchmark(ctx, db, baseline);
    assert(await ctx.provider.send("evm_revert", [start]));
    const after = await benchmark(ctx, db, undefined, true);
    assert.deepEqual(before.result, after.result);
    assert.equal(before.root, after.root);
    assert.equal(before.proof, after.proof);
    const get = (rows, label) => sumGas(rows.filter(row => row.group === "normal" && row.action.startsWith(label)));
    const optimizations = [
      { name: "Store the authorized fee once", measured: "createShipment receipt",
        before: get(before.rows, "ShipmentEscrow.createShipment"), after: get(after.rows, "ShipmentEscrow.createShipment") },
      { name: "Pack the packet cursor with evidence", measured: "Sum of the same 24 commitPacket receipts",
        before: get(before.rows, "TelemetryRegistry.commitPacket"), after: get(after.rows, "TelemetryRegistry.commitPacket") },
    ].map(row => ({ ...row, savedGas: row.before - row.after, savedPercent: Number(((row.before - row.after) * 100 / row.before).toFixed(2)) }));
    if (optimizations.some(row => row.savedGas <= 0)) throw new Error("A proposed optimization did not save gas");
    const summary = summarize(after.rows);
    const normal = sumGas(after.rows.filter(row => row.group === "normal"));
    const penaltyAdditional = sumGas(after.rows.filter(row => row.group === "penalty"));
    const registerModel = get(after.rows, "TelemetryRegistry.registerModel");
    const conditionalUsdPerEth = 3000;
    const cost = [10, 40].map(priceGwei => ({
      priceGwei, conditionalUsdPerEth, feeEth: formatEther(BigInt(normal) * BigInt(priceGwei) * 1000000000n),
      feeUsd: (normal * priceGwei * 1e-9 * conditionalUsdPerEth).toFixed(6),
    }));
    writeJson(`${OUT}/gas.json`, {
      chainId: 31337, hardfork: "cancun", initialTimestamp, feeWei: "1001", compiler: "0.8.28",
      optimizer: { enabled: true, runs: 200 }, normal, normalBefore: sumGas(before.rows.filter(row => row.group === "normal")),
      penalty: penaltyAdditional + registerModel, penaltyAdditional, cost, optimizations, pairedNormalBaseline: before.rows,
      summary, receipts: after.rows,
    });
    writeFileSync(`${OUT}/gas.csv`, "group,action,gasUsed,measurement,transactionHash\n" +
      after.rows.map(row => Object.values(row).join(",")).join("\n") + "\n");
    writeFileSync(`${OUT}/gas-table.md`, "# Вимірювання газу\n\n| Дія | Вимірів | Мін. | Макс. | Середнє | Метод |\n|---|---:|---:|---:|---:|---|\n" +
      summary.map(row => `| \`${row.action}\` | ${row.count} | ${row.min} | ${row.max} | ${row.mean} | ${row.measurement} |`).join("\n") + "\n");
    console.table(optimizations);
    console.table(cost);
    console.log(`Normal scenario: ${normal} gas. Penalty (including model registration): ${penaltyAdditional + registerModel} gas.`);
  } finally { db.close(); }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
