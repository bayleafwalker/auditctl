# S4 source snapshot preflight

`auditctl source-preflight` is a read-only source qualification command for a
later S4 import review. It verifies only explicitly named files, uses
Auditctl's own event and central-observation validators, and emits a bounded
JSON report. It does not search for shards, use the configured SQLite database,
write records, contact a central store, import data, or authorize a cutover.

The caller supplies a manifest file and its separately recorded SHA-256:

```sh
auditctl source-preflight \
  --manifest /private/review/frozen-sources.json \
  --manifest-sha256 <sha256-of-exact-manifest-bytes>
```

The exact manifest object is:

```json
{
  "schema_version": "auditctl-source-snapshot-manifest/v1",
  "sources": [
    {
      "source_id": "repo-a-2026-10-01",
      "source_repo_id": "repo-a",
      "scope": "committed-shard",
      "path": "events-2026-10-01.ndjson",
      "byte_count": 12345,
      "line_count": 27,
      "sha256": "<lowercase SHA-256 of exact file bytes>",
      "record_digest_domain": "unknown"
    }
  ]
}
```

Relative paths resolve only against the manifest directory. Every path must be
an explicit regular file. The tool checks the externally supplied manifest
digest, each whole-file byte count and digest, final newline, and exact line
count before parsing. Reports include source ids, scope, counts and digests,
not local paths or event payloads. Files and manifests are bounded to 512 MiB
and 4 MiB respectively. A manifest may declare at most 100,000 source lines
across all files, including exact duplicate copies. Over-bound manifests are
refused before any source is opened; actual line counts must still match the
frozen descriptors. Line framing is scanned without building a full line list,
so the per-record report cannot grow independently of the declared record bound.
A larger inventory needs a separately reviewed qualification strategy; splitting
a producer stream across independent runs does not establish its full sequence
coverage.
Both manifest and source are opened with no-follow and nonblocking flags and
checked as regular files before reading, so a symlink or FIFO is refused.
The `scope` value is a manifest assertion; this command does not verify Git
blob/commit provenance or whether a tail is protected. Use the Agentops overlay
verifier for those checks before treating the inventory as reviewed.
`record_digest_domain` is optional and defaults to `unknown`; the only supported
declared domain is `auditctl-central-v1`. The field is frozen by the manifest
digest and applies to source `record_sha256` values in that file.

Each line is parsed as strict UTF-8 JSON with duplicate object keys and
non-finite numbers refused. `validate_event_object` checks the original
Auditctl event. A present envelope must be complete and valid; a legacy event
without the envelope remains legacy. The report records every line's source
id, line number, byte offset and raw-line SHA-256. It distinguishes an absent
source `payload_sha256` or `record_sha256` from a derived digest. For complete
envelopes, `prepare_observation` validates the payload digest and supplies a
separately named `auditctl-central-v1` record digest. A supplied source
`record_sha256` is compared only when the manifest explicitly declares that
domain and the event has a verifiable envelope. Otherwise the original
lowercase hash is preserved with `unknown-domain` or `unverifiable-domain`
status. A mismatch in the explicitly declared `auditctl-central-v1` domain
fails preflight. Missing, unknown, and unverifiable original digest counts make
`record_digest_qualification` partial. The import fingerprint has its own
explicit domain and never replaces an authored digest.

Repeated stable event ids are counted as exact duplicate copies only when the
raw line bytes and source repository identity match. Different bytes or repo
identity conflict. Reused producer `(origin_stream_id, origin_seq)` tuples,
producer sequences that do not form a contiguous range beginning at 1, and
reused explicit `idempotency_key` values bound to different records fail the
preflight. The collision check applies only to an
explicit source-level `idempotency_key`; Auditctl's producer idempotency key is
request context and is not embedded in ordinary shard events. The report sets
`qualification=source-only-qualified`, `s4_authority_established=false`, and
`cutover_authorized=false`; passing it is not full S4 qualification. Agentops
overlay validation remains the owner of Git blob and protected-tail provenance
verification, while Sprintctl remains the owner of destination admission,
authority storage, import receipts and cutover protocol.

## Incompatible historical source diagnosis

When strict preflight refuses an older source, run a separate read-only
command against the same immutable manifest:

```sh
auditctl source-diagnostics \
  --manifest /private/review/frozen-sources.json \
  --manifest-sha256 <sha256-of-exact-manifest-bytes>
```

This reports every framed line's raw byte fingerprint and, when parseable,
observed stable event identity and producer position. It counts current
validator refusals, including historical empty runtime-session strings, and
reports observed duplicate/conflicting identities, producer tuples,
idempotency keys and missing producer ranges. It does not normalize those
strings to null, reconstruct central records, or omit invalid rows. Invalid
JSON/non-object rows remain bound by original raw-line hash. The strict
manifest and file bounds, byte digests and line framing still apply; changed
or unavailable bytes fail without producing a partial report.

The result is always `qualification=diagnostic-only`. `current-valid` means
only that the current event/central validator accepted the parsed event; it
is not source digest-domain qualification or destination admission. Observed
producer positions are not accepted sequence coverage. The strict preflight
remains unchanged. Reconcile incompatible rows using explicitly reviewed
historical representations rather than weakening ordinary ingestion.

## Index-only historical positions

A missing authored shard line can have a surviving row in the current or
retained historical SQLite index. Freeze that database through the SQLite
backup API to a new private standalone DELETE-journal snapshot, retaining
its SHA-256 separately. Select only the explicitly investigated positions:

```sh
auditctl index-source-preflight --snapshot /private/review/index.sqlite \
  --sha256 <sha256-of-exact-snapshot-bytes> \
  --position 40b89732-b2c7-4f60-98c2-199a960c2a20:7
```

Repeat `--position` for each unique UUID/sequence. The source reader accepts
known historical index shapes (versions 2 and 4), validates the frozen file,
schema, row identities and requested selection, and binds all stored fields
with type-tagged `auditctl-index-row/v1` SHA-256 digests. It does not open the
configured ledger, mutate source, infer missing fields, or substitute a
reconstructed NDJSON line. `raw_line_available=false` and
`raw_line_sha256=null` remain explicit even for a row accepted by the current
validator. Missing requested rows and historical validator refusals remain
visible. This is separate index-only evidence, never an authored-shard
qualification or cutover authority.

### Opt-in private exact index-row material

The default `index-source-preflight` report remains unchanged and does not
contain complete stored values. A later reviewed historical mapping may need
those exact values. In a **private, owner-controlled directory outside shared
artifacts and Git**, retain the exact preflight report bytes and independently
record their SHA-256. For example, with a previously frozen index snapshot and
one explicitly reviewed selection:

```sh
# Create the private directory separately, mode 0700, outside Git or a share.
auditctl index-source-material \
  --snapshot /private/review/index.sqlite \
  --sha256 <sha256-of-exact-snapshot-bytes> \
  --position <reviewed-uuid>:<reviewed-sequence> \
  --report /private/review/index-preflight.json \
  --report-sha256 <sha256-of-exact-reviewed-report-bytes> \
  --output /private/review/index-material.json
```

Repeat the same explicit positions supplied to preflight. The carrier reads
the exact named report and frozen snapshot, independently verifies the report
SHA-256, re-runs the existing schema, snapshot, position and identity checks
in the same in-memory SQLite snapshot, and requires the complete regenerated
summary to equal the reviewed one. It refuses missing positions, changed
selection, source/report drift and unsupported source shapes rather than emit
partial material. A matching report digest does not authenticate its author's
review; that is the later operator/import authority's responsibility.

The closed `auditctl-index-source-material/v1` artifact binds exact snapshot
and report digests, source schema version, original row position and the
source preflight row, plus all stored columns and type-tagged values. Its
`row_material` object has exactly the existing `auditctl-index-row/v1`
digest basis: sorted column names paired with `null`, `text`, base64
`blob`, decimal-string `integer`, or hexadecimal-string `real` cells.
Original stored text, including JSON whitespace and the historical empty
session string, is not normalized. The carrier verifies every complete typed
row against the existing independently held report's row SHA-256 and checks
the exact source schema/identity. The internal material verifier can repeat
that comparison against the separately held report bytes and digest.
The material digest is a distinct SHA-256 of the exact canonical artifact;
keep it separately if later re-verifying the artifact. File bounds are 64
MiB each for report and material, in addition to the existing source and
selection bounds. Exceeding a bound refuses without publishing material.

**This artifact contains potentially private stored data.** The command
requires a newly named output in an existing user-owned mode-0700 directory
and produces a mode-0600 file. The file is fully written and fsynced before
a create-only same-directory link; existing files and symlinks are never
replaced. On success stdout contains only the material SHA-256 receipt,
not typed rows, identifiers, private paths or counts. Ordinary errors have no
row content. A process killed before publication can leave a mode-0600
temporary file in that private directory; inspect it locally, retain or
dispose of it only under the approved private evidence policy. A failure
after the final link but before directory fsync reports durability unknown;
verify a possible existing complete artifact and do not overwrite it.
Never publish, commit, or put carrier contents into chat or shared artifacts.

This carrier **does not create or recover authored NDJSON**. It retains
`raw_line_available=false`, `raw_line_sha256=null` and explicit negative
authority/cutover/stream-completeness flags. No originally absent authored
digest, class, payload, run, grant or producer record is inferred from
stored values. Source validation status is the original summary's
classification, including current-rejected rows; it is not destination
admission. The separate operator decision on historical loss and complete
destination manifest reconciliation remains required.
