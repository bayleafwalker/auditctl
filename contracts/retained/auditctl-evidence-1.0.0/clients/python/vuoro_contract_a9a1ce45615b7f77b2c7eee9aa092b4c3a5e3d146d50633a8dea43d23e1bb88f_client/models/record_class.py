from enum import StrEnum


class RecordClass(StrEnum):
    DECISION = "decision"
    OBSERVATION = "observation"

    def __str__(self) -> str:
        return str(self.value)
