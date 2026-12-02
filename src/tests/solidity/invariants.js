const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { time, ethers, hash, MODEL, base } = require("./helpers");
const { makeTerms, hashTerms } = require("../../scripts/flow");

function generator(seed) {
  let state = seed >>> 0;
  return limit => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return (state >>> 0) % limit;
  };
}

describe("Funded-shipment invariant fuzzing", () => {
  it("preserves balance, exclusive custody reservation, exact settlement and once-only withdrawals across 64 inputs", async () => {
    const { supplier, arbiter, buyer, carrier, batches, escrow } = await loadFixture(base);
    const rand = generator(0xC01DC4A1);
    let buyerAvailable = 0n, carrierAvailable = 0n;
    for (let iteration = 0; iteration < 64; iteration++) {
      const id = iteration + 1;
      const fee = BigInt(rand(1000000) + 1);
      const bps = iteration < 2 ? iteration * 10000 : rand(10001);
      const route = iteration % 3;
      const terms = makeTerms(await time.latest(), MODEL, fee, 30 + rand(60));
      if (id > 1) await batches.connect(supplier).registerBatch(hash(`fuzz batch ${id}`));
      await batches.connect(supplier).authorizeShipment(id, buyer.address, carrier.address, hashTerms(terms));
      await escrow.connect(buyer).createShipment(id, carrier.address, terms, { value: fee });

      // The balance equals this run's locked deposits plus the previously allocated credits.
      expect(await ethers.provider.getBalance(escrow.target)).to.equal(fee + buyerAvailable + carrierAvailable);
      expect(await escrow.totalLocked()).to.equal(fee);
      expect(await escrow.activeShipmentForBatch(id)).to.equal(BigInt(id));
      await expect(escrow.connect(buyer).createShipment(id, carrier.address, terms, { value: fee }))
        .to.be.revertedWithCustomError(escrow, "ActiveShipmentExists");

      let expected;
      if (route === 2) {
        expected = 0n;
        await time.increaseTo(terms.startBy + 1);
        await escrow.connect(buyer).timeout(id);
      } else {
        await batches.connect(supplier).proposeCustody(id, carrier.address);
        await batches.connect(carrier).acceptCustody(id);
        await escrow.connect(carrier).startShipment(id);
        await time.increaseTo(terms.deadline + 172801);
        await escrow.connect(buyer).timeout(id);
        const dispute = await escrow.getShipment(id);
        if (route === 0) {
          expected = fee * BigInt(bps) / 10000n;
          await escrow.connect(arbiter).resolveDispute(id, bps);
        } else {
          expected = fee / 2n;
          await time.increaseTo(dispute.disputedAt + 604800n);
          await escrow.connect(buyer).timeout(id);
        }
      }

      const result = await escrow.getShipment(id);
      expect(result.buyerCredit + result.carrierCredit).to.equal(fee);
      expect(result.carrierCredit).to.equal(expected);
      expect(await escrow.activeShipmentForBatch(id)).to.equal(0n);
      expect(await escrow.totalLocked()).to.equal(0n);
      await expect(escrow.timeout(id)).to.be.revertedWithCustomError(escrow, "InvalidState");

      buyerAvailable += fee - expected;
      carrierAvailable += expected;
      expect(await escrow.totalCredits()).to.equal(buyerAvailable + carrierAvailable);
      expect(await escrow.credits(buyer.address)).to.equal(buyerAvailable);
      expect(await escrow.credits(carrier.address)).to.equal(carrierAvailable);

      if (rand(4) === 0 || iteration === 63) {
        for (const [party, available] of [[buyer, buyerAvailable], [carrier, carrierAvailable]]) {
          if (available) {
            await expect(escrow.connect(party).withdraw()).to.emit(escrow, "Withdrawn").withArgs(party.address, available);
          }
          await expect(escrow.connect(party).withdraw()).to.be.revertedWithCustomError(escrow, "NothingToWithdraw");
        }
        expect(await escrow.totalCredits()).to.equal(0n);
        expect(await ethers.provider.getBalance(escrow.target)).to.equal(0n);
        buyerAvailable = 0n;
        carrierAvailable = 0n;
      }
    }
  });
});
