from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.evidence_export_missing_observations import (
    EvidenceExportMissingObservations,
)
from ..models.evidence_export_schema_version import EvidenceExportSchemaVersion

if TYPE_CHECKING:
    from ..models.artifact_reference import ArtifactReference
    from ..models.exported_shard import ExportedShard
    from ..models.stream_gap import StreamGap
    from ..models.vuoro_contracts_identity_scope import VuoroContractsIdentityScope


T = TypeVar("T", bound="EvidenceExport")


@_attrs_define
class EvidenceExport:
    """The manifest of a directory that holds original shard bytes and the artifacts they cite.

    Attributes:
        schema_version (EvidenceExportSchemaVersion):
        scope (VuoroContractsIdentityScope): workspace_id is null only where the deployment has no workspaces. Names
            route; they are not identity.
        shards (list[ExportedShard]):
        artifacts (list[ArtifactReference]):
        unresolved_artifacts (list[str]): Cited by a record, not in this set. Unknown here, not absent everywhere.
        stream_gaps (list[StreamGap]):
        missing_observations (EvidenceExportMissingObservations):
    """

    schema_version: EvidenceExportSchemaVersion
    scope: VuoroContractsIdentityScope
    shards: list[ExportedShard]
    artifacts: list[ArtifactReference]
    unresolved_artifacts: list[str]
    stream_gaps: list[StreamGap]
    missing_observations: EvidenceExportMissingObservations
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        schema_version = self.schema_version.value

        scope = self.scope.to_dict()

        shards = []
        for shards_item_data in self.shards:
            shards_item = shards_item_data.to_dict()
            shards.append(shards_item)

        artifacts = []
        for artifacts_item_data in self.artifacts:
            artifacts_item = artifacts_item_data.to_dict()
            artifacts.append(artifacts_item)

        unresolved_artifacts = self.unresolved_artifacts

        stream_gaps = []
        for stream_gaps_item_data in self.stream_gaps:
            stream_gaps_item = stream_gaps_item_data.to_dict()
            stream_gaps.append(stream_gaps_item)

        missing_observations = self.missing_observations.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "schema_version": schema_version,
                "scope": scope,
                "shards": shards,
                "artifacts": artifacts,
                "unresolved_artifacts": unresolved_artifacts,
                "stream_gaps": stream_gaps,
                "missing_observations": missing_observations,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.artifact_reference import ArtifactReference
        from ..models.exported_shard import ExportedShard
        from ..models.stream_gap import StreamGap
        from ..models.vuoro_contracts_identity_scope import (
            VuoroContractsIdentityScope,
        )

        d = dict(src_dict)
        schema_version = EvidenceExportSchemaVersion(d.pop("schema_version"))

        scope = VuoroContractsIdentityScope.from_dict(d.pop("scope"))

        shards = []
        _shards = d.pop("shards")
        for shards_item_data in _shards:
            shards_item = ExportedShard.from_dict(shards_item_data)

            shards.append(shards_item)

        artifacts = []
        _artifacts = d.pop("artifacts")
        for artifacts_item_data in _artifacts:
            artifacts_item = ArtifactReference.from_dict(artifacts_item_data)

            artifacts.append(artifacts_item)

        unresolved_artifacts = cast(list[str], d.pop("unresolved_artifacts"))

        stream_gaps = []
        _stream_gaps = d.pop("stream_gaps")
        for stream_gaps_item_data in _stream_gaps:
            stream_gaps_item = StreamGap.from_dict(stream_gaps_item_data)

            stream_gaps.append(stream_gaps_item)

        missing_observations = EvidenceExportMissingObservations(
            d.pop("missing_observations")
        )

        evidence_export = cls(
            schema_version=schema_version,
            scope=scope,
            shards=shards,
            artifacts=artifacts,
            unresolved_artifacts=unresolved_artifacts,
            stream_gaps=stream_gaps,
            missing_observations=missing_observations,
        )

        evidence_export.additional_properties = d
        return evidence_export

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
