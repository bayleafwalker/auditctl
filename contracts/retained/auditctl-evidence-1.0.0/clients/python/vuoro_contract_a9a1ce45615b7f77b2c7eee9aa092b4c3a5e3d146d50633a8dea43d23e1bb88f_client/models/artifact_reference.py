from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.vuoro_contracts_identity_artifact_ref import (
        VuoroContractsIdentityArtifactRef,
    )


T = TypeVar("T", bound="ArtifactReference")


@_attrs_define
class ArtifactReference:
    """Names an artifact by content address and size. It never carries the content.

    Attributes:
        artifact (VuoroContractsIdentityArtifactRef):
        byte_count (int):
        media_type (str):
        expires_at (str): RFC 3339 instant in UTC. An offset other than Z is refused, not converted.
    """

    artifact: VuoroContractsIdentityArtifactRef
    byte_count: int
    media_type: str
    expires_at: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        artifact = self.artifact.to_dict()

        byte_count = self.byte_count

        media_type = self.media_type

        expires_at = self.expires_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "artifact": artifact,
                "byte_count": byte_count,
                "media_type": media_type,
                "expires_at": expires_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.vuoro_contracts_identity_artifact_ref import (
            VuoroContractsIdentityArtifactRef,
        )

        d = dict(src_dict)
        artifact = VuoroContractsIdentityArtifactRef.from_dict(d.pop("artifact"))

        byte_count = d.pop("byte_count")

        media_type = d.pop("media_type")

        expires_at = d.pop("expires_at")

        artifact_reference = cls(
            artifact=artifact,
            byte_count=byte_count,
            media_type=media_type,
            expires_at=expires_at,
        )

        artifact_reference.additional_properties = d
        return artifact_reference

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
