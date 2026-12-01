// Runs the conformance vectors against the JavaScript verifier; exits 1 on any mismatch.
//
//   node standalone/run-evidence-verifier-js/check_vectors.mjs docs/run-evidence/v0.1/vectors.json
//
// Vectors that require RFC 3161 support are skipped and counted.

import { readFileSync } from "node:fs";

import { verifyRunEvidence } from "./verify.mjs";

const decode = (value) => (value === null ? null : Buffer.from(value, "base64"));

const { vectors } = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const mismatches = [];
let skipped = 0;
for (const vector of vectors) {
  if (vector.requires.includes("rfc3161")) {
    skipped += 1;
    continue;
  }
  const given = vector.given;
  const sources =
    given.sources_base64 === null
      ? null
      : Object.fromEntries(Object.entries(given.sources_base64).map(([id, value]) => [id, decode(value)]));
  const result = verifyRunEvidence({
    pack: decode(vector.pack_base64),
    publicKey: given.public_key_hex === null ? null : Buffer.from(given.public_key_hex, "hex"),
    sources,
    output: decode(given.output_base64),
  });
  const findings = Object.fromEntries(result.findings.map((item) => [item.check, item.status]));
  const expected = vector.expected;
  const same =
    result.trusted === expected.trusted &&
    Object.keys(expected.findings).length === result.findings.length &&
    Object.entries(expected.findings).every(([name, status]) => findings[name] === status);
  if (!same) mismatches.push(`${vector.name}: got ${JSON.stringify(findings)} trusted=${result.trusted}`);
}
const checked = vectors.length - skipped;
console.log(`node ${process.versions.node}: ${checked} vectors checked, ${skipped} skipped (rfc3161), ${mismatches.length} mismatches`);
for (const line of mismatches) console.log(`  mismatch: ${line}`);
process.exit(mismatches.length > 0 || checked === 0 ? 1 : 0);
