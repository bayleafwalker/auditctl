from enum import StrEnum


class UnavailableCode(StrEnum):
    AUDIT_DATABASE_UNAVAILABLE = "audit-database-unavailable"
    AUDIT_SCHEMA_INCOMPATIBLE = "audit-schema-incompatible"

    def __str__(self) -> str:
        return str(self.value)
