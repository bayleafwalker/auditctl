from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.vuoro_contracts_identity_artifact_ref_kind import (
    VuoroContractsIdentityArtifactRefKind,
)

if TYPE_CHECKING:
    from ..models.vuoro_contracts_identity_scope import VuoroContractsIdentityScope


T = TypeVar("T", bound="VuoroContractsIdentityArtifactRef")


@_attrs_define
class VuoroContractsIdentityArtifactRef:
    """
    Attributes:
        kind (VuoroContractsIdentityArtifactRefKind):
        scope (VuoroContractsIdentityScope): workspace_id is null only where the deployment has no workspaces. Names
            route; they are not identity.
        artifact_id (str): Content address of an immutable artifact.
    """

    kind: VuoroContractsIdentityArtifactRefKind
    scope: VuoroContractsIdentityScope
    artifact_id: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        kind = self.kind.value

        scope = self.scope.to_dict()

        artifact_id = self.artifact_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "kind": kind,
                "scope": scope,
                "artifact_id": artifact_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.vuoro_contracts_identity_scope import (
            VuoroContractsIdentityScope,
        )

        d = dict(src_dict)
        kind = VuoroContractsIdentityArtifactRefKind(d.pop("kind"))

        scope = VuoroContractsIdentityScope.from_dict(d.pop("scope"))

        artifact_id = d.pop("artifact_id")

        vuoro_contracts_identity_artifact_ref = cls(
            kind=kind,
            scope=scope,
            artifact_id=artifact_id,
        )

        vuoro_contracts_identity_artifact_ref.additional_properties = d
        return vuoro_contracts_identity_artifact_ref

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
