const { createHash, randomUUID } = require("node:crypto");
const { resolve, join } = require("node:path");
const { performance } = require("node:perf_hooks");
const hre = require("hardhat");
const { connect, deploy, Journal, readJson, requireRole, setup, withWriterLock, writeJson } = require("./runtime");

const REPEATS = 30;
const SIZES = [128, 4096, 65536];
const POPULATIONS = [0, 10, 50, 100];

function documentHash(size, label) {
  const document = Buffer.alloc(size);
  document.write(label);
  return "0x" + createHash("sha256").update(document).digest("hex");
}

function receiptRow(receipt, start) {
  if (receipt.status !== 1) throw new Error("LR4_TRANSACTION_REVERTED");
  return {
    latencyMs: performance.now() - start, transactionHash: receipt.hash,
    blockNumber: receipt.blockNumber, gasUsed: Number(receipt.gasUsed),
    effectiveGasPriceWei: receipt.gasPrice.toString(),
  };
}

async function local(ctx, deployment, output) {
  const { batches } = await deploy(ctx, deployment);
  const registry = batches.connect(requireRole(ctx, "supplier"));
  const send = async (size, label) => {
    const digest = documentHash(size, label);
    const start = performance.now();
    const receipt = await (await registry.registerBatch(digest)).wait(1);
    return receiptRow(receipt, start);
  };
  const latency = [];
  const gas = [];
  const root = await ctx.provider.send("evm_snapshot", []);
  try {
    for (let repeat = 1; repeat <= REPEATS; repeat++) {
      latency.push({ repeat, ...await send(SIZES[0], `latency-${repeat}`) });
    }
  } finally {
    if (!await ctx.provider.send("evm_revert", [root])) throw new Error("SNAPSHOT_RESTORE_FAILED");
  }
  let population = 0;
  for (const existingBatches of POPULATIONS) {
    for (; population < existingBatches; population++) await send(SIZES[0], `populate-${population}`);
    for (const documentBytes of SIZES) {
      for (let repeat = 1; repeat <= 5; repeat++) {
        const label = `gas-${existingBatches}-${documentBytes}-${repeat}`;
        const snapshot = await ctx.provider.send("evm_snapshot", []);
        try {
          gas.push({ existingBatches, documentBytes, calldataBytes: 36, repeat, ...await send(documentBytes, label) });
        } finally {
          if (!await ctx.provider.send("evm_revert", [snapshot])) throw new Error("SNAPSHOT_RESTORE_FAILED");
        }
      }
    }
  }
  writeJson(join(output, "chain-local.json"), { chainId: 31337, action: "registerBatch", latency, gas });
}

async function sepolia(ctx, runPath, output, budget) {
  const { batches } = await connect(ctx, readJson("shared/deployments/11155111.json"));
  const supplier = requireRole(ctx, "supplier");
  const registry = batches.connect(supplier);
  await withWriterLock(runPath + ".lock.sqlite", async () => {
    const journal = new Journal(runPath, { runId: randomUUID(), chainId: ctx.chainId, budgetWei: String(budget), samples: [] });
    if (journal.data.budgetWei !== String(budget) || journal.data.chainId !== ctx.chainId) {
      throw new Error("LR4_JOURNAL_MISMATCH");
    }
    journal.save();
    const publish = () => writeJson(join(output, "chain-sepolia.json"), {
      chainId: ctx.chainId, action: "registerBatch", contract: registry.target, latency: journal.data.samples,
      planned: REPEATS,
    });
    for (let repeat = journal.data.samples.length + 1; repeat <= REPEATS; repeat++) {
      const label = `registerBatch.${repeat}`;
      const digest = documentHash(SIZES[0], `${journal.data.runId}-${repeat}`);
      const previous = journal.data.transactions[label];
      if (previous?.status === "reverted") throw new Error("LR4_TRANSACTION_REVERTED");
      const spent = journal.data.samples.reduce((sum, row) => sum + BigInt(row.effectiveGasPriceWei) * BigInt(row.gasUsed), 0n);
      const cap = (budget - spent) / BigInt(REPEATS - repeat + 1);
      let start = performance.now();
      const receipt = await journal.transact(label, ctx.provider, async () => {
        const gasLimit = await registry.registerBatch.estimateGas(digest);
        const { maxFeePerGas, maxPriorityFeePerGas } = await ctx.provider.getFeeData();
        if (maxFeePerGas === null || maxPriorityFeePerGas === null || gasLimit * maxFeePerGas > cap ||
            await ctx.provider.getBalance(supplier.address) < gasLimit * maxFeePerGas) {
          throw new Error("LR4_SEPOLIA_FEE_CAP");
        }
        start = performance.now();
        return registry.registerBatch(digest, { gasLimit, maxFeePerGas, maxPriorityFeePerGas });
      });
      const row = receiptRow(receipt, start);
      journal.data.samples.push({ repeat, ...row, latencyMs: previous ? null : row.latencyMs });
      journal.save();
      publish();
      console.log(`Sepolia ${repeat}/${REPEATS}: ${receipt.hash}`);
    }
    publish();
  });
}

async function main() {
  const [mode, root, ...options] = process.argv.slice(2);
  if (!["deploy", "local", "sepolia"].includes(mode) || !root) {
    throw new Error("Usage: node src/scripts/lr4-chain.js deploy|local|sepolia OUTPUT [--send-testnet MAX_TOTAL_FEE_WEI]");
  }
  if (mode === "sepolia" && (options.length !== 2 || options[0] !== "--send-testnet" || !/^[1-9]\d*$/.test(options[1]))) {
    throw new Error("LR4_SEPOLIA_REQUIRES_EXPLICIT_FEE_CAP");
  }
  if (mode !== "sepolia" && !/^http:\/\/127\.0\.0\.1:\d+$/.test(process.env.RPC_URL || "")) {
    throw new Error("LR4_LOCAL_RPC_URL_REQUIRED");
  }
  const output = resolve(root);
  const ctx = await setup(mode === "sepolia" ? "sepolia" : "localhost");
  try {
    const deployment = join(output, "deployment.json");
    if (mode === "deploy") await deploy(ctx, deployment);
    if (mode === "local") await local(ctx, deployment, output);
    if (mode === "sepolia") await sepolia(ctx, join(output, "sepolia-journal.json"), output, BigInt(options[1]));
  } finally {
    await ctx.provider.destroy();
  }
}

main().catch(error => {
  console.error(error.code || (/^(LR4_|waiting_for_receipt)/.test(error.message) ? error.message : "LR4_CHAIN_ERROR"));
  process.exitCode = 1;
});
