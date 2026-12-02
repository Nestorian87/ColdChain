const assert = require("node:assert/strict");
const { mkdtempSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { Wallet, toQuantity } = require("ethers");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { setup, deploy, connect, Journal, JournalWallet, readJson } = require("../../scripts/runtime");
const { scenario } = require("../../scripts/flow");
const { Documents } = require("../../scripts/documents");

const temp = () => mkdtempSync(join(tmpdir(), "coldchain-resume-"));

describe("Sepolia journal and time gates with a local EVM", () => {
  it("keeps the signed transaction hash when broadcast fails and sends the same transaction on restart", async () => {
    const ctx = await setup("localhost", true);
    const offline = new Proxy(ctx.provider, {
      get(target, field) {
        if (field === "broadcastTransaction") return async () => { throw new Error("transport interrupted"); };
        const value = Reflect.get(target, field, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });
    const payer = new JournalWallet(Wallet.createRandom().privateKey, offline);
    await ctx.provider.send("hardhat_setBalance", [payer.address, toQuantity(10n ** 18n)]);
    const to = await ctx.roles.buyer.getAddress();
    const before = await ctx.provider.getBalance(to);
    const file = join(temp(), "journal.json");
    const first = new Journal(file, {});
    await assert.rejects(first.transact("transfer", offline, () => payer.sendTransaction({ to, value: 7n })), /waiting_for_receipt/);
    const prepared = readJson(file).transactions.transfer;
    assert.equal(prepared.status, "submitted");
    assert.equal(await ctx.provider.getTransaction(prepared.hash), null);

    const resumed = new Journal(file, {});
    await resumed.reconcile(ctx.provider);
    assert.equal(resumed.data.transactions.transfer.hash, prepared.hash);
    assert.equal(resumed.data.transactions.transfer.status, "confirmed");
    await resumed.reconcile(ctx.provider);
    assert.equal(await ctx.provider.getBalance(to), before + 7n);
    assert.equal(await ctx.provider.getTransactionCount(payer.address), 1);
  });

  it("pins deployment sender and constructor calldata when reopening a manifest", async () => {
    const ctx = await setup("localhost", true);
    const file = join(temp(), "31337.json");
    const first = await deploy(ctx, file);
    const reopened = await deploy(ctx, file);
    assert.deepEqual(reopened.manifest, first.manifest);
    await connect(ctx, readJson(file));
    const supplier = ctx.roles.supplier;
    const modified = { ...ctx, roles: { ...ctx.roles, supplier: ctx.roles.carrier } };
    await assert.rejects(deploy(modified, file), /DEPLOYMENT_INPUT_MISMATCH BatchRegistry/);
    assert.deepEqual(readJson(file), first.manifest);
    assert.ok(await first.batches.hasRole(await first.batches.SUPPLIER_ROLE(), supplier.address));
  });

  it("resumes a real shipment across packet and challenge gates without mining from the runner", async () => {
    const local = await setup("localhost", true);
    const system = await deploy(local);
    const ctx = { ...local, isLocal: false };
    const dir = temp();
    const file = join(dir, "run.json");
    const run = async () => {
      const db = new Documents(join(dir, "documents.sqlite"));
      const journal = new Journal(file, { mode: "normal" });
      try {
        await journal.reconcile(ctx.provider);
        return await scenario(ctx, system, journal, db, "normal");
      } finally { db.close(); }
    };

    const first = await run();
    assert.equal(first.status, "waiting_for_window");
    assert.equal(first.packetSeq, 0);
    const at = Number((await system.escrow.getShipment(first.shipmentId)).startedAt);
    const count = Object.keys(readJson(file).transactions).length;
    assert.deepEqual(await run(), first);
    assert.equal(Object.keys(readJson(file).transactions).length, count);
    await time.increaseTo(at + 43200);
    const half = await run();
    assert.equal(half.packetSeq, 12);
    assert.equal(half.forecastStatus, "confirmed");
    await time.increaseTo(at + 86400);
    const proposed = await run();
    assert.equal(proposed.step, "finalize");
    await time.increaseTo(proposed.until);
    const finished = await run();
    assert.equal(finished.state, "Settled");
    assert.equal(finished.carrierCredit, "1001");
    assert.equal(finished.carrierAvailable, "0");
    assert.deepEqual(await run(), finished);
  });
});
