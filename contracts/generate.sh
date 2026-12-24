#!/usr/bin/env bash
# Usage: contracts/generate.sh VUORO_CHECKOUT [--write]
# Checks auditctl/evidence_contract against contracts/evidence, or writes it anew.
# VUORO_CHECKOUT must be at the commit below, with its contract toolchain restored as
# its own contracts-production-toolchain workflow does.
set -euo pipefail

toolchain=b4fab4b50cb17e88814631372910d645d5b43871
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
vuoro="$(cd "$1" && pwd)"
if [ "$(git -C "$vuoro" rev-parse HEAD)" != "$toolchain" ]; then
    echo "the contract toolchain must be at vuoro commit $toolchain" >&2
    exit 1
fi

cd "$vuoro"
node="${VUORO_CONTRACT_NODE:-$(nix develop ./tools/contracts/toolchain --command bash -c 'command -v node')}"
VUORO_CONTRACT_NODE="$node" VUORO_CONTRACT_PYTHON="$vuoro/tools/contracts/.venv/bin/python" \
PYTHONPATH="$vuoro/packages/vuoro-contracts/src" \
    .venv/bin/python scripts/contracts/generate.py --source "$root/contracts/evidence" \
    --output "$root/auditctl/evidence_contract" --contract-id auditctl-evidence/v1 "${@:2}"

digest="$(sha256sum "$root/auditctl/evidence_contract/integrity.json" | cut -d' ' -f1)"
if ! grep -q "^INTEGRITY_SHA256 = \"$digest\"$" "$root/auditctl/contract.py"; then
    echo "set INTEGRITY_SHA256 in auditctl/contract.py to $digest" >&2
    exit 1
fi
