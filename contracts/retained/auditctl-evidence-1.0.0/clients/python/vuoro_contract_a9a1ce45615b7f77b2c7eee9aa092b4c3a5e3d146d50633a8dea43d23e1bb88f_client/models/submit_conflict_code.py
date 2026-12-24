from enum import StrEnum


class SubmitConflictCode(StrEnum):
    AUDIT_OBSERVATION_CONFLICT = "audit-observation-conflict"
    AUDIT_ORIGIN_SEQUENCE_GAP = "audit-origin-sequence-gap"

    def __str__(self) -> str:
        return str(self.value)
