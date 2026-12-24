"""Vuoro protocol-v1 adapter for the audit observation application core.

The adapter intentionally depends on the small registry surface at composition
time instead of importing the Vuoro service from auditctl's local capture path.
This keeps SQLite/NDJSON capture usable when the served-substrate extras are not
installed and keeps all admission rules in :mod:`auditctl.central`. Request and
result schemas are the generated ones in :mod:`auditctl.contract`.
"""

from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import sys
from typing import Any, Callable, Iterator, NoReturn
from uuid import UUID

from vuoro_adapter_kit import (
    CatalogRegistry,
    SCHEMA_FEATURES as _ADAPTER_SCHEMA_FEATURES,
)

from . import contract
from .central import (
    IngestConflictError,
    IngestGapError,
    IngestUnstorableError,
    get_receipt,
    get_stream_status,
    ingest_observation,
    list_observations,
)
from .central_schema import SchemaCompatibilityError, check_compatibility
from .validation import canonical_json

DOMAIN_NAME = "audit"
DOMAIN_API_VERSION = "audit/v1"
SCHEMA_FEATURES = list(_ADAPTER_SCHEMA_FEATURES)
READ_AUTHORITY = "audit.observation.read"
SUBMIT_AUTHORITY = "audit.observation.submit"

ConnectionFactory = Callable[[], AbstractContextManager[Any]]
OperationDefinitionFactory = Callable[..., Any]
RejectionFactory = Callable[[str, str, int], BaseException]



def _operation(
    name: str, handler_name: str, authority: str, execution_semantics: str, idempotency: str
) -> dict[str, Any]:
    input_schema, result_schema = contract.catalog_schemas(name)
    return {
        "name": name,
        "owning_domain": DOMAIN_NAME,
        "input_schema": input_schema,
        "result_schema": result_schema,
        "required_authority": authority,
        "execution_semantics": execution_semantics,
        "idempotency": idempotency,
        "deprecation": {
            "deprecated": False,
            "replacement": None,
            "sunset_at": None,
        },
        "required_client_schema_features": SCHEMA_FEATURES,
        "_handler_name": handler_name,
    }


_OPERATIONS = (
    _operation(
        "audit.observation.submit", "submit_observation", SUBMIT_AUTHORITY, "write", "required"
    ),
    *(
        _operation(name, handler_name, READ_AUTHORITY, "read", "not-allowed")
        for name, handler_name in (
            ("audit.receipt.lookup", "lookup_receipt"),
            ("audit.observation.list", "read_observations"),
            ("audit.stream.status", "stream_status"),
            ("audit.schema.compatibility", "schema_compatibility"),
        )
    ),
)


def catalog_operation_specs() -> tuple[dict[str, Any], ...]:
    """Return immutable-by-convention catalog data without importing Vuoro."""
    return tuple(deepcopy(spec) for spec in _OPERATIONS)


def _load_operation_definition(**values: Any) -> Any:
    try:
        from vuoro_service.contracts import OperationDefinition
    except ImportError as exc:  # pragma: no cover - depends on composed image
        raise RuntimeError(
            "registering the audit adapter requires vuoro-service in the composed runtime"
        ) from exc
    return OperationDefinition(**values)


def _load_rejection(code: str, message: str, http_status: int) -> BaseException:
    try:
        from vuoro_service.catalog import OperationRejectedError
    except ImportError as exc:  # pragma: no cover - depends on composed image
        raise RuntimeError(
            "invoking the audit adapter requires vuoro-service in the composed runtime"
        ) from exc
    return OperationRejectedError(code, message, http_status=http_status)


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_value(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(child) for child in value]
    return value


def _uuid_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} must be a UUID")
    try:
        return str(UUID(value))
    except ValueError as error:
        raise ValueError(f"{field} must be a UUID") from error


@dataclass(frozen=True)
class VuoroAuditAdapter:
    """Bind Vuoro operation handlers to an audit runtime connection factory."""

    connection_factory: ConnectionFactory
    schema: str = "audit"
    rejection_factory: RejectionFactory = _load_rejection

    def _reject(self, code: str, message: str, http_status: int) -> NoReturn:
        raise self.rejection_factory(code, message, http_status)

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        """Open a connection without passing on what the driver says if it fails."""

        manager = None
        try:
            manager = self.connection_factory()
            conn = manager.__enter__()
        except Exception as exc:  # noqa: BLE001 - only the kind of error is kept
            manager = None
            kind = type(exc).__name__
        if manager is None:
            # Raised after the handler, so that the driver's error is not attached.
            self._reject(
                "audit-database-unavailable",
                f"the audit database is not reachable ({kind})",
                503,
            )
        try:
            yield conn
        except BaseException as exc:
            if not manager.__exit__(type(exc), exc, exc.__traceback__):
                raise
        else:
            manager.__exit__(None, None, None)

    def _run(
        self,
        query: Callable[..., Any],
        *arguments: Any,
        failure: str = "the audit database did not complete the request",
        **options: Any,
    ) -> Any:
        """Run one ledger query, without passing on what the driver says if it fails."""
        result = kind = None
        try:
            with self._connection() as conn:
                result = query(conn, *arguments, schema=self.schema, **options)
        except Exception as error:  # noqa: BLE001
            # Imported by whoever opened the connection, if a driver is in use at all.
            driver = sys.modules.get("psycopg")
            if driver is None or not isinstance(error, driver.Error):
                raise
            kind = type(error).__name__
        if kind is not None:
            # Raised after the handler, so that the driver's error is not attached.
            self._reject(
                "audit-database-unavailable",
                f"{failure} ({kind})",
                503,
            )
        return result

    def _check(self, operation: str, arguments: Any, code: str) -> None:
        name = contract.OPERATIONS[operation]["request"].removesuffix(".json")
        try:
            contract.check(name, arguments)
        except contract.ContractViolation as error:
            self._reject(code, str(error), 422)
        limit = contract.OPERATIONS[operation]["requestMaxBytes"]
        if len(canonical_json(arguments).encode("utf-8", "surrogatepass")) > limit:
            self._reject(code, f"the request exceeds {limit} bytes", 422)

    def submit_observation(self, arguments: dict[str, Any], context: Any) -> dict[str, Any]:
        if not getattr(context, "idempotency_key", None):
            self._reject(
                "audit-idempotency-key-required",
                "observation submission requires an idempotency key",
                400,
            )
        self._check("audit.observation.submit", arguments, "audit-observation-invalid")
        try:
            receipt = self._run(
                ingest_observation,
                arguments["observation"],
                # The commit may have succeeded and only its answer been lost.
                failure="the submission may have been stored; send the same record again",
            )
        except IngestGapError as error:
            self._reject(
                "audit-origin-sequence-gap",
                f"origin stream expected sequence {error.expected}, received {error.received}",
                409,
            )
        except IngestConflictError as error:
            self._reject("audit-observation-conflict", str(error), 409)
        except SchemaCompatibilityError as error:
            self._reject("audit-schema-incompatible", str(error), 503)
        except (IngestUnstorableError, KeyError, ValueError) as error:
            self._reject("audit-observation-invalid", str(error), 422)
        return {"receipt": receipt.to_dict()}

    def lookup_receipt(self, arguments: dict[str, Any], _context: Any) -> dict[str, Any]:
        self._check("audit.receipt.lookup", arguments, "audit-receipt-lookup-invalid")
        if len(arguments) != 1:
            self._reject(
                "audit-receipt-lookup-invalid",
                "provide exactly one of receipt_id or event_id",
                422,
            )
        try:
            receipt_id = arguments.get("receipt_id")
            if receipt_id is not None:
                receipt_id = _uuid_text(receipt_id, "receipt_id")
            receipt = self._run(
                get_receipt, receipt_id=receipt_id, event_id=arguments.get("event_id")
            )
        except SchemaCompatibilityError as error:
            self._reject("audit-schema-incompatible", str(error), 503)
        except ValueError as error:
            self._reject("audit-receipt-lookup-invalid", str(error), 422)
        if receipt is None:
            return {"receipt": None, "state": "unknown"}
        return {"receipt": receipt.to_dict(), "state": "received"}

    def read_observations(self, arguments: dict[str, Any], _context: Any) -> dict[str, Any]:
        self._check("audit.observation.list", arguments, "audit-read-invalid")
        after_offset = arguments.get("after_offset", 0)
        if "\0" in (arguments.get("event_type") or ""):
            self._reject("audit-read-invalid", "event_type holds a character no record can", 422)
        try:
            origin_stream_id = arguments.get("origin_stream_id")
            if origin_stream_id is not None:
                origin_stream_id = _uuid_text(
                    origin_stream_id, "origin_stream_id"
                )
            rows = self._run(
                list_observations,
                after_offset=after_offset,
                limit=arguments.get("limit", 50),
                event_type=arguments.get("event_type"),
                origin_stream_id=origin_stream_id,
            )
        except SchemaCompatibilityError as error:
            self._reject("audit-schema-incompatible", str(error), 503)
        except ValueError as error:
            self._reject("audit-read-invalid", str(error), 422)
        observations = _json_value(rows)
        watermark = (
            int(observations[-1]["ingest_offset"]) if observations else after_offset
        )
        return {
            "observations": observations,
            "watermark": watermark,
            "missing_observations": "unknown",
        }

    def stream_status(self, arguments: dict[str, Any], _context: Any) -> dict[str, Any]:
        self._check("audit.stream.status", arguments, "audit-stream-status-invalid")
        try:
            origin_stream_id = _uuid_text(
                arguments["origin_stream_id"], "origin_stream_id"
            )
            status = self._run(get_stream_status, origin_stream_id=origin_stream_id)
        except SchemaCompatibilityError as error:
            self._reject("audit-schema-incompatible", str(error), 503)
        except (KeyError, ValueError) as error:
            self._reject("audit-stream-status-invalid", str(error), 422)
        return {
            **asdict(status),
            "state": "received" if status.highest_contiguous_seq else "unknown",
            "missing_observations": "unknown",
        }

    def compatibility(self) -> dict[str, Any]:
        """Return the read-only state used by service startup and handshake."""
        return self._run(check_compatibility, expected_role_kind="runtime").to_dict()

    def schema_compatibility(
        self, _arguments: dict[str, Any], _context: Any
    ) -> dict[str, Any]:
        return self.compatibility()

    def register(
        self,
        registry: CatalogRegistry,
        *,
        operation_definition_factory: OperationDefinitionFactory = _load_operation_definition,
    ) -> None:
        """Register every owned operation in a protocol-v1 catalog registry."""
        for raw_spec in catalog_operation_specs():
            handler_name = raw_spec.pop("_handler_name")
            registry.register(
                operation_definition_factory(**raw_spec),
                getattr(self, handler_name),
            )


__all__ = [
    "DOMAIN_API_VERSION",
    "READ_AUTHORITY",
    "SUBMIT_AUTHORITY",
    "VuoroAuditAdapter",
    "catalog_operation_specs",
]
