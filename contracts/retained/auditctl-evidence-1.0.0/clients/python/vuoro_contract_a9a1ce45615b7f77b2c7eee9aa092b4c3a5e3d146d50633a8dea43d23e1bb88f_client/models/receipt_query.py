from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ReceiptQuery")


@_attrs_define
class ReceiptQuery:
    """Exactly one of the two; the owner refuses anything else. The generator has no union bodies.

    Attributes:
        receipt_id (str | Unset):
        event_id (str | Unset): Releases up to 0.2.0 also admitted one trailing newline.
    """

    receipt_id: str | Unset = UNSET
    event_id: str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        receipt_id = self.receipt_id

        event_id = self.event_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if receipt_id is not UNSET:
            field_dict["receipt_id"] = receipt_id
        if event_id is not UNSET:
            field_dict["event_id"] = event_id

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        receipt_id = d.pop("receipt_id", UNSET)

        event_id = d.pop("event_id", UNSET)

        receipt_query = cls(
            receipt_id=receipt_id,
            event_id=event_id,
        )

        receipt_query.additional_properties = d
        return receipt_query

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
