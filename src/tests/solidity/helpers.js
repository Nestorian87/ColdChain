const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { makeTerms, hashTerms } = require("../../scripts/flow");
const { context, initialRoot, nextRoot } = require("../../scripts/documents");

const hash = text => ethers.id(text);
const { ZeroHash, ZeroAddress } = ethers;
const MODEL = hash("model v1");
const META = hash("batch metadata");
const MANIFEST = hash("model manifest");
const PROOF = hash("proof");
const FEATURES = hash("features");

async function installed() {
  const [admin, supplier, arbiter, oracle, buyer, carrier, stranger, replacement] = await ethers.getSigners();
  const batches = await ethers.deployContract("BatchRegistry", [admin.address, supplier.address]);
  const escrow = await ethers.deployContract("ShipmentEscrow", [admin.address, arbiter.address, batches.target]);
  const telemetry = await ethers.deployContract("TelemetryRegistry", [admin.address, oracle.address, escrow.target]);
  return { admin, supplier, arbiter, oracle, buyer, carrier, stranger, replacement, batches, escrow, telemetry };
}

async function base() {
  const x = await installed();
  const { batches, escrow, telemetry, supplier } = x;
  await batches.configureEscrow(escrow.target);
  await escrow.configureTelemetry(telemetry.target);
  await telemetry.registerModel(MODEL, MANIFEST);
  await batches.connect(supplier).registerBatch(META);
  x.terms = makeTerms(await time.latest(), MODEL);
  return x;
}

async function authorize(x, terms = x.terms, buyer = x.buyer.address, carrier = x.carrier.address, id = 1) {
  return x.batches.connect(x.supplier).authorizeShipment(id, buyer, carrier, hashTerms(terms));
}

async function fund(x, terms = x.terms, buyer = x.buyer, carrier = x.carrier.address, id = 1) {
  return x.escrow.connect(buyer).createShipment(id, carrier, terms, { value: terms.agreedFee });
}

async function funded() {
  const x = await base();
  await authorize(x);
  await fund(x);
  return x;
}

async function toCarrier(x, carrier = x.carrier, batch = 1) {
  await x.batches.connect(x.supplier).proposeCustody(batch, carrier.address);
  await x.batches.connect(carrier).acceptCustody(batch);
}

async function started() {
  const x = await funded();
  await toCarrier(x);
  await x.escrow.connect(x.carrier).startShipment(1);
  x.start = Number((await x.escrow.getShipment(1)).startedAt);
  return x;
}

function packetArgs(start, seq, packetHash = hash(`packet-${seq}`), validBps = 10000) {
  const from = start + seq * 3600;
  return [1, seq, packetHash, from, from + 3600, validBps];
}

async function packets(x, first, last) {
  await time.increaseTo(x.start + (last + 1) * 3600);
  for (let seq = first; seq <= last; seq++) {
    await x.telemetry.connect(x.oracle).commitPacket(...packetArgs(x.start, seq));
  }
}

async function half() {
  const x = await started();
  await packets(x, 0, 11);
  return x;
}

async function all() {
  const x = await half();
  await forecast(x, 4250);
  await packets(x, 12, 23);
  return x;
}

function forecast(x, score = 0, model = MODEL, featuresHash = FEATURES, observedUntil = x.start + 43200) {
  return x.telemetry.connect(x.oracle).submitForecast(1, score, model, featuresHash, observedUntil);
}

async function closeArgs(x, parameters = {}) {
  const { proofHash = PROOF, root = await x.telemetry.packetsRoot(1),
    breach = 0, valid = 10000, gap = 0, from = x.start, to = x.start + 86400 } = parameters;
  return [1, proofHash, root, breach, valid, gap, from, to];
}
async function close(x, parameters) {
  return x.telemetry.connect(x.oracle).closeTelemetry(...await closeArgs(x, parameters));
}

async function deliver(x, handover = true) {
  await x.escrow.connect(x.carrier).markDelivered(1);
  if (handover) {
    await x.batches.connect(x.carrier).proposeCustody(1, x.buyer.address);
    await x.batches.connect(x.buyer).acceptCustody(1);
  }
}

async function proposed() {
  const x = await all();
  await close(x);
  await deliver(x);
  await x.escrow.proposeSettlement(1);
  return x;
}

async function disputed() {
  const x = await proposed();
  await x.escrow.connect(x.buyer).challenge(1, hash("document"));
  return x;
}

function calculateRoot(x, count = 24) {
  let root = initialRoot(context(31337, x.telemetry.target, 1));
  for (let seq = 0; seq < count; seq++) {
    const [, , packetHash, from, to, valid] = packetArgs(x.start, seq);
    root = nextRoot(root, packetHash, seq, from, to, valid);
  }
  return root;
}

module.exports = {
  time, ethers, hash, ZeroHash, ZeroAddress, MODEL, META, MANIFEST, PROOF, FEATURES,
  installed, base, funded, started, half, all, proposed, disputed, authorize, fund, toCarrier, forecast,
  packetArgs, packets, closeArgs, close, deliver, calculateRoot,
};
