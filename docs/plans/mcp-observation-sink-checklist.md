# MCP observation sink checklist

Use with [`docs/contracts/mcp-observation-sink.md`](../contracts/mcp-observation-sink.md).
This list is an acceptance aid. It is not a record that any composition or lab
item has passed.
Whether and how a hosted edge exposes these operations is decided by that edge.
These tool names become a public contract with the release that ships contract
1.1.0.

## Owner contract (this repository)

- [x] Five catalog operations stay registered on `VuoroAuditAdapter`.
- [x] `contracts/evidence/contract.json` maps each public operation to one
      MCP tool.
- [x] Generated `mcp-tools.json` lists those five tools with read/proposal
      intent and catalog bindings.
- [x] Request and result schemas stay the 1.0.0 wire forms.
- [x] Retained 1.0.0 still records the historical empty sidecar.
- [x] Local CLI, SQLite and NDJSON capture stay independent of MCP.
- [x] A hosted-reviewer observation fixture validates against the submit schema
      and central admission.

## Composition and lab

- [ ] Vuoro composition publishes the generated tools and binds each call to
      the existing catalog handler.
- [ ] Submit without an idempotency key is refused.
- [ ] Exact retry of one hosted-reviewer observation returns the original receipt.
- [ ] A recurring finding uses a new `origin_seq` and keeps `finding_id`.
- [ ] Stream status after a refused gap reports `next_expected_seq`.
