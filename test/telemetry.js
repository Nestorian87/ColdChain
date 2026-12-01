const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { time, hash, ZeroHash, ZeroAddress, MODEL, MANIFEST, FEATURES, PROOF, base, funded, started, half, all,
  forecast, packetArgs, packets, close, closeArgs, deliver, calculateRoot } = require("./helpers");

describe("TelemetryRegistry", () => {
  it("enforces admin model registration and immutable model records", async () => {
    const { telemetry, oracle } = await loadFixture(base);
    const model = hash("model v2");
    expect((await telemetry.getModel(model)).registered).to.equal(false);
    await expect(telemetry.connect(oracle).registerModel(model, MANIFEST)).to.be.revertedWithCustomError(telemetry, "AccessControlUnauthorizedAccount");
    await expect(telemetry.registerModel(ZeroHash, MANIFEST)).to.be.revertedWithCustomError(telemetry, "InvalidHash");
    await expect(telemetry.registerModel(model, ZeroHash)).to.be.revertedWithCustomError(telemetry, "InvalidHash");
    await expect(telemetry.registerModel(MODEL, MANIFEST)).to.be.revertedWithCustomError(telemetry, "ModelAlreadyRegistered");
    const timestamp = (await time.latest()) + 10;
    await time.setNextBlockTimestamp(timestamp);
    await expect(telemetry.registerModel(model, MANIFEST)).to.emit(telemetry, "ModelRegistered").withArgs(model, MANIFEST, timestamp);
    const record = await telemetry.getModel(model);
    expect(record.toArray()).to.deep.equal([MANIFEST, BigInt(timestamp), true]);
  });

  it("replaces the oracle atomically even while paused", async () => {
    const x = await loadFixture(started);
    const { oracle, telemetry, replacement, admin } = x;
    const role = await telemetry.ORACLE_ROLE();
    expect(await telemetry.oracle()).to.equal(oracle.address);
    await expect(telemetry.connect(oracle).replaceOracle(replacement.address)).to.be.revertedWithCustomError(telemetry, "AccessControlUnauthorizedAccount");
    await expect(telemetry.replaceOracle(ZeroAddress)).to.be.revertedWithCustomError(telemetry, "ZeroAddress");
    await expect(telemetry.replaceOracle(oracle.address)).to.be.revertedWithCustomError(telemetry, "ManagedOracleRole");
    await expect(telemetry.grantRole(role, replacement.address)).to.be.revertedWithCustomError(telemetry, "ManagedOracleRole");
    await expect(telemetry.revokeRole(role, oracle.address)).to.be.revertedWithCustomError(telemetry, "ManagedOracleRole");
    await expect(telemetry.connect(oracle).renounceRole(role, oracle.address)).to.be.revertedWithCustomError(telemetry, "ManagedOracleRole");
    await telemetry.pause();
    await expect(telemetry.replaceOracle(replacement.address))
      .to.emit(telemetry, "RoleRevoked").withArgs(role, oracle.address, admin.address)
      .and.to.emit(telemetry, "RoleGranted").withArgs(role, replacement.address, admin.address)
      .and.to.emit(telemetry, "OracleReplaced").withArgs(oracle.address, replacement.address);
    expect(await telemetry.oracle()).to.equal(replacement.address);
    expect(await telemetry.hasRole(role, oracle.address)).to.equal(false);
    await time.increaseTo(x.start + 3600);
    await expect(telemetry.connect(replacement).commitPacket(...packetArgs(x.start, 0))).to.be.revertedWithCustomError(telemetry, "EnforcedPause");
    await telemetry.unpause();
    await expect(telemetry.connect(oracle).commitPacket(...packetArgs(x.start, 0))).to.be.revertedWithCustomError(telemetry, "AccessControlUnauthorizedAccount");
    await telemetry.connect(replacement).commitPacket(...packetArgs(x.start, 0));
  });

  it("keeps ordinary AccessControl operations available", async () => {
    const { telemetry, replacement } = await loadFixture(base);
    const role = hash("OTHER_ROLE");
    await telemetry.pause();
    await telemetry.grantRole(role, replacement.address);
    expect(await telemetry.hasRole(role, replacement.address)).to.equal(true);
    await telemetry.revokeRole(role, replacement.address);
    await telemetry.grantRole(role, replacement.address);
    await telemetry.connect(replacement).renounceRole(role, replacement.address);
    expect(await telemetry.hasRole(role, replacement.address)).to.equal(false);
    await telemetry.registerModel(hash("model while paused"), MANIFEST);
  });

  it("distinguishes unknown shipment, unknown packet and a zero pre-start root", async () => {
    const { telemetry } = await loadFixture(funded);
    for (const invoke of [() => telemetry.getEvidence(0), () => telemetry.getPacket(0, 0),
      () => telemetry.nextPacketSeq(0), () => telemetry.packetsRoot(0)]) {
      await expect(invoke()).to.be.revertedWithCustomError(telemetry, "UnknownShipment").withArgs(0);
    }
    await expect(telemetry.getPacket(1, 0)).to.be.revertedWithCustomError(telemetry, "UnknownPacket").withArgs(1, 0);
    expect(await telemetry.packetsRoot(1)).to.equal(ZeroHash);
    expect((await telemetry.getEvidence(1)).packetsRoot).to.equal(ZeroHash);
  });

  it("requires InTransit for packets and forecasts, and an active delivery state for closing", async () => {
    const x = await loadFixture(funded);
    for (const fn of [() => x.telemetry.connect(x.oracle).commitPacket(...packetArgs(0, 0)),
      () => forecast(x, 0, MODEL, FEATURES, 0), () => close(x, { from: 0, to: 0 })]) {
      await expect(fn()).to.be.revertedWithCustomError(x.telemetry, "InvalidState");
    }
  });

  it("rejects malformed, future and out-of-sequence packets", async () => {
    const x = await loadFixture(started);
    const telemetry = x.telemetry.connect(x.oracle), args = packetArgs(x.start, 0);
    for (const [parameters, error] of [
      [packetArgs(x.start, 24), "InvalidSequence"], [packetArgs(x.start, 1), "InvalidSequence"],
      [packetArgs(x.start, 0, ZeroHash), "InvalidHash"], [packetArgs(x.start, 0, PROOF, 10001), "InvalidBps"],
      [packetArgs(x.start + 1, 0), "InvalidWindow"], [[...args.slice(0, 4), args[4] + 1, 10000], "InvalidWindow"],
      [args, "TooEarly"],
    ]) await expect(telemetry.commitPacket(...parameters)).to.be.revertedWithCustomError(telemetry, error);
    expect(await telemetry.nextPacketSeq(1)).to.equal(0n);
  });

  it("accepts a packet at its exact end, emits the new root and rejects a replay", async () => {
    const x = await loadFixture(started);
    expect(await x.telemetry.packetsRoot(1)).to.equal(calculateRoot(x, 0));
    const [id, seq, packetHash, from, to, valid] = packetArgs(x.start, 0);
    await time.setNextBlockTimestamp(to);
    await expect(x.telemetry.connect(x.oracle).commitPacket(id, seq, packetHash, from, to, valid))
      .to.emit(x.telemetry, "PacketCommitted").withArgs(id, seq, packetHash, from, to, valid, calculateRoot(x, 1));
    expect((await x.telemetry.getPacket(id, seq)).toArray()).to.deep.equal([packetHash, BigInt(from), BigInt(to), BigInt(valid)]);
    await expect(x.telemetry.connect(x.oracle).commitPacket(id, seq, packetHash, from, to, valid))
      .to.be.revertedWithCustomError(x.telemetry, "InvalidSequence").withArgs(1, 0);
  });

  it("distinguishes zero from missing and records the complete unique forecast event", async () => {
    const x = await loadFixture(half);
    const observed = x.start + 43200;
    expect((await x.telemetry.getEvidence(1)).hasForecast).to.equal(false);
    await expect(forecast(x)).to.emit(x.telemetry, "ForecastSubmitted").withArgs(1, MODEL, 0, FEATURES, observed);
    const stored = await x.telemetry.getEvidence(1);
    expect([stored.hasForecast, stored.scoreBps, stored.featuresHash, stored.observedUntil]).to.deep.equal([true, 0n, FEATURES, BigInt(observed)]);
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "AlreadyForecasted");
  });

  it("validates score, hashes and the exact registered model", async () => {
    const x = await loadFixture(half);
    const unknown = hash("unregistered");
    const mismatch = hash("registered but wrong");
    await x.telemetry.registerModel(mismatch, MANIFEST);
    for (const [call, error] of [[() => forecast(x, 10001), "InvalidScore"],
      [() => forecast(x, 0, MODEL, ZeroHash), "InvalidHash"],
      [() => forecast(x, 0, unknown), "ModelNotRegistered"],
      [() => forecast(x, 0, mismatch), "ModelMismatch"],
      [() => forecast(x, 0, MODEL, FEATURES, x.start + 43199), "InvalidWindow"]]) {
      await expect(call()).to.be.revertedWithCustomError(x.telemetry, error);
    }
    await expect(x.telemetry.connect(x.buyer).submitForecast(1, 0, MODEL, FEATURES, x.start + 43200))
      .to.be.revertedWithCustomError(x.telemetry, "AccessControlUnauthorizedAccount");
  });

  it("enforces the half-open forecast time window and the prefix of 12 packets", async () => {
    const x = await loadFixture(started);
    await time.setNextBlockTimestamp(x.start + 43199);
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "TooEarly");
    await time.setNextBlockTimestamp(x.start + 43200);
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "MissingPacket");
    await time.setNextBlockTimestamp(x.start + 86400);
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "TooLate");
  });

  it("rejects closure with missing packets and malformed final proof fields", async () => {
    let x = await loadFixture(started);
    await expect(close(x)).to.be.revertedWithCustomError(x.telemetry, "MissingPacket");
    x = await loadFixture(all);
    for (const [input, error] of [[{ proofHash: ZeroHash }, "InvalidHash"], [{ root: ZeroHash }, "PacketRootMismatch"],
      [{ from: x.start - 1 }, "InvalidWindow"], [{ to: x.start + 86401 }, "InvalidWindow"],
      [{ breach: 86401 }, "InvalidWindow"], [{ gap: 86401 }, "InvalidWindow"], [{ valid: 10001 }, "InvalidBps"]]) {
      await expect(close(x, input)).to.be.revertedWithCustomError(x.telemetry, error);
    }
    await expect(x.telemetry.connect(x.buyer).closeTelemetry(...await closeArgs(x)))
      .to.be.revertedWithCustomError(x.telemetry, "AccessControlUnauthorizedAccount");
  });

  it("stores low coverage without a forecast after delivery and verifies the 24-packet root", async () => {
    const x = await loadFixture(half);
    await packets(x, 12, 23);
    await deliver(x, false);
    const root = calculateRoot(x);
    expect(await x.telemetry.nextPacketSeq(1)).to.equal(24n);
    expect(await x.telemetry.packetsRoot(1)).to.equal(root);
    await expect(close(x, { valid: 8000, gap: 2400 })).to.emit(x.telemetry, "TelemetryClosed")
      .withArgs(1, PROOF, root, 0, 8000, 2400, x.start, x.start + 86400);
    const evidence = await x.telemetry.getEvidence(1);
    expect([evidence.closed, evidence.hasForecast, evidence.validBps, evidence.packetsRoot]).to.deep.equal([true, false, 8000n, root]);
    await expect(close(x)).to.be.revertedWithCustomError(x.telemetry, "AlreadyClosed");
  });

  it("rejects additional telemetry after closing in transit", async () => {
    const x = await loadFixture(all);
    await close(x);
    await expect(x.telemetry.connect(x.oracle).commitPacket(...packetArgs(x.start, 23)))
      .to.be.revertedWithCustomError(x.telemetry, "AlreadyClosed");
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "AlreadyClosed");
  });

  it("blocks forecast and proof transactions during pause and allows reads", async () => {
    const x = await loadFixture(half);
    await x.telemetry.pause();
    await expect(forecast(x)).to.be.revertedWithCustomError(x.telemetry, "EnforcedPause");
    await expect(close(x)).to.be.revertedWithCustomError(x.telemetry, "EnforcedPause");
    expect(await x.telemetry.paused()).to.equal(true);
    expect(await x.telemetry.nextPacketSeq(1)).to.equal(12n);
  });
});
