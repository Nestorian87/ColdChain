const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { ethers, hash, ZeroHash, ZeroAddress, META, installed, base, funded, started, all, proposed, disputed,
  authorize, fund, deliver, time, close, toCarrier } = require("./helpers");
const { hashTerms } = require("../../scripts/flow");

describe("BatchRegistry", () => {
  it("uses a single checked configuration and rejects an unrelated escrow", async () => {
    const { admin, buyer, batches, escrow, telemetry } = await loadFixture(installed);
    await expect(batches.connect(buyer).configureEscrow(escrow.target))
      .to.be.revertedWithCustomError(batches, "AccessControlUnauthorizedAccount").withArgs(buyer.address, ZeroHash);
    await expect(batches.configureEscrow(ZeroAddress)).to.be.revertedWithCustomError(batches, "ZeroAddress");
    await expect(batches.configureEscrow(telemetry.target)).to.be.revertedWithCustomError(batches, "InvalidConfiguration");
    await expect(batches.configureEscrow(admin.address)).to.be.revertedWithCustomError(batches, "InvalidConfiguration");
    const otherBatch = await ethers.deployContract("BatchRegistry", [admin.address, buyer.address]);
    await expect(otherBatch.configureEscrow(escrow.target)).to.be.revertedWithCustomError(otherBatch, "InvalidConfiguration");
    await expect(batches.configureEscrow(escrow.target)).to.emit(batches, "EscrowConfigured").withArgs(escrow.target);
    await expect(batches.configureEscrow(escrow.target)).to.be.revertedWithCustomError(batches, "AlreadyConfigured");
  });

  it("registers sequential batches only for suppliers and forbids a zero hash", async () => {
    const { batches, supplier, stranger } = await loadFixture(base);
    await expect(batches.connect(stranger).registerBatch(META))
      .to.be.revertedWithCustomError(batches, "AccessControlUnauthorizedAccount").withArgs(stranger.address, await batches.SUPPLIER_ROLE());
    await expect(batches.connect(supplier).registerBatch(ZeroHash)).to.be.revertedWithCustomError(batches, "InvalidHash");
    await expect(batches.connect(supplier).registerBatch(META)).to.emit(batches, "BatchRegistered").withArgs(2, supplier.address, META);
    const batch = await batches.getBatch(2);
    expect([batch.supplier, batch.custodian, batch.metadataHash]).to.deep.equal([supplier.address, supplier.address, META]);
  });

  it("rejects unknown batches for getters and custody", async () => {
    const { batches, supplier, carrier } = await loadFixture(base);
    for (const call of [() => batches.getBatch(0), () => batches.pendingCustody(0),
      () => batches.getShipmentAuthorization(0), () => batches.connect(supplier).proposeCustody(0, carrier.address),
      () => batches.connect(carrier).acceptCustody(0)]) {
      await expect(call()).to.be.revertedWithCustomError(batches, "UnknownBatch").withArgs(0);
    }
  });

  it("authorizes a precise tuple, allows replacement, and emits revocation", async () => {
    const x = await loadFixture(base);
    const { batches, buyer, carrier, replacement, supplier, terms } = x;
    expect((await batches.getShipmentAuthorization(1)).exists).to.equal(false);
    await expect(authorize(x)).to.emit(batches, "ShipmentAuthorized").withArgs(1, buyer.address, carrier.address, hashTerms(terms));
    await authorize(x, terms, replacement.address);
    const auth = await batches.getShipmentAuthorization(1);
    expect([auth.buyer, auth.carrier, auth.termsHash, auth.exists]).to.deep.equal([replacement.address, carrier.address, hashTerms(terms), true]);
    await expect(batches.connect(supplier).revokeShipmentAuthorization(1)).to.emit(batches, "ShipmentAuthorizationRevoked").withArgs(1);
    expect((await batches.getShipmentAuthorization(1)).exists).to.equal(false);
  });

  it("rejects non-custodians, invalid parties and a zero terms hash", async () => {
    const { batches, buyer, carrier, supplier } = await loadFixture(base);
    const auth = (b, c, h) => batches.connect(supplier).authorizeShipment(1, b, c, h);
    await expect(batches.connect(buyer).authorizeShipment(1, buyer.address, carrier.address, META))
      .to.be.revertedWithCustomError(batches, "NotCustodian");
    await expect(batches.connect(buyer).revokeShipmentAuthorization(1)).to.be.revertedWithCustomError(batches, "NotCustodian");
    await expect(auth(ZeroAddress, carrier.address, META)).to.be.revertedWithCustomError(batches, "ZeroAddress");
    await expect(auth(buyer.address, ZeroAddress, META)).to.be.revertedWithCustomError(batches, "ZeroAddress");
    await expect(auth(buyer.address, buyer.address, META)).to.be.revertedWithCustomError(batches, "AuthorizationMismatch");
    await expect(auth(buyer.address, carrier.address, ZeroHash)).to.be.revertedWithCustomError(batches, "InvalidHash");
  });

  it("consumes only the exact authorization and rejects direct calls and replays", async () => {
    const x = await loadFixture(base);
    const { batches, escrow, buyer, carrier, stranger, replacement, terms } = x;
    await expect(batches.consumeShipmentAuthorization(1, buyer.address, carrier.address, hashTerms(terms)))
      .to.be.revertedWithCustomError(batches, "OnlyEscrow");
    await expect(fund(x)).to.be.revertedWithCustomError(batches, "AuthorizationMismatch");
    await authorize(x);
    for (const call of [() => fund(x, terms, stranger), () => fund(x, terms, buyer, replacement.address),
      () => fund(x, { ...terms, penaltyBps: 1 })]) {
      await expect(call()).to.be.revertedWithCustomError(batches, "AuthorizationMismatch");
    }
    await expect(fund(x)).to.emit(batches, "ShipmentAuthorizationConsumed").withArgs(1, buyer.address, carrier.address, hashTerms(terms));
    expect((await batches.getShipmentAuthorization(1)).exists).to.equal(false);
    expect(await batches.pendingCustody(1)).to.equal(ZeroAddress);
    await expect(fund(x)).to.be.revertedWithCustomError(escrow, "ActiveShipmentExists");
  });

  it("permits only the proposed recipient and invalidates authorization on transfer", async () => {
    const x = await loadFixture(base);
    const { batches, supplier, carrier, buyer, stranger } = x;
    await authorize(x);
    await expect(batches.connect(stranger).proposeCustody(1, carrier.address)).to.be.revertedWithCustomError(batches, "NotCustodian");
    await expect(batches.connect(supplier).proposeCustody(1, ZeroAddress)).to.be.revertedWithCustomError(batches, "ZeroAddress");
    await expect(batches.connect(supplier).proposeCustody(1, supplier.address)).to.be.revertedWithCustomError(batches, "InvalidCustodyTransfer");
    await expect(batches.connect(supplier).proposeCustody(1, carrier.address)).to.emit(batches, "CustodyProposed").withArgs(1, carrier.address);
    expect(await batches.pendingCustody(1)).to.equal(carrier.address);
    await expect(authorize(x)).to.be.revertedWithCustomError(batches, "PendingCustodyExists");
    await expect(batches.connect(buyer).acceptCustody(1)).to.be.revertedWithCustomError(batches, "NotRecipient");
    await expect(batches.connect(carrier).acceptCustody(1)).to.emit(batches, "CustodyAccepted").withArgs(1, carrier.address);
    expect((await batches.getShipmentAuthorization(1)).exists).to.equal(false);
    await expect(batches.connect(carrier).acceptCustody(1)).to.be.revertedWithCustomError(batches, "NotRecipient");
  });

  it("clears an older pending transfer when authorized creation consumes it", async () => {
    const x = await loadFixture(base);
    await authorize(x);
    await x.batches.connect(x.supplier).proposeCustody(1, x.stranger.address);
    await fund(x);
    expect(await x.batches.pendingCustody(1)).to.equal(ZeroAddress);
    await expect(x.batches.connect(x.stranger).acceptCustody(1)).to.be.revertedWithCustomError(x.batches, "NotRecipient");
  });

  it("prevents reauthorization and restricts Funded handover to the carrier", async () => {
    const x = await loadFixture(funded);
    const { batches, supplier, buyer, carrier } = x;
    await expect(authorize(x)).to.be.revertedWithCustomError(batches, "ActiveShipmentExists");
    await expect(batches.connect(supplier).revokeShipmentAuthorization(1)).to.be.revertedWithCustomError(batches, "ActiveShipmentExists");
    await expect(batches.connect(supplier).proposeCustody(1, buyer.address)).to.be.revertedWithCustomError(batches, "InvalidCustodyTransfer");
    await toCarrier(x);
    expect((await batches.getBatch(1)).custodian).to.equal(carrier.address);
  });

  it("rejects custody and proposal changes in transit", async () => {
    const { batches, carrier, stranger } = await loadFixture(started);
    await expect(batches.connect(carrier).proposeCustody(1, stranger.address)).to.be.revertedWithCustomError(batches, "InvalidCustodyTransfer");
  });

  it("invalidates a pending carrier transfer when the funded shipment is cancelled", async () => {
    const x = await loadFixture(funded);
    await x.batches.connect(x.supplier).proposeCustody(1, x.carrier.address);
    await time.increaseTo(x.terms.startBy + 1);
    await x.escrow.timeout(1);
    expect(await x.batches.pendingCustody(1)).to.equal(ZeroAddress);
    await expect(x.batches.connect(x.carrier).acceptCustody(1)).to.be.revertedWithCustomError(x.batches, "InvalidCustodyTransfer");
    const terms = { ...x.terms, startBy: (await time.latest()) + 600, deadline: (await time.latest()) + 87000 };
    await authorize(x, terms);
    await fund(x, terms);
    expect(await x.escrow.activeShipmentForBatch(1)).to.equal(2n);
    expect(await x.batches.pendingCustody(1)).to.equal(ZeroAddress);
  });

  it("allows only carrier-to-buyer delivery handover", async () => {
    const x = await loadFixture(all);
    await close(x);
    await deliver(x, false);
    await expect(x.batches.connect(x.carrier).proposeCustody(1, x.stranger.address))
      .to.be.revertedWithCustomError(x.batches, "InvalidCustodyTransfer");
    await x.batches.connect(x.carrier).proposeCustody(1, x.buyer.address);
    await x.batches.connect(x.buyer).acceptCustody(1);
    await expect(x.batches.connect(x.buyer).proposeCustody(1, x.stranger.address))
      .to.be.revertedWithCustomError(x.batches, "InvalidCustodyTransfer");
  });

  it("blocks handover in Proposed and Disputed, then allows a new transfer", async () => {
    for (const fixture of [proposed, disputed]) {
      const x = await loadFixture(fixture);
      await expect(x.batches.connect(x.buyer).proposeCustody(1, x.stranger.address))
        .to.be.revertedWithCustomError(x.batches, "InvalidCustodyTransfer");
      if (fixture === disputed) await x.escrow.connect(x.arbiter).resolveDispute(1, 5000);
      else {
        await time.increaseTo((await x.escrow.getShipment(1)).challengeUntil);
        await x.escrow.finalize(1);
      }
      await x.batches.connect(x.buyer).proposeCustody(1, x.stranger.address);
      await x.batches.connect(x.stranger).acceptCustody(1);
      expect((await x.batches.getBatch(1)).custodian).to.equal(x.stranger.address);
    }
  });

  it("blocks batch mutations when paused, preserves reads and supports resume", async () => {
    const x = await loadFixture(base);
    const { batches, supplier, buyer, carrier, admin } = x;
    await expect(batches.connect(buyer).pause()).to.be.revertedWithCustomError(batches, "AccessControlUnauthorizedAccount");
    await expect(batches.pause()).to.emit(batches, "Paused").withArgs(admin.address);
    await expect(batches.connect(buyer).unpause()).to.be.revertedWithCustomError(batches, "AccessControlUnauthorizedAccount");
    expect(await batches.paused()).to.equal(true);
    expect((await batches.getBatch(1)).metadataHash).to.equal(META);
    for (const call of [() => authorize(x), () => batches.connect(supplier).registerBatch(META),
      () => batches.connect(supplier).proposeCustody(1, carrier.address), () => batches.connect(carrier).acceptCustody(1),
      () => batches.connect(supplier).revokeShipmentAuthorization(1)]) {
      await expect(call()).to.be.revertedWithCustomError(batches, "EnforcedPause");
    }
    await expect(batches.unpause()).to.emit(batches, "Unpaused").withArgs(admin.address);
    await authorize(x);
  });

  it("handles ordinary custody and authorization before the escrow is linked", async () => {
    const { batches, supplier, carrier, buyer } = await loadFixture(installed);
    await batches.connect(supplier).registerBatch(META);
    await batches.connect(supplier).authorizeShipment(1, buyer.address, carrier.address, hash("terms"));
    await batches.connect(supplier).proposeCustody(1, carrier.address);
    await batches.connect(carrier).acceptCustody(1);
    expect((await batches.getBatch(1)).custodian).to.equal(carrier.address);
  });
});
