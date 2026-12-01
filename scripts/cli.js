const { parseArgs } = require("node:util");
const { existsSync, readFileSync, renameSync } = require("node:fs");
const path = require("node:path");

const { positionals, values } = parseArgs({
  allowPositionals: true,
  options: {
    network: { type: "string", default: "localhost" }, mode: { type: "string", default: "normal" },
    run: { type: "string", default: "demo" }, fee: { type: "string" }, id: { type: "string" },
    manifest: { type: "string" }, database: { type: "string" }, fresh: { type: "boolean" },
    "score-bps": { type: "string" }, "model-hash": { type: "string" }, "features-hash": { type: "string" },
    "observed-until": { type: "string" }, tampered: { type: "string" }, unpause: { type: "boolean" },
    "mutate-byte": { type: "boolean" }, "start-only": { type: "boolean" },
  },
});
require("dotenv").config();
if (positionals[0] === "verify-sepolia" && values.network === "sepolia" && process.env.SEPOLIA_RPC_URL) {
  process.env.HARDHAT_NETWORK = "sepolia";
}
const hre = require("hardhat");
const { setup, deploy, connect, requireRole, Journal, readJson, withWriterLock, NAMES, ROLES } = require("./runtime");
const { seed, oracleStub, scenario, MODES } = require("./flow");
const { Documents, context, verifyProof, stubHash, sha256 } = require("./documents");
const report = result => console.log(JSON.stringify(result, (_, value) => typeof value === "bigint" ? String(value) : value, 2));

async function main() {
  const [command] = positionals;
  if (!Object.hasOwn(MODES, values.mode) || !/^[a-zA-Z0-9_-]+$/.test(values.run)) throw new Error("INVALID_SCENARIO_OPTIONS");
  if (values.fee !== undefined && !/^[1-9][0-9]*$/.test(values.fee)) throw new Error("INVALID_FEE");
  const ctx = await setup(values.network);
  if (command === "sepolia-check") {
    if (ctx.isLocal) throw new Error("Use --network sepolia for the preflight");
    const accounts = {};
    for (const role of ROLES) {
      const address = ctx.roles[role]?.address ?? process.env[`${role.toUpperCase()}_ADDRESS`];
      accounts[role] = {
        address: address ? hre.ethers.getAddress(address) : null,
        signerConfigured: Boolean(ctx.roles[role]),
        balanceWei: address ? String(await ctx.provider.getBalance(address)) : null,
      };
    }
    const explorerKeyConfigured = Boolean(process.env.ETHERSCAN_API_KEY);
    const distinctParties = Boolean(accounts.buyer.address && accounts.carrier.address && accounts.buyer.address !== accounts.carrier.address);
    const ready = explorerKeyConfigured && distinctParties && Object.entries(accounts).every(([role, account]) =>
      role === "arbiter" ? Boolean(account.address) : account.signerConfigured && BigInt(account.balanceWei) > 0n);
    report({ status: ready ? "normal_demo_configured" : "configuration_incomplete", chainId: ctx.chainId,
      explorerKeyConfigured, distinctParties, accounts });
    if (!ready) process.exitCode = 1;
    return;
  }
  const manifestPath = values.manifest || `shared/deployments/${ctx.chainId}.json`;
  if (command === "deploy") {
    const lockPath = path.join(".coldchain", "deploy", sha256(path.resolve(manifestPath)) + ".sqlite");
    return withWriterLock(lockPath, async () => {
      if (values.fresh) {
        if (!ctx.isLocal) throw new Error("Use a new --manifest path for another Sepolia deployment");
        if (existsSync(manifestPath)) renameSync(manifestPath, `${manifestPath}.${Date.now()}.previous`);
      }
      const { manifest } = await deploy(ctx, manifestPath);
      report({ status: "deployed", manifestPath, contracts: manifest.contracts });
    });
  }
  const system = await connect(ctx, readJson(manifestPath));
  const namespace = system.manifest.contracts.ShipmentEscrow.transactionHash.slice(2);
  const work = path.join(".coldchain", String(ctx.chainId), namespace);
  const run = () => runConnected(command, ctx, system, work);
  return ["seed", "scenario", "oracle-stub", "pause-system"].includes(command) ?
    withWriterLock(path.join(work, "writer.sqlite"), run) : run();
}

async function runConnected(command, ctx, system, work) {
  const journal = new Journal(path.join(work, `${values.mode}-${values.run}.json`), { mode: values.mode });
  const { batches, escrow, telemetry } = system;
  if (command === "verify-sepolia") {
    if (ctx.isLocal || !process.env.ETHERSCAN_API_KEY) throw new Error("Sepolia and ETHERSCAN_API_KEY are required");
    for (const name of NAMES) {
      const item = system.manifest.contracts[name];
      await hre.run("verify:verify", {
        address: item.address, constructorArguments: item.constructorArguments, contract: `contracts/${name}.sol:${name}`,
      });
    }
    return;
  }
  if (command === "pause-system") {
    const method = values.unpause ? "unpause" : "pause";
    const admin = requireRole(ctx, "admin");
    const receipts = [];
    // Each contract uses its own transaction and can be verified independently.
    for (const [name, contract] of [["batch", batches], ["escrow", escrow], ["telemetry", telemetry]]) {
      if (await contract.paused() === !values.unpause) {
        receipts.push({ contract: name, status: "already_set" });
        continue;
      }
      const receipt = await (await contract.connect(admin)[method]()).wait();
      if (receipt.status !== 1 || await contract.paused() !== !values.unpause) throw new Error("PAUSE_RECEIPT_FAILED");
      receipts.push({ contract: name, transactionHash: receipt.hash });
    }
    report(receipts);
    return;
  }

  const dbPath = values.database || process.env.DATABASE_URL || path.join(work, "documents.sqlite");
  const db = new Documents(dbPath);
  try {
    if (["seed", "scenario", "oracle-stub"].includes(command)) await journal.reconcile(ctx.provider);
    if (command === "seed") {
      const id = await seed(ctx, system, journal, db, values.mode, values.fee);
      report({ status: "confirmed", shipmentId: id, journal: journal.path });
      return;
    }
    if (command === "scenario") {
      report({ ...await scenario(ctx, system, journal, db, values.mode, { fee: values.fee, startOnly: values["start-only"] }), journal: journal.path });
      return;
    }
    const idText = values.id || journal.data.shipmentId;
    if (!idText || !/^[1-9][0-9]*$/.test(idText)) throw new Error("Provide a seeded shipment or --id");
    const id = BigInt(idText);
    if (command === "oracle-stub") {
      const score = values["score-bps"] === undefined ? undefined : Number(values["score-bps"]);
      if (score !== undefined && (!/^[0-9]+$/.test(values["score-bps"]) || !Number.isInteger(score) || score > 10000)) {
        throw new Error("INVALID_SCORE");
      }
      const fields = [values["model-hash"], values["features-hash"], values["observed-until"]];
      if (fields.some(value => value !== undefined)) {
        const [modelHash, featuresHash, observedUntil] = fields;
        if (score === undefined || modelHash !== stubHash || !/^0x[0-9a-f]{64}$/.test(featuresHash || "") ||
            !/^[0-9]+$/.test(observedUntil || "")) throw new Error("Provide all forecast fields for stub-v1");
        const document = db.read(featuresHash, "forecast-input");
        if (document.chainId !== ctx.chainId || document.telemetryRegistry !== telemetry.target.toLowerCase() ||
            document.shipmentId !== idText || document.modelHash !== modelHash || BigInt(document.observedUntil) !== BigInt(observedUntil)) {
          throw new Error("FORECAST_INPUT_MISMATCH");
        }
        const receipt = await journal.transact(`oracle.${id}.submitForecast`, ctx.provider,
          () => telemetry.connect(requireRole(ctx, "oracle")).submitForecast(id, score, modelHash, featuresHash, observedUntil));
        report({ status: "confirmed", transactionHash: receipt.hash, modelVersion: "stub-v1" });
      } else {
        const mode = journal.data.shipmentId === idText ? MODES[values.mode] : undefined;
        report(await oracleStub(ctx, system, journal, db, id, { score, mode, prefix: `oracle.${id}.` }));
      }
      return;
    }
    if (command === "verify-integrity") {
      const shipment = await escrow.getShipment(id);
      const evidence = await telemetry.getEvidence(id);
      if (values.tampered && values["mutate-byte"]) throw new Error("Choose one replacement proof source");
      const bytes = values.tampered ? readFileSync(values.tampered) :
        values["mutate-byte"] ? db.get(evidence.proofHash) : undefined;
      if (values["mutate-byte"] && !bytes) throw new Error("DATA_UNAVAILABLE");
      if (values["mutate-byte"]) bytes[bytes.length - 1] ^= 1;
      report(await verifyProof(db, context(ctx.chainId, telemetry.target, id), shipment, evidence,
        seq => telemetry.getPacket(id, seq), bytes));
      return;
    }
    throw new Error("Unknown command");
  } finally {
    db.close();
  }
}

main().catch(error => {
  // Avoid dumping RPC request objects, URLs or environment settings.
  const secrets = Object.entries(process.env)
    .filter(([name, value]) => value && /PRIVATE_KEY|RPC_URL|ETHERSCAN_API_KEY/.test(name))
    .map(([, value]) => value);
  let message = error.info?.error?.message || error.shortMessage || error.message;
  if (message === "database is locked") message = "Another ColdChain command is writing this deployment";
  for (const secret of secrets) message = message.replaceAll(secret, "[redacted]");
  console.error(message);
  process.exitCode = message.startsWith("waiting_for_receipt") ? 0 : 1;
});
