from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="VuoroContractsIdentityScope")


@_attrs_define
class VuoroContractsIdentityScope:
    """workspace_id is null only where the deployment has no workspaces. Names route; they are not identity.

    Attributes:
        workspace_id (str): Issued by Vuoro Cloud; checked by the service's gateway identity.
        authority_repo_uuid (str): Permanent repository identity issued by the deployment operator.
    """

    workspace_id: str
    authority_repo_uuid: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        workspace_id = self.workspace_id

        authority_repo_uuid = self.authority_repo_uuid

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "workspace_id": workspace_id,
                "authority_repo_uuid": authority_repo_uuid,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        workspace_id = d.pop("workspace_id")

        authority_repo_uuid = d.pop("authority_repo_uuid")

        vuoro_contracts_identity_scope = cls(
            workspace_id=workspace_id,
            authority_repo_uuid=authority_repo_uuid,
        )

        vuoro_contracts_identity_scope.additional_properties = d
        return vuoro_contracts_identity_scope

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
