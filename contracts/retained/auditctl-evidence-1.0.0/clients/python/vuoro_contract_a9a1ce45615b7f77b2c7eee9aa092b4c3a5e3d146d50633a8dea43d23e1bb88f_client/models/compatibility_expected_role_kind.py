from enum import StrEnum


class CompatibilityExpectedRoleKind(StrEnum):
    RUNTIME = "runtime"

    def __str__(self) -> str:
        return str(self.value)
