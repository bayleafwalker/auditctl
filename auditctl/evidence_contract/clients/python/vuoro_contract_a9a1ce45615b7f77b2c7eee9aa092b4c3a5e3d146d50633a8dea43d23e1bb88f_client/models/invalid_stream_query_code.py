from enum import StrEnum


class InvalidStreamQueryCode(StrEnum):
    AUDIT_STREAM_STATUS_INVALID = "audit-stream-status-invalid"

    def __str__(self) -> str:
        return str(self.value)
