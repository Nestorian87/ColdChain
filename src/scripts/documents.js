const { createHash } = require("node:crypto");
const { readFileSync, mkdirSync } = require("node:fs");
const { dirname } = require("node:path");
const { DatabaseSync } = require("node:sqlite");
const { solidityPacked, isAddress, ZeroHash } = require("ethers");
const Ajv = require("ajv");

const schemas = new Ajv({ allErrors: true });
const validators = Object.fromEntries(
  ["telemetry-packet", "forecast-input", "telemetry-proof", "model-manifest", "batch-metadata", "challenge"].map(
    kind => [kind, schemas.compile(require(`../../shared/schemas/${kind}.json`))],
  ),
);
const SCHEMA = "coldchain-v1";
const FEATURE_ORDER = ["temp_mean", "temp_max", "temp_std", "humidity_mean", "minutes_above8",
  "degree_hours_above8", "initial_age_h", "missing_fraction"];

function asciiString(value) {
  if (/[^\x00-\x7f]/.test(value)) throw new TypeError("Only ASCII strings are supported");
  return JSON.stringify(value).replace(/\x7f/g, "\\u007f");
}

function encode(value) {
  if (typeof value === "string") return asciiString(value);
  if (value === null || typeof value === "boolean" || Number.isSafeInteger(value)) return JSON.stringify(value);
  if (Array.isArray(value)) {
    if (Object.keys(value).length !== value.length) throw new TypeError("Expected a dense JSON array");
    return `[${Array.from(value, encode).join(",")}]`;
  }
  if (typeof value === "object" && [Object.prototype, null].includes(Object.getPrototypeOf(value))) {
    return `{${Object.keys(value).sort().map(key => `${asciiString(key)}:${encode(value[key])}`).join(",")}}`;
  }
  throw new TypeError("Only ASCII JSON with safe integers is supported");
}

const canonical = value => Buffer.from(encode(value), "utf8");
const sha256 = bytes => "0x" + createHash("sha256").update(bytes).digest("hex");
const bytesOf = hex => Buffer.from(hex.slice(2), "hex");

function validate(kind, value) {
  const validator = validators[kind];
  if (!validator?.(value)) throw new Error(`INVALID_DOCUMENT ${kind}: ${JSON.stringify(validator?.errors)}`);
  if (kind === "forecast-input" || kind === "model-manifest") {
    if (JSON.stringify(value.featureOrder) !== JSON.stringify(FEATURE_ORDER)) throw new Error("INVALID_FEATURE_ORDER");
  }
  return value;
}

function checkDocument(expected, bytes, kind) {
  if (!bytes) throw new Error("DATA_UNAVAILABLE");
  if (sha256(bytes) !== expected) throw new Error("INTEGRITY_MISMATCH");
  const document = JSON.parse(bytes.toString("utf8"));
  if (!canonical(document).equals(bytes)) throw new Error("NON_CANONICAL_JSON");
  return validate(kind, document);
}

class Documents {
  constructor(path) {
    if (path !== ":memory:") mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec(`PRAGMA busy_timeout = 5000;
      CREATE TABLE IF NOT EXISTS documents (
        hash TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL, bytes BLOB NOT NULL
      ) STRICT`);
  }

  put(document) {
    const bytes = canonical(validate(document.kind, document));
    const hash = sha256(bytes);
    this.db.prepare("INSERT INTO documents VALUES (?, ?, ?) ON CONFLICT(hash) DO NOTHING").run(hash, document.kind, bytes);
    if (!this.get(hash)?.equals(bytes)) throw new Error("STORED_DOCUMENT_MISMATCH");
    return hash;
  }

  get(hash) {
    const row = this.db.prepare("SELECT bytes FROM documents WHERE hash = ?").get(hash);
    return row && Buffer.from(row.bytes);
  }

  read(hash, kind) { return checkDocument(hash, this.get(hash), kind); }
  close() { this.db.close(); }
}

function scaleDecimal(text, scale) {
  const match = /^(-?)([0-9]+)(?:\.([0-9]+))?$/.exec(text);
  if (!match) throw new TypeError("Expected a decimal CSV value");
  const [, sign, whole, fraction = ""] = match;
  const padded = fraction.padEnd(scale + 1, "0");
  const magnitude = BigInt(whole + padded.slice(0, scale)) + BigInt(Number(padded[scale]) >= 5);
  const number = Number(sign ? -magnitude : magnitude);
  if (!Number.isSafeInteger(number)) throw new RangeError("Scaled CSV value out of range");
  return number;
}

function loadReplay(shipmentId, path = "data/raw/telemetry.csv") {
  const rows = new Array(144).fill(null);
  let age;
  const csv = readFileSync(path, "utf8").split(/\r?\n/);
  if (csv.shift() !== "shipment_id,sample_index,timestamp,temperature_c,humidity_pct,initial_age_h") {
    throw new Error("INVALID_CSV_HEADER");
  }
  for (const line of csv) {
    if (!line.startsWith(`${shipmentId},`)) continue;
    const [, sequence, , temp, humidity, initialAge] = line.split(",");
    const seq = Number(sequence);
    if (!Number.isInteger(seq) || seq < 0 || seq >= rows.length || rows[seq]) throw new Error("INVALID_CSV_SEQUENCE");
    const initialAgeMicroHours = scaleDecimal(initialAge, 6);
    age ??= initialAgeMicroHours;
    if (age !== initialAgeMicroHours) throw new Error("INVALID_CSV_INITIAL_AGE");
    const temperature = temp === "" ? null : scaleDecimal(temp, 3);
    const valid = temp !== "" && Number(temp) >= -5 && Number(temp) <= 30;
    rows[seq] = {
      temperatureMilliC: valid ? temperature : null,
      humidityCentiPct: humidity === "" ? null : scaleDecimal(humidity, 2),
      quality: valid ? "valid" : temp === "" ? "missing" : "invalid",
    };
  }
  if (age === undefined) throw new Error("CSV_SHIPMENT_NOT_FOUND");
  return { age, rows: rows.map(row => row ?? { temperatureMilliC: null, humidityCentiPct: null, quality: "missing" }) };
}

function context(chainId, telemetryRegistry, shipmentId) {
  if (!Number.isSafeInteger(Number(chainId)) || BigInt(chainId) <= 0n || BigInt(shipmentId) <= 0n ||
      !isAddress(telemetryRegistry)) throw new Error("INVALID_DOMAIN");
  return { schemaVersion: SCHEMA, chainId: Number(chainId), telemetryRegistry: telemetryRegistry.toLowerCase(), shipmentId: String(shipmentId) };
}

function initialRoot(domain) {
  return sha256(bytesOf(solidityPacked(
    ["string", "uint256", "address", "uint256"],
    ["ColdChainPackets:v1", domain.chainId, domain.telemetryRegistry, domain.shipmentId],
  )));
}

function nextRoot(previous, packetHash, sequence, from, to, validBps) {
  return sha256(bytesOf(solidityPacked(
    ["bytes32", "bytes32", "uint64", "uint64", "uint64", "uint16"],
    [previous, packetHash, sequence, from, to, validBps],
  )));
}

function aggregate(samples, terms) {
  let valid = 0, breaches = 0, missing = 0, longest = 0;
  for (const { temperatureMilliC: temp } of samples) {
    if (temp === null) {
      missing++;
      longest = Math.max(longest, missing);
    } else {
      valid++;
      missing = 0;
      if (temp < Number(terms.minTempDeciC) * 100 || temp > Number(terms.maxTempDeciC) * 100) breaches++;
    }
  }
  return { validBps: Math.floor(valid * 10000 / samples.length), breachSeconds: breaches * 600, maxGapSeconds: longest * 600 };
}

const sum = values => values.reduce((total, x) => total + BigInt(x), 0n);
function round(numerator, divisor) {
  const absolute = numerator < 0n ? -numerator : numerator;
  const magnitude = (2n * absolute + divisor) / (2n * divisor);
  return numerator < 0n ? -magnitude : magnitude;
}

function sqrtRound(numerator, denominator) {
  let low = 0n, high = 1n;
  while (high * high * denominator <= numerator) high *= 2n;
  while (high - low > 1n) {
    const mid = (low + high) / 2n;
    if (mid * mid * denominator <= numerator) low = mid;
    else high = mid;
  }
  return low + BigInt(4n * numerator >= denominator * (2n * low + 1n) ** 2n);
}

function decimal6(micro) {
  const absolute = micro < 0n ? -micro : micro;
  return `${micro < 0n ? "-" : ""}${absolute / 1000000n}.${String(absolute % 1000000n).padStart(6, "0")}`;
}

function features(samples, age) {
  const temps = samples.map(sample => sample.temperatureMilliC).filter(value => value !== null);
  const humidity = samples.map(sample => sample.humidityCentiPct).filter(value => value !== null);
  const above = temps.filter(value => value > 8000);
  const count = BigInt(temps.length), tempSum = sum(temps);
  const varianceNumerator = count * sum(temps.map(temp => BigInt(temp) ** 2n)) - tempSum ** 2n;
  return {
    temp_mean: count ? decimal6(round(tempSum * 1000n, count)) : null,
    temp_max: count ? decimal6(BigInt(Math.max(...temps)) * 1000n) : null,
    temp_std: count > 1n ? decimal6(sqrtRound(varianceNumerator * 1000000n, count * (count - 1n))) : null,
    humidity_mean: humidity.length ? decimal6(round(sum(humidity) * 10000n, BigInt(humidity.length))) : null,
    minutes_above8: above.length * 10,
    degree_hours_above8: decimal6(round(sum(above.map(temp => temp - 8000)) * 1000n, 6n)),
    initial_age_h: decimal6(BigInt(age)),
    missing_fraction: decimal6(round(BigInt(samples.length - temps.length) * 1000000n, BigInt(samples.length))),
  };
}

function batchMetadata(replayId, age) {
  return { schemaVersion: SCHEMA, kind: "batch-metadata", initialAgeMicroHours: age, replayId };
}

function prepareDocuments(db, domain, startedAt, replay, terms, metadataHash) {
  if (replay.rows.length !== 144) throw new Error("INVALID_REPLAY_LENGTH");
  const packetHashes = [];
  let packetsRoot = initialRoot(domain);
  const packets = Array.from({ length: 24 }, (_, packetSeq) => {
    const from = startedAt + packetSeq * 3600, to = from + 3600;
    const samples = replay.rows.slice(packetSeq * 6, packetSeq * 6 + 6).map((sample, position) => ({
      ...sample, sampleSeq: packetSeq * 6 + position, timestamp: from + position * 600,
    }));
    const packetHash = db.put({ ...domain, kind: "telemetry-packet", packetSeq, from, to, samples });
    const { validBps } = aggregate(samples, terms);
    packetHashes.push(packetHash);
    packetsRoot = nextRoot(packetsRoot, packetHash, packetSeq, from, to, validBps);
    return { packetHash, from, to, validBps, packetsRoot };
  });
  const firstHalf = replay.rows.slice(0, 72);
  const forecast = {
    ...domain, kind: "forecast-input", modelHash: terms.modelHash, metadataHash,
    observedUntil: startedAt + 43200, packetHashes: packetHashes.slice(0, 12),
    featureOrder: FEATURE_ORDER, features: features(firstHalf, replay.age),
  };
  const featuresHash = db.put(forecast);
  const proof = {
    ...domain, kind: "telemetry-proof", from: startedAt, to: startedAt + 86400,
    packetsRoot, packetHashes, ...aggregate(replay.rows, terms),
  };
  return { packets, forecast, featuresHash, proof, proofHash: db.put(proof), forecastQuality: aggregate(firstHalf, terms) };
}

function sameDomain(a, b) {
  return ["schemaVersion", "chainId", "telemetryRegistry", "shipmentId"].every(key => a[key] === b[key]);
}

async function verifyProof(db, domain, shipment, evidence, getPacket, alteredBytes) {
  if (!evidence.closed || evidence.proofHash === ZeroHash) throw new Error("EVIDENCE_NOT_CLOSED");
  const bytes = alteredBytes ?? db.get(evidence.proofHash);
  const proof = checkDocument(evidence.proofHash, bytes, "telemetry-proof");
  const from = Number(shipment.startedAt);
  if (!sameDomain(proof, domain) || proof.from !== from || proof.to !== from + 86400 ||
      proof.from !== Number(evidence.from) || proof.to !== Number(evidence.to)) throw new Error("PROOF_WINDOW_MISMATCH");
  let root = initialRoot(domain);
  const samples = [];
  for (const [seq, hash] of proof.packetHashes.entries()) {
    const packet = db.read(hash, "telemetry-packet");
    const start = from + seq * 3600;
    if (!sameDomain(packet, domain) || packet.packetSeq !== seq || packet.from !== start || packet.to !== start + 3600) {
      throw new Error("PACKET_WINDOW_MISMATCH");
    }
    for (const [position, sample] of packet.samples.entries()) {
      if (sample.sampleSeq !== seq * 6 + position || sample.timestamp !== start + position * 600) {
        throw new Error("SAMPLE_WINDOW_MISMATCH");
      }
    }
    const { validBps } = aggregate(packet.samples, shipment.terms);
    const onchain = await getPacket(seq);
    if (onchain.packetHash !== hash || Number(onchain.from) !== start || Number(onchain.to) !== packet.to ||
        Number(onchain.validBps) !== validBps) throw new Error("ONCHAIN_PACKET_MISMATCH");
    root = nextRoot(root, hash, seq, packet.from, packet.to, validBps);
    samples.push(...packet.samples);
  }
  if (root !== proof.packetsRoot || root !== evidence.packetsRoot) throw new Error("PACKET_ROOT_MISMATCH");
  for (const [key, value] of Object.entries(aggregate(samples, shipment.terms))) {
    if (proof[key] !== value || Number(evidence[key]) !== value) throw new Error("PROOF_AGGREGATE_MISMATCH");
  }
  return { status: "INTEGRITY_OK", proofHash: evidence.proofHash, packetsRoot: root, packets: proof.packetHashes.length };
}

const stubArtifact = { schemaVersion: SCHEMA, kind: "stub-artifact", modelVersion: "stub-v1", limitations: "Not a trained ML model" };
const stubHash = sha256(canonical(stubArtifact));
const stubManifest = {
  schemaVersion: SCHEMA, kind: "model-manifest", modelVersion: "stub-v1", modelHash: stubHash,
  featureSchemaVersion: SCHEMA, featureOrder: FEATURE_ORDER, preprocessing: "Integer-normalized CSV replay",
  thresholdBps: 4250, trainingDataHash: null, splitHash: null, seed: null,
  versions: { stub: "1.0" }, metrics: {}, limitations: "Not a trained ML model",
};

module.exports = {
  Documents, canonical, sha256, checkDocument, scaleDecimal, loadReplay, batchMetadata, context, initialRoot,
  nextRoot, aggregate, features, prepareDocuments, verifyProof, stubArtifact, stubHash, stubManifest, FEATURE_ORDER,
};
