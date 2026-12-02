require("dotenv").config();
require("@nomicfoundation/hardhat-ethers");
require("@nomicfoundation/hardhat-chai-matchers");
require("@nomicfoundation/hardhat-verify");
require("solidity-coverage");

const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD).setAction(async ({ solcVersion }, _, runSuper) => {
  if (solcVersion !== "0.8.28") return runSuper();
  return {
    compilerPath: require.resolve("solc/soljson.js"),
    isSolcJs: true,
    version: solcVersion,
    longVersion: "0.8.28+commit.7893614a",
  };
});

module.exports = {
  // Keep compiler source names stable for the contracts already deployed to Sepolia.
  paths: { root: "./src", tests: "./tests/solidity", cache: "../cache", artifacts: "../artifacts" },
  solidity: { version: "0.8.28", settings: { optimizer: { enabled: true, runs: 200 }, evmVersion: "cancun" } },
  networks: {
    hardhat: { chainId: 31337, hardfork: "cancun" },
    localhost: { chainId: 31337, url: "http://127.0.0.1:8545" },
    ...(process.env.SEPOLIA_RPC_URL && {
      sepolia: { chainId: 11155111, url: process.env.SEPOLIA_RPC_URL },
    }),
  },
  etherscan: { apiKey: process.env.ETHERSCAN_API_KEY || "" },
  mocha: { timeout: 90000 },
};
