---
doc_id: auditctl-central-observation-ingest
status: ratified
governing_decision: auditctl-vuoro-served-audit-alignment@git:0751c6a77cacc5a2dd016705a5d2e9756a3216f2
---

# Central observation ingest contract

## Boundary

The central audit schema is an observation ledger and receipt index for a
served Vuoro audit adapter. The source schema is version 3 and admits the closed
`record_class` vocabulary `observation` and `decision` under the existing
auditctl envelope. The record class preserves the distinction between what was
observed and a recorded judgment; ingestion does not grant the producer
settlement authority or apply that judgment to current work. It has no tables or
operations for grants, queue leases, knowledge acceptance or authority commands.
Historical decision records remain evidence; current work settlement and effect
authority stay with their owners.

SQLite remains the machine-local query index and NDJSON remains the portable
producer/recovery record. A successful local append does not depend on the
central database. If submission or its response is lost, the original NDJSON
record is the retry source; central loss can be reconstructed from those
records.

The HTTP/catalog adapter is `auditctl.vuoro_adapter`. It calls this
owner-provided application core rather than duplicating admission rules in
Vuoro. Importing auditctl's local capture path does not import Vuoro or a
PostgreSQL driver; the composed service supplies its catalog registry and
runtime connection factory explicitly.

## Admission and receipt identity

Each observation is validated with auditctl's local envelope validator, then
canonically hashed over its producer identity, event identity, observation
metadata, payload, and producer timestamp.

For one `origin_stream_id`:

1. Before touching origin-stream state, the runtime takes a transaction
   advisory lock scoped to the environment schema and global `event_id`. This
   serializes different origin streams competing for that event identity, so
   the loser observes the committed winner during its precheck without first
   creating a stream cursor. The exact database event-ID constraint is also
   translated to the owner-level conflict error as a defensive fallback.
2. The runtime then inserts or locks the origin-stream cursor row. This second
   lock serializes sequence admission within that producer stream.
3. An exact retry of an existing `(origin_stream_id, origin_seq)` and record
   hash returns the original `receipt_id` and increments duplicate telemetry.
4. Reusing the tuple for different content is a conflict.
5. Reusing an `event_id` for another origin record is a conflict; the losing
   stream transaction leaves neither a stream row nor an observation.
6. A new observation must equal `highest_contiguous_seq + 1`.
7. A higher sequence is rejected without partial admission and reports the
   expected and received sequence.
8. The observation, receipt, and cursor advance commit in one PostgreSQL
   transaction.
9. A new observation is refused, without residue, when its canonical envelope
   exceeds the 16 KiB shard line bound, or when PostgreSQL `jsonb` would not
   return the payload named by `payload_sha256`. The latter affects NUL
   characters, negative zero and floating-point values of magnitude 1e16 or more.
   A record with an old timestamp or event id spelling (see
   [canonical-digests.md](canonical-digests.md)) is also refused, because PostgreSQL
   would read some of those timestamps as another instant. A record admitted by an
   earlier release keeps its receipt on retry, with one exception: releases up to
   0.2.0 admitted a `schema_version` written as `true` or `1.0`. Such a record is now
   refused as invalid before the retry check, so a retry gets an error instead of the
   receipt. Receipt lookup by event ID still returns it.
   Its stream cannot advance past that record; the authored line remains the
   evidence. Refusals describe the problem without quoting record content.

The canonical spelling and digest rules are in
[canonical-digests.md](canonical-digests.md). Producer timestamps are stored as
instants, so the record digest is recomputable from the authored line, not from
the stored columns; the payload digest is recomputable from both.

The synchronization order is therefore schema-scoped event advisory lock,
then origin-stream row lock. The first protects global event identity across
streams; the second protects contiguous sequence admission within one stream.
Different event IDs, streams, and environment schemas remain independent. A
caller whose response is interrupted has an unknown response outcome, but
retrying the same record yields the stable receipt rather than a second
observation.

## Read contract

Reads are ordered by the server-assigned `ingest_offset` and require a limit
between 1 and 100. Indexes support offset, event-type, origin-stream, and
occurrence-time access. Receipt lookup accepts exactly one stable receipt ID or
event ID. Stream status exposes `highest_contiguous_seq` and
`next_expected_seq`; it does not invent or fill missing producer events.

## Vuoro adapter and catalog

The owner adapter registers five domain-qualified protocol-v1 operations:

| Operation | Semantics | Idempotency | Authority |
| --- | --- | --- | --- |
| `audit.observation.submit` | write one complete local observation envelope | required; durable identity is the origin tuple and canonical record hash | `audit.observation.submit` |
| `audit.receipt.lookup` | read by exactly one receipt ID or event ID | not allowed | `audit.observation.read` |
| `audit.observation.list` | read at most 100 observations after an ingest offset | not allowed | `audit.observation.read` |
| `audit.stream.status` | read the contiguous producer cursor | not allowed | `audit.observation.read` |
| `audit.schema.compatibility` | read installed schema and runtime-role compatibility | not allowed | `audit.observation.read` |

The operation schemas are generated; see [evidence-contract.md](evidence-contract.md).
They use JSON Schema 2020-12, reject undeclared top-level
arguments, and declare only the protocol-v1 base schema feature. Submission
requires a transport idempotency key, but auditctl does not treat that opaque
key as a second event identity. Exact retry is established by the stable
`(origin_stream_id, origin_seq)` and record hash already stored in the central
ledger. Conflicts and sequence gaps are intentional domain rejections; a gap
reports the expected and received sequences, and stream status exposes the
durable cursor.

Adapter instances are stateless. A process restart creates a new adapter over
the same runtime database and a producer retries from its local NDJSON record.
The service never writes local shards and central availability is not a
precondition for local append or rebuild.

## Compatibility and roles

The current source central schema is version 3 and serves `audit/v1`; this is
not an observation of a deployed schema. Migration 3 adds the decision record
class without rewriting existing observations. Runtime
compatibility requires:

- an installed schema within the package's explicit supported range;
- the connection's `current_user` to match the recorded runtime role; and
- the runtime principal record written by the migration entrypoint.

Compatibility checks are read-only. An absent, older, newer, or role-mismatched
schema fails closed and is never migrated during service startup. A principal
without schema usage receives an explicit `schema_access_denied` state without
attempting a table read.

The deployment migration role owns and applies DDL. The runtime role receives
only schema usage, bounded table DML, sequence usage, and compatibility reads.
It receives no schema `CREATE`, table `DELETE`, migration-ledger write, or
authority-table privileges. Conversely, the migration role fails the runtime
compatibility gate even though it owns schema objects, so it cannot be used to
serve normal requests through the conforming adapter. When deployment rotates
the configured runtime role, the migration transaction revokes all schema,
table, and sequence privileges from the previous principal before granting the
new one.

## Established and deferred evidence

Disposable-PostgreSQL tests establish within their stated bounds:

- empty-to-v1-to-v2 upgrade with receipt backfill;
- idempotent and advisory-lock-serialized migration jobs;
- checksum drift and newer-schema refusal;
- duplicate, lost-response retry, conflict, gap, and bounded-read behaviour;
- concurrent identical submission returning one receipt;
- separate schemas retaining isolated histories;
- a client killed before or after commit converging on one observation;
- logical dump and restore preserving observations, digests and receipts; and
- runtime DDL denial, runtime-role rotation, and migration-role service refusal.

The owner adapter's catalog metadata and handler-to-application-core mapping
are covered locally. Deployment topology, identity issuance, composed-service
HTTP fault injection, backup/restore, and cross-machine functional tests
remain owned by Vuoro composition and appservice rollout work.

## Historical import remains a separate gate

The optional snapshot-attribution CLI consumer is described in
[attribution-list-snapshots.md](attribution-list-snapshots.md). Neither it nor
central envelope admission establishes the full S4 import. Original committed
shards remain authoritative historical bytes until verified import. The
[Agentops S4 preparation contract](https://github.com/bayleafwalker/agentops/blob/main/docs/plans/2026-10-03-s4-evidence-home-preparation.md)
requires original digest-domain and provenance preservation, a complete frozen
manifest, isolated rehearsal, coverage/digest reconciliation, causal absorb
gates and explicit cutover. Passing synthetic ingestion tests cannot substitute
for that real-inventory gate. No hook, retention or authority cutover follows
from this documentation reconciliation.
