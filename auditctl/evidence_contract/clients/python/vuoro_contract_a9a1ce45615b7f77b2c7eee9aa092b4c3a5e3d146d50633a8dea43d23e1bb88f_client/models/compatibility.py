from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.compatibility_domain_api_version import CompatibilityDomainApiVersion
from ..models.compatibility_expected_role_kind import CompatibilityExpectedRoleKind

T = TypeVar("T", bound="Compatibility")


@_attrs_define
class Compatibility:
    """
    Attributes:
        schema (str):
        domain_api_version (CompatibilityDomainApiVersion):
        installed_schema_version (int | None):
        minimum_schema_version (int): Position in one producer stream, or in the central ledger.
        maximum_schema_version (int): Position in one producer stream, or in the central ledger.
        current_role (str):
        expected_role_kind (CompatibilityExpectedRoleKind):
        configured_role (None | str):
        compatible (bool):
        reasons (list[str]):
    """

    schema: str
    domain_api_version: CompatibilityDomainApiVersion
    installed_schema_version: int | None
    minimum_schema_version: int
    maximum_schema_version: int
    current_role: str
    expected_role_kind: CompatibilityExpectedRoleKind
    configured_role: None | str
    compatible: bool
    reasons: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        schema = self.schema

        domain_api_version = self.domain_api_version.value

        installed_schema_version: int | None
        installed_schema_version = self.installed_schema_version

        minimum_schema_version = self.minimum_schema_version

        maximum_schema_version = self.maximum_schema_version

        current_role = self.current_role

        expected_role_kind = self.expected_role_kind.value

        configured_role: None | str
        configured_role = self.configured_role

        compatible = self.compatible

        reasons = self.reasons

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "schema": schema,
                "domain_api_version": domain_api_version,
                "installed_schema_version": installed_schema_version,
                "minimum_schema_version": minimum_schema_version,
                "maximum_schema_version": maximum_schema_version,
                "current_role": current_role,
                "expected_role_kind": expected_role_kind,
                "configured_role": configured_role,
                "compatible": compatible,
                "reasons": reasons,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        schema = d.pop("schema")

        domain_api_version = CompatibilityDomainApiVersion(d.pop("domain_api_version"))

        def _parse_installed_schema_version(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        installed_schema_version = _parse_installed_schema_version(
            d.pop("installed_schema_version")
        )

        minimum_schema_version = d.pop("minimum_schema_version")

        maximum_schema_version = d.pop("maximum_schema_version")

        current_role = d.pop("current_role")

        expected_role_kind = CompatibilityExpectedRoleKind(d.pop("expected_role_kind"))

        def _parse_configured_role(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        configured_role = _parse_configured_role(d.pop("configured_role"))

        compatible = d.pop("compatible")

        reasons = cast(list[str], d.pop("reasons"))

        compatibility = cls(
            schema=schema,
            domain_api_version=domain_api_version,
            installed_schema_version=installed_schema_version,
            minimum_schema_version=minimum_schema_version,
            maximum_schema_version=maximum_schema_version,
            current_role=current_role,
            expected_role_kind=expected_role_kind,
            configured_role=configured_role,
            compatible=compatible,
            reasons=reasons,
        )

        compatibility.additional_properties = d
        return compatibility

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
