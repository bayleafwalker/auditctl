from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.resolved_context_stream_class import ResolvedContextStreamClass
from ..types import UNSET, Unset

T = TypeVar("T", bound="ResolvedContext")


@_attrs_define
class ResolvedContext:
    """How the writer resolved its ledger. Local provenance: no payload or record digest covers it.

    Attributes:
        repo_id (str):
        repo_root (str):
        artifacts_root (str):
        published_from (str):
        resolution_source (str):
        stream_class (ResolvedContextStreamClass | Unset): Absent means live.
    """

    repo_id: str
    repo_root: str
    artifacts_root: str
    published_from: str
    resolution_source: str
    stream_class: ResolvedContextStreamClass | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        repo_id = self.repo_id

        repo_root = self.repo_root

        artifacts_root = self.artifacts_root

        published_from = self.published_from

        resolution_source = self.resolution_source

        stream_class: str | Unset = UNSET
        if not isinstance(self.stream_class, Unset):
            stream_class = self.stream_class.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "repo_id": repo_id,
                "repo_root": repo_root,
                "artifacts_root": artifacts_root,
                "published_from": published_from,
                "resolution_source": resolution_source,
            }
        )
        if stream_class is not UNSET:
            field_dict["stream_class"] = stream_class

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        d = dict(src_dict)
        repo_id = d.pop("repo_id")

        repo_root = d.pop("repo_root")

        artifacts_root = d.pop("artifacts_root")

        published_from = d.pop("published_from")

        resolution_source = d.pop("resolution_source")

        _stream_class = d.pop("stream_class", UNSET)
        stream_class: ResolvedContextStreamClass | Unset
        if isinstance(_stream_class, Unset):
            stream_class = UNSET
        else:
            stream_class = ResolvedContextStreamClass(_stream_class)

        resolved_context = cls(
            repo_id=repo_id,
            repo_root=repo_root,
            artifacts_root=artifacts_root,
            published_from=published_from,
            resolution_source=resolution_source,
            stream_class=stream_class,
        )

        resolved_context.additional_properties = d
        return resolved_context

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
