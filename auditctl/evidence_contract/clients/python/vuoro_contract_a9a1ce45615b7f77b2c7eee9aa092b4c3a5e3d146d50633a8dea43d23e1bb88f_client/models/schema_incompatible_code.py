from enum import StrEnum


class SchemaIncompatibleCode(StrEnum):
    AUDIT_SCHEMA_INCOMPATIBLE = "audit-schema-incompatible"

    def __str__(self) -> str:
        return str(self.value)
