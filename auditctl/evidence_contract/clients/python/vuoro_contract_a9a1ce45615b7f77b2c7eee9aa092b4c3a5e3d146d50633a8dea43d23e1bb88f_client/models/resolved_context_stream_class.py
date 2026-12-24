from enum import StrEnum


class ResolvedContextStreamClass(StrEnum):
    FIXTURE = "fixture"
    LIVE = "live"

    def __str__(self) -> str:
        return str(self.value)
