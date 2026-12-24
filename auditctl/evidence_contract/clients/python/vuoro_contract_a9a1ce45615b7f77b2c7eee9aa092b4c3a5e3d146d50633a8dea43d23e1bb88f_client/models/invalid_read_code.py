from enum import StrEnum


class InvalidReadCode(StrEnum):
    AUDIT_READ_INVALID = "audit-read-invalid"

    def __str__(self) -> str:
        return str(self.value)
