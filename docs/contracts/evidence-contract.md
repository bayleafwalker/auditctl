# Evidence contract

The wire forms of audit evidence are defined in TypeSpec, in
[`contracts/evidence/main.tsp`](../../contracts/evidence/main.tsp). Everything under
`auditctl/evidence_contract/` is generated from it: JSON Schema, OpenAPI, the operation
manifest, and Python and TypeScript clients. The adapter takes its request and result
schemas from there. There is no second model to keep in step.

This page states only what those schemas cannot.

## Changing the contract

1. Edit `contracts/evidence/`.
2. Run `contracts/generate.sh VUORO_CHECKOUT --write` and set `INTEGRITY_SHA256` in
   `auditctl/contract.py` to the digest it prints.
3. Commit source and output together. CI generates again and fails if they differ.

`contracts/support.json` lists the released versions that a change must stay compatible
with, and `contracts/retained/` keeps each of them unchanged. auditctl 0.4.0 is the first
release with version 1.0.0. After an addition, raise `contractVersion`, and list and
retain the new version when it is released. A breaking change needs a new contract ID,
and the old one stays.

Version 1.1.0 adds the MCP tool projection. `contract.json` marks the five
served operations public and names one tool for each. The generated
`mcp-tools.json` sidecar is definition-only. See
[mcp-observation-sink.md](mcp-observation-sink.md).

At run time auditctl reads the schemas with a small validator of its own, because local
capture has no validation dependency. It refuses to load a schema with a keyword that
it does not implement. Tests compare its verdicts with `jsonschema`.

## Rules beyond the schemas

- `audit.receipt.lookup` takes exactly one of `receipt_id` and `event_id`.
- A timestamp must also be a real date. `payload` must repeat the event's own fields,
  and the digests must match; see [canonical-digests.md](canonical-digests.md).
- A request may have at most the bytes that the operation manifest states. Central
  ingest also refuses a new record above the 16 KiB shard line limit.
- Refusals name a field, a file or a line. They never quote a record or a database
  driver.

## Unknown is not zero

Audit records are what arrived. `missing_observations` is always `unknown`: auditctl
cannot know what a producer never sent.

| Result | Meaning |
|---|---|
| receipt `state: unknown` | no receipt here; the event may exist elsewhere |
| stream `state: unknown`, sequence 0 | nothing received; not an empty stream |
| empty page | nothing received after that offset |
| `stream_gaps` in an export | these sequence numbers are not in the set |
| `unresolved_artifacts` in an export | cited, but not in the set |

A comparison of outcomes follows the same rule: an attempt without an outcome record has
an unknown outcome, not a failed one. auditctl keeps the records that a comparison
needs. It does not compute one and does not choose a model from it.

## Records by version

A record is read by the decoder for its own version, and each form keeps its schema.

| Form | Recognized by | Schema |
|---|---|---|
| `auditctl-event/v0` | no envelope field at all | `RecordedEventV0` |
| `auditctl-event/v1` | a full envelope, `schema_version` 1 | `RecordedEventV1` |

Another version is refused by name, even if everything else would fit version 1. A
partial envelope is refused too. The decoded record links to the original through the
SHA-256 of the exact line, and the line is never rewritten. Early releases also admitted
`true` or `1.0` as the version; those lines decode, but have no record digest.

No storage migration belongs to this contract. The existing SQLite and PostgreSQL
migrations already keep every old value.

## Digest domains

Each domain keeps its exact output. None is merged with another, and a changed rule
gets a new name.

| Domain | Covers |
|---|---|
| raw line SHA-256 | the bytes of one shard line, with its newline |
| `payload_sha256` | canonical `payload` |
| `auditctl-central-v1` | canonical record fields |
| `auditctl-s4-import-fingerprint/v1` | manifest digest, repository, event ID and raw line digest |
| `auditctl-semantic-interpretation-key/v1` | the intent of one semantic analysis |
| `semantic_result_sha256` | canonical semantic result |
| index row material | one historical SQLite row, as stored |
| file SHA-256 | the bytes of a manifest, shard, snapshot or artifact |

`dispatch_result_digest` is supplied by the producer. auditctl checks its form only.

Python, Go and TypeScript check the vectors for the first three.
`tests/test_digest_domains.py` freezes the others.

## Artifacts and exported sets

A record or result refers to an artifact by content address, size and scope. It never
carries the content. `auditctl.evidence.open_artifact` refuses a reference that is
`malformed_reference`, `unauthorized`, `expired`, `too_large`, `missing` or
`corrupted`. Scope is compared first, so a foreign reference learns nothing more.

`auditctl evidence-export` copies whole shards, byte for byte, with the artifacts they
cite, and prints the manifest digest. Keep that digest apart from the set.
`auditctl evidence-verify` checks every byte against it. The set can then be used
anywhere: `auditctl rebuild --from-ndjson SET/shards`. A set with a stream gap can be
verified but not rebuilt into a new ledger. A set with two different records under one
event ID or sequence number is refused. An export that fails halfway leaves a directory
without a manifest: delete it before the next try.

A shard holding a record from a stream that was not named with `--stream` is refused as
a whole. Records from before origin streams need `--include-streamless`.

## Workspaces and access

A record names no workspace, and auditctl does not derive one.

auditctl guarantees that:

- an adapter reads and writes only the PostgreSQL schema it was given;
- each operation states the authority it needs, and `decision` records need the same
  authority as observations and are labelled as decisions in every page;
- `resolved_context`, which can hold local paths, is accepted on submission and then
  neither stored centrally nor returned;
- an export holds only the named streams and carries the scope it was given.

The composing service must:

- authenticate the caller and enforce the authority of each operation;
- choose schema and connection from the caller's entitlement, one schema for each
  workspace. Inside one schema, every reader sees every stream;
- pass the entitled scope to `open_artifact` and `verify_export`, never the scope found
  in the reference or manifest.

## Deleted and revoked data

- Records are append-only. auditctl has no operation that deletes one, locally or
  centrally. Do not put a secret in a record.
- After the runtime role is revoked, every operation fails without content.
- A deleted artifact is `missing`. An expired reference is refused even if the bytes
  still exist. A new export lists an artifact that was left out as unresolved.
- An exported set is a copy. Revoking access later does not reach it, so give its
  references an expiry when that matters.

## Moving a consumer to this contract

Request forms that the 0.3.0 catalog accepted and ingest could store are still accepted.
Results have new fields, so the catalog revision changes. A consumer that keeps its own
closed copy of the old result schemas must take the new ones first.

1. Release auditctl, then raise the consumer's pin. Service and catalog change together.
2. Keep one writer for each origin stream throughout.
3. To go back, restore the old pin. Nothing stored has changed form. The old catalog
   cannot return a page that contains a `decision`, so check for those first.
