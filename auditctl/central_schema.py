from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from importlib import resources
from typing import Any, NoReturn, Sequence

from vuoro_schema_runtime import (
    MigrationAsset,
    compatibility_report,
    identifier,
    quote_identifier,
    render_schema_sql,
    sha256_text,
    validate_contiguous_migrations,
)

CURRENT_SCHEMA_VERSION = 3
MIN_RUNTIME_SCHEMA_VERSION = 2
MAX_RUNTIME_SCHEMA_VERSION = 3
DOMAIN_API_VERSION = "audit/v1"
MIGRATION_LOCK_NAMESPACE = "auditctl-central-schema"


class CentralSchemaError(RuntimeError):
    """Base error for explicit central-schema operations."""


class MigrationRoleError(CentralSchemaError):
    """The migration entrypoint is running as an unexpected database role."""


class MigrationDriftError(CentralSchemaError):
    """An already-applied migration no longer has its recorded checksum."""


class SchemaCompatibilityError(CentralSchemaError):
    """The served audit runtime cannot safely use the selected schema."""


# Preserve the existing domain-module type name while its implementation comes
# from the shared, database-independent runtime.
Migration = MigrationAsset


@dataclass(frozen=True)
class MigrationResult:
    schema: str
    installed_version: int
    applied_versions: tuple[int, ...]
    migration_role: str
    runtime_role: str


@dataclass(frozen=True)
class Compatibility:
    schema: str
    domain_api_version: str
    installed_schema_version: int | None
    minimum_schema_version: int
    maximum_schema_version: int
    current_role: str
    expected_role_kind: str
    configured_role: str | None
    compatible: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["reasons"] = list(self.reasons)
        return value


def _identifier(value: str, field: str) -> str:
    return identifier(value, field)


def _quoted(value: str, field: str) -> str:
    return quote_identifier(value, field)


def load_migrations() -> tuple[MigrationAsset, ...]:
    root = resources.files("auditctl.central_migrations").joinpath("versions")
    migrations: list[MigrationAsset] = []
    for asset in sorted(root.iterdir(), key=lambda item: item.name):
        if not asset.name.endswith(".sql"):
            continue
        prefix, _, name = asset.name.partition("_")
        version = int(prefix)
        sql = asset.read_text(encoding="utf-8")
        migrations.append(
            MigrationAsset(
                version=version,
                name=name.removesuffix(".sql"),
                sql=sql,
                sha256=sha256_text(sql),
            )
        )
    versions = [migration.version for migration in migrations]
    if versions != list(range(1, CURRENT_SCHEMA_VERSION + 1)):
        raise CentralSchemaError(
            f"migration assets must be contiguous through {CURRENT_SCHEMA_VERSION}: {versions}"
        )
    return validate_contiguous_migrations(migrations)


def _validate_applied_migrations(
    migrations: Sequence[MigrationAsset], applied: dict[int, tuple[str, str]]
) -> None:
    """Apply the shared pure ledger verdict while preserving local errors."""
    if not applied:
        return
    report = compatibility_report(
        migrations,
        applied,
        schema="audit_ledger_verdict",
        domain_api_version=DOMAIN_API_VERSION,
        minimum_schema_version=1,
        maximum_schema_version=CURRENT_SCHEMA_VERSION,
        current_role="audit_ledger_verifier",
        configured_role="audit_ledger_verifier",
    )
    if "migration_ledger_not_contiguous" in report.reasons:
        raise MigrationDriftError("migration ledger versions are not contiguous")
    if "schema_too_new" in report.reasons:
        assert report.installed_schema_version is not None
        raise MigrationDriftError(
            f"installed schema version {report.installed_schema_version} "
            "is newer than this package"
        )
    if "migration_ledger_drift" in report.reasons:
        by_version = {migration.version: migration for migration in migrations}
        version = next(
            version
            for version, recorded in sorted(applied.items())
            if version not in by_version
            or recorded
            != (by_version[version].name, by_version[version].sha256)
        )
        raise MigrationDriftError(
            f"migration {version} checksum or name does not match the ledger"
        )


def _current_user(conn: Any) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT current_user")
        row = cur.fetchone()
    return str(row[0] if not isinstance(row, dict) else row["current_user"])


def _bootstrap_ledger(conn: Any, schema: str) -> None:
    schema_ident = _quoted(schema, "schema")
    with conn.cursor() as cur:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_ident}")
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {schema_ident}.schema_migration (
                version     integer     PRIMARY KEY CHECK (version > 0),
                name        text        NOT NULL,
                sha256      text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
                applied_at  timestamptz NOT NULL DEFAULT clock_timestamp()
            )
            """
        )


def _applied_migrations(conn: Any, schema: str) -> dict[int, tuple[str, str]]:
    schema_ident = _quoted(schema, "schema")
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT version, name, sha256 FROM {schema_ident}.schema_migration ORDER BY version"
        )
        rows = cur.fetchall()
    values: dict[int, tuple[str, str]] = {}
    for row in rows:
        if isinstance(row, dict):
            values[int(row["version"])] = (str(row["name"]), str(row["sha256"]))
        else:
            values[int(row[0])] = (str(row[1]), str(row[2]))
    return values


def _record_principals(
    conn: Any, *, schema: str, migration_role: str, runtime_role: str
) -> None:
    schema_ident = _quoted(schema, "schema")
    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO {schema_ident}.schema_principal (role_kind, role_name)
            VALUES ('migration', %s), ('runtime', %s)
            ON CONFLICT (role_kind) DO UPDATE
            SET role_name = EXCLUDED.role_name, recorded_at = clock_timestamp()
            """,
            (migration_role, runtime_role),
        )


def _configured_principal(conn: Any, *, schema: str, role_kind: str) -> str | None:
    schema_ident = _quoted(schema, "schema")
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT role_name::text FROM {schema_ident}.schema_principal WHERE role_kind = %s",
            (role_kind,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return str(row[0] if not isinstance(row, dict) else next(iter(row.values())))


def _revoke_rotated_runtime(
    conn: Any, *, schema: str, old_runtime_role: str, runtime_role: str
) -> None:
    if old_runtime_role == runtime_role:
        return
    schema_ident = _quoted(schema, "schema")
    old_runtime_ident = _quoted(old_runtime_role, "recorded runtime_role")
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (old_runtime_role,))
        if cur.fetchone() is None:
            return
        cur.execute(
            f"REVOKE ALL ON ALL TABLES IN SCHEMA {schema_ident} FROM {old_runtime_ident}"
        )
        cur.execute(
            f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {schema_ident} FROM {old_runtime_ident}"
        )
        cur.execute(f"REVOKE ALL ON SCHEMA {schema_ident} FROM {old_runtime_ident}")


def _configure_runtime_privileges(
    conn: Any, *, schema: str, migration_role: str, runtime_role: str, installed: int
) -> None:
    schema_ident = _quoted(schema, "schema")
    runtime_ident = _quoted(runtime_role, "runtime_role")
    migration_ident = _quoted(migration_role, "migration_role")
    statements = [
        f"REVOKE ALL ON SCHEMA {schema_ident} FROM PUBLIC",
        f"GRANT USAGE ON SCHEMA {schema_ident} TO {runtime_ident}",
        f"REVOKE CREATE ON SCHEMA {schema_ident} FROM {runtime_ident}",
        f"REVOKE ALL ON {schema_ident}.schema_migration FROM PUBLIC, {runtime_ident}",
        f"GRANT SELECT ON {schema_ident}.schema_migration TO {runtime_ident}",
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {migration_ident} IN SCHEMA {schema_ident} "
            "REVOKE ALL ON TABLES FROM PUBLIC"
        ),
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {migration_ident} IN SCHEMA {schema_ident} "
            "REVOKE ALL ON SEQUENCES FROM PUBLIC"
        ),
    ]
    if installed >= 1:
        statements.extend(
            [
                f"REVOKE ALL ON {schema_ident}.ingest_stream FROM PUBLIC, {runtime_ident}",
                f"GRANT SELECT, INSERT, UPDATE ON {schema_ident}.ingest_stream TO {runtime_ident}",
                f"REVOKE ALL ON {schema_ident}.ingest_observation FROM PUBLIC, {runtime_ident}",
                f"GRANT SELECT, INSERT ON {schema_ident}.ingest_observation TO {runtime_ident}",
                (
                    f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {schema_ident} "
                    f"TO {runtime_ident}"
                ),
            ]
        )
    if installed >= 2:
        statements.extend(
            [
                f"REVOKE ALL ON {schema_ident}.ingest_receipt FROM PUBLIC, {runtime_ident}",
                f"GRANT SELECT, INSERT, UPDATE ON {schema_ident}.ingest_receipt TO {runtime_ident}",
                f"REVOKE ALL ON {schema_ident}.schema_principal FROM PUBLIC, {runtime_ident}",
                f"GRANT SELECT ON {schema_ident}.schema_principal TO {runtime_ident}",
            ]
        )
    with conn.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


def migrate(
    conn: Any,
    *,
    schema: str,
    migration_role: str,
    runtime_role: str,
    target_version: int = CURRENT_SCHEMA_VERSION,
) -> MigrationResult:
    """Apply audit migrations explicitly under the deployment migration role.

    The advisory transaction lock serializes jobs per schema. This function is
    never called from auditctl startup or the local capture path.
    """
    _identifier(schema, "schema")
    _identifier(migration_role, "migration_role")
    _identifier(runtime_role, "runtime_role")
    if migration_role == runtime_role:
        raise ValueError("migration_role and runtime_role must be different roles")
    if target_version < 1 or target_version > CURRENT_SCHEMA_VERSION:
        raise ValueError(
            f"target_version must be between 1 and {CURRENT_SCHEMA_VERSION}"
        )
    applied_now: list[int] = []
    with conn.transaction():
        current_user = _current_user(conn)
        if current_user != migration_role:
            raise MigrationRoleError(
                f"migration connection role is {current_user!r}, expected {migration_role!r}"
            )
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{MIGRATION_LOCK_NAMESPACE}:{schema}",),
            )
        _bootstrap_ledger(conn, schema)
        applied = _applied_migrations(conn, schema)
        migrations = load_migrations()
        _validate_applied_migrations(migrations, applied)
        for migration in migrations:
            recorded = applied.get(migration.version)
            if recorded is not None:
                if recorded != (migration.name, migration.sha256):
                    raise MigrationDriftError(
                        f"migration {migration.version} checksum or name does not match the ledger"
                    )
                continue
            if migration.version > target_version:
                break
            schema_ident = _quoted(schema, "schema")
            rendered = render_schema_sql(migration.sql, schema)
            with conn.cursor() as cur:
                cur.execute(rendered)
                cur.execute(
                    f"""
                    INSERT INTO {schema_ident}.schema_migration (version, name, sha256)
                    VALUES (%s, %s, %s)
                    """,
                    (migration.version, migration.name, migration.sha256),
                )
            applied_now.append(migration.version)

        installed = max(_applied_migrations(conn, schema), default=0)
        if installed >= 2:
            old_runtime_role = _configured_principal(
                conn, schema=schema, role_kind="runtime"
            )
            if old_runtime_role is not None:
                _revoke_rotated_runtime(
                    conn,
                    schema=schema,
                    old_runtime_role=old_runtime_role,
                    runtime_role=runtime_role,
                )
            _record_principals(
                conn,
                schema=schema,
                migration_role=migration_role,
                runtime_role=runtime_role,
            )
        _configure_runtime_privileges(
            conn,
            schema=schema,
            migration_role=migration_role,
            runtime_role=runtime_role,
            installed=installed,
        )
    return MigrationResult(
        schema=schema,
        installed_version=installed,
        applied_versions=tuple(applied_now),
        migration_role=migration_role,
        runtime_role=runtime_role,
    )


def check_compatibility(
    conn: Any, *, schema: str, expected_role_kind: str = "runtime"
) -> Compatibility:
    """Read schema and role compatibility without creating or migrating state."""
    _identifier(schema, "schema")
    if expected_role_kind not in {"runtime", "migration"}:
        raise ValueError("expected_role_kind must be runtime or migration")
    schema_ident = _quoted(schema, "schema")
    current_user = _current_user(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT has_schema_privilege(current_user, oid, 'USAGE') AS has_usage
            FROM pg_namespace
            WHERE nspname = %s
            """,
            (schema,),
        )
        namespace = cur.fetchone()
    if namespace is None:
        return Compatibility(
            schema=schema,
            domain_api_version=DOMAIN_API_VERSION,
            installed_schema_version=None,
            minimum_schema_version=MIN_RUNTIME_SCHEMA_VERSION,
            maximum_schema_version=MAX_RUNTIME_SCHEMA_VERSION,
            current_role=current_user,
            expected_role_kind=expected_role_kind,
            configured_role=None,
            compatible=False,
            reasons=("schema_not_initialized",),
        )
    has_usage = bool(
        namespace[0] if not isinstance(namespace, dict) else namespace["has_usage"]
    )
    if not has_usage:
        return Compatibility(
            schema=schema,
            domain_api_version=DOMAIN_API_VERSION,
            installed_schema_version=None,
            minimum_schema_version=MIN_RUNTIME_SCHEMA_VERSION,
            maximum_schema_version=MAX_RUNTIME_SCHEMA_VERSION,
            current_role=current_user,
            expected_role_kind=expected_role_kind,
            configured_role=None,
            compatible=False,
            reasons=("schema_access_denied",),
        )
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass(%s)", (f"{schema}.schema_migration",))
        row = cur.fetchone()
        ledger_exists = (
            row[0] if not isinstance(row, dict) else next(iter(row.values()))
        ) is not None
    if not ledger_exists:
        return Compatibility(
            schema=schema,
            domain_api_version=DOMAIN_API_VERSION,
            installed_schema_version=None,
            minimum_schema_version=MIN_RUNTIME_SCHEMA_VERSION,
            maximum_schema_version=MAX_RUNTIME_SCHEMA_VERSION,
            current_role=current_user,
            expected_role_kind=expected_role_kind,
            configured_role=None,
            compatible=False,
            reasons=("schema_not_initialized",),
        )

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT max(version) AS version FROM {schema_ident}.schema_migration"
        )
        row = cur.fetchone()
    raw_version = row[0] if not isinstance(row, dict) else row["version"]
    installed = int(raw_version or 0)
    reasons: list[str] = []
    if installed < MIN_RUNTIME_SCHEMA_VERSION:
        reasons.append("schema_too_old")
    if installed > MAX_RUNTIME_SCHEMA_VERSION:
        reasons.append("schema_too_new")

    configured_role: str | None = None
    version_compatible = (
        MIN_RUNTIME_SCHEMA_VERSION <= installed <= MAX_RUNTIME_SCHEMA_VERSION
    )
    if version_compatible:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT role_name::text FROM {schema_ident}.schema_principal WHERE role_kind = %s",
                (expected_role_kind,),
            )
            row = cur.fetchone()
        if row is not None:
            configured_role = str(
                row[0] if not isinstance(row, dict) else next(iter(row.values()))
            )
        if configured_role is None:
            reasons.append("role_not_configured")
        elif current_user != configured_role:
            reasons.append("role_kind_mismatch")

    return Compatibility(
        schema=schema,
        domain_api_version=DOMAIN_API_VERSION,
        installed_schema_version=installed,
        minimum_schema_version=MIN_RUNTIME_SCHEMA_VERSION,
        maximum_schema_version=MAX_RUNTIME_SCHEMA_VERSION,
        current_role=current_user,
        expected_role_kind=expected_role_kind,
        configured_role=configured_role,
        compatible=not reasons,
        reasons=tuple(reasons),
    )


def require_runtime_compatibility(conn: Any, *, schema: str) -> Compatibility:
    result = check_compatibility(conn, schema=schema, expected_role_kind="runtime")
    if not result.compatible:
        reasons = ", ".join(result.reasons)
        raise SchemaCompatibilityError(
            f"central audit schema is incompatible: {reasons}"
        )
    return result


def _connect(dsn: str) -> Any:
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:  # pragma: no cover - exercised in minimal installs
        raise CentralSchemaError(
            "central schema commands require auditctl[central]"
        ) from exc
    try:
        return psycopg.connect(dsn, row_factory=dict_row)
    except Exception as exc:  # noqa: BLE001 - only the kind of error is kept
        kind = type(exc).__name__
    # Raised after the handler, so that the driver's error is not attached.
    raise CentralSchemaError(f"cannot connect to the central database ({kind})")


def _env_dsn(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise CentralSchemaError(
            "the environment variable named by --dsn-env is not set"
        )
    return value


class _Parser(argparse.ArgumentParser):
    """Usage errors name options, not values."""

    def error(self, message: str) -> NoReturn:
        # This one names only options of this command.
        if not message.startswith("the following arguments are required: "):
            message = "invalid arguments; run with --help"
        super().error(message)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="auditctl-central-schema")
    commands = parser.add_subparsers(dest="command", required=True)
    migrate_parser = commands.add_parser("migrate")
    migrate_parser.add_argument("--schema", default="audit")
    migrate_parser.add_argument("--migration-role", required=True)
    migrate_parser.add_argument("--runtime-role", required=True)
    migrate_parser.add_argument(
        "--target-version", type=int, default=CURRENT_SCHEMA_VERSION
    )
    migrate_parser.add_argument("--dsn-env", default="AUDITCTL_CENTRAL_MIGRATION_DSN")
    check_parser = commands.add_parser("check-compatibility")
    check_parser.add_argument("--schema", default="audit")
    check_parser.add_argument(
        "--expected-role-kind", choices=("runtime", "migration"), default="runtime"
    )
    check_parser.add_argument("--dsn-env", default="AUDITCTL_CENTRAL_RUNTIME_DSN")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except CentralSchemaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    dsn = _env_dsn(args.dsn_env)
    with _connect(dsn) as conn:
        if args.command == "migrate":
            result = migrate(
                conn,
                schema=args.schema,
                migration_role=args.migration_role,
                runtime_role=args.runtime_role,
                target_version=args.target_version,
            )
            print(json.dumps(asdict(result), sort_keys=True))
            return 0
        result = check_compatibility(
            conn, schema=args.schema, expected_role_kind=args.expected_role_kind
        )
        print(json.dumps(result.to_dict(), sort_keys=True))
        return 0 if result.compatible else 2
    raise AssertionError("unreachable")


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
