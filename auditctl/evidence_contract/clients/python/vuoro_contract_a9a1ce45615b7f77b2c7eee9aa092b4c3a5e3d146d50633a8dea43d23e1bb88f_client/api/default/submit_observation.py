from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.invalid_observation import InvalidObservation
from ...models.key_required import KeyRequired
from ...models.schema_incompatible import SchemaIncompatible
from ...models.submit_conflict import SubmitConflict
from ...models.submit_request import SubmitRequest
from ...models.submit_result import SubmitResult
from ...types import Response


def _get_kwargs(
    *,
    body: SubmitRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/audit.observation.submit",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> (
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
    | None
):
    if response.status_code == 200:
        response_200 = SubmitResult.from_dict(response.json())

        return response_200

    if response.status_code == 400:
        response_400 = KeyRequired.from_dict(response.json())

        return response_400

    if response.status_code == 409:
        response_409 = SubmitConflict.from_dict(response.json())

        return response_409

    if response.status_code == 422:
        response_422 = InvalidObservation.from_dict(response.json())

        return response_422

    if response.status_code == 503:
        response_503 = SchemaIncompatible.from_dict(response.json())

        return response_503

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient | Client,
    body: SubmitRequest,
) -> Response[
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
]:
    """
    Args:
        body (SubmitRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[InvalidObservation | KeyRequired | SchemaIncompatible | SubmitConflict | SubmitResult]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient | Client,
    body: SubmitRequest,
) -> (
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
    | None
):
    """
    Args:
        body (SubmitRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        InvalidObservation | KeyRequired | SchemaIncompatible | SubmitConflict | SubmitResult
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient | Client,
    body: SubmitRequest,
) -> Response[
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
]:
    """
    Args:
        body (SubmitRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[InvalidObservation | KeyRequired | SchemaIncompatible | SubmitConflict | SubmitResult]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient | Client,
    body: SubmitRequest,
) -> (
    InvalidObservation
    | KeyRequired
    | SchemaIncompatible
    | SubmitConflict
    | SubmitResult
    | None
):
    """
    Args:
        body (SubmitRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        InvalidObservation | KeyRequired | SchemaIncompatible | SubmitConflict | SubmitResult
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
