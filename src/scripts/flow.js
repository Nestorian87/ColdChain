const { AbiCoder, keccak256 } = require("ethers");
const { now, reach, requireRole, roleAddress, eventArgs } = require("./runtime");
const { batchMetadata, loadReplay, context, prepareDocuments, stubManifest, stubHash } = require("./documents");

const TERM_TUPLE = "tuple(uint256 agreedFee,int16 minTempDeciC,int16 maxTempDeciC,uint32 breachLimitSeconds,uint16 penaltyBps,uint16 riskThresholdBps,uint16 minValidBps,uint32 sampleStepSeconds,uint32 maxGapSeconds,uint64 startBy,uint64 deadline,bytes32 modelHash)";
const hashTerms = terms => keccak256(AbiCoder.defaultAbiCoder().encode([TERM_TUPLE], [terms]));
const makeTerms = (now, modelHash = stubHash, fee = "1001", lead = 3600) => ({
  agreedFee: String(fee), minTempDeciC: 20, maxTempDeciC: 80, breachLimitSeconds: 7200, penaltyBps: 3000,
  riskThresholdBps: 4250, minValidBps: 9000, sampleStepSeconds: 600, maxGapSeconds: 1200,
  startBy: now + lead, deadline: now + lead + 86400, modelHash,
});
const MODES = {
  normal: { replayId: 0, score: 0 },
  penalty: { replayId: 1, score: 4250 },
  forecast_conflict: { replayId: 1, score: 4249, arbitration: true },
  challenge: { replayId: 0, score: 1900, challenge: true, arbitration: true },
  missing_forecast: { replayId: 0 },
  low_coverage: { replayId: 0, score: 1900, lateMissing: true, arbitration: true },
  timeout: { replayId: 0, timeout: true },
  cancelled: { replayId: 0, cancel: true },
};
const STATES = ["Funded", "InTransit", "Delivered", "Proposed", "Disputed", "Settled", "Cancelled"];

function demoReplay(mode) {
  const replay = loadReplay(mode.replayId);
  if (mode.lateMissing) {
    for (let i = 90; i < 114; i++) replay.rows[i] = { ...replay.rows[i], temperatureMilliC: null, quality: "missing" };
  }
  return replay;
}

async function seed(ctx, system, journal, db, modeName, fee = "1001") {
  const mode = MODES[modeName];
  if (!mode) throw new Error("UNKNOWN_SCENARIO");
  const { batches, escrow, telemetry } = system;
  const data = journal.data;
  if (data.mode !== modeName) throw new Error("SCENARIO_JOURNAL_MODE_MISMATCH");
  if (data.shipmentId) return BigInt(data.shipmentId);

  const metadataHash = db.put(batchMetadata(mode.replayId, demoReplay(mode).age));
  const manifestHash = db.put(stubManifest);
  const model = await telemetry.getModel(stubHash);
  if (!model.registered || data.transactions["TelemetryRegistry.registerModel"]) {
    await journal.transact("TelemetryRegistry.registerModel", ctx.provider,
      () => telemetry.connect(requireRole(ctx, "admin")).registerModel(stubHash, manifestHash));
  } else if (model.manifestHash !== manifestHash) {
    throw new Error("STUB_MANIFEST_MISMATCH");
  }
  const registered = await journal.transact("BatchRegistry.registerBatch", ctx.provider,
    () => batches.connect(requireRole(ctx, "supplier")).registerBatch(metadataHash));
  const batchId = eventArgs(batches, registered, "BatchRegistered").batchId;
  const buyer = await roleAddress(ctx, "buyer"), carrier = await roleAddress(ctx, "carrier");
  data.terms ??= makeTerms(await now(ctx), stubHash, fee, ctx.isLocal ? 3600 : 21600);
  data.batchId = String(batchId);
  journal.save();
  await journal.transact("BatchRegistry.authorizeShipment", ctx.provider,
    () => batches.connect(requireRole(ctx, "supplier")).authorizeShipment(batchId, buyer, carrier, hashTerms(data.terms)));
  const created = await journal.transact("ShipmentEscrow.createShipment", ctx.provider,
    () => escrow.connect(requireRole(ctx, "buyer")).createShipment(batchId, carrier, data.terms, { value: data.terms.agreedFee }));
  const shipmentId = eventArgs(escrow, created, "ShipmentCreated").shipmentId;
  data.shipmentId = String(shipmentId);
  journal.save();
  return shipmentId;
}

async function oracleStub(ctx, system, journal, db, id, options = {}) {
  const { batches, escrow, telemetry } = system;
  const shipment = await escrow.getShipment(id);
  const evidence = await telemetry.getEvidence(id);
  if (shipment.terms.modelHash !== stubHash) throw new Error("EXPECTED_STUB_V1_MODEL");
  if (evidence.closed) return { status: "confirmed", proofHash: evidence.proofHash, packetsRoot: evidence.packetsRoot };
  if (shipment.state !== 1n && shipment.state !== 2n) return { status: "failed", state: STATES[Number(shipment.state)] };
  const metadataHash = (await batches.getBatch(shipment.batchId)).metadataHash;
  const metadata = db.read(metadataHash, "batch-metadata");
  const mode = options.mode ?? { replayId: metadata.replayId, score: options.score };
  if (mode.replayId !== metadata.replayId) throw new Error("REPLAY_ID_MISMATCH");
  const replay = demoReplay(mode);
  if (metadata.initialAgeMicroHours !== replay.age) throw new Error("METADATA_AGE_MISMATCH");
  const startedAt = Number(shipment.startedAt);
  const domain = context(ctx.chainId, telemetry.target, id);
  const documents = prepareDocuments(db, domain, startedAt, replay, shipment.terms, metadataHash);
  const score = options.score ?? mode.score;
  const oracle = telemetry.connect(requireRole(ctx, "oracle"));
  const prefix = options.prefix ?? "";
  const send = (name, action) => journal.transact(`${prefix}TelemetryRegistry.${name}`, ctx.provider, action);
  let next = Number(await telemetry.nextPacketSeq(id));

  for (let index = 0; index < next; index++) {
    const onchain = await telemetry.getPacket(id, index);
    if (onchain.packetHash !== documents.packets[index].packetHash) throw new Error("REPLAY_PACKET_HASH_MISMATCH");
    const label = `${prefix}TelemetryRegistry.commitPacket.${index}`;
    if (journal.data.transactions[label]?.status === "submitted") {
      await send(`commitPacket.${index}`, () => { throw new Error("PACKET_ALREADY_COMMITTED"); });
    }
  }

  async function commit(seq) {
    const p = documents.packets[seq];
    if (!await reach(ctx, p.to)) return false;
    await send(`commitPacket.${seq}`, () => oracle.commitPacket(id, seq, p.packetHash, p.from, p.to, p.validBps));
    return true;
  }

  while (next < 12) {
    if (!await commit(next)) return { status: "waiting_for_window", packetSeq: next, until: documents.packets[next].to };
    next++;
  }

  const quality = documents.forecastQuality;
  const eligible = quality.validBps >= Number(shipment.terms.minValidBps) && quality.maxGapSeconds <= Number(shipment.terms.maxGapSeconds);
  const forecastOpen = shipment.state === 1n && await now(ctx) + 1 < startedAt + 86400;
  let forecastStatus = evidence.hasForecast ? "confirmed" : "skipped_missing_score";
  if (evidence.hasForecast && journal.data.transactions[`${prefix}TelemetryRegistry.submitForecast`]?.status === "submitted") {
    await send("submitForecast", () => { throw new Error("FORECAST_ALREADY_COMMITTED"); });
  }
  if (!evidence.hasForecast && score !== undefined) {
    if (!eligible) {
      forecastStatus = "skipped_insufficient_data";
    } else if (!forecastOpen) {
      forecastStatus = "skipped_window_closed";
    } else {
      await send("submitForecast", () => oracle.submitForecast(id, score, stubHash, documents.featuresHash, documents.forecast.observedUntil));
      forecastStatus = "confirmed";
    }
  }
  while (next < 24) {
    if (!await commit(next)) return { status: "waiting_for_window", forecastStatus, packetSeq: next, until: documents.packets[next].to };
    next++;
  }
  const p = documents.proof;
  await send("closeTelemetry", () => oracle.closeTelemetry(id, documents.proofHash, p.packetsRoot,
    p.breachSeconds, p.validBps, p.maxGapSeconds, p.from, p.to));
  return { status: "confirmed", forecastStatus, proofHash: documents.proofHash, packetsRoot: p.packetsRoot };
}

async function scenario(ctx, system, journal, db, modeName, options = {}) {
  const mode = MODES[modeName];
  const id = await seed(ctx, system, journal, db, modeName, options.fee);
  const { batches, escrow } = system;
  let shipment = await escrow.getShipment(id);
  const batchId = shipment.batchId;
  const buyer = () => requireRole(ctx, "buyer");
  const carrier = () => requireRole(ctx, "carrier");
  const send = (label, fn) => journal.transact(label, ctx.provider, fn);
  const waiting = (until, step) => ({ status: "waiting_for_window", shipmentId: String(id), until, step });
  const refresh = async () => { shipment = await escrow.getShipment(id); };

  if (shipment.state === 0n && mode.cancel) {
    const until = Number(shipment.terms.startBy) + 1;
    if (!await reach(ctx, until)) return waiting(until, "funded-timeout");
    await send("ShipmentEscrow.timeout.funded", () => escrow.connect(buyer()).timeout(id));
    await refresh();
  } else if (shipment.state === 0n) {
    const custodian = (await batches.getBatch(batchId)).custodian;
    if (custodian !== shipment.carrier) {
      if (await batches.pendingCustody(batchId) !== shipment.carrier) {
        await send("BatchRegistry.proposeCustody.carrier", () => batches.connect(requireRole(ctx, "supplier")).proposeCustody(batchId, shipment.carrier));
      }
      await send("BatchRegistry.acceptCustody.carrier", () => batches.connect(carrier()).acceptCustody(batchId));
    }
    if (await now(ctx) >= Number(shipment.terms.startBy)) {
      const until = Number(shipment.terms.startBy) + 1;
      if (!await reach(ctx, until)) return waiting(until, "expired-start");
      await send("ShipmentEscrow.timeout.funded", () => escrow.connect(buyer()).timeout(id));
    } else {
      await send("ShipmentEscrow.startShipment", () => escrow.connect(carrier()).startShipment(id));
    }
    await refresh();
  }

  if (options.startOnly) return { status: "confirmed", shipmentId: String(id), state: STATES[Number(shipment.state)] };

  if ([1n, 2n].includes(shipment.state)) {
    const grace = Number(shipment.terms.deadline) + 172800;
    if (mode.timeout || await now(ctx) >= grace) {
      const until = grace + 1;
      if (!await reach(ctx, until)) return waiting(until, "shipment-timeout");
      await send("ShipmentEscrow.timeout.transit", () => escrow.connect(buyer()).timeout(id));
    } else {
      const oracle = await oracleStub(ctx, system, journal, db, id, { mode });
      if (oracle.status === "waiting_for_window") return { ...oracle, shipmentId: String(id) };
      if (oracle.status !== "confirmed") throw new Error(`ORACLE_STATUS ${oracle.status}`);
      if (shipment.state === 1n) {
        await send("ShipmentEscrow.markDelivered", () => escrow.connect(carrier()).markDelivered(id));
      }
      if ((await batches.getBatch(batchId)).custodian !== shipment.buyer) {
        if (await batches.pendingCustody(batchId) !== shipment.buyer) {
          await send("BatchRegistry.proposeCustody.buyer", () => batches.connect(carrier()).proposeCustody(batchId, shipment.buyer));
        }
        await send("BatchRegistry.acceptCustody.buyer", () => batches.connect(buyer()).acceptCustody(batchId));
      }
      await send("ShipmentEscrow.proposeSettlement", () => escrow.connect(buyer()).proposeSettlement(id));
    }
    await refresh();
  }
  if (shipment.state === 3n && mode.challenge && await now(ctx) + 1 < Number(shipment.challengeUntil)) {
    const reason = db.put({ schemaVersion: "coldchain-v1", kind: "challenge", shipmentId: String(id),
      reason: "Demo buyer requests independent review of the proposed allocation." });
    await send("ShipmentEscrow.challenge", () => escrow.connect(buyer()).challenge(id, reason));
    await refresh();
  }
  if (shipment.state === 3n) {
    if (await escrow.paused()) {
      const until = Number(shipment.challengeUntil) + 604800;
      if (!await reach(ctx, until)) return waiting(until, "paused-proposal-timeout");
      await send("ShipmentEscrow.timeout.proposed", () => escrow.connect(buyer()).timeout(id));
    } else {
      const until = Number(shipment.challengeUntil);
      if (!await reach(ctx, until)) return waiting(until, "finalize");
      await send("ShipmentEscrow.finalize", () => escrow.connect(buyer()).finalize(id));
    }
    await refresh();
  }
  if (shipment.state === 4n) {
    const until = Number(shipment.disputedAt) + 604800;
    if (mode.arbitration && await now(ctx) + 1 < until) {
      await send("ShipmentEscrow.resolveDispute", () => escrow.connect(requireRole(ctx, "arbiter")).resolveDispute(id, 6500));
    } else {
      if (!await reach(ctx, until)) return waiting(until, "arbitration-timeout");
      await send("ShipmentEscrow.timeout.disputed", () => escrow.connect(buyer()).timeout(id));
    }
    await refresh();
  }
  if ([5n, 6n].includes(shipment.state)) {
    for (const [role, address] of [["buyer", shipment.buyer], ["carrier", shipment.carrier]]) {
      const label = `ShipmentEscrow.withdraw.${role}`;
      if (await escrow.credits(address) > 0n || journal.data.transactions[label]?.status === "submitted") {
        await send(label, () => escrow.connect(requireRole(ctx, role)).withdraw());
      }
    }
  }
  return { status: "confirmed", mode: modeName, shipmentId: String(id), state: STATES[Number(shipment.state)],
    buyerCredit: String(shipment.buyerCredit), carrierCredit: String(shipment.carrierCredit),
    buyerAvailable: String(await escrow.credits(shipment.buyer)), carrierAvailable: String(await escrow.credits(shipment.carrier)) };
}

module.exports = { makeTerms, hashTerms, MODES, STATES, demoReplay, seed, oracleStub, scenario };
