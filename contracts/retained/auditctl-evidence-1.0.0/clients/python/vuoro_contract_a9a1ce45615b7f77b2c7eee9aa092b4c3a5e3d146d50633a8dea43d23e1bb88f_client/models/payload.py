from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.json_object import JsonObject


T = TypeVar("T", bound="Payload")


@_attrs_define
class Payload:
    """
    Attributes:
        summary (str):
        detail (None | str):
        refs (list[str]):
        source (str):
        metadata (JsonObject):
    """

    summary: str
    detail: None | str
    refs: list[str]
    source: str
    metadata: JsonObject
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        summary = self.summary

        detail: None | str
        detail = self.detail

        refs = self.refs

        source = self.source

        metadata = self.metadata.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "summary": summary,
                "detail": detail,
                "refs": refs,
                "source": source,
                "metadata": metadata,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.json_object import JsonObject

        d = dict(src_dict)
        summary = d.pop("summary")

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        refs = cast(list[str], d.pop("refs"))

        source = d.pop("source")

        metadata = JsonObject.from_dict(d.pop("metadata"))

        payload = cls(
            summary=summary,
            detail=detail,
            refs=refs,
            source=source,
            metadata=metadata,
        )

        payload.additional_properties = d
        return payload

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
