from enum import StrEnum


class Knowledge(StrEnum):
    RECEIVED = "received"
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return str(self.value)
