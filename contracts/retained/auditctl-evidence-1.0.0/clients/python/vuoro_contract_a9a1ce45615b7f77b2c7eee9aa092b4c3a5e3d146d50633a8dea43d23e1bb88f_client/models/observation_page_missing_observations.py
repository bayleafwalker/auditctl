from enum import StrEnum


class ObservationPageMissingObservations(StrEnum):
    UNKNOWN = "unknown"

    def __str__(self) -> str:
        return str(self.value)
