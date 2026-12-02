const { expect } = require("chai");
const { setup, deploy, Journal } = require("../../scripts/runtime");
const { scenario } = require("../../scripts/flow");
const { Documents, canonical, sha256, checkDocument, context, verifyProof, scaleDecimal, features, aggregate } = require("../../scripts/documents");

describe("SQLite commitments and real on-chain replay", () => {
  it("sorts ASCII keys including integer-like names and rejects unsafe values", () => {
    expect(canonical({ 2: 2, 10: 10, nested: { z: false, a: [null, "\x7f"] } }).toString())
      .to.equal('{"10":10,"2":2,"nested":{"a":[null,"\\u007f"],"z":false}}');
    for (const value of [1.01, Infinity, NaN, 9007199254740992, "молоко", undefined, Array(2)]) {
      expect(() => canonical(value)).to.throw(TypeError);
    }
    expect(scaleDecimal("-0.0005", 3)).to.equal(-1);
    expect(scaleDecimal("1.2345", 3)).to.equal(1235);
  });

  it("computes exact sample variance, inclusive range and edge gaps", () => {
    const samples = [null, 2000, 8000, 9000, null, null].map(temperatureMilliC => ({
      temperatureMilliC, humidityCentiPct: 7000,
    }));
    expect(aggregate(samples, { minTempDeciC: 20, maxTempDeciC: 80 }))
      .to.deep.equal({ validBps: 5000, breachSeconds: 600, maxGapSeconds: 1200 });
    expect(features(samples, 12550000)).to.deep.equal({
      temp_mean: "6.333333", temp_max: "9.000000", temp_std: "3.785939", humidity_mean: "70.000000",
      minutes_above8: 10, degree_hours_above8: "0.166667", initial_age_h: "12.550000", missing_fraction: "0.500000",
    });
  });

  it("stores exact canonical bytes and distinguishes changed, missing and pretty-printed documents", () => {
    const db = new Documents(":memory:");
    try {
      const data = { replayId: 0, initialAgeMicroHours: 120000, schemaVersion: "coldchain-v1", kind: "batch-metadata" };
      const hash = db.put(data);
      expect(db.get(hash)).to.deep.equal(canonical(data));
      expect(db.put(data)).to.equal(hash);
      expect(db.read(hash, data.kind)).to.deep.equal(data);
      const pretty = Buffer.from(JSON.stringify(data, null, 2));
      expect(() => checkDocument(sha256(pretty), pretty, data.kind)).to.throw("NON_CANONICAL_JSON");
      expect(() => checkDocument(hash, pretty, data.kind)).to.throw("INTEGRITY_MISMATCH");
      expect(() => db.read("0xdead", data.kind)).to.throw("DATA_UNAVAILABLE");
    } finally { db.close(); }
  });

  it("verifies the live penalty proof, rejects one changed byte and resumes without re-sending", async () => {
    const ctx = await setup("localhost", true);
    const system = await deploy(ctx);
    const journal = new Journal(undefined, { mode: "penalty" });
    const db = new Documents(":memory:");
    try {
      const result = await scenario(ctx, system, journal, db, "penalty");
      expect(result).to.include({ status: "confirmed", state: "Settled", buyerCredit: "300", carrierCredit: "701" });
      const { escrow, telemetry } = system;
      const id = BigInt(result.shipmentId);
      const shipment = await escrow.getShipment(id), evidence = await telemetry.getEvidence(id);
      const domain = context(ctx.chainId, telemetry.target, id);
      const check = (bytes, packet = seq => telemetry.getPacket(id, seq)) => verifyProof(db, domain, shipment, evidence, packet, bytes);
      expect(await check()).to.deep.equal({
        status: "INTEGRITY_OK", proofHash: evidence.proofHash, packetsRoot: evidence.packetsRoot, packets: 24,
      });
      const replacement = db.get(evidence.proofHash);
      replacement[replacement.length - 1] ^= 1;
      await expect(check(replacement)).to.be.rejectedWith("INTEGRITY_MISMATCH");
      await expect(check(undefined, async seq => {
        const packet = await telemetry.getPacket(id, seq);
        return seq === 0 ? { ...packet.toObject(), validBps: 9 } : packet;
      })).to.be.rejectedWith("ONCHAIN_PACKET_MISMATCH");
      const transactions = Object.keys(journal.data.transactions);
      expect(await scenario(ctx, system, journal, db, "penalty")).to.deep.equal(result);
      expect(Object.keys(journal.data.transactions)).to.deep.equal(transactions);
    } finally { db.close(); }
  });
});
