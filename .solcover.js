module.exports = {
  // Test probes are not deployed with ColdChain. All production contracts are instrumented.
  skipFiles: ["test"],
  istanbulReporter: ["html", "text", "json", "lcov"],
};
