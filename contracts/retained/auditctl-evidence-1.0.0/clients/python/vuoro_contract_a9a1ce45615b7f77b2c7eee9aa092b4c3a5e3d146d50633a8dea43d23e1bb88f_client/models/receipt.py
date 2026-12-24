from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="Receipt")


@_attrs_define
class Receipt:
    """
    Attributes:
        receipt_id (str):
        ingest_offset (int): Position in one producer stream, or in the central ledger.
        origin_stream_id (str):
        origin_seq (int): Position in one producer stream, or in the central ledger.
        event_id (str): Releases up to 0.2.0 also admitted one trailing newline.
        record_sha256 (str): Lowercase hexadecimal SHA-256 without a prefix.
        first_received_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
        last_seen_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
        duplicate_count (int):
        duplicate (bool):
    """

    receipt_id: str
    ingest_offset: int
    origin_stream_id: str
    origin_seq: int
    event_id: str
    record_sha256: str
    first_received_at: str
    last_seen_at: str
    duplicate_count: int
    duplicate: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        receipt_id = self.receipt_id

        ingest_offset = self.ingest_offset

        origin_stream_id = self.origin_stream_id

        origin_seq = self.origin_seq

        event_id = self.event_id

        record_sha256 = self.record_sha256

        first_received_at = self.first_received_at

        last_seen_at = self.last_seen_at

        duplicate_count = self.duplicate_count

        duplicate = self.duplicate

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "receipt_id": receipt_id,
                "ingest_offset": ingest_offset,
                "origin_stream_id": origin_stream_id,
                "origin_seq": origin_seq,
                "event_id": event_id,
                "record_sha256": record_sha256,
                "first_received_at": first_received_at,
                "last_seen_at": last_seen_at,
                "duplicate_count": duplicate_count,
                "duplicate": duplicate,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        receipt_id = d.pop("receipt_id")

        ingest_offset = d.pop("ingest_offset")

        origin_stream_id = d.pop("origin_stream_id")

        origin_seq = d.pop("origin_seq")

        event_id = d.pop("event_id")

        record_sha256 = d.pop("record_sha256")

        first_received_at = d.pop("first_received_at")

        last_seen_at = d.pop("last_seen_at")

        duplicate_count = d.pop("duplicate_count")

        duplicate = d.pop("duplicate")

        receipt = cls(
            receipt_id=receipt_id,
            ingest_offset=ingest_offset,
            origin_stream_id=origin_stream_id,
            origin_seq=origin_seq,
            event_id=event_id,
            record_sha256=record_sha256,
            first_received_at=first_received_at,
            last_seen_at=last_seen_at,
            duplicate_count=duplicate_count,
            duplicate=duplicate,
        )

        receipt.additional_properties = d
        return receipt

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
