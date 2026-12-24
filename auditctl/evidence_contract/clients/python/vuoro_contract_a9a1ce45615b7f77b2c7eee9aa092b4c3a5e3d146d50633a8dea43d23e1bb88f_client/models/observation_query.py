from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ObservationQuery")


@_attrs_define
class ObservationQuery:
    """
    Attributes:
        after_offset (int | Unset):
        limit (int | Unset): Absent means 50.
        event_type (str | Unset):
        origin_stream_id (None | str | Unset):
    """

    after_offset: int | Unset = UNSET
    limit: int | Unset = UNSET
    event_type: str | Unset = UNSET
    origin_stream_id: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        after_offset = self.after_offset

        limit = self.limit

        event_type = self.event_type

        origin_stream_id: None | str | Unset
        if isinstance(self.origin_stream_id, Unset):
            origin_stream_id = UNSET
        else:
            origin_stream_id = self.origin_stream_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if after_offset is not UNSET:
            field_dict["after_offset"] = after_offset
        if limit is not UNSET:
            field_dict["limit"] = limit
        if event_type is not UNSET:
            field_dict["event_type"] = event_type
        if origin_stream_id is not UNSET:
            field_dict["origin_stream_id"] = origin_stream_id

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        after_offset = d.pop("after_offset", UNSET)

        limit = d.pop("limit", UNSET)

        event_type = d.pop("event_type", UNSET)

        def _parse_origin_stream_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        origin_stream_id = _parse_origin_stream_id(d.pop("origin_stream_id", UNSET))

        observation_query = cls(
            after_offset=after_offset,
            limit=limit,
            event_type=event_type,
            origin_stream_id=origin_stream_id,
        )

        observation_query.additional_properties = d
        return observation_query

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
