from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.record_class import RecordClass
from ..models.recorded_event_v1_schema_version_type_0 import (
    RecordedEventV1SchemaVersionType0,
)
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.json_object import JsonObject
    from ..models.payload import Payload
    from ..models.resolved_context import ResolvedContext


T = TypeVar("T", bound="RecordedEventV1")


@_attrs_define
class RecordedEventV1:
    """Any line with an envelope that a release admitted. Up to 0.2.0 that included `schema_version: true`. Unknown fields
    are kept.

        Attributes:
            id (str): Releases up to 0.2.0 also admitted one trailing newline.
            ts (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
            type_ (str):
            actor (str):
            summary (str):
            refs (list[str]):
            source (str):
            metadata (JsonObject):
            created_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
            event_id (str): Releases up to 0.2.0 also admitted one trailing newline.
            schema_version (bool | RecordedEventV1SchemaVersionType0):
            record_class (RecordClass): What was observed, or what someone concluded. Neither changes work or grants an
                effect.
            origin_stream_id (str):
            origin_seq (int): Position in one producer stream, or in the central ledger.
            event_type (str):
            runtime_session_id (None | str):
            occurred_at (str): Any spelling a release admitted. The owner parses it; a digest covers it as written.
            basis_revision (None | str):
            correlation_id (None | str):
            causation_id (None | str):
            payload (Payload):
            payload_sha256 (str): Lowercase hexadecimal SHA-256 without a prefix.
            detail (None | str | Unset):
            resolved_context (ResolvedContext | Unset): How the writer resolved its ledger. Local provenance: no payload or
                record digest covers it.
    """

    id: str
    ts: str
    type_: str
    actor: str
    summary: str
    refs: list[str]
    source: str
    metadata: JsonObject
    created_at: str
    event_id: str
    schema_version: bool | RecordedEventV1SchemaVersionType0
    record_class: RecordClass
    origin_stream_id: str
    origin_seq: int
    event_type: str
    runtime_session_id: None | str
    occurred_at: str
    basis_revision: None | str
    correlation_id: None | str
    causation_id: None | str
    payload: Payload
    payload_sha256: str
    detail: None | str | Unset = UNSET
    resolved_context: ResolvedContext | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = self.id

        ts = self.ts

        type_ = self.type_

        actor = self.actor

        summary = self.summary

        refs = self.refs

        source = self.source

        metadata = self.metadata.to_dict()

        created_at = self.created_at

        event_id = self.event_id

        schema_version: bool | int
        if isinstance(self.schema_version, RecordedEventV1SchemaVersionType0):
            schema_version = self.schema_version.value
        else:
            schema_version = self.schema_version

        record_class = self.record_class.value

        origin_stream_id = self.origin_stream_id

        origin_seq = self.origin_seq

        event_type = self.event_type

        runtime_session_id: None | str
        runtime_session_id = self.runtime_session_id

        occurred_at = self.occurred_at

        basis_revision: None | str
        basis_revision = self.basis_revision

        correlation_id: None | str
        correlation_id = self.correlation_id

        causation_id: None | str
        causation_id = self.causation_id

        payload = self.payload.to_dict()

        payload_sha256 = self.payload_sha256

        detail: None | str | Unset
        if isinstance(self.detail, Unset):
            detail = UNSET
        else:
            detail = self.detail

        resolved_context: dict[str, Any] | Unset = UNSET
        if not isinstance(self.resolved_context, Unset):
            resolved_context = self.resolved_context.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "ts": ts,
                "type": type_,
                "actor": actor,
                "summary": summary,
                "refs": refs,
                "source": source,
                "metadata": metadata,
                "created_at": created_at,
                "event_id": event_id,
                "schema_version": schema_version,
                "record_class": record_class,
                "origin_stream_id": origin_stream_id,
                "origin_seq": origin_seq,
                "event_type": event_type,
                "runtime_session_id": runtime_session_id,
                "occurred_at": occurred_at,
                "basis_revision": basis_revision,
                "correlation_id": correlation_id,
                "causation_id": causation_id,
                "payload": payload,
                "payload_sha256": payload_sha256,
            }
        )
        if detail is not UNSET:
            field_dict["detail"] = detail
        if resolved_context is not UNSET:
            field_dict["resolved_context"] = resolved_context

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.json_object import JsonObject
        from ..models.payload import Payload
        from ..models.resolved_context import ResolvedContext

        d = dict(src_dict)
        id = d.pop("id")

        ts = d.pop("ts")

        type_ = d.pop("type")

        actor = d.pop("actor")

        summary = d.pop("summary")

        refs = cast(list[str], d.pop("refs"))

        source = d.pop("source")

        metadata = JsonObject.from_dict(d.pop("metadata"))

        created_at = d.pop("created_at")

        event_id = d.pop("event_id")

        def _parse_schema_version(
            data: object,
        ) -> bool | RecordedEventV1SchemaVersionType0:
            try:
                if not isinstance(data, int):
                    raise TypeError()
                schema_version_type_0 = RecordedEventV1SchemaVersionType0(data)

                return schema_version_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(bool | RecordedEventV1SchemaVersionType0, data)

        schema_version = _parse_schema_version(d.pop("schema_version"))

        record_class = RecordClass(d.pop("record_class"))

        origin_stream_id = d.pop("origin_stream_id")

        origin_seq = d.pop("origin_seq")

        event_type = d.pop("event_type")

        def _parse_runtime_session_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        runtime_session_id = _parse_runtime_session_id(d.pop("runtime_session_id"))

        occurred_at = d.pop("occurred_at")

        def _parse_basis_revision(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        basis_revision = _parse_basis_revision(d.pop("basis_revision"))

        def _parse_correlation_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        correlation_id = _parse_correlation_id(d.pop("correlation_id"))

        def _parse_causation_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        causation_id = _parse_causation_id(d.pop("causation_id"))

        payload = Payload.from_dict(d.pop("payload"))

        payload_sha256 = d.pop("payload_sha256")

        def _parse_detail(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        detail = _parse_detail(d.pop("detail", UNSET))

        _resolved_context = d.pop("resolved_context", UNSET)
        resolved_context: ResolvedContext | Unset
        if isinstance(_resolved_context, Unset):
            resolved_context = UNSET
        else:
            resolved_context = ResolvedContext.from_dict(_resolved_context)

        recorded_event_v1 = cls(
            id=id,
            ts=ts,
            type_=type_,
            actor=actor,
            summary=summary,
            refs=refs,
            source=source,
            metadata=metadata,
            created_at=created_at,
            event_id=event_id,
            schema_version=schema_version,
            record_class=record_class,
            origin_stream_id=origin_stream_id,
            origin_seq=origin_seq,
            event_type=event_type,
            runtime_session_id=runtime_session_id,
            occurred_at=occurred_at,
            basis_revision=basis_revision,
            correlation_id=correlation_id,
            causation_id=causation_id,
            payload=payload,
            payload_sha256=payload_sha256,
            detail=detail,
            resolved_context=resolved_context,
        )

        recorded_event_v1.additional_properties = d
        return recorded_event_v1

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
