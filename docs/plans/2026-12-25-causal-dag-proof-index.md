# Auditctl Evolution Spec: Offline-Verifiable Causal DAG Proof Index & Witness Receipt Verifier

Target Repo: `bayleafwalker/auditctl`  
Recommended Target Path: `docs/plans/2026-12-25-causal-dag-proof-index.md`  
Status: **Draft PR Spec** · Builds on: `docs/contracts/canonical-digests.md`, `docs/contracts/evidence-contract.md`, `docs/contracts/evidence-set-and-decision.md`, `docs/contracts/publisher-subprocess.md`, `verification/vectors/auditctl-central-v1.json`

---

## 1. Purpose: From Ex-Post Event Log to Cryptographic Proof Verifier

Today, `auditctl` records human, agent, git, `sprintctl`, and `actionq` events into a repo-local SQLite index and durable daily NDJSON shards (`_artifacts/<repo_id>/audit/events-YYYY-MM-DD.ndjson`), with canonical digests frozen in `docs/contracts/canonical-digests.md`. That proves *what was logged*, but cannot by itself prove *that an executed effect was causally authorized by a human intent without untrusted control-plane tampering*.

This evolution keeps `auditctl` strictly **read/index/verify-only** (never a runtime authz gate or secret holder) and upgrades it into an **Offline-Verifiable Causal DAG Proof Index & Witness Receipt Verifier**:
- Every `CausalNode`, `DeclassificationWitness`, and `effect_receipt` emitted by `sovite`, `vuoro`, and HostProto adapters appends additively into the existing daily NDJSON shards and SQLite index.
- A new offline command, `auditctl verify-proof <effect_cid>`, cryptographically walks the Merkle DAG back to a human-signed `intent_root` using only local NDJSON shards and pinned public keys—requiring **zero network access and zero central authz service**.

---

## 2. Additive Storage & Digest Design (Zero Breaking Changes)

### 2.1 Existing Digest Compatibility
- Preserves all three existing digests in `docs/contracts/canonical-digests.md` (raw line SHA-256, `payload_sha256`, `auditctl-central-v1` record SHA-256).
- Existing shards without causal fields remain 100% readable and rebuildable via `auditctl rebuild --from-ndjson`.
- `CausalNode.cid` uses the exact same compact UTF-8, Unicode code-point sorted JSON canonicalization already verified in `verification/vectors/auditctl-central-v1.json` (Python, Go, and TypeScript readers).

### 2.2 Additive NDJSON Envelope Fields
New causal records written through the CLI-only publisher boundary (`docs/contracts/publisher-subprocess.md`) use `type` values `causal.node`, `causal.declassification`, and `causal.effect_receipt` and carry:
- `causal_cid`: Content-addressed `sha256:...` digest of the `CausalNode`.
- `parent_cids`: Array of parent `causal_cid` strings.
- `principal`: Immutable Vuoro `issuer:subject:epoch`.
- `exact_payload_sha256`: Present on `effect_proposal` and `effect_receipt` events.
- `taint_summary`: Compact array of `TaintLabel` objects.
- `quorum_summary`: Witness roles, principals, `min_epoch`, and signature digests from `ThresholdWitnessQuorum`.

### 2.3 Derived SQLite Index Tables (Rebuildable from NDJSON)
Add two derived tables to `.auditctl/auditctl.db` (rebuilt deterministically by `auditctl rebuild`):
- `causal_nodes(cid PRIMARY KEY, kind, principal, payload_sha256, created_at, producer_key_id, raw_event_id, has_untrusted_taint)`
- `causal_edges(child_cid, parent_cid, PRIMARY KEY (child_cid, parent_cid))`
- `witness_receipts(ticket_id PRIMARY KEY, effect_cid, proposal_cid, exact_payload_sha256, min_epoch, policy_tier, quorum_valid_cached)`

---

## 3. Offline Cryptographic Verification CLI

### `auditctl verify-proof <effect_cid> [--keyring <path>] [--format json|text]`
Executes a deterministic 6-step offline audit over the local DAG:
1. **Hash Integrity**: Recompute every reachable node's `cid` from canonical JSON and verify exact match against stored `causal_cid` and `payload_sha256`.
2. **Root Anchor**: Verify every ancestor branch terminates in a valid `intent_root` signed by a trusted human operator key in `--keyring`.
3. **Signature Chain**: Verify `producer_sig` (Ed25519/ES256) on every node along the causal path.
4. **Taint & Declassification Audit**: Trace every `tainted: true` branch from `untrusted_external` / `peer_harness_output` nodes. Confirm zero uncleared tainted values reached `control_plane_params` without a cryptographically valid `DeclassificationWitness` matching `(tainted_source_cid, field_path, clean_value_sha256)`.
5. **Quorum & Separation-of-Duties Audit (VU-K06)**: Verify `ThresholdWitnessQuorum` meets the required `policy_tier`, all witness signatures match `(proposal_cid || exact_payload_sha256 || epoch)`, and `proposer_principal` != any witness principal under any epoch.
6. **Ticket Freshness & Nonce Uniqueness**: Verify `expires_at - issued_at <= 30s` and `ticket_id` appears at most once across all indexed `effect_receipt` records.

### Exit Codes
- `0`: Full cryptographic proof chain valid.
- `2`: Missing ancestor node / incomplete DAG (`PROOF_INCOMPLETE`).
- `3`: Signature, CID hash, or payload digest mismatch (`PROOF_TAMPERED`).
- `4`: Uncleared control-plane taint, invalid quorum, replay, or VU-K06 self-approval violation (`POLICY_INVARIANT_VIOLATED`).

---

## 4. Concrete Repo Touchpoints & Qualification
- `docs/contracts/canonical-digests.md`: Add short cross-reference noting `causal.node/v1` reuses the frozen canonical spelling rules.
- `verification/vectors/causal-dag-v1.json`: Add frozen golden proof-chain vectors (1 valid clean chain, 1 valid declassified chain, 1 tampered 1-bit payload, 1 uncleared control-plane taint, 1 replayed `ticket_id`) checked in CI by Python, Go, and TypeScript readers.
- `auditctl/causal_verify.py` & CLI subcommand `auditctl verify-proof`: Zero external runtime dependencies beyond standard library + Ed25519 verification.
- **Performance Target**: Verify a 100-node cross-harness causal proof chain offline in **<50 ms** on a fresh machine with only NDJSON shards + public keys.
