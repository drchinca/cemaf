// Verifies every pack in a cases file and prints the findings as JSON, for cross-checks with another verifier.
//
//   node compare.mjs cases.json
//
// cases.json: {"key": hex, "sources": {id: base64}, "output": base64, "packs": [base64, ...]}

import { readFileSync } from "node:fs";

import { verifyRunEvidence } from "./verify.mjs";

const data = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const sources = Object.fromEntries(
  Object.entries(data.sources).map(([id, value]) => [id, Buffer.from(value, "base64")]),
);
const results = data.packs.map((pack) => {
  const report = verifyRunEvidence({
    pack: Buffer.from(pack, "base64"),
    publicKey: Buffer.from(data.key, "hex"),
    sources,
    output: Buffer.from(data.output, "base64"),
  });
  const findings = Object.fromEntries(report.findings.map((item) => [item.check, item.status]));
  return { trusted: report.trusted, findings };
});
console.log(JSON.stringify(results));
