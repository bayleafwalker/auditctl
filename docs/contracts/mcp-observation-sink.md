---
doc_id: auditctl-mcp-observation-sink
status: proposed
governing_decision: bayleafwalker/vuoro-cloud#10 Decision 3
---

# MCP observation sink

This page is the owner-side MCP tool contract for the five served audit
operations already defined in
[central-observation-ingest.md](central-observation-ingest.md). It does not
grant a hosted bot, open `/mcp`, or add a `vuoro-cloud` `MCP_TOOL_SCOPES` row.
A generated tool list is definition-only: it is not a handler, route, grant,
or authorization decision.

## Why the sidecar was empty

`auditctl/evidence_contract/mcp-tools.json` is generated from
`contracts/evidence/`. Until this change every operation was `internal` and
`contract.json` had no `mcpTools` mapping, so the qualified generator emitted
`"tools": []`. No auditctl test asserted that empty list as a remaining gate.
The retained 1.0.0 bundle still records that historical empty sidecar.

Version 1.1.0 marks the five operations `public` and maps each one to exactly
one MCP tool. Request and result schemas are unchanged. Compatibility with
the retained 1.0.0 release is an addition: those operations are now public.

## Generated tools

MCP names follow the toolset grammar `^[a-z][a-z0-9_]{0,63}$`. Catalog names
stay domain-qualified. The binding path is the catalog operation.

| MCP tool | Catalog operation | Intent | Adapter handler | Authority |
| --- | --- | --- | --- | --- |
| `audit_observation_submit` | `audit.observation.submit` | proposal | `submit_observation` | `audit.observation.submit` |
| `audit_receipt_lookup` | `audit.receipt.lookup` | read | `lookup_receipt` | `audit.observation.read` |
| `audit_observation_list` | `audit.observation.list` | read | `read_observations` | `audit.observation.read` |
| `audit_stream_status` | `audit.stream.status` | read | `stream_status` | `audit.observation.read` |
| `audit_schema_compatibility` | `audit.schema.compatibility` | read | `schema_compatibility` | `audit.observation.read` |

`VuoroAuditAdapter` already registers those catalog operations. Local CLI
import still does not load Vuoro or PostgreSQL. Composition, identity, and
MCP transport remain with Vuoro and vuoro-cloud.

Submit stays a proposal. Ingestion records an observation or a decision. It
does not settle work, accept a judgement, or apply an effect. Reads keep the
existing unknown-not-zero rule: a missing receipt, an unseen stream, and an
empty page are unknown.

## Proposed vuoro-cloud scope rows

Current Cloud `MCP_TOOL_SCOPES` has no Auditctl row, so a tool without a row
is already `403 insufficient_scope`. These rows are a proposal for a later
Cloud change. They are not live.

| MCP tool | Proposed `MCP_TOOL_SCOPES` | Kind |
| --- | --- | --- |
| `audit_observation_submit` | `vuoro:audit.observation.submit` | write |
| `audit_receipt_lookup` | `vuoro:audit.read` | read |
| `audit_observation_list` | `vuoro:audit.read` | read |
| `audit_stream_status` | `vuoro:audit.read` | read |
| `audit_schema_compatibility` | `vuoro:audit.read` | read |

Read and write stay separate. An `audit-observer` profile such as Flake may
hold the read scope. Submit is a distinct grant. Neither profile receives
`vuoro:work.claim`, sprint, lifecycle, admin, or effect-apply authority.

Cloud owner and admin roles currently hold `audit:read`. The served adapter
requires `audit.observation.read` and `audit.observation.submit`. Mapping
those vocabularies is a Cloud composition decision, not an auditctl grant.

## Hosted reviewer mapping

A hosted reviewer such as Flake maps one recurring finding to one
`observation` record. The closed record class stays `observation` unless a
later owner decision admits a hosted `decision`. Advisory text is not
Sprintctl acceptance.

Dated evidence uses fields the envelope already has:

- `ts` and `occurred_at` are the observation instant, UTC, ending in `Z`.
- `refs` hold dated pointers that already pass local admission:
  `sha:<commit>`, `pr:<id>`, `wi:<id>`, `ad:<event-id>`. A URL or a bare
  calendar date is refused.
- `metadata.finding_id` is stable across recurrences of the same finding.
- `metadata.observed_on` is the calendar date of that observation.
- `metadata.evidence_dated_at` is the instant the cited evidence was read.

Each bot keeps one `origin_stream_id`. A new finding, or a new dated
observation of a recurring finding, takes the next `origin_seq` and a new
`event_id`. Retry of the same record reuses that origin tuple, the same
canonical hash, and the same transport idempotency key. The suggested key is
`{origin_stream_id}:{origin_seq}:{event_id}`. The opaque key is not a second
event identity. After a gap, `audit_stream_status` reports
`next_expected_seq`; the producer does not invent a missing sequence.

The actor is the bot principal, for example `bot:kotona/flake`, not the
approving human. `source` names the reviewer. The worked example is
[`tests/fixtures/flake-observation.json`](../../tests/fixtures/flake-observation.json).

## Remaining gates

Landing this contract does not make the tools callable on public MCP.

1. vuoro-cloud Decision 3 must accept Auditctl MCP tools, or keep Flake on
   work-read plus optional evidence.
2. Cloud must add the scope rows above and map them onto adapter authorities.
3. Vuoro composition must publish the generated tools and bind each call to
   the existing catalog handler, with the submit idempotency key.
4. Hosted-bot `/mcp` admission remains a separate Cloud decision. Current
   `/mcp` still refuses every `vuo_*` bearer.

Until those gates close, `"tools"` in this repository is the owner
definition. It is not a live catalog.

## Open decisions for Juha

1. Keep all five operations public, or project only the four reads until
   submit is separately granted.
2. Confirm the snake_case MCP names, or choose another stable grammar.
3. Confirm the proposed Cloud scopes and the `audit:read` versus
   `audit.observation.read` mapping.
4. Whether `audit-observer` receives submit on the first lab, or read-only
   first.
5. Whether a hosted reviewer may ever submit `record_class: decision`.
6. Whether each bot principal owns one origin stream for the workspace, or
   one stream per repository.
