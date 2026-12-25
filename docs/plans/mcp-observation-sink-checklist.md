# MCP observation sink checklist

Use with [`docs/contracts/mcp-observation-sink.md`](../contracts/mcp-observation-sink.md).
This list is an acceptance aid. It is not a record that any Cloud or vendor
item has passed.

## Owner contract (this repository)

- [x] Five catalog operations stay registered on `VuoroAuditAdapter`.
- [x] `contracts/evidence/contract.json` maps each public operation to one
      MCP tool.
- [x] Generated `mcp-tools.json` lists those five tools with read/proposal
      intent and catalog bindings.
- [x] Request and result schemas stay the 1.0.0 wire forms.
- [x] Retained 1.0.0 still records the historical empty sidecar.
- [x] Local CLI, SQLite and NDJSON capture stay independent of MCP.
- [x] A Flake-style observation fixture validates against the submit schema
      and central admission.

## vuoro-cloud follow-up

- [ ] Decision 3 accepts Auditctl MCP tools, or records that Flake stays on
      work-read plus optional evidence.
- [ ] `MCP_TOOL_SCOPES` gains the five proposed rows, with submit separate
      from the four reads.
- [ ] `audit-observer` cannot call claim, sprint, lifecycle or admin tools.
- [ ] Submit without the write scope returns `403 insufficient_scope`.
- [ ] A read-only observer token can list and look up, and cannot submit.
- [ ] Cloud maps MCP scopes onto `audit.observation.read` and
      `audit.observation.submit`.

## Composition and lab

- [ ] Vuoro composition publishes the generated tools and binds each call to
      the existing catalog handler.
- [ ] Submit without an idempotency key is refused.
- [ ] Exact retry of one Flake observation returns the original receipt.
- [ ] A recurring finding uses a new `origin_seq` and keeps `finding_id`.
- [ ] Stream status after a refused gap reports `next_expected_seq`.
- [ ] Hosted-bot `/mcp` admission is decided separately. Current `/mcp` still
      refuses every `vuo_*` bearer.
