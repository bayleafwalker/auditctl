from enum import StrEnum


class EvidenceExportSchemaVersion(StrEnum):
    AUDITCTL_EVIDENCE_EXPORTV1 = "auditctl-evidence-export/v1"

    def __str__(self) -> str:
        return str(self.value)
