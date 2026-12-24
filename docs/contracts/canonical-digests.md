# Canonical payload and `auditctl-central-v1` digests

This states the existing rules precisely enough to reimplement. It selects no
IDL, transport, signature or generated package (EC-00 and EC-03 own those), and
changes no digest. The frozen examples are
[`verification/vectors/auditctl-central-v1.json`](../../verification/vectors/auditctl-central-v1.json).
The Python package and a separate Go reader (`verification/vectors/go`, standard
library only) both check them in CI.

## Three separate digests

| Digest | Covers |
|---|---|
| raw line SHA-256 | the exact authored bytes of one shard line, including its newline |
| `payload_sha256` | the canonical spelling of `payload` |
| `auditctl-central-v1` record SHA-256 | the canonical spelling of the record fields below |

Only the raw line digest covers fields unknown to this version, `resolved_context`,
key order, whitespace and number spelling. A derived digest never replaces it.
Actor, class, sequence and creation time are outside `payload_sha256`; the record
digest binds them.

## Canonical spelling

- Compact UTF-8 JSON. Object keys are sorted by Unicode code point (not by UTF-16
  unit, which is what a JavaScript default sort gives). Array order is kept.
- Strings are not normalized. Only `"`, `\` and characters below U+0020 are
  escaped, as `\b \f \n \r \t` or lowercase `\u00xx`.
- A number without a fraction or exponent is an integer of any size; `-0` is `0`.
  Any other number is an IEEE 754 double, spelled with the shortest digits that
  read back equal: positional with at least one decimal for exponents -4 to 15,
  otherwise like `1e+16` or `5e-324`. So `1`, `1.0`, `true` and `"1"` are four
  different values, and `1.0`, `1.000` and `10e-1` are one.

## Record fields

`origin_stream_id`, `origin_seq`, `event_id`, `schema_version`, `record_class`,
`event_type`, `actor`, `runtime_session_id`, `occurred_at`, `basis_revision`,
`correlation_id`, `causation_id`, `payload`, `payload_sha256`, and
`producer_created_at` (the event's `created_at`). Timestamps are bound as authored
text, so another spelling of the same instant is another record.
New timestamps have the form `YYYY-MM-DDTHH:MM:SS`, an optional fraction, and `Z`.
Releases up to 0.2.0 also admitted other ISO 8601 spellings that Python parses, and
one trailing newline after an event id. Such records stay readable with their value
and digests unchanged. Central ingest does not admit them.

A record with no envelope field is a legacy record. It has no payload or record
digest, and none is invented for it. A partial envelope is refused, as are another
schema version, a class outside `observation` and `decision`, a payload that is not
exactly the event's `summary`, `detail`, `refs`, `source` and `metadata`, and a
`payload_sha256` that does not match. The local `rebuild` reader alone still reads
lines from releases up to 0.2.0 in which the schema version or a number in the payload
differs only by JSON type, such as `true` for `1`. It keeps the event's own value.

A verifier also refuses duplicate keys, non-finite numbers, lone surrogates and
trailing content. `source-preflight` does so. The local `rebuild` reader refuses
trailing content, and the numbers and surrogates only inside an enveloped payload,
and keeps the last of duplicate keys. Use `source-preflight` before relying on what
a line means.

## Changing the rules

A vector's expected digest is never edited. A different rule needs a new digest
domain name and its own vector file, and this reader stays for old records.
