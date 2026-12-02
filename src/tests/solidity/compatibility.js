const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { Contract, Interface } = require("ethers");
const { base, funded, started, half, authorize, fund, time, packetArgs, forecast, MODEL, FEATURES } = require("./helpers");

const archived = name => new Interface(require(`../../../docs/specification/ColdChain_LR2_Contract_v1/shared/abi/${name}.json`));

async function decodeEvent(tx, abi, contract, name) {
  const receipt = await (await tx).wait();
  const log = receipt.logs.find(entry => entry.address === contract.target && entry.topics[0] === abi.getEvent(name).topicHash);
  return { log, args: abi.parseLog(log).args };
}

describe("Archived v1 ABI on a running deployment", () => {
  it("reports the v1 version and configured escrow through the original ABI", async () => {
    const { batches, telemetry, escrow } = await loadFixture(base);
    for (const [name, contract] of [["BatchRegistry", batches], ["TelemetryRegistry", telemetry], ["ShipmentEscrow", escrow]]) {
      const client = new Contract(contract.target, archived(name), contract.runner);
      expect(await client.specVersion()).to.equal("1.0");
      if (name === "BatchRegistry") expect(await client.escrow()).to.equal(escrow.target);
    }
  });

  it("decodes the indexed buyer and the archived packet and forecast topics", async () => {
    const a = await loadFixture(base);
    await authorize(a);
    const created = await decodeEvent(fund(a), archived("ShipmentEscrow"), a.escrow, "ShipmentCreated");
    expect(created.log.topics).to.have.length(4);
    expect(created.args.buyer).to.equal(a.buyer.address);

    const b = await loadFixture(started);
    await time.increaseTo(b.start + 3600);
    const telemetry = archived("TelemetryRegistry");
    const packet = await decodeEvent(b.telemetry.connect(b.oracle).commitPacket(...packetArgs(b.start, 0)),
      telemetry, b.telemetry, "PacketCommitted");
    expect(packet.log.topics).to.have.length(3);
    expect(packet.args.seq).to.equal(0n);

    const c = await loadFixture(half);
    const result = await decodeEvent(forecast(c), telemetry, c.telemetry, "ForecastSubmitted");
    expect(result.log.topics).to.have.length(3);
    expect(result.args.modelHash).to.equal(MODEL);
    expect(result.args.scoreBps).to.equal(0n);
    expect(result.args.featuresHash).to.equal(FEATURES);
  });
});
