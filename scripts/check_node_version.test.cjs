const assert = require("node:assert/strict");
const test = require("node:test");
const supported = require("./check_node_version.cjs");

test("accepts the Node versions supported by both Vite and Vitest", () => {
  for (const version of ["20.19.0", "20.20.1", "22.12.0", "22.13.1", "24.0.0", "25.1.0"]) {
    assert.equal(supported(version), true, version);
  }
  for (const version of ["18.20.0", "20.18.9", "21.7.3", "22.11.9", "23.1.0", "24.0.0-rc.1"]) {
    assert.equal(supported(version), false, version);
  }
});
