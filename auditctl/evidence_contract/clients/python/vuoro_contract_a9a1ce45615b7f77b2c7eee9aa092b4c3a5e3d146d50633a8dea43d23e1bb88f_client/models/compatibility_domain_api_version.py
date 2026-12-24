from enum import StrEnum


class CompatibilityDomainApiVersion(StrEnum):
    AUDITV1 = "audit/v1"

    def __str__(self) -> str:
        return str(self.value)
