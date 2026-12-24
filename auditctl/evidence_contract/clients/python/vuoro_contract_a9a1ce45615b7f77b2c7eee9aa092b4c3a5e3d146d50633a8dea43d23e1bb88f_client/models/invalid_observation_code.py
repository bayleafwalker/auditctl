from enum import StrEnum


class InvalidObservationCode(StrEnum):
    AUDIT_OBSERVATION_INVALID = "audit-observation-invalid"

    def __str__(self) -> str:
        return str(self.value)
