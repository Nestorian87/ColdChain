const { expect } = require("chai");
const { loadFixture } = require("@nomicfoundation/hardhat-network-helpers");
const { base, funded, started, proposed, hash, packetArgs, closeArgs, MODEL, MANIFEST } = require("./helpers");

const actors = ["admin", "supplier", "arbiter", "oracle", "buyer", "carrier", "stranger", "replacement"];
const adminFunctions = ["pause", "unpause", "grantRole", "revokeRole"];
const contracts = ["batches", "escrow", "telemetry"];
const restricted = [
  ...contracts.flatMap(name => adminFunctions.map(operation => ({
    name, operation, allowed: "admin",
    args: async x => operation.endsWith("Role") ? [hash("LR4 test role"), x.replacement.address] : [],
  }))),
  { name: "batches", operation: "configureEscrow", allowed: "admin", args: async x => [x.escrow.target] },
  { name: "escrow", operation: "configureTelemetry", allowed: "admin", args: async x => [x.telemetry.target] },
  { name: "batches", operation: "registerBatch", allowed: "supplier", args: async () => [MANIFEST] },
  { name: "telemetry", operation: "registerModel", allowed: "admin", args: async () => [MODEL, MANIFEST] },
  { name: "telemetry", operation: "replaceOracle", allowed: "admin", args: async x => [x.replacement.address] },
  { name: "telemetry", operation: "commitPacket", allowed: "oracle", fixture: started,
    args: async x => packetArgs(x.start, 0) },
  { name: "telemetry", operation: "submitForecast", allowed: "oracle", fixture: started,
    args: async x => [1, 2000, MODEL, MANIFEST, x.start + 43200] },
  { name: "telemetry", operation: "closeTelemetry", allowed: "oracle", fixture: started, args: closeArgs },
  { name: "escrow", operation: "resolveDispute", allowed: "arbiter", args: async () => [1, 6500] },
];

describe("LR4 permission matrix", () => {
  for (const { name, operation, allowed, args, fixture = base } of restricted) {
    it(`${name}.${operation} rejects all seven unauthorized actors`, async () => {
      const state = await loadFixture(fixture);
      const target = state[name];
      const inputs = await args(state);
      for (const actor of actors.filter(role => role !== allowed)) {
        await expect(target.connect(state[actor])[operation].staticCall(...inputs))
          .to.be.revertedWithCustomError(target, "AccessControlUnauthorizedAccount");
      }
    });
  }

  for (const { operation, allowed, args, fixture } of [
    { operation: "startShipment", allowed: ["carrier"], args: [1], fixture: funded },
    { operation: "markDelivered", allowed: ["carrier"], args: [1], fixture: started },
    { operation: "challenge", allowed: ["buyer", "carrier"], args: [1, MANIFEST], fixture: proposed },
  ]) {
    it(`escrow.${operation} rejects all actors outside the shipment permission`, async () => {
      const state = await loadFixture(fixture);
      for (const actor of actors.filter(role => !allowed.includes(role))) {
        await expect(state.escrow.connect(state[actor])[operation].staticCall(...args))
          .to.be.revertedWithCustomError(state.escrow, "UnauthorizedParty");
      }
    });
  }
});
