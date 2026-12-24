from enum import StrEnum


class EvidenceExportMissingObservations(StrEnum):
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return str(self.value)
