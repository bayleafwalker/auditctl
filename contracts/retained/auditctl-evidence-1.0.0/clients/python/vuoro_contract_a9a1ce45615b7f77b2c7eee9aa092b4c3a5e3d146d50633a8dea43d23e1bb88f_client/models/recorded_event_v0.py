from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.json_object import JsonObject
    from ..models.resolved_context import ResolvedContext


T = TypeVar("T", bound="RecordedEventV0")


@_attrs_define
class RecordedEventV0:
    """A line from before the envelope. It has no version, position, class or digest.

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

        recorded_event_v0 = cls(
            id=id,
            ts=ts,
            type_=type_,
            actor=actor,
            summary=summary,
            refs=refs,
            source=source,
            metadata=metadata,
            created_at=created_at,
            detail=detail,
            resolved_context=resolved_context,
        )

        recorded_event_v0.additional_properties = d
        return recorded_event_v0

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
