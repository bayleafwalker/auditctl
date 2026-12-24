from enum import StrEnum


class InvalidReceiptQueryCode(StrEnum):
    AUDIT_RECEIPT_LOOKUP_INVALID = "audit-receipt-lookup-invalid"

    def __str__(self) -> str:
        return str(self.value)
