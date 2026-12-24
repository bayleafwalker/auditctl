from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="ExportedShard")


@_attrs_define
class ExportedShard:
    """
    Attributes:
        name (str):
        byte_count (int):
        line_count (int):
        sha256 (str): Lowercase hexadecimal SHA-256 without a prefix.
    """

    name: str
    byte_count: int
    line_count: int
    sha256: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        byte_count = self.byte_count

        line_count = self.line_count

        sha256 = self.sha256

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
                "byte_count": byte_count,
                "line_count": line_count,
                "sha256": sha256,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        name = d.pop("name")

        byte_count = d.pop("byte_count")

        line_count = d.pop("line_count")

        sha256 = d.pop("sha256")

        exported_shard = cls(
            name=name,
            byte_count=byte_count,
            line_count=line_count,
            sha256=sha256,
        )

        exported_shard.additional_properties = d
        return exported_shard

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
