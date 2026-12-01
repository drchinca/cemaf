// An independent verifier for run evidence v0.1 packs, written from SPEC-29.
//
// Node 20 or later, no dependencies. It checks the envelope, the signature, the
// statement and the content findings. It does not check RFC 3161 timestamps
// (SPEC-30): the anchor finding is always not_checked.

import { createHash, createPublicKey, verify as verifySignature } from "node:crypto";

export const FORMAT_VERSION = "0.1";
const PAYLOAD_TYPE = "application/vnd.in-toto+json";
const STATEMENT_TYPE = "https://in-toto.io/Statement/v1";
const PREDICATE_TYPE = "https://github.com/drchinca/cemaf/tree/main/docs/run-evidence/v0.1";
const SUBJECT_NAME = "run-output";
const MAX_TEXT_LENGTH = 512;
const MAX_TIMESTAMPS = 8;
const MAX_DEPTH = 200;
const KEY_LENGTH = 32;
const SIGNATURE_LENGTH = 64;
const ED25519_SPKI_PREFIX = Buffer.from("302a300506032b6570032100", "hex");
const CHECK_KINDS = new Set(["gate", "vote", "verifier", "clearance"]);
const CHECK_VERDICTS = new Set(["pass", "fail", "not_run"]);
const VERIFIED = "verified";
const FAILED = "failed";
const NOT_CHECKED = "not_checked";

class Malformed extends Error {}

const sha256Hex = (bytes) => createHash("sha256").update(bytes).digest("hex");

// ---------------------------------------------------------------- strict JSON

// Parses JSON with the reading rules of SPEC-29 §2.1: no duplicate keys, no
// floats, NaN or Infinity, no lone surrogates, no invalid UTF-8, nothing after
// the value. Integers outside the safe range are kept as BigInt so range checks fail.
function parseStrictly(bytes) {
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    throw new Malformed("not valid UTF-8");
  }
  let position = 0;

  const fail = (reason) => {
    throw new Malformed(`not valid JSON: ${reason} at ${position}`);
  };
  const skipSpace = () => {
    while (position < text.length && " \t\n\r".includes(text[position])) position += 1;
  };

  function parseString() {
    position += 1;
    let result = "";
    for (;;) {
      if (position >= text.length) fail("unterminated string");
      const character = text[position];
      if (character === '"') {
        position += 1;
        break;
      }
      if (character < " ") fail("control character in string");
      if (character !== "\\") {
        result += character;
        position += 1;
        continue;
      }
      const escape = text[position + 1];
      const simple = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" }[escape];
      if (simple !== undefined) {
        result += simple;
        position += 2;
      } else if (escape === "u" && /^[0-9a-fA-F]{4}$/.test(text.slice(position + 2, position + 6))) {
        result += String.fromCharCode(Number.parseInt(text.slice(position + 2, position + 6), 16));
        position += 6;
      } else {
        fail("bad escape");
      }
    }
    if (!result.isWellFormed()) throw new Malformed("a string holds a lone surrogate");
    return result;
  }

  function parseNumber() {
    const match = /^-?(?:0|[1-9][0-9]*)/.exec(text.slice(position));
    if (!match) fail("bad number");
    const end = position + match[0].length;
    if (end < text.length && ".eE".includes(text[end])) {
      throw new Malformed("a float is not allowed; signed fields hold integers only");
    }
    position = end;
    const value = Number(match[0]);
    return Number.isSafeInteger(value) ? value : BigInt(match[0]);
  }

  function parseValue(depth) {
    if (depth > MAX_DEPTH) throw new Malformed("nested too deeply");
    skipSpace();
    const character = text[position];
    if (character === "{") {
      position += 1;
      const result = new Map();
      skipSpace();
      if (text[position] === "}") {
        position += 1;
        return result;
      }
      for (;;) {
        skipSpace();
        if (text[position] !== '"') fail("expected a key");
        const key = parseString();
        if (result.has(key)) throw new Malformed(`duplicate key ${JSON.stringify(key)}`);
        skipSpace();
        if (text[position] !== ":") fail("expected a colon");
        position += 1;
        result.set(key, parseValue(depth + 1));
        skipSpace();
        if (text[position] === ",") {
          position += 1;
        } else if (text[position] === "}") {
          position += 1;
          return result;
        } else {
          fail("expected a comma or closing brace");
        }
      }
    }
    if (character === "[") {
      position += 1;
      const result = [];
      skipSpace();
      if (text[position] === "]") {
        position += 1;
        return result;
      }
      for (;;) {
        result.push(parseValue(depth + 1));
        skipSpace();
        if (text[position] === ",") {
          position += 1;
        } else if (text[position] === "]") {
          position += 1;
          return result;
        } else {
          fail("expected a comma or closing bracket");
        }
      }
    }
    if (character === '"') return parseString();
    for (const [word, value] of [["true", true], ["false", false], ["null", null]]) {
      if (text.startsWith(word, position)) {
        position += word.length;
        return value;
      }
    }
    if (character === "-" || (character >= "0" && character <= "9")) return parseNumber();
    return fail("unexpected character");
  }

  const value = parseValue(0);
  skipSpace();
  if (position !== text.length) fail("data after the value");
  return value;
}

// ------------------------------------------------------------------- envelope

function decodeBase64(value, where) {
  if (typeof value !== "string") throw new Malformed(`envelope ${where} is not a base64 string`);
  const standard = Buffer.from(value, "base64");
  if (standard.toString("base64") === value) return standard;
  const urlSafe = Buffer.from(value, "base64url");
  if (urlSafe.toString("base64").replaceAll("+", "-").replaceAll("/", "_") === value) return urlSafe;
  throw new Malformed(`envelope ${where} is not canonical padded base64`);
}

function readEnvelope(bytes) {
  const envelope = parseStrictly(bytes);
  if (!(envelope instanceof Map)) throw new Malformed("envelope is not an object");
  const payloadType = envelope.get("payloadType");
  const rawSignatures = envelope.get("signatures");
  if (typeof payloadType !== "string" || !Array.isArray(rawSignatures)) {
    throw new Malformed("envelope needs a payloadType string and a signatures array");
  }
  const signatures = rawSignatures.map((raw) => {
    if (!(raw instanceof Map)) throw new Malformed("each signature is an object");
    const keyId = raw.has("keyid") ? raw.get("keyid") : "";
    if (typeof keyId !== "string") throw new Malformed("a keyid is a string");
    return { keyId, signature: decodeBase64(raw.get("sig"), "sig") };
  });
  const payload = decodeBase64(envelope.get("payload"), "payload");
  const rawTimestamps = envelope.has("timestamps") ? envelope.get("timestamps") : [];
  if (rawTimestamps !== null) {
    if (!Array.isArray(rawTimestamps) || rawTimestamps.length > MAX_TIMESTAMPS) {
      throw new Malformed("envelope timestamps is not an array of at most eight entries");
    }
    for (const entry of rawTimestamps) {
      if (!(entry instanceof Map)) throw new Malformed("each timestamp is an object");
      if (entry.has("rfc3161")) decodeBase64(entry.get("rfc3161"), "timestamp");
    }
  }
  const timestampCount = (rawTimestamps ?? []).filter((entry) => entry.has("rfc3161")).length;
  return { payloadType, payload, signatures, timestampCount };
}

function preAuthenticationEncoding(payloadType, payload) {
  const type = Buffer.from(payloadType, "utf-8");
  return Buffer.concat([Buffer.from(`DSSEv1 ${type.length} `), type, Buffer.from(` ${payload.length} `), payload]);
}

// ---------------------------------------------------------------- public keys

const FIELD_PRIME = 2n ** 255n - 19n;
const mod = (value) => ((value % FIELD_PRIME) + FIELD_PRIME) % FIELD_PRIME;

function power(base, exponent) {
  let result = 1n;
  let factor = mod(base);
  for (let remaining = exponent; remaining > 0n; remaining >>= 1n) {
    if (remaining & 1n) result = mod(result * factor);
    factor = mod(factor * factor);
  }
  return result;
}

const inverse = (value) => power(value, FIELD_PRIME - 2n);
const CURVE_D = mod(-121665n * inverse(121666n));
const SQRT_MINUS_ONE = power(2n, (FIELD_PRIME - 1n) / 4n);

// True for bytes that are not a canonical Ed25519 point, or a point whose order divides 8.
function isWeakPublicKey(key) {
  let encoded = 0n;
  for (let index = key.length - 1; index >= 0; index -= 1) encoded = (encoded << 8n) | BigInt(key[index]);
  const signBit = 1n << 255n;
  const y = encoded & (signBit - 1n);
  if (y >= FIELD_PRIME) return true;
  const xSquared = mod((y * y - 1n) * inverse(CURVE_D * y * y + 1n));
  let x = power(xSquared, (FIELD_PRIME + 3n) / 8n);
  if (mod(x * x - xSquared) !== 0n) x = mod(x * SQRT_MINUS_ONE);
  if (mod(x * x - xSquared) !== 0n) return true;
  if (x === 0n && (encoded & signBit) !== 0n) return true;
  let point = [x, y];
  for (let doubling = 0; doubling < 3; doubling += 1) {
    const [px, py] = point;
    const product = mod(CURVE_D * px * px * py * py);
    point = [mod(2n * px * py * inverse(1n + product)), mod((py * py + px * px) * inverse(1n - product))];
  }
  return point[0] === 0n && point[1] === 1n;
}

function signatureProblem(envelope, publicKey) {
  if (publicKey.length !== KEY_LENGTH) return `public key is ${publicKey.length} bytes, expected ${KEY_LENGTH}`;
  if (isWeakPublicKey(publicKey)) return "public key is not a usable Ed25519 key";
  if (envelope.signatures.length !== 1) {
    return `envelope holds ${envelope.signatures.length} signatures, expected exactly one`;
  }
  const { keyId, signature } = envelope.signatures[0];
  if (keyId !== "" && keyId !== sha256Hex(publicKey)) {
    return "keyid is not the fingerprint of the supplied public key";
  }
  if (signature.length !== SIGNATURE_LENGTH) return "signature does not verify";
  try {
    const key = createPublicKey({
      key: Buffer.concat([ED25519_SPKI_PREFIX, publicKey]),
      format: "der",
      type: "spki",
    });
    const message = preAuthenticationEncoding(envelope.payloadType, envelope.payload);
    return verifySignature(null, message, key, signature) ? null : "signature does not verify";
  } catch {
    return "signature does not verify";
  }
}

// ------------------------------------------------------------------ statement

function exactObject(value, fields, where) {
  if (!(value instanceof Map)) throw new Malformed(`${where} is not an object`);
  const keys = [...value.keys()];
  if (keys.length !== fields.length || !fields.every((field) => value.has(field))) {
    throw new Malformed(`${where} has missing or unknown fields`);
  }
  return value;
}

function text(value, where) {
  if (typeof value !== "string") throw new Malformed(`${where} is not a string`);
  if ([...value].length > MAX_TEXT_LENGTH) throw new Malformed(`${where} is longer than ${MAX_TEXT_LENGTH} characters`);
  return value;
}

function wholeNumber(value, where) {
  if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 0) {
    throw new Malformed(`${where} is not a non-negative integer of at most 2^53 - 1`);
  }
  return value;
}

function digest(value, where) {
  const found = exactObject(value, ["sha256"], where);
  const hex = found.get("sha256");
  if (typeof hex !== "string" || !/^[a-f0-9]{64}$/.test(hex)) {
    throw new Malformed(`${where} is not a lowercase SHA-256 hex digest`);
  }
  return hex;
}

function list(value, where) {
  if (!Array.isArray(value)) throw new Malformed(`${where} is not an array`);
  return value;
}

function isUtcSecond(value) {
  const match = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z$/.exec(value);
  if (!match) return false;
  const [year, month, day, hour, minute, second] = match.slice(1).map(Number);
  if (year < 1 || hour > 23 || minute > 59 || second > 59) return false;
  const date = new Date(Date.UTC(2000, month - 1, day));
  date.setUTCFullYear(year);
  return date.getUTCMonth() === month - 1 && date.getUTCDate() === day && month >= 1 && month <= 12;
}

function requireUnique(ids, where) {
  if (new Set(ids).size !== ids.length) throw new Malformed(`${where} values are not unique`);
}

function readStatement(payload) {
  const statement = parseStrictly(payload);
  if (!(statement instanceof Map)) throw new Malformed("statement is not an object");
  if (statement.get("_type") !== STATEMENT_TYPE) throw new Malformed("statement _type is not an in-toto Statement v1");
  if (statement.get("predicateType") !== PREDICATE_TYPE) throw new Malformed("unsupported predicate type");

  const predicate = exactObject(statement.get("predicate"), ["run", "sources", "citations", "checks", "coverage"], "predicate");
  const run = exactObject(predicate.get("run"), ["run_id", "sealed_at", "emitter"], "run");
  const emitter = exactObject(run.get("emitter"), ["name", "version"], "run.emitter");
  text(run.get("run_id"), "run.run_id");
  text(emitter.get("name"), "run.emitter.name");
  text(emitter.get("version"), "run.emitter.version");
  if (!isUtcSecond(text(run.get("sealed_at"), "run.sealed_at"))) {
    throw new Malformed("run.sealed_at is not an RFC 3339 UTC time in whole seconds ending in Z");
  }

  const subjects = list(statement.get("subject"), "subject");
  if (subjects.length !== 1) throw new Malformed("subject must hold exactly one entry");
  if (!(subjects[0] instanceof Map)) throw new Malformed("subject[0] is not an object");
  if (subjects[0].get("name") !== SUBJECT_NAME) throw new Malformed("subject name is not run-output");
  const outputDigest = digest(subjects[0].get("digest"), "subject[0].digest");

  const sources = list(predicate.get("sources"), "sources").map((raw) => {
    const found = exactObject(raw, ["source_id", "digest", "size_bytes", "locator", "media_type"], "source");
    text(found.get("locator"), "source.locator");
    text(found.get("media_type"), "source.media_type");
    return {
      sourceId: text(found.get("source_id"), "source.source_id"),
      digest: digest(found.get("digest"), "source.digest"),
      sizeBytes: wholeNumber(found.get("size_bytes"), "source.size_bytes"),
    };
  });

  const citations = list(predicate.get("citations"), "citations").map((raw) => {
    const found = exactObject(raw, ["citation_id", "source_id", "source_digest", "span", "quote_digest"], "citation");
    let span = null;
    if (found.get("span") !== null) {
      const rawSpan = exactObject(found.get("span"), ["start", "end"], "citation.span");
      span = {
        start: wholeNumber(rawSpan.get("start"), "citation.span.start"),
        end: wholeNumber(rawSpan.get("end"), "citation.span.end"),
      };
      if (span.start >= span.end) throw new Malformed("citation.span must satisfy start < end");
    }
    const quoteDigest = found.get("quote_digest") === null ? null : digest(found.get("quote_digest"), "citation.quote_digest");
    if ((span === null) !== (quoteDigest === null)) {
      throw new Malformed("citation.span and citation.quote_digest must both be set or both be null");
    }
    return {
      citationId: text(found.get("citation_id"), "citation.citation_id"),
      sourceId: text(found.get("source_id"), "citation.source_id"),
      sourceDigest: digest(found.get("source_digest"), "citation.source_digest"),
      span,
      quoteDigest,
    };
  });

  const checks = list(predicate.get("checks"), "checks").map((raw) => {
    const found = exactObject(raw, ["check_id", "kind", "verdict", "checker", "subject_digest", "detail"], "check");
    const checker = exactObject(found.get("checker"), ["name", "version"], "check.checker");
    text(checker.get("name"), "check.checker.name");
    text(checker.get("version"), "check.checker.version");
    text(found.get("detail"), "check.detail");
    if (!CHECK_KINDS.has(text(found.get("kind"), "check.kind")) || !CHECK_VERDICTS.has(text(found.get("verdict"), "check.verdict"))) {
      throw new Malformed("check has an unknown kind or verdict");
    }
    if (found.get("subject_digest") !== null) digest(found.get("subject_digest"), "check.subject_digest");
    return { checkId: text(found.get("check_id"), "check.check_id") };
  });

  if (predicate.get("coverage") !== null) {
    const coverage = exactObject(predicate.get("coverage"), ["unit", "total", "cited"], "coverage");
    text(coverage.get("unit"), "coverage.unit");
    const total = wholeNumber(coverage.get("total"), "coverage.total");
    if (wholeNumber(coverage.get("cited"), "coverage.cited") > total) {
      throw new Malformed("coverage.cited is greater than coverage.total");
    }
  }

  requireUnique(sources.map((source) => source.sourceId), "source_id");
  requireUnique(citations.map((citation) => citation.citationId), "citation_id");
  requireUnique(checks.map((check) => check.checkId), "check_id");
  const sizes = new Map(sources.map((source) => [source.sourceId, source.sizeBytes]));
  for (const citation of citations) {
    if (citation.span !== null && sizes.has(citation.sourceId) && citation.span.end > sizes.get(citation.sourceId)) {
      throw new Malformed(`citation ${citation.citationId} has a span that ends past its source`);
    }
  }
  return { outputDigest, sources, citations, checkCount: checks.length };
}

// ------------------------------------------------------------------- findings

const finding = (check, status, detail) => ({ check, status, detail });

function checkCitationBinding(evidence) {
  if (evidence.citations.length === 0) return finding("citation_binding", NOT_CHECKED, "the pack has no citations");
  const sources = new Map(evidence.sources.map((source) => [source.sourceId, source]));
  const problems = [];
  for (const citation of evidence.citations) {
    const source = sources.get(citation.sourceId);
    if (source === undefined) problems.push(`${citation.citationId}: source is not recorded`);
    else if (source.digest !== citation.sourceDigest) problems.push(`${citation.citationId}: digest differs from its source`);
  }
  return problems.length > 0
    ? finding("citation_binding", FAILED, problems.join("; "))
    : finding("citation_binding", VERIFIED, `${evidence.citations.length} citation(s) bound to a recorded source`);
}

function checkSourceBytes(evidence, supplied) {
  if (evidence.sources.length === 0) return finding("source_bytes", NOT_CHECKED, "the pack records no sources");
  const recorded = new Map(evidence.sources.map((source) => [source.sourceId, source]));
  const problems = [];
  let missing = 0;
  for (const source of evidence.sources) {
    const content = supplied.get(source.sourceId);
    if (content === undefined) missing += 1;
    else if (content.length !== source.sizeBytes || sha256Hex(content) !== source.digest) {
      problems.push(`${source.sourceId}: supplied bytes do not match the recorded digest and size`);
    }
  }
  for (const citation of evidence.citations) {
    const content = supplied.get(citation.sourceId);
    const source = recorded.get(citation.sourceId);
    if (content === undefined || source === undefined || citation.span === null) continue;
    if (sha256Hex(content) !== source.digest) continue;
    if (sha256Hex(content.subarray(citation.span.start, citation.span.end)) !== citation.quoteDigest) {
      problems.push(`${citation.citationId}: bytes at the span do not match the quote digest`);
    }
  }
  const unrecorded = [...supplied.keys()].filter((sourceId) => !recorded.has(sourceId)).length;
  if (unrecorded > 0) problems.push(`${unrecorded} supplied source id(s) are not recorded in the pack`);
  if (problems.length > 0) return finding("source_bytes", FAILED, problems.join("; "));
  if (missing > 0) {
    return finding("source_bytes", NOT_CHECKED, `bytes for ${missing} of ${evidence.sources.length} source(s) were not supplied`);
  }
  return finding("source_bytes", VERIFIED, `bytes for ${evidence.sources.length} source(s) match`);
}

// Checks a pack. `sources` maps source id to bytes; absent inputs are never a pass.
export function verifyRunEvidence({ pack, publicKey = null, sources = null, output = null }) {
  let envelope;
  try {
    envelope = readEnvelope(pack);
  } catch (error) {
    if (!(error instanceof Malformed)) throw error;
    const reason = `envelope could not be read: ${error.message}`;
    return report([
      finding("signature", FAILED, reason),
      finding("statement", FAILED, reason),
      ...["citation_binding", "source_bytes", "output", "recorded_checks", "anchor"].map((name) =>
        finding(name, NOT_CHECKED, "the pack could not be read"),
      ),
    ]);
  }

  let signature;
  if (publicKey === null) {
    signature = finding("signature", NOT_CHECKED, "no public key was supplied");
  } else {
    const problem = signatureProblem(envelope, publicKey);
    signature = problem === null ? finding("signature", VERIFIED, "signed by the supplied public key") : finding("signature", FAILED, problem);
  }

  let evidence = null;
  let statement;
  if (envelope.payloadType !== PAYLOAD_TYPE) {
    statement = finding("statement", FAILED, "payload type is not an in-toto statement");
  } else {
    try {
      evidence = readStatement(envelope.payload);
      statement = finding("statement", VERIFIED, `well-formed v${FORMAT_VERSION} statement`);
    } catch (error) {
      if (!(error instanceof Malformed)) throw error;
      statement = finding("statement", FAILED, error.message);
    }
  }

  let content;
  let anchor;
  if (signature.status !== VERIFIED || evidence === null) {
    const reason = evidence === null ? "the statement is not well-formed" : "the signature did not verify";
    content = ["citation_binding", "source_bytes", "output"].map((name) => finding(name, NOT_CHECKED, reason));
    anchor = finding("anchor", NOT_CHECKED, reason);
  } else {
    const supplied = new Map(Object.entries(sources ?? {}));
    const outputFinding =
      output === null
        ? finding("output", NOT_CHECKED, "no output was supplied")
        : sha256Hex(output) === evidence.outputDigest
          ? finding("output", VERIFIED, "supplied output matches the subject digest")
          : finding("output", FAILED, "supplied output does not match the subject digest");
    content = [checkCitationBinding(evidence), checkSourceBytes(evidence, supplied), outputFinding];
    anchor =
      envelope.timestampCount === 0
        ? finding("anchor", NOT_CHECKED, "the pack carries no timestamp")
        : finding("anchor", NOT_CHECKED, `${envelope.timestampCount} timestamp(s) present; this verifier does not check RFC 3161`);
  }

  const recorded = evidence === null ? 0 : evidence.checkCount;
  return report([
    signature,
    statement,
    ...content,
    finding("recorded_checks", NOT_CHECKED, `${recorded} check(s) asserted by the emitter; not re-run`),
    anchor,
  ]);
}

function report(findings) {
  const failed = findings.some((item) => item.status === FAILED);
  return { formatVersion: FORMAT_VERSION, trusted: findings[0].status === VERIFIED && !failed, findings };
}
