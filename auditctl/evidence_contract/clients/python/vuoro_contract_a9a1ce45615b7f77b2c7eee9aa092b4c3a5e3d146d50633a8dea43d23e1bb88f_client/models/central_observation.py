from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.central_observation_schema_version import CentralObservationSchemaVersion
from ..models.record_class import RecordClass

if TYPE_CHECKING:
    from ..models.payload import Payload


T = TypeVar("T", bound="CentralObservation")


@_attrs_define
class CentralObservation:
    """An admitted record. Its times are instants; the authored spelling is in the producer's line.

    Attributes:
        ingest_offset (int): Position in one producer stream, or in the central ledger.
        origin_stream_id (str):
        origin_seq (int): Position in one producer stream, or in the central ledger.
        event_id (str): Releases up to 0.2.0 also admitted one trailing newline.
        schema_version (CentralObservationSchemaVersion):
        record_class (RecordClass): What was observed, or what someone concluded. Neither changes work or grants an
            effect.
        event_type (str):
        actor (str):
        runtime_session_id (str):
        occurred_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
        basis_revision (str):
        correlation_id (str):
        causation_id (str):
        payload (Payload):
        payload_sha256 (str): Lowercase hexadecimal SHA-256 without a prefix.
        record_sha256 (str): Lowercase hexadecimal SHA-256 without a prefix.
        producer_created_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
        ingested_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
        receipt_id (str):
    """

    ingest_offset: int
    origin_stream_id: str
    origin_seq: int
    event_id: str
    schema_version: CentralObservationSchemaVersion
    record_class: RecordClass
    event_type: str
    actor: str
    runtime_session_id: str
    occurred_at: str
    basis_revision: str
    correlation_id: str
    causation_id: str
    payload: Payload
    payload_sha256: str
    record_sha256: str
    producer_created_at: str
    ingested_at: str
    receipt_id: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        ingest_offset = self.ingest_offset

        origin_stream_id = self.origin_stream_id

        origin_seq = self.origin_seq

        event_id = self.event_id

        schema_version = self.schema_version.value

        record_class = self.record_class.value

        event_type = self.event_type

        actor = self.actor

        runtime_session_id = self.runtime_session_id

        occurred_at = self.occurred_at

        basis_revision = self.basis_revision

        correlation_id = self.correlation_id

        causation_id = self.causation_id

        payload = self.payload.to_dict()

        payload_sha256 = self.payload_sha256

        record_sha256 = self.record_sha256

        producer_created_at = self.producer_created_at

        ingested_at = self.ingested_at

        receipt_id = self.receipt_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "ingest_offset": ingest_offset,
                "origin_stream_id": origin_stream_id,
                "origin_seq": origin_seq,
                "event_id": event_id,
                "schema_version": schema_version,
                "record_class": record_class,
                "event_type": event_type,
                "actor": actor,
                "runtime_session_id": runtime_session_id,
                "occurred_at": occurred_at,
                "basis_revision": basis_revision,
                "correlation_id": correlation_id,
                "causation_id": causation_id,
                "payload": payload,
                "payload_sha256": payload_sha256,
                "record_sha256": record_sha256,
                "producer_created_at": producer_created_at,
                "ingested_at": ingested_at,
                "receipt_id": receipt_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.payload import Payload

        d = dict(src_dict)
        ingest_offset = d.pop("ingest_offset")

        origin_stream_id = d.pop("origin_stream_id")

        origin_seq = d.pop("origin_seq")

        event_id = d.pop("event_id")

        schema_version = CentralObservationSchemaVersion(d.pop("schema_version"))

        record_class = RecordClass(d.pop("record_class"))

        event_type = d.pop("event_type")

        actor = d.pop("actor")

        runtime_session_id = d.pop("runtime_session_id")

        occurred_at = d.pop("occurred_at")

        basis_revision = d.pop("basis_revision")

        correlation_id = d.pop("correlation_id")

        causation_id = d.pop("causation_id")

        payload = Payload.from_dict(d.pop("payload"))

        payload_sha256 = d.pop("payload_sha256")

        record_sha256 = d.pop("record_sha256")

        producer_created_at = d.pop("producer_created_at")

        ingested_at = d.pop("ingested_at")

        receipt_id = d.pop("receipt_id")

        central_observation = cls(
            ingest_offset=ingest_offset,
            origin_stream_id=origin_stream_id,
            origin_seq=origin_seq,
            event_id=event_id,
            schema_version=schema_version,
            record_class=record_class,
            event_type=event_type,
            actor=actor,
            runtime_session_id=runtime_session_id,
            occurred_at=occurred_at,
            basis_revision=basis_revision,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=payload,
            payload_sha256=payload_sha256,
            record_sha256=record_sha256,
            producer_created_at=producer_created_at,
            ingested_at=ingested_at,
            receipt_id=receipt_id,
        )

        central_observation.additional_properties = d
        return central_observation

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
