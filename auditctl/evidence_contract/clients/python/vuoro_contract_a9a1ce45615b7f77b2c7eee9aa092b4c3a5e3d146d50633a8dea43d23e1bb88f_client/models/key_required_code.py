from enum import StrEnum


class KeyRequiredCode(StrEnum):
    AUDIT_IDEMPOTENCY_KEY_REQUIRED = "audit-idempotency-key-required"

    def __str__(self) -> str:
        return str(self.value)
