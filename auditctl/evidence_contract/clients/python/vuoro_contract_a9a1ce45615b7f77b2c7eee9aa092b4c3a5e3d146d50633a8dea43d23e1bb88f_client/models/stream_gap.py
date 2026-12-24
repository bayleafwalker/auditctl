from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="StreamGap")


@_attrs_define
class StreamGap:
    """
    Attributes:
        origin_stream_id (str):
        after (int):
        before (int): Position in one producer stream, or in the central ledger.
    """

    origin_stream_id: str
    after: int
    before: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        origin_stream_id = self.origin_stream_id

        after = self.after

        before = self.before

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "origin_stream_id": origin_stream_id,
                "after": after,
                "before": before,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        origin_stream_id = d.pop("origin_stream_id")

        after = d.pop("after")

        before = d.pop("before")

        stream_gap = cls(
            origin_stream_id=origin_stream_id,
            after=after,
            before=before,
        )

        stream_gap.additional_properties = d
        return stream_gap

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
