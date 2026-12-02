const { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } = require("node:fs");
const { dirname } = require("node:path");
const { DatabaseSync } = require("node:sqlite");
const { AsyncLocalStorage } = require("node:async_hooks");
const { JsonRpcProvider, Wallet, Contract, ContractFactory, Transaction, ZeroAddress } = require("ethers");
const hre = require("hardhat");

const NAMES = ["BatchRegistry", "ShipmentEscrow", "TelemetryRegistry"];
const ROLES = ["admin", "supplier", "arbiter", "oracle", "buyer", "carrier"];
const beforeBroadcast = new AsyncLocalStorage();

class JournalWallet extends Wallet {
  async sendTransaction(request) {
    const persist = beforeBroadcast.getStore();
    if (!persist) return super.sendTransaction(request);
    const signed = await this.signTransaction(await this.populateTransaction(request));
    persist(signed);
    return this.provider.broadcastTransaction(signed);
  }
}

function readJson(path, fallback) {
  return existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : fallback;
}

function writeJson(path, data) {
  mkdirSync(dirname(path), { recursive: true });
  const temp = `${path}.${process.pid}.tmp`;
  writeFileSync(temp, JSON.stringify(data, (_, value) => typeof value === "bigint" ? value.toString() : value, 2) + "\n");
  renameSync(temp, path);
}

async function withWriterLock(path, action) {
  mkdirSync(dirname(path), { recursive: true });
  const lock = new DatabaseSync(path);
  try {
    lock.exec("PRAGMA busy_timeout = 1000; BEGIN IMMEDIATE");
    try { return await action(); }
    finally { lock.exec("ROLLBACK"); }
  } finally { lock.close(); }
}

async function setup(network, inProcess = false) {
  if (!["localhost", "sepolia"].includes(network)) throw new Error("Expected localhost or sepolia");
  const isLocal = network === "localhost";
  const chainId = isLocal ? 31337 : 11155111;
  const url = isLocal ? process.env.RPC_URL || "http://127.0.0.1:8545" : process.env.SEPOLIA_RPC_URL;
  if (!inProcess && !url) throw new Error("SEPOLIA_RPC_URL is required");
  // The same calldata can take a different path after the previous state-changing receipt.
  const provider = inProcess ? hre.ethers.provider : new JsonRpcProvider(url, undefined, { cacheTimeout: -1 });
  let detected;
  try { detected = await provider.send("eth_chainId", []); }
  catch { throw new Error(`${network.toUpperCase()}_RPC_UNREACHABLE`); }
  if (BigInt(detected) !== BigInt(chainId)) throw new Error("CHAIN_ID_MISMATCH");
  const roles = {};
  if (isLocal) {
    for (const [index, role] of ROLES.entries()) roles[role] = await provider.getSigner(index);
  } else {
    for (const role of ROLES) {
      const field = `${role.toUpperCase()}_PRIVATE_KEY`;
      if (process.env[field]) {
        try {
          roles[role] = new JournalWallet(process.env[field], provider);
        } catch {
          throw new Error(`${field} is not a valid test-account key`);
        }
      }
      const addressField = `${role.toUpperCase()}_ADDRESS`;
      if (roles[role] && process.env[addressField] &&
          hre.ethers.getAddress(process.env[addressField]) !== roles[role].address) {
        throw new Error(`${addressField} does not match the signer`);
      }
    }
  }
  return { provider, roles, chainId, isLocal, network };
}

function requireRole(ctx, role) {
  if (!ctx.roles[role]) throw new Error(`${role.toUpperCase()}_PRIVATE_KEY is required for this step`);
  return ctx.roles[role];
}

async function roleAddress(ctx, role) {
  if (ctx.roles[role]) return ctx.roles[role].getAddress();
  const field = `${role.toUpperCase()}_ADDRESS`;
  if (!process.env[field]) throw new Error(`${field} or ${role.toUpperCase()}_PRIVATE_KEY is required`);
  return hre.ethers.getAddress(process.env[field]);
}

async function now(ctx) {
  return Number(BigInt((await ctx.provider.send("eth_getBlockByNumber", ["latest", false])).timestamp));
}

async function reach(ctx, timestamp) {
  if (await now(ctx) >= timestamp) return true;
  if (!ctx.isLocal) return false;
  await ctx.provider.send("evm_setNextBlockTimestamp", [timestamp]);
  await ctx.provider.send("evm_mine", []);
  return true;
}

class Journal {
  constructor(path, defaults) {
    this.path = path;
    this.data = path ? readJson(path, defaults) : defaults;
    this.data.transactions ??= {};
  }

  save() {
    if (this.path) writeJson(this.path, this.data);
  }

  async reconcile(provider) {
    for (const [label, entry] of Object.entries(this.data.transactions)) {
      if (entry.status !== "submitted") continue;
      await this.transact(label, provider, () => { throw new Error("PENDING_RECEIPT_REQUIRED"); });
    }
  }

  async transact(label, provider, send) {
    const previous = this.data.transactions[label];
    if (previous?.status === "confirmed") {
      const receipt = await provider.getTransactionReceipt(previous.hash);
      if (!receipt || receipt.status !== 1 || receipt.blockHash !== previous.blockHash) throw new Error(`RECEIPT_REORG ${label}`);
      return receipt;
    }
    let tx;
    let receipt;
    if (previous?.status === "submitted") {
      receipt = await provider.getTransactionReceipt(previous.hash);
      if (!receipt) {
        const signed = readJson(this.signedPath(previous.hash));
        if (signed && !await provider.getTransaction(previous.hash)) {
          if (Transaction.from(signed).hash !== previous.hash) throw new Error(`SIGNED_TRANSACTION_MISMATCH ${label}`);
          try { await provider.broadcastTransaction(signed); } catch { /* Reconcile the original hash on the next run. */ }
          receipt = await provider.getTransactionReceipt(previous.hash);
        }
        if (!receipt) throw new Error(`waiting_for_receipt ${label} ${previous.hash}`);
      }
    } else {
      const persist = signed => {
        const hash = Transaction.from(signed).hash;
        writeJson(this.signedPath(hash), signed);
        this.data.transactions[label] = { hash, status: "submitted" };
        this.save();
      };
      try {
        tx = this.path ? await beforeBroadcast.run(persist, send) : await send();
      } catch (error) {
        const prepared = this.data.transactions[label];
        if (prepared?.status === "submitted") throw new Error(`waiting_for_receipt ${label} ${prepared.hash}`);
        throw error;
      }
      const prepared = this.data.transactions[label];
      if (prepared?.status === "submitted" && prepared.hash !== tx.hash) throw new Error(`BROADCAST_HASH_MISMATCH ${label}`);
      this.data.transactions[label] = { hash: tx.hash, status: "submitted" };
      this.save();
      try {
        receipt = await tx.wait(1, 120000);
      } catch (error) {
        if (error.code === "TIMEOUT") throw new Error(`waiting_for_receipt ${label} ${tx.hash}`);
        if (error.code === "TRANSACTION_REPLACED") throw new Error(`TRANSACTION_REPLACED ${label} ${tx.hash}`);
        if (!error.receipt) throw error;
        receipt = error.receipt;
      }
    }
    if (receipt.hash !== this.data.transactions[label].hash) throw new Error(`RECEIPT_HASH_MISMATCH ${label}`);
    this.data.transactions[label] = {
      hash: receipt.hash, status: receipt.status === 1 ? "confirmed" : "reverted",
      blockHash: receipt.blockHash, block: String(receipt.blockNumber), gasUsed: String(receipt.gasUsed),
      ...(receipt.contractAddress && { contractAddress: receipt.contractAddress }),
    };
    this.save();
    if (receipt.status !== 1) throw new Error(`TRANSACTION_REVERTED ${label}`);
    return receipt;
  }

  signedPath(hash) { return `.coldchain/signed/${hash}.json`; }
}

async function deploy(ctx, manifestPath, factories = {}) {
  const journal = new Journal(manifestPath, {
    schemaVersion: "1.0", specVersion: "1.0", chainId: ctx.chainId,
    compiler: "0.8.28+commit.7893614a", optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun", contracts: {},
  });
  const manifest = journal.data;
  if (manifest.chainId !== ctx.chainId || !manifest.contracts) throw new Error("DEPLOYMENT_CHAIN_MISMATCH");
  const specs = {
    BatchRegistry: [await roleAddress(ctx, "admin"), await roleAddress(ctx, "supplier")],
    ShipmentEscrow: [await roleAddress(ctx, "admin"), await roleAddress(ctx, "arbiter")],
    TelemetryRegistry: [await roleAddress(ctx, "admin"), await roleAddress(ctx, "oracle")],
  };
  const admin = requireRole(ctx, "admin");
  const contracts = {};
  for (const name of NAMES) {
    const args = [...specs[name]];
    if (name === "ShipmentEscrow") args.push(await contracts.BatchRegistry.getAddress());
    if (name === "TelemetryRegistry") args.push(await contracts.ShipmentEscrow.getAddress());
    const artifact = factories[name] ?? await hre.artifacts.readArtifact(name);
    const factory = new ContractFactory(artifact.abi, artifact.bytecode, admin);
    const receipt = await journal.transact(`deploy.${name}`, ctx.provider, async () => {
      const instance = await factory.deploy(...args);
      return instance.deploymentTransaction();
    });
    const tx = await ctx.provider.getTransaction(receipt.hash);
    const expected = await factory.getDeployTransaction(...args);
    if (!tx || tx.from !== await admin.getAddress() || tx.data !== expected.data) {
      throw new Error(`DEPLOYMENT_INPUT_MISMATCH ${name}`);
    }
    manifest.contracts[name] = {
      address: receipt.contractAddress, deploymentBlock: String(receipt.blockNumber), transactionHash: receipt.hash,
      constructorArguments: args,
    };
    journal.save();
    contracts[name] = factory.attach(receipt.contractAddress);
  }
  const { BatchRegistry: batches, ShipmentEscrow: escrow, TelemetryRegistry: telemetry } = contracts;
  await journal.transact("configure.BatchRegistry.configureEscrow", ctx.provider, () => batches.configureEscrow(escrow.target));
  await journal.transact("configure.ShipmentEscrow.configureTelemetry", ctx.provider, () => escrow.configureTelemetry(telemetry.target));
  await checkLinks(batches, escrow, telemetry);
  if (!manifest.configured) {
    for (const [contract, role, address] of [
      [batches, await batches.SUPPLIER_ROLE(), specs.BatchRegistry[1]],
      [escrow, await escrow.ARBITER_ROLE(), specs.ShipmentEscrow[1]],
      [telemetry, await telemetry.ORACLE_ROLE(), specs.TelemetryRegistry[1]],
      ...[batches, escrow, telemetry].map(instance => [instance, hre.ethers.ZeroHash, specs.BatchRegistry[0]]),
    ]) {
      if (!await contract.hasRole(role, address)) throw new Error("DEPLOYMENT_ROLE_MISMATCH");
    }
    if (await telemetry.oracle() !== specs.TelemetryRegistry[1]) throw new Error("DEPLOYMENT_ORACLE_MISMATCH");
  }
  manifest.configured = true;
  journal.save();
  return { batches, escrow, telemetry, manifest };
}

async function connect(ctx, manifest) {
  if (!manifest?.configured || manifest.chainId !== ctx.chainId) throw new Error("DEPLOYMENT_MANIFEST_REQUIRED");
  const instances = [];
  for (const name of NAMES) {
    const item = manifest.contracts[name];
    const receipt = await ctx.provider.getTransactionReceipt(item.transactionHash);
    const code = await ctx.provider.getCode(item.address);
    if (code === "0x" || !receipt || receipt.status !== 1 || receipt.contractAddress !== item.address ||
        String(receipt.blockNumber) !== item.deploymentBlock) throw new Error(`DEPLOYMENT_NOT_FOUND ${name}`);
    const { abi } = await hre.artifacts.readArtifact(name);
    instances.push(new Contract(item.address, abi, ctx.provider));
  }
  const [batches, escrow, telemetry] = instances;
  await checkLinks(batches, escrow, telemetry);
  return { batches, escrow, telemetry, manifest };
}

async function checkLinks(batches, escrow, telemetry) {
  if (await escrow.batchRegistry() !== batches.target || await batches.escrow() !== escrow.target ||
      await escrow.telemetry() !== telemetry.target || await telemetry.escrow() !== escrow.target ||
      escrow.target === ZeroAddress) throw new Error("DEPLOYMENT_LINK_MISMATCH");
}

function eventArgs(contract, receipt, name) {
  for (const log of receipt.logs) {
    if (log.address.toLowerCase() !== contract.target.toLowerCase()) continue;
    const event = contract.interface.parseLog(log);
    if (event?.name === name) return event.args;
  }
  throw new Error(`EVENT_NOT_FOUND ${name}`);
}

module.exports = { setup, deploy, connect, reach, now, requireRole, roleAddress, Journal, JournalWallet, readJson, writeJson, withWriterLock, eventArgs, ROLES, NAMES };
