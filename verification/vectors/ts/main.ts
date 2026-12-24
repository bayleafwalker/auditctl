// Checks the auditctl-central-v1 golden vectors in TypeScript, without Python.
//
// It is written from the rules in docs/contracts/canonical-digests.md and does its own
// JSON parsing: JSON.parse rounds integers above 2^53, turns 1.0 into 1, and accepts
// duplicate keys and lone surrogates.
//
//   node verification/vectors/ts/main.ts verification/vectors/auditctl-central-v1.json
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

class Spelled { // a number in its canonical spelling, integer or float
  readonly text: string;
  constructor(text: string) { this.text = text; }
}
type Value = null | boolean | string | Spelled | Value[] | Map<string, Value>;

const NUMBER = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;
const ESCAPES: Record<string, string> = {
  '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t",
};

function spellFloat(value: number): string {
  if (value === 0) return Object.is(value, -0) ? "-0.0" : "0.0";
  // The shortest digits that read back equal, as d.ddde±x.
  const [, sign, digits, power] = /^(-?)([0-9.]+)e([+-][0-9]+)$/.exec(value.toExponential())!;
  const exponent = Number(power);
  if (exponent < -4 || exponent >= 16) {
    return `${sign}${digits}e${exponent < 0 ? "-" : "+"}${String(Math.abs(exponent)).padStart(2, "0")}`;
  }
  const plain = digits.replace(".", "");
  if (exponent < 0) return `${sign}0.${"0".repeat(-exponent - 1)}${plain}`;
  const whole = plain.slice(0, exponent + 1).padEnd(exponent + 1, "0");
  return `${sign}${whole}.${plain.slice(exponent + 1) || "0"}`;
}

class Parser {
  private at = 0;
  private readonly text: string;
  constructor(text: string) { this.text = text; }

  static parse(text: string): Value {
    const parser = new Parser(text);
    const value = parser.value();
    parser.space();
    if (parser.at !== text.length) throw new Error("trailing content");
    return value;
  }

  private space(): void {
    while (" \t\r\n".includes(this.text[this.at] ?? "x")) this.at++;
  }

  private take(token: string): boolean {
    if (!this.text.startsWith(token, this.at)) return false;
    this.at += token.length;
    return true;
  }

  private value(): Value {
    this.space();
    if (this.take("null")) return null;
    if (this.take("true")) return true;
    if (this.take("false")) return false;
    if (this.take("{")) return this.object();
    if (this.take("[")) return this.array();
    if (this.text[this.at] === '"') return this.string();
    return this.number();
  }

  private object(): Value {
    const result = new Map<string, Value>();
    this.space();
    if (this.take("}")) return result;
    for (;;) {
      this.space();
      const key = this.string();
      if (result.has(key)) throw new Error("duplicate key");
      this.space();
      if (!this.take(":")) throw new Error("expected colon");
      result.set(key, this.value());
      this.space();
      if (this.take("}")) return result;
      if (!this.take(",")) throw new Error("expected comma");
    }
  }

  private array(): Value {
    const result: Value[] = [];
    this.space();
    if (this.take("]")) return result;
    for (;;) {
      result.push(this.value());
      this.space();
      if (this.take("]")) return result;
      if (!this.take(",")) throw new Error("expected comma");
    }
  }

  private number(): Value {
    NUMBER.lastIndex = this.at;
    const shape = NUMBER.exec(this.text)?.[0];
    if (shape === undefined) throw new Error("not a JSON value");
    this.at += shape.length;
    if (!/[.eE]/.test(shape)) return new Spelled(shape === "-0" ? "0" : shape);
    const float = Number(shape);
    if (!Number.isFinite(float)) throw new Error("non-finite number");
    return new Spelled(spellFloat(float));
  }

  private string(): string {
    if (!this.take('"')) throw new Error("expected string");
    let out = "";
    while (this.at < this.text.length) {
      const char = this.text[this.at++];
      if (char === '"') {
        if (!out.isWellFormed()) throw new Error("lone surrogate");
        return out;
      }
      if (char < " ") throw new Error("raw control character");
      if (char !== "\\") {
        out += char;
        continue;
      }
      const escape = this.text[this.at++] ?? "";
      if (escape === "u") {
        const hex = this.text.slice(this.at, this.at + 4);
        if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw new Error("short escape");
        this.at += 4;
        out += String.fromCharCode(parseInt(hex, 16));
      } else if (Object.hasOwn(ESCAPES, escape)) {
        out += ESCAPES[escape];
      } else {
        throw new Error("unknown escape");
      }
    }
    throw new Error("unterminated string");
  }
}

function compareCodePoints(left: string, right: string): number {
  return Buffer.compare(Buffer.from(left, "utf8"), Buffer.from(right, "utf8"));
}

function canonical(value: Value): string {
  if (value === null || typeof value === "boolean") return String(value);
  if (value instanceof Spelled) return value.text;
  // JSON.stringify escapes a well-formed string exactly as the rules say.
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  const keys = [...value.keys()].sort(compareCodePoints);
  return `{${keys.map((key) => `${JSON.stringify(key)}:${canonical(value.get(key)!)}`).join(",")}}`;
}

const sha256 = (text: string): string => createHash("sha256").update(text, "utf8").digest("hex");

const ENVELOPE = [
  "event_id", "schema_version", "record_class", "origin_stream_id", "origin_seq",
  "event_type", "runtime_session_id", "occurred_at", "basis_revision",
  "correlation_id", "causation_id", "payload", "payload_sha256",
];

interface Digests { payload: string | null; payloadSha: string | null; recordSha: string | null }

function verify(line: string): Digests {
  const event = Parser.parse(line);
  if (!(event instanceof Map)) throw new Error("not an object");
  const present = ENVELOPE.filter((field) => event.has(field));
  // A legacy record never had a payload or record digest, and gets none.
  if (present.length === 0) return { payload: null, payloadSha: null, recordSha: null };
  if (present.length !== ENVELOPE.length) throw new Error("incomplete envelope");
  const version = event.get("schema_version");
  if (!(version instanceof Spelled) || version.text !== "1") throw new Error("unsupported schema version");
  if (!["observation", "decision"].includes(event.get("record_class") as string)) {
    throw new Error("unsupported record class");
  }
  const copied = ["summary", "detail", "refs", "source", "metadata"];
  const projection = new Map(copied.map((field) => [field, event.get(field) ?? null] as const));
  const payload = canonical(event.get("payload")!);
  if (payload !== canonical(projection)) throw new Error("payload differs from event fields");
  const payloadSha = sha256(payload);
  if (event.get("payload_sha256") !== payloadSha) throw new Error("payload digest");
  const record = new Map(ENVELOPE.map((field) => [field, event.get(field)!] as const));
  record.set("actor", event.get("actor")!);
  record.set("producer_created_at", event.get("created_at")!);
  return { payload, payloadSha, recordSha: sha256(canonical(record)) };
}

interface Vector {
  name: string; line: string; raw_line_sha256: string;
  canonical_payload: string | null; payload_sha256: string | null; record_sha256: string | null;
  same_record_as?: string; differs_from?: string;
}
interface Refusal { name: string; line: string; reason: string }

const file = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(readFileSync(process.argv[2]))) as {
  schema_version: string; digest_domain: string; records: Vector[]; refused: Refusal[];
};
let failures = 0;
const fail = (name: string, text: string): void => {
  failures++;
  console.log(`FAIL ${name}: ${text}`);
};
if (
  file.schema_version !== "auditctl-golden-vectors/v1" || file.digest_domain !== "auditctl-central-v1" ||
  file.records.length === 0 || file.refused.length === 0
) fail("file", "unsupported or empty vector file");

const computed = new Map<string, string | null>();
for (const item of file.records) {
  try {
    const got = verify(item.line);
    computed.set(item.name, got.recordSha);
    if (
      got.payload !== item.canonical_payload || got.payloadSha !== item.payload_sha256 ||
      got.recordSha !== item.record_sha256
    ) fail(item.name, `got ${JSON.stringify(got)}`);
    if (sha256(`${item.line}\n`) !== item.raw_line_sha256) fail(item.name, "raw line digest differs");
    if (item.same_record_as && got.recordSha !== computed.get(item.same_record_as)) {
      fail(item.name, `record digest should equal ${item.same_record_as}`);
    }
    if (item.differs_from && got.recordSha === computed.get(item.differs_from)) {
      fail(item.name, `record digest should differ from ${item.differs_from}`);
    }
  } catch (error) {
    fail(item.name, `refused: ${(error as Error).message}`);
  }
}
for (const item of file.refused) {
  let reason = "accepted";
  try {
    verify(item.line);
  } catch (error) {
    reason = (error as Error).message;
  }
  if (reason !== item.reason) fail(item.name, `got ${reason}, want refusal: ${item.reason}`);
}
console.log(`${file.records.length} record and ${file.refused.length} refusal vectors, ${failures} failures`);
process.exitCode = failures ? 1 : 0;
