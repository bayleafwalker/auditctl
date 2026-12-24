from enum import StrEnum


class VuoroContractsIdentityArtifactRefKind(StrEnum):
    ARTIFACT = "artifact"

    def __str__(self) -> str:
        return str(self.value)
