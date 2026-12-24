from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.knowledge import Knowledge
from ..models.stream_status_missing_observations import StreamStatusMissingObservations

T = TypeVar("T", bound="StreamStatus")


@_attrs_define
class StreamStatus:
    """
    Attributes:
        origin_stream_id (str):
        highest_contiguous_seq (int):
        next_expected_seq (int): Position in one producer stream, or in the central ledger.
        state (Knowledge): `unknown`: this ledger has not received it. It does not say that nothing happened.
        missing_observations (StreamStatusMissingObservations): Whether the producer recorded more than was received.
    """

    origin_stream_id: str
    highest_contiguous_seq: int
    next_expected_seq: int
    state: Knowledge
    missing_observations: StreamStatusMissingObservations
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        origin_stream_id = self.origin_stream_id

        highest_contiguous_seq = self.highest_contiguous_seq

        next_expected_seq = self.next_expected_seq

        state = self.state.value

        missing_observations = self.missing_observations.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "origin_stream_id": origin_stream_id,
                "highest_contiguous_seq": highest_contiguous_seq,
                "next_expected_seq": next_expected_seq,
                "state": state,
                "missing_observations": missing_observations,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        origin_stream_id = d.pop("origin_stream_id")

        highest_contiguous_seq = d.pop("highest_contiguous_seq")

        next_expected_seq = d.pop("next_expected_seq")

        state = Knowledge(d.pop("state"))

        missing_observations = StreamStatusMissingObservations(
            d.pop("missing_observations")
        )

        stream_status = cls(
            origin_stream_id=origin_stream_id,
            highest_contiguous_seq=highest_contiguous_seq,
            next_expected_seq=next_expected_seq,
            state=state,
            missing_observations=missing_observations,
        )

        stream_status.additional_properties = d
        return stream_status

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
