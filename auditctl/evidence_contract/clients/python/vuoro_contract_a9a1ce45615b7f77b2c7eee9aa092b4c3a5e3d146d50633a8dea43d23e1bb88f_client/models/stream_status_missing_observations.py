from enum import StrEnum


class StreamStatusMissingObservations(StrEnum):
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return str(self.value)
