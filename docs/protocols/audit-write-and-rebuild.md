---
doc_id: auditctl.audit-write-and-rebuild
status: draft
supersedes: null
---

# Audit write and rebuild protocol

## Boundary

One audit event has a stable ID and two representations:

- a SQLite row used as the local query index;
- one canonical line in a daily NDJSON shard used as the portable recovery and cockpit artifact.

Neither store alone is a distributed transaction coordinator. The command controls ordering and exposes recovery.

## Add operation

1. Validate and assign the stable audit event ID.
2. Begin an immediate SQLite transaction and reconcile valid NDJSON shards.
   This recovers any record fsynced by a writer that crashed before its SQLite
   commit, including that record's producer cursor.
3. Begin the event transaction, mint or load the durable
   `origin_stream_id`, and allocate the next `origin_seq` in that transaction.
4. Insert the observation envelope into SQLite.
5. Lock the shard, append one canonical line, and `fsync` it.
6. Commit SQLite.
7. Return success only after both writes complete.

New records retain `id` as auditctl's stable event identity and also carry the
shared producer envelope: matching `event_id`, schema version, observation
class, origin stream and sequence, mapped event type and occurrence time,
optional runtime/basis/correlation fields, and a digest of the canonical audit
payload. Legacy records without these additive fields remain valid and
rebuildable.

## Effects and unknown outcomes

| Interruption | Possible durable state | Recovery |
|---|---|---|
| Before NDJSON append | Neither copy after SQLite rollback | Retry with a new event only when caller knows no success occurred |
| During append | SQLite rolls back; shard may require corruption detection | Inspect/repair shard before retry |
| After NDJSON fsync, before SQLite commit | NDJSON may contain the event; SQLite may not | Rebuild/import by stable event ID |
| After SQLite commit, before response | Both copies may exist; caller sees unknown outcome | Search by event ID or semantic ref before retry |

Cross-store atomicity is not claimed. A successful response promises both copies. Crash recovery promises detectable divergence and convergence from valid NDJSON shards.

Reconciliation and event insertion are separate SQLite transactions. This is
intentional: the first transaction repairs NDJSON-ahead state; the second
allocates and writes the new observation. Another conforming writer may run
between them and consume the next sequence, but every committed envelope still
has one monotonically increasing sequence in the shared producer stream.

## Producer identity and sequence

One audit ledger mints one UUID `origin_stream_id`. Its next sequence is stored
in SQLite and updated under `BEGIN IMMEDIATE`. A reported append failure rolls
back both the event row and its allocation, so the unused sequence can be
retried. If the line reached `fsync` before a crash, the next writer reads that
line while holding the SQLite writer lock, imports it, advances the cursor, and
only then allocates. This prevents a restart from assigning the same origin
tuple to a different event.

The gap-free claim is bounded to valid records produced by one audit ledger and
all writers using this add/rebuild path. Corrupt or missing shards stop
reconciliation visibly; auditctl does not skip them or fabricate cursor
progress. Remote ingestion offsets and gap arbitration remain outside
auditctl.

## Concurrent writers

Shard append uses an exclusive advisory file lock, append mode, one encoded line, and `fsync`. The intended safety property is that completed concurrent writes produce complete, separately parseable lines. This depends on all writers using the auditctl append path and a filesystem honoring the locking assumptions.

## Rebuild

Rebuild preflights the complete input batch before opening a writer transaction
or, with `--replace`, replacing the destination rows. Rejection is typed and
fail-closed: unsupported envelope schema or class, malformed envelope, corrupt
or missing shard, origin-stream discontinuity, and an incompatible reuse of an
event ID reject the entire batch. Rejection does not import a prefix, advance a
cursor, write a receipt or quarantine record, coerce a record, alter a source
shard, or replace the destination database.

An exact canonical retry of an existing event ID is the sole duplicate that is
skipped. A same ID with any persisted record difference is not a retry. Legacy
records with no envelope fields remain an explicitly supported rebuild path and
do not participate in producer-stream cursor advancement.

After the input has passed an empty-ledger preflight, `--replace` takes the SQLite
writer lock, copies the committed ledger (its write-ahead log included) to a new
standalone backup, and replaces the rows in one transaction. The ledger file is
never renamed or swapped, so other processes may have it open. A concurrent writer
commits before or after the whole replacement. If it added an event after the
preflight, the command stops with `destination_changed`; if it holds the lock too
long, with `destination_busy`. Neither changes any row. A process killed at any step
leaves all old or all new rows, and running the command again converges. It can also
leave an unused `auditctl.db.partial-*` file, or a backup of a ledger that was not
replaced. A symlinked ledger is followed, and its backup is written beside the real
file. Source shards are never rewritten.

If the ledger file is damaged, `rebuild` can stop with `destination_unreadable` or
`destination_unwritable`, say so, and change nothing. Stop the writers, move the file and any
`-wal` and `-shm` files beside it to another directory, and run `rebuild` again.
Coverage can then no longer be compared with the old index: rows that no shard
carries exist only in the moved files. Keep them.

This works only if the shards hold the whole numbered stream. Shards from early
releases can have records without `origin_seq` whose numbers only the ledger knew. A
new ledger then starts at a gap, and `rebuild` stops with `origin_discontinuity` and
says that the ledger is needed. Put the moved files back or restore a backup; there is
no way to finish from those shards alone.

A ledger with an older schema is not damaged: `rebuild` reads it as it is and migrates
it when it writes. A database of another application is refused with
`destination_not_a_ledger` and left alone. `backup_failed` means the backup could not be
written, for example on a filesystem without hard links; nothing is changed. The two
`destination_` codes without the advice about damage mean that SQLite could not read
or write for another reason, such as a full disk or missing permissions. Remove that
cause and run the command again; moving the file aside does not help.

Events are checked and imported in `origin_seq` order, not in shard order, because
`add --ts` with an earlier day writes a later number to an earlier shard. A gap, a
reused number or a second stream is still refused.

Every record form that an earlier release admitted stays readable. This includes a
line whose `schema_version`, or a number in its `payload` copy, has another JSON type
than it should (`true` or `1.0` for `1`): the index keeps the value in the event's own
fields, which is the one `payload_sha256` covers. `source-preflight` and central
ingest refuse such a line. An unreadable shard line is reported by file and line
number, never by its content.

Preflight reads committed rows from a write-ahead log left by a killed writer, so
they count as index-only events instead of disappearing.

## Safety properties

- Successful `add` returns only after SQLite commit and NDJSON fsync.
- Reported NDJSON append failure does not leave a committed SQLite row.
- Concurrent completed append operations do not interleave JSON lines.
- Only exact canonical duplicate IDs do not create duplicate SQLite rows during rebuild.
- Invalid JSON or invalid event shape fails visibly with a shard and line reference.
- Every rejected rebuild leaves the destination rows/cursor and source shards unchanged.
- New observations have one durable stream identity and unique, gap-free local sequences.
- Restart after an NDJSON-ahead crash reconciles the old sequence before allocation.

## Liveness

- No progress guarantee is made if filesystem locking, disk space, or SQLite availability fails.
- Rebuild is operator-driven.
- A publisher retry is not exactly-once unless it preserves and reconciles the original event ID.

## Evidence

Reusable test intent lives in `verification/contexts/sqlite-ndjson-convergence.json`. Result packets must distinguish example, concurrency, and fault-injection evidence from documented-only claims.
