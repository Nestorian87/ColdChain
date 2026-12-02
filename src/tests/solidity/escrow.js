const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { ethers, time, hash, ZeroAddress, ZeroHash, MODEL, META, installed, base, funded, started, half, all,
  proposed, disputed, authorize, fund, toCarrier, forecast, packets, close, deliver } = require("./helpers");
const { makeTerms, hashTerms } = require("../../scripts/flow");

describe("ShipmentEscrow", () => {
  it("rejects zero constructor arguments and non-contract dependencies", async () => {
    const { admin, supplier, arbiter, oracle, buyer, batches, escrow, telemetry } = await loadFixture(installed);
    for (const [factory, args, expected] of [
      ["BatchRegistry", [ZeroAddress, supplier.address], "ZeroAddress"],
      ["BatchRegistry", [admin.address, ZeroAddress], "ZeroAddress"],
      ["ShipmentEscrow", [ZeroAddress, arbiter.address, batches.target], "ZeroAddress"],
      ["ShipmentEscrow", [admin.address, ZeroAddress, batches.target], "ZeroAddress"],
      ["ShipmentEscrow", [admin.address, arbiter.address, ZeroAddress], "ZeroAddress"],
      ["ShipmentEscrow", [admin.address, arbiter.address, buyer.address], "InvalidConfiguration"],
      ["TelemetryRegistry", [ZeroAddress, oracle.address, escrow.target], "ZeroAddress"],
      ["TelemetryRegistry", [admin.address, ZeroAddress, escrow.target], "ZeroAddress"],
      ["TelemetryRegistry", [admin.address, oracle.address, ZeroAddress], "ZeroAddress"],
      ["TelemetryRegistry", [admin.address, oracle.address, telemetry.target], "InvalidConfiguration"],
    ]) {
      const current = { BatchRegistry: batches, ShipmentEscrow: escrow, TelemetryRegistry: telemetry }[factory];
      await expect(ethers.deployContract(factory, args)).to.be.revertedWithCustomError(current, expected);
    }
  });

  it("refuses to create before configuration and validates both contract links", async () => {
    const x = await loadFixture(installed);
    const { buyer, admin, arbiter, oracle, batches, escrow, telemetry } = x;
    await expect(fund(x, makeTerms(await time.latest(), MODEL))).to.be.revertedWithCustomError(escrow, "InvalidConfiguration");
    await expect(escrow.connect(buyer).configureTelemetry(telemetry.target)).to.be.revertedWithCustomError(escrow, "AccessControlUnauthorizedAccount");
    await expect(escrow.configureTelemetry(ZeroAddress)).to.be.revertedWithCustomError(escrow, "ZeroAddress");
    await expect(escrow.configureTelemetry(batches.target)).to.be.revertedWithCustomError(escrow, "InvalidConfiguration");
    const wrongEscrow = await ethers.deployContract("ShipmentEscrow", [admin.address, arbiter.address, batches.target]);
    const wrongTelemetry = await ethers.deployContract("TelemetryRegistry", [admin.address, oracle.address, wrongEscrow.target]);
    await expect(escrow.configureTelemetry(wrongTelemetry.target)).to.be.revertedWithCustomError(escrow, "InvalidConfiguration");
    await expect(escrow.configureTelemetry(telemetry.target)).to.emit(escrow, "TelemetryConfigured").withArgs(telemetry.target);
    await expect(escrow.configureTelemetry(telemetry.target)).to.be.revertedWithCustomError(escrow, "AlreadyConfigured");
    await telemetry.registerModel(MODEL, META);
    await batches.connect(x.supplier).registerBatch(META);
    x.terms = makeTerms(await time.latest(), MODEL);
    await authorize(x);
    await expect(fund(x)).to.be.revertedWithCustomError(batches, "OnlyEscrow");
    await batches.configureEscrow(escrow.target);
    await fund(x);
    expect(await escrow.telemetry()).to.equal(telemetry.target);
    expect(await escrow.batchRegistry()).to.equal(batches.target);
    expect(await telemetry.escrow()).to.equal(escrow.target);
  });

  it("requires a real batch, exact positive value and distinct parties", async () => {
    const x = await loadFixture(base);
    const { escrow, batches, buyer, carrier, terms } = x;
    await expect(fund(x, terms, buyer, ZeroAddress)).to.be.revertedWithCustomError(escrow, "ZeroAddress");
    await expect(fund(x, terms, buyer, buyer.address)).to.be.revertedWithCustomError(escrow, "UnauthorizedParty");
    await expect(fund(x, { ...terms, agreedFee: "0" })).to.be.revertedWithCustomError(escrow, "IncorrectDeposit");
    await expect(escrow.connect(buyer).createShipment(1, carrier.address, terms, { value: 1000 }))
      .to.be.revertedWithCustomError(escrow, "IncorrectDeposit");
    await expect(fund(x, terms, buyer, carrier.address, 999)).to.be.revertedWithCustomError(batches, "UnknownBatch").withArgs(999);
  });

  const invalidTerms = [
    ["temperature order", x => ({ minTempDeciC: x.maxTempDeciC })],
    ["penalty above basis", () => ({ penaltyBps: 10001 })],
    ["risk threshold above basis", () => ({ riskThresholdBps: 10001 })],
    ["zero coverage threshold", () => ({ minValidBps: 0 })],
    ["coverage above basis", () => ({ minValidBps: 10001 })],
    ["breach greater than the trip", () => ({ breachLimitSeconds: 86401 })],
    ["wrong sample step", () => ({ sampleStepSeconds: 601 })],
    ["gap below one step", () => ({ maxGapSeconds: 0 })],
    ["gap greater than the trip", () => ({ maxGapSeconds: 87000 })],
    ["gap not a multiple of the sample step", () => ({ maxGapSeconds: 601 })],
    ["startBy in the past", () => ({ startBy: 1 })],
    ["deadline too early", x => ({ deadline: x.startBy + 86399 })],
    ["deadline plus grace overflows uint64", () => ({ deadline: 2n ** 64n - 1n })],
    ["zero model hash", () => ({ modelHash: ZeroHash })],
    ["unregistered model hash", () => ({ modelHash: hash("absent model") })],
  ];
  for (const [reason, change] of invalidTerms) {
    it(`rejects Terms with ${reason}`, async () => {
      const x = await loadFixture(base);
      await expect(fund(x, { ...x.terms, ...change(x.terms) })).to.be.revertedWithCustomError(x.escrow, "InvalidTerms");
      expect(await x.escrow.totalLocked()).to.equal(0n);
    });
  }

  it("starts at startBy and only with the designated carrier holding custody", async () => {
    const x = await loadFixture(funded);
    const { escrow, buyer, carrier, terms } = x;
    await expect(escrow.connect(buyer).startShipment(1)).to.be.revertedWithCustomError(escrow, "UnauthorizedParty");
    await expect(escrow.connect(carrier).startShipment(1)).to.be.revertedWithCustomError(escrow, "CustodyMismatch");
    await toCarrier(x);
    await time.setNextBlockTimestamp(terms.startBy);
    await expect(escrow.connect(carrier).startShipment(1)).to.emit(escrow, "ShipmentStarted").withArgs(1, terms.startBy);
    await expect(escrow.connect(carrier).startShipment(1)).to.be.revertedWithCustomError(escrow, "InvalidState");
  });

  it("credits cancellation strictly after startBy, even while paused", async () => {
    const x = await loadFixture(funded);
    const { escrow, buyer, carrier, terms } = x;
    await toCarrier(x);
    await time.setNextBlockTimestamp(terms.startBy);
    await expect(escrow.timeout(1)).to.be.revertedWithCustomError(escrow, "TooEarly");
    await expect(escrow.connect(carrier).startShipment(1)).to.be.revertedWithCustomError(escrow, "TooLate");
    await escrow.pause();
    await expect(escrow.timeout(1)).to.emit(escrow, "Cancelled").withArgs(1, 1001);
    expect((await escrow.getShipment(1)).state).to.equal(6n);
    expect(await escrow.activeShipmentForBatch(1)).to.equal(0n);
    expect(await escrow.credits(buyer.address)).to.equal(1001n);
    await expect(escrow.connect(buyer).withdraw()).to.emit(escrow, "Withdrawn").withArgs(buyer.address, 1001);
    await expect(escrow.timeout(1)).to.be.revertedWithCustomError(escrow, "InvalidState");
  });

  it("checks caller and exact minimum delivery time", async () => {
    const x = await loadFixture(started);
    const { escrow, buyer, carrier, start } = x;
    await expect(escrow.connect(buyer).markDelivered(1)).to.be.revertedWithCustomError(escrow, "UnauthorizedParty");
    await time.setNextBlockTimestamp(start + 86399);
    await expect(escrow.connect(carrier).markDelivered(1)).to.be.revertedWithCustomError(escrow, "TooEarly");
    await time.setNextBlockTimestamp(start + 86400);
    await expect(escrow.connect(carrier).markDelivered(1)).to.emit(escrow, "Delivered").withArgs(1, start + 86400);
  });

  it("accepts delivery at the grace deadline and rejects later settlement proposals", async () => {
    const x = await loadFixture(started);
    const expiry = x.terms.deadline + 172800;
    await time.setNextBlockTimestamp(expiry);
    await expect(x.escrow.connect(x.carrier).markDelivered(1)).to.emit(x.escrow, "Delivered").withArgs(1, expiry);
    await expect(x.escrow.proposeSettlement(1)).to.be.revertedWithCustomError(x.escrow, "TooLate");
    await expect(x.escrow.timeout(1)).to.emit(x.escrow, "Disputed");
  });

  it("rejects delivery after grace and opens a transit timeout only after grace", async () => {
    const x = await loadFixture(started);
    const expiry = x.terms.deadline + 172800;
    await time.setNextBlockTimestamp(expiry);
    await expect(x.escrow.timeout(1)).to.be.revertedWithCustomError(x.escrow, "TooEarly");
    await expect(x.escrow.connect(x.carrier).markDelivered(1)).to.be.revertedWithCustomError(x.escrow, "TooLate");
    const timestamp = (await time.latest()) + 1;
    await expect(x.escrow.timeout(1)).to.emit(x.escrow, "Disputed").withArgs(1, hash("SHIPMENT_TIMEOUT"), 2, timestamp);
  });

  it("requires Delivered, buyer custody and a closed proof", async () => {
    const x = await loadFixture(all);
    const { escrow, batches, buyer, carrier } = x;
    await expect(escrow.proposeSettlement(1)).to.be.revertedWithCustomError(escrow, "InvalidState");
    await deliver(x, false);
    await expect(escrow.proposeSettlement(1)).to.be.revertedWithCustomError(escrow, "CustodyMismatch");
    await batches.connect(carrier).proposeCustody(1, buyer.address);
    await batches.connect(buyer).acceptCustody(1);
    await expect(escrow.proposeSettlement(1)).to.be.revertedWithCustomError(escrow, "EvidenceNotClosed");
    await close(x);
    await expect(escrow.proposeSettlement(1)).to.emit(escrow, "SettlementProposed");
  });

  it("treats a compliant closed proof as normal regardless of a high score", async () => {
    const x = await loadFixture(all);
    await close(x, { breach: 7200, valid: 9000, gap: 1200 });
    await deliver(x);
    const timestamp = (await time.latest()) + 20;
    await time.setNextBlockTimestamp(timestamp);
    await expect(x.escrow.connect(x.stranger).proposeSettlement(1)).to.emit(x.escrow, "SettlementProposed")
      .withArgs(1, 0, 1001, timestamp + 86400);
    const shipment = await x.escrow.getShipment(1);
    expect(shipment.terms.agreedFee).to.equal(1001n);
    expect(shipment.buyerCredit + shipment.carrierCredit).to.equal(0n);
    expect(await x.escrow.totalLocked()).to.equal(1001n);
    expect(await x.escrow.totalCredits()).to.equal(0n);
  });

  it("floors the exact threshold penalty and pays only after finalize", async () => {
    const x = await loadFixture(all);
    await close(x, { breach: 7201 });
    await deliver(x);
    await x.escrow.proposeSettlement(1);
    const s = await x.escrow.getShipment(1);
    expect([s.buyerCredit, s.carrierCredit]).to.deep.equal([0n, 0n]);
    await expect(x.escrow.finalize(1)).to.be.revertedWithCustomError(x.escrow, "TooEarly");
    await expect(x.escrow.timeout(1)).to.be.revertedWithCustomError(x.escrow, "InvalidState");
    await time.setNextBlockTimestamp(s.challengeUntil);
    await expect(x.escrow.finalize(1)).to.emit(x.escrow, "Settled").withArgs(1, 300, 701);
    expect(await x.escrow.credits(x.buyer.address)).to.equal(300n);
    expect(await x.escrow.credits(x.carrier.address)).to.equal(701n);
    await expect(x.escrow.finalize(1)).to.be.revertedWithCustomError(x.escrow, "InvalidState");
  });

  for (const [reason, parameters, score, late] of [
    ["LATE_DELIVERY", { valid: 1000, gap: 7200 }, 0, true],
    ["LOW_COVERAGE", { valid: 8999, gap: 1201 }, 0, false],
    ["LARGE_GAP", { gap: 1201 }, undefined, false],
    ["MISSING_FORECAST", {}, undefined, false],
    ["FORECAST_CONFLICT", { breach: 7201 }, 4249, false],
  ]) {
    it(`uses automatic dispute reason ${reason} in priority order`, async () => {
      const x = await loadFixture(half);
      if (score !== undefined) await forecast(x, score);
      await packets(x, 12, 23);
      await close(x, parameters);
      if (late) await time.increaseTo(x.terms.deadline);
      await deliver(x);
      const timestamp = (await time.latest()) + 1;
      await expect(x.escrow.proposeSettlement(1)).to.emit(x.escrow, "Disputed").withArgs(1, hash(reason), 0, timestamp);
      const s = await x.escrow.getShipment(1);
      expect([s.state, s.buyerCredit, s.carrierCredit]).to.deep.equal([4n, 0n, 0n]);
    });
  }

  it("permits challenges only for the parties, with a nonzero hash, strictly before cutoff", async () => {
    const x = await loadFixture(proposed);
    const h = hash("challenge document"), { challengeUntil } = await x.escrow.getShipment(1);
    await expect(x.escrow.connect(x.stranger).challenge(1, h)).to.be.revertedWithCustomError(x.escrow, "UnauthorizedParty");
    await expect(x.escrow.connect(x.buyer).challenge(1, ZeroHash)).to.be.revertedWithCustomError(x.escrow, "InvalidHash");
    await time.setNextBlockTimestamp(challengeUntil);
    await expect(x.escrow.connect(x.buyer).challenge(1, h)).to.be.revertedWithCustomError(x.escrow, "TooLate");
  });

  it("permits the carrier to challenge one second before cutoff while paused", async () => {
    const x = await loadFixture(proposed);
    const h = hash("challenge document"), { challengeUntil } = await x.escrow.getShipment(1);
    await x.escrow.pause();
    await expect(x.escrow.finalize(1)).to.be.revertedWithCustomError(x.escrow, "EnforcedPause");
    await time.setNextBlockTimestamp(challengeUntil - 1n);
    await expect(x.escrow.connect(x.carrier).challenge(1, h)).to.emit(x.escrow, "Disputed").withArgs(1, h, 1, challengeUntil - 1n);
    await expect(x.escrow.connect(x.arbiter).resolveDispute(1, 5000)).to.be.revertedWithCustomError(x.escrow, "EnforcedPause");
    expect(await x.escrow.paused()).to.equal(true);
  });

  it("restricts arbitration, bounds bps and accepts cutoff minus one", async () => {
    const x = await loadFixture(disputed);
    await expect(x.escrow.connect(x.buyer).resolveDispute(1, 5000)).to.be.revertedWithCustomError(x.escrow, "AccessControlUnauthorizedAccount");
    await expect(x.escrow.connect(x.arbiter).resolveDispute(1, 10001)).to.be.revertedWithCustomError(x.escrow, "InvalidBps");
    const deadline = (await x.escrow.getShipment(1)).disputedAt + 604800n;
    await time.setNextBlockTimestamp(deadline - 1n);
    await expect(x.escrow.connect(x.arbiter).resolveDispute(1, 6500)).to.emit(x.escrow, "Settled").withArgs(1, 351, 650);
    await expect(x.escrow.connect(x.arbiter).resolveDispute(1, 6000)).to.be.revertedWithCustomError(x.escrow, "InvalidState");
  });

  it("calculates a split when multiplying fee by bps would overflow uint256", async () => {
    const x = await loadFixture(base);
    const fee = 2n ** 255n + 1n;
    await ethers.provider.send("hardhat_setBalance", [x.buyer.address, ethers.toQuantity(ethers.MaxUint256)]);
    const terms = { ...x.terms, agreedFee: String(fee) };
    await authorize(x, terms);
    await fund(x, terms);
    await toCarrier(x);
    await x.escrow.connect(x.carrier).startShipment(1);
    await time.increaseTo(terms.deadline + 172801);
    await x.escrow.timeout(1);
    await x.escrow.connect(x.arbiter).resolveDispute(1, 9999);
    const shipment = await x.escrow.getShipment(1);
    expect(shipment.carrierCredit).to.equal(fee * 9999n / 10000n);
    expect(shipment.buyerCredit + shipment.carrierCredit).to.equal(fee);
    expect(await x.escrow.totalCredits()).to.equal(fee);
  });

  it("rejects arbitration at cutoff and reserves the odd wei for the buyer", async () => {
    const x = await loadFixture(disputed);
    const deadline = (await x.escrow.getShipment(1)).disputedAt + 604800n;
    await time.setNextBlockTimestamp(deadline - 1n);
    await expect(x.escrow.timeout(1)).to.be.revertedWithCustomError(x.escrow, "TooEarly");
    await time.setNextBlockTimestamp(deadline);
    await expect(x.escrow.connect(x.arbiter).resolveDispute(1, 5000)).to.be.revertedWithCustomError(x.escrow, "TooLate");
    await expect(x.escrow.timeout(1)).to.emit(x.escrow, "Settled").withArgs(1, 501, 500);
    expect(await x.escrow.totalLocked()).to.equal(0n);
    expect(await x.escrow.totalCredits()).to.equal(1001n);
  });

  it("allows timeout at the arbitration cutoff while paused", async () => {
    const x = await loadFixture(disputed);
    await x.escrow.pause();
    const deadline = (await x.escrow.getShipment(1)).disputedAt + 604800n;
    await time.setNextBlockTimestamp(deadline);
    await expect(x.escrow.timeout(1)).to.emit(x.escrow, "Settled").withArgs(1, 501, 500);
  });

  it("releases an unchallenged proposal after the pause recovery deadline exactly once", async () => {
    const x = await loadFixture(proposed);
    const { challengeUntil } = await x.escrow.getShipment(1);
    const recoveryAt = challengeUntil + 604800n;
    await x.escrow.pause();
    await time.setNextBlockTimestamp(recoveryAt - 1n);
    await expect(x.escrow.connect(x.stranger).timeout(1)).to.be.revertedWithCustomError(x.escrow, "TooEarly");
    await time.setNextBlockTimestamp(recoveryAt);
    await expect(x.escrow.connect(x.stranger).timeout(1)).to.emit(x.escrow, "Settled").withArgs(1, 0, 1001);
    expect(await x.escrow.totalLocked()).to.equal(0n);
    expect(await x.escrow.credits(x.carrier.address)).to.equal(1001n);
    await expect(x.escrow.timeout(1)).to.be.revertedWithCustomError(x.escrow, "InvalidState");
    await x.escrow.connect(x.carrier).withdraw();
    expect(await x.escrow.totalCredits()).to.equal(0n);
  });

  it("blocks ordinary escrow writes under pause and does not lose batch authorization", async () => {
    const x = await loadFixture(base);
    await authorize(x);
    await x.escrow.pause();
    for (const fn of [() => fund(x), () => x.escrow.startShipment(1), () => x.escrow.markDelivered(1), () => x.escrow.proposeSettlement(1)]) {
      await expect(fn()).to.be.revertedWithCustomError(x.escrow, "EnforcedPause");
    }
    await x.escrow.unpause();
    await x.batches.pause();
    await expect(fund(x)).to.be.revertedWithCustomError(x.batches, "EnforcedPause");
    expect((await x.batches.getShipmentAuthorization(1)).exists).to.equal(true);
    await x.batches.unpause();
    await expect(fund(x)).to.emit(x.escrow, "ShipmentCreated").withArgs(1, 1, x.buyer.address, x.carrier.address, 1001);
  });

  it("rejects unknown IDs and prevents premature or repeated withdrawal", async () => {
    const x = await loadFixture(proposed);
    await expect(x.escrow.getShipment(0)).to.be.revertedWithCustomError(x.escrow, "UnknownShipment");
    await expect(x.escrow.timeout(0)).to.be.revertedWithCustomError(x.escrow, "UnknownShipment");
    await expect(x.escrow.connect(x.carrier).withdraw()).to.be.revertedWithCustomError(x.escrow, "NothingToWithdraw");
    await time.increaseTo((await x.escrow.getShipment(1)).challengeUntil);
    await x.escrow.finalize(1);
    await expect(x.escrow.connect(x.carrier).withdraw()).to.changeEtherBalances([x.escrow, x.carrier], [-1001, 1001]);
    expect(await x.escrow.totalCredits()).to.equal(0n);
    expect((await x.escrow.getShipment(1)).carrierCredit).to.equal(1001n);
    await expect(x.escrow.connect(x.carrier).withdraw()).to.be.revertedWithCustomError(x.escrow, "NothingToWithdraw");
  });

  it("leaves credit intact upon a failed transfer and allows another recipient to withdraw", async () => {
    const x = await loadFixture(base);
    const receiver = await ethers.deployContract("UnavailableRecipient");
    await authorize(x, x.terms, receiver.target);
    await receiver.create(x.escrow.target, 1, x.carrier.address, x.terms, { value: x.terms.agreedFee });
    await toCarrier(x);
    await x.escrow.connect(x.carrier).startShipment(1);
    await time.increaseTo(x.terms.deadline + 172801);
    await x.escrow.timeout(1);
    await x.escrow.connect(x.arbiter).resolveDispute(1, 5000);
    await expect(receiver.withdraw(x.escrow.target)).to.be.revertedWithCustomError(x.escrow, "TransferFailed");
    expect(await x.escrow.credits(receiver.target)).to.equal(501n);
    expect(await x.escrow.totalCredits()).to.equal(1001n);
    await x.escrow.connect(x.carrier).withdraw();
    expect(await x.escrow.totalCredits()).to.equal(501n);
    await receiver.setAvailable();
    await expect(receiver.withdraw(x.escrow.target)).to.emit(x.escrow, "Withdrawn").withArgs(receiver.target, 501);
    expect(await x.escrow.totalCredits()).to.equal(0n);
  });

  it("rejects nested withdrawal entry using the actual escrow guard", async () => {
    const x = await loadFixture(base);
    const probe = await ethers.deployContract("WithdrawalGuardProbe", [x.admin.address, x.arbiter.address, x.batches.target]);
    await expect(probe.checkNestedEntry()).to.be.revertedWithCustomError(probe, "ReentrancyGuardReentrantCall");
    await expect(probe.withdraw()).to.be.revertedWithCustomError(probe, "NothingToWithdraw");
  });

  it("allows a rejecting credit owner to redirect its own payout once while paused", async () => {
    const x = await loadFixture(base);
    const receiver = await ethers.deployContract("UnavailableRecipient");
    await authorize(x, x.terms, receiver.target);
    await receiver.create(x.escrow.target, 1, x.carrier.address, x.terms, { value: x.terms.agreedFee });
    await time.increaseTo(x.terms.startBy + 1);
    await x.escrow.pause();
    await x.escrow.timeout(1);
    await expect(x.escrow.connect(x.stranger).withdrawTo(x.stranger.address)).to.be.revertedWithCustomError(x.escrow, "NothingToWithdraw");
    await expect(receiver.withdrawTo(x.escrow.target, ZeroAddress)).to.be.revertedWithCustomError(x.escrow, "ZeroAddress");
    await expect(receiver.withdrawTo(x.escrow.target, receiver.target)).to.be.revertedWithCustomError(x.escrow, "TransferFailed");
    expect(await x.escrow.credits(receiver.target)).to.equal(1001n);
    await expect(receiver.withdrawTo(x.escrow.target, x.buyer.address))
      .to.changeEtherBalances([x.escrow, x.buyer], [-1001, 1001]);
    expect(await x.escrow.credits(receiver.target)).to.equal(0n);
    await expect(receiver.withdrawTo(x.escrow.target, x.buyer.address)).to.be.revertedWithCustomError(x.escrow, "NothingToWithdraw");
  });
});
