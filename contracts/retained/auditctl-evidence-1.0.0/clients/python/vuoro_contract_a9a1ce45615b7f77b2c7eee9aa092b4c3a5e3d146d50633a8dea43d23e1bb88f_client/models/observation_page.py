from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Self, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.observation_page_missing_observations import (
    ObservationPageMissingObservations,
)

if TYPE_CHECKING:
    from ..models.central_observation import CentralObservation


T = TypeVar("T", bound="ObservationPage")


@_attrs_define
class ObservationPage:
    """
    Attributes:
        observations (list[CentralObservation]):
        watermark (int):
        missing_observations (ObservationPageMissingObservations): A page holds what was received. An empty page is not
            proof that nothing happened.
    """

    observations: list[CentralObservation]
    watermark: int
    missing_observations: ObservationPageMissingObservations
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        observations = []
        for observations_item_data in self.observations:
            observations_item = observations_item_data.to_dict()
            observations.append(observations_item)

        watermark = self.watermark

        missing_observations = self.missing_observations.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "observations": observations,
                "watermark": watermark,
                "missing_observations": missing_observations,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls, src_dict: Mapping[str, Any]) -> Self:
        from ..models.central_observation import CentralObservation

        d = dict(src_dict)
        observations = []
        _observations = d.pop("observations")
        for observations_item_data in _observations:
            observations_item = CentralObservation.from_dict(observations_item_data)

            observations.append(observations_item)

        watermark = d.pop("watermark")

        missing_observations = ObservationPageMissingObservations(
            d.pop("missing_observations")
        )

        observation_page = cls(
            observations=observations,
            watermark=watermark,
            missing_observations=missing_observations,
        )

        observation_page.additional_properties = d
        return observation_page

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
