from __future__ import annotations

import json
import hashlib
import os
import shlex
import sqlite3
from difflib import get_close_matches
from datetime import datetime, timedelta, timezone
from pathlib import Path

import click

from . import __version__, db
from .ids import new_event_id
from .ndjson import ImportInputError, append_event, read_events, resolve_inputs
from .paths import resolve_audit_context, resolve_paths, shard_path
from .render import render_text
from .validation import (
    canonical_json,
    canonical_payload_json,
    observation_payload,
    parse_timestamp,
    parse_metadata,
    validate_event_object,
    validate_refs,
    validate_timestamp,
    with_observation_envelope,
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _open_db():
    paths = resolve_paths()
    conn = db.connect(paths.db_path)
    db.init_db(conn)
    return paths, conn


def _context_description(paths) -> str:
    cwd = Path.cwd().resolve()
    repo_root = paths.repo_root.resolve()
    if paths.source == "explicit-db":
        resolution = "env: AUDITCTL_DB"
    elif paths.source == "worktree-main":
        resolution = "worktree-main"
    elif cwd == repo_root:
        resolution = f"repo marker ({paths.source})"
    else:
        resolution = f"parent-walk from {cwd} ({paths.source})"
    return f"context: repo {paths.repo_id} · ledger {paths.db_path} · resolved via {resolution}"


def _relative_age(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


class AuditNotFound(click.ClickException):
    exit_code = 3

    def show(self, file=None) -> None:
        if file is None:
            file = click.get_text_stream("stderr")
        click.echo(f"error: {self.format_message()}", file=file)
        click.echo("  fix: auditctl status", file=file)


def _reconcile_shards_before_allocation(conn, shard_dir: Path) -> None:
    """Recover an NDJSON-ahead crash while holding the SQLite writer lock."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        input_paths = resolve_inputs(str(shard_dir)) if shard_dir.exists() else []
        for event in read_events(input_paths):
            db.insert_event_ignore(conn, event)
            db.observe_origin(conn, event)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


class AuditGroup(click.Group):
    """Click group with a task-oriented command map."""

    sections = (
        ("Start here", ("status",)),
        ("Daily", ("add",)),
        ("Inspect", ("list", "render")),
        ("Maintain", ("rebuild",)),
        ("Plumbing", ("semantic-replay", "source-preflight", "source-diagnostics", "index-source-preflight", "evidence-export", "evidence-verify")),
    )

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        commands = {name: self.get_command(ctx, name) for name in self.list_commands(ctx)}
        width = max((len(name) for name, command in commands.items() if command), default=0)
        for heading, names in self.sections:
            rows = [
                (name, commands[name].get_short_help_str())
                for name in names
                if name in commands and commands[name] is not None
            ]
            if rows:
                with formatter.section(heading):
                    formatter.write_dl(rows, col_max=width)
        listed = {name for _, names in self.sections for name in names}
        other_rows = [
            (name, commands[name].get_short_help_str())
            for name in commands
            if name not in listed and commands[name] is not None
        ]
        if other_rows:
            with formatter.section("Other"):
                formatter.write_dl(other_rows, col_max=width)

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        super().format_help(ctx, formatter)
        formatter.write_paragraph()
        formatter.write(
            "Examples:\n"
            "  auditctl status\n"
            "  auditctl list --limit 10\n"
            "  auditctl add --type decision --actor you --summary \"Chose an approach\"\n"
            "Run `auditctl <command> --help` for command options.\n"
        )

    def resolve_command(self, ctx: click.Context, args: list[str]):
        if args and self.get_command(ctx, args[0]) is None:
            suggestion = get_close_matches(args[0], self.list_commands(ctx), n=1, cutoff=0.55)
            if suggestion:
                raise click.UsageError(
                    f"unknown command '{args[0]}'; did you mean {suggestion[0]}?", ctx
                )
        return super().resolve_command(ctx, args)


@click.group(
    cls=AuditGroup,
    invoke_without_command=True,
    no_args_is_help=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
@click.version_option(version=__version__, prog_name="auditctl")
def cli() -> None:
    """Repo-local audit ledger for this repository."""
    if click.get_current_context().invoked_subcommand is None:
        click.echo(click.get_current_context().get_help())


@cli.command("status", short_help="Summarize this audit ledger")
@click.option("--json", "output_json", is_flag=True, help="Emit a versioned JSON object")
def status_cmd(output_json: bool) -> None:
    """Show the resolved ledger, recent activity and next commands."""
    try:
        context = resolve_audit_context()
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    now = datetime.now(timezone.utc)
    # A status read must not create the ledger or its parent directory.
    ledger_exists = context.index_path.exists()
    if ledger_exists:
        try:
            conn = db.connect(context.index_path)
            try:
                counts = conn.execute(
                    """SELECT type,
                              SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END) AS last_24h,
                              SUM(CASE WHEN ts >= ? THEN 1 ELSE 0 END) AS last_7d
                       FROM audit_event GROUP BY type ORDER BY type""",
                    (
                        (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                ).fetchall()
                total = int(conn.execute("SELECT COUNT(*) FROM audit_event").fetchone()[0])
                newest = conn.execute("SELECT MAX(ts) FROM audit_event").fetchone()[0]
            finally:
                conn.close()
        except (OSError, ValueError) as exc:
            raise click.ClickException(str(exc)) from exc
    else:
        counts, total, newest = [], 0, None

    now_text = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    shard_dir = context.artifacts_root / "_artifacts" / context.repo_id / "audit"
    shard_files = sorted(shard_dir.glob("events-*.ndjson")) if shard_dir.exists() else []
    shard_bytes = sum(path.stat().st_size for path in shard_files)
    shard_count: int | None = None
    if shard_bytes <= 8 * 1024 * 1024:
        try:
            shard_count = 0
            for path in shard_files:
                with path.open("rb") as shard:
                    shard_count += sum(1 for _ in shard)
        except OSError:
            shard_count = None

    rebuild = f"auditctl rebuild --from-ndjson {shlex.quote(str(shard_dir))} --dry-run"
    needs: list[str] = []
    if shard_count is not None and shard_count != total:
        if ledger_exists:
            needs.append(f"ledger drift: sqlite={total}, shards={shard_count}")
        else:
            needs.append(f"no sqlite index for {shard_count} shard event(s)")
        next_steps = [rebuild]
    elif not ledger_exists:
        next_steps = ["auditctl add --help"]
    else:
        next_steps = ["auditctl list --limit 10", "auditctl add --help"]

    if output_json:
        payload = {
            "schema": "auditctl.status/v1",
            "context": {
                "repo_id": context.repo_id,
                "repo_root": str(context.repo_root),
                "ledger_path": str(context.index_path),
                "ledger_exists": ledger_exists,
                "artifacts_root": str(context.artifacts_root),
                "resolution": context.resolution_source,
            },
            "needs_you": needs,
            "counts": {
                "last_24h": {row["type"]: row["last_24h"] for row in counts},
                "last_7d": {row["type"]: row["last_7d"] for row in counts},
            },
            "newest_event": (
                {
                    "ts": newest,
                    "age_seconds": max(0, int((now - parse_timestamp(newest)).total_seconds())),
                }
                if newest
                else None
            ),
            "drift": {
                "check": "line-count",
                "sqlite_events": total,
                "shard_events": shard_count,
                "state": (
                    "unknown"
                    if shard_count is None
                    else ("matched" if shard_count == total else "mismatch")
                ),
            },
            "generated_at": now_text,
            "next": next_steps,
        }
        click.echo(json.dumps(payload, sort_keys=True))
        return

    click.echo(
        f"context: repo {context.repo_id} · ledger {context.index_path} · "
        f"resolved via {context.resolution_source}"
    )
    if needs:
        click.echo(f"▲ needs you ({len(needs)})")
        for item in needs:
            click.echo(f"  ▲ {item}")
    elif not ledger_exists:
        click.echo("No ledger yet.")
    else:
        click.echo("Nothing needs you.")
    click.echo("In flight: none")
    if counts:
        click.echo("events by type (24h / 7d):")
        width = max(len(row["type"]) for row in counts)
        for row in counts:
            click.echo(f"  {row['type']:<{width}}  {row['last_24h']:>5} / {row['last_7d']:>5}")
    else:
        click.echo("events by type (24h / 7d): none")
    if newest:
        newest_age = (now - parse_timestamp(newest)).total_seconds()
        click.echo(f"newest event: {_relative_age(newest_age)} ({newest})")
    else:
        click.echo("newest event: none")
    if shard_count is None:
        click.echo(f"◌ shard/sqlite: check skipped ({len(shard_files)} shard(s), {shard_bytes} bytes)")
    else:
        state = "matched" if shard_count == total else f"drift: sqlite={total}, shards={shard_count}"
        click.echo(f"shard/sqlite line count: {state}")
    click.echo(f"events: {total}")
    for step in next_steps:
        click.echo(f"next: {step}")


def _scope(repository: str, workspace: str | None) -> dict[str, str | None]:
    return {"workspace_id": workspace, "authority_repo_uuid": repository}


@cli.command("evidence-export", short_help="Copy shards and cited artifacts into a set")
@click.option("--shard", "shards", type=click.Path(path_type=Path), multiple=True, required=True)
@click.option("--artifact", "artifacts", type=click.Path(path_type=Path), multiple=True)
@click.option("--stream", "streams", multiple=True, help="Origin stream that may be exported; repeat as needed")
@click.option("--include-streamless", is_flag=True, help="Admit records from before origin streams")
@click.option("--repository", required=True, help="Repository authority UUID that owns the set")
@click.option("--workspace", help="Workspace ID, where the deployment has workspaces")
@click.option("--expires-at", help="Refuse the artifact references from this UTC instant")
@click.option("--output", type=click.Path(path_type=Path), required=True, help="New directory")
def evidence_export_cmd(
    shards, artifacts, streams, include_streamless, repository, workspace, expires_at, output
) -> None:
    """Write a set that evidence-verify can check and rebuild can read in another place."""
    from .evidence import ArtifactSource, write_export

    try:
        digest = write_export(
            output,
            shards=shards,
            artifacts=[ArtifactSource(path, None, expires_at) for path in artifacts],
            streams=set(streams),
            scope=_scope(repository, workspace),
            now=datetime.now(timezone.utc),
            include_streamless=include_streamless,
        )
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps({"manifest_sha256": digest}))


@cli.command("evidence-verify", short_help="Check an exported evidence set")
@click.option("--set", "folder", type=click.Path(path_type=Path), required=True)
@click.option("--manifest-sha256", required=True, help="Digest that evidence-export printed")
@click.option("--repository", required=True, help="Repository authority UUID you may read")
@click.option("--workspace", help="Workspace ID, where the deployment has workspaces")
def evidence_verify_cmd(folder: Path, manifest_sha256: str, repository: str, workspace: str | None) -> None:
    """Check every byte of a set, then print its manifest."""
    from .evidence import verify_export

    try:
        manifest = verify_export(
            folder,
            manifest_sha256,
            scope=_scope(repository, workspace),
            now=datetime.now(timezone.utc),
        )
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(manifest, sort_keys=True))


@cli.command("source-preflight", short_help="Qualify a frozen source manifest")
@click.option(
    "--manifest",
    "manifest_path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    required=True,
    help="Explicit frozen source manifest",
)
@click.option(
    "--manifest-sha256",
    required=True,
    help="Externally recorded lowercase SHA-256 of the exact manifest bytes",
)
def source_preflight_cmd(manifest_path: Path, manifest_sha256: str) -> None:
    """Qualify an explicitly frozen source snapshot without opening the ledger database."""
    from .source_preflight import preflight

    try:
        report = preflight(manifest_path, manifest_sha256)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(report, sort_keys=True, ensure_ascii=False, allow_nan=False))


@cli.command("source-diagnostics", short_help="Diagnose frozen source incompatibilities")
@click.option("--manifest", "manifest_path", type=click.Path(path_type=Path), required=True)
@click.option("--manifest-sha256", required=True)
def source_diagnostics_cmd(manifest_path: Path, manifest_sha256: str) -> None:
    """Diagnose exact frozen bytes without qualifying them for import."""
    from .source_diagnostics import diagnose_manifest

    try:
        report = diagnose_manifest(manifest_path, manifest_sha256)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(report, sort_keys=True, ensure_ascii=False, allow_nan=False))


@cli.command("index-source-preflight", short_help="Inspect a frozen historical SQLite index")
@click.option("--snapshot", type=click.Path(path_type=Path), required=True)
@click.option("--sha256", "expected_sha256", required=True, help="External SHA-256 of exact snapshot bytes")
@click.option("--position", "positions", multiple=True, required=True, help="Explicit UUID:positive-sequence; repeat as needed")
def index_source_preflight_cmd(snapshot: Path, expected_sha256: str, positions: tuple[str, ...]) -> None:
    """Report index-only source coverage; never assert authored shard bytes."""
    from .index_source_preflight import parse_position, preflight

    try:
        report = preflight(snapshot, expected_sha256, [parse_position(value) for value in positions])
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(report, sort_keys=True, ensure_ascii=False, allow_nan=False))


@cli.command("index-source-material", short_help="Prepare private typed index-row material")
@click.option("--snapshot", type=click.Path(path_type=Path), required=True)
@click.option("--sha256", "expected_sha256", required=True, help="External SHA-256 of exact snapshot bytes")
@click.option("--position", "positions", multiple=True, required=True, help="Explicit UUID:positive-sequence; repeat as needed")
@click.option("--report", "report_path", type=click.Path(path_type=Path), required=True, help="Previously reviewed summary preflight report")
@click.option("--report-sha256", required=True, help="External SHA-256 of exact reviewed report bytes")
@click.option("--output", type=click.Path(path_type=Path), required=True, help="New file in an owned mode-0700 private directory")
def index_source_material_cmd(snapshot: Path, expected_sha256: str, positions: tuple[str, ...], report_path: Path, report_sha256: str, output: Path) -> None:
    """Write verified typed index rows privately, never authored line bytes."""
    from .index_source_material import prepare_material, write_private_material, IndexSourceMaterialError
    from .index_source_preflight import parse_position

    try:
        material = prepare_material(snapshot, expected_sha256, [parse_position(value) for value in positions], report_path, report_sha256)
        digest = write_private_material(output, material)
    except IndexSourceMaterialError as exc:
        raise click.ClickException(str(exc)) from exc
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise click.ClickException("private index source material refused") from exc
    click.echo(json.dumps({"material_sha256": digest}, sort_keys=True))


def _record_event(
    event: dict,
    *,
    interpretation_key: str | None = None,
    immutable_input_paths: tuple[Path, ...] = (),
) -> tuple[dict, object, Path, bool]:
    """Append with the existing local writer, optionally deduping semantic replay."""
    context = resolve_audit_context()
    event = {
        **event,
        "id": new_event_id(),
        "created_at": _now(),
        "resolved_context": context.as_record(Path.cwd()),
    }
    event = validate_event_object(event)
    ndjson_path = context.shard_for(event["ts"])

    for input_path in immutable_input_paths:
        try:
            aliases_output = os.path.samefile(ndjson_path, input_path)
        except OSError:
            aliases_output = False
        if aliases_output or os.path.normcase(os.path.realpath(ndjson_path)) == os.path.normcase(
            os.path.realpath(input_path)
        ):
            raise ValueError("replay destination shard aliases an immutable replay input")

    conn = db.connect(context.index_path)
    db.init_db(conn)
    try:
        _reconcile_shards_before_allocation(conn, ndjson_path.parent)
        conn.execute("BEGIN IMMEDIATE")
        if interpretation_key is not None:
            semantic = event["metadata"]["semantic_observation"]
            supersedes = semantic["supersedes"]
            if supersedes is not None:
                prior = db.find_semantic_observation_by_id(conn, supersedes)
                prior_metadata = prior.get("metadata") if prior is not None else None
                prior_semantic = (
                    prior_metadata.get("semantic_observation")
                    if isinstance(prior_metadata, dict)
                    else None
                )
                if (
                    not isinstance(prior_semantic, dict)
                    or prior_semantic.get("case_id") != semantic["case_id"]
                    or prior_semantic.get("work_ref") != semantic["work_ref"]
                    or type(prior_semantic.get("analysis_generation")) is not int
                    or prior_semantic["analysis_generation"] >= semantic["analysis_generation"]
                ):
                    raise click.ClickException(
                        "supersedes_conflict: prior event must be a lower-generation observation for the same case and work"
                    )
            matches = db.find_semantic_observations_by_key(conn, interpretation_key)
            if matches:
                conn.rollback()
                if len(matches) != 1:
                    raise click.ClickException(
                        "interpretation_key_conflict: multiple local observations already use this key"
                    )
                existing = matches[0]
                candidate_digest = hashlib.sha256(
                    canonical_payload_json(observation_payload(event)).encode("utf-8")
                ).hexdigest()
                existing_digest = hashlib.sha256(
                    canonical_payload_json(observation_payload(existing)).encode("utf-8")
                ).hexdigest()
                if existing_digest != candidate_digest:
                    raise click.ClickException(
                        "interpretation_key_conflict: key already has different content; use a new analysis_generation"
                    )
                return existing, context, context.shard_for(existing["ts"]), True

        origin_stream_id, origin_seq = db.allocate_origin(conn)
        event = validate_event_object(
            with_observation_envelope(
                event,
                origin_stream_id=origin_stream_id,
                origin_seq=origin_seq,
            )
        )
        db.insert_event(conn, event)
        try:
            append_event(ndjson_path, event)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                click.echo(
                    f"auditctl: sqlite rollback failed after NDJSON append failure; audit_event {event['id']} may be inconsistent",
                    err=True,
                )
            raise click.ClickException(str(exc)) from exc
        try:
            conn.commit()
        except Exception as exc:
            click.echo(
                "auditctl: sqlite commit failed after NDJSON append; run auditctl rebuild --from-ndjson",
                err=True,
            )
            raise click.ClickException(str(exc)) from exc
        return event, context, ndjson_path, False
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc
    finally:
        conn.close()


@cli.command("add", short_help="Record an audit event (writes the ledger)")
@click.option("--type", "type_", required=True, help="Audit event type")
@click.option("--actor", required=True, help="Actor responsible for the event")
@click.option("--summary", required=True, help="One-line event summary")
@click.option("--detail", default=None, help="Optional Markdown detail")
@click.option("--ref", "refs", multiple=True, help="Reference such as sha:<hash> or wi:<id>")
@click.option("--source", default="manual", show_default=True, help="Publisher source")
@click.option("--metadata", default=None, help="JSON object with publisher metadata")
@click.option("--ts", default=None, help="ISO UTC timestamp ending in Z")
@click.option("--json", "output_json", is_flag=True, default=False, help="Emit JSON")
def add_cmd(type_, actor, summary, detail, refs, source, metadata, ts, output_json) -> None:
    """Add one audit event to sqlite and today's NDJSON shard."""
    if type_ == "semantic.observation" or source == "semantic-consumer":
        raise click.ClickException("semantic.observation must use semantic-replay")
    try:
        timestamp = validate_timestamp(ts or _now())
        event = {
            "ts": timestamp,
            "type": type_,
            "actor": actor,
            "summary": summary,
            "detail": detail,
            "refs": validate_refs(list(refs)),
            "source": source,
            "metadata": parse_metadata(metadata),
        }
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        event, context, ndjson_path, _duplicate = _record_event(event)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    if output_json:
        click.echo(
            json.dumps(
                {
                    "id": event["id"],
                    "event_id": event["event_id"],
                    "origin_stream_id": event["origin_stream_id"],
                    "origin_seq": event["origin_seq"],
                    "ts": event["ts"],
                    "type": event["type"],
                    "source": event["source"],
                    "repo_id": context.repo_id,
                    "ndjson_path": str(ndjson_path),
                    "resolution_source": context.resolution_source,
                },
                sort_keys=True,
            )
        )
    else:
        click.echo(f"Added {event['id']} {event['type']} {event['source']} {event['ts']}")


@cli.command("semantic-replay", short_help="Verify and record a semantic result")
@click.option(
    "--manifest",
    "manifest_path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    required=True,
    help="Frozen Auditctl source snapshot manifest",
)
@click.option(
    "--manifest-sha256",
    required=True,
    help="Externally recorded lowercase SHA-256 of the exact manifest bytes",
)
@click.option(
    "--result",
    "result_path",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    required=True,
    help="Precomputed semantic-observation/v1 result from an out-of-process consumer",
)
@click.option(
    "--result-sha256",
    required=True,
    help="Externally recorded lowercase SHA-256 of the exact result bytes",
)
def semantic_replay_cmd(
    manifest_path: Path, manifest_sha256: str, result_path: Path, result_sha256: str
) -> None:
    """Verify and append one asynchronous semantic result against frozen sources."""
    from .semantic import build_event, interpretation_key, read_result, validate_result
    from .source_preflight import manifest_source_paths, preflight

    try:
        basis = preflight(manifest_path, manifest_sha256)
        source_paths = manifest_source_paths(manifest_path, manifest_sha256)
        result, actual_result_sha256 = read_result(result_path, result_sha256)
        result = validate_result(result, basis["manifest_sha256"])
        key = interpretation_key(result)
        event, context, ndjson_path, duplicate = _record_event(
            build_event(result, actual_result_sha256),
            interpretation_key=key,
            immutable_input_paths=(manifest_path, result_path, *source_paths),
        )
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(
        json.dumps(
            {
                "event_id": event["event_id"],
                "origin_stream_id": event["origin_stream_id"],
                "origin_seq": event["origin_seq"],
                "interpretation_key": key,
                "source_basis_ref": result["source_basis_ref"],
                "source_basis_sha256": result["source_basis_sha256"],
                "source_manifest_sha256": basis["manifest_sha256"],
                "result_sha256": actual_result_sha256,
                "basis_qualification": basis["qualification"],
                "duplicate": duplicate,
                "ndjson_path": str(ndjson_path),
                "repo_id": context.repo_id,
            },
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        )
    )


@cli.command("list", short_help="List audit events newest first")
@click.option("--type", "type_", default=None, help="Filter by event type")
@click.option("--source", default=None, help="Filter by source")
@click.option("--since", default=None, help="Inclusive ISO UTC lower bound")
@click.option("--until", default=None, help="Inclusive ISO UTC upper bound")
@click.option("--limit", type=int, default=50, show_default=True, help="Maximum events to return")
@click.option(
    "--json",
    "output_json",
    is_flag=True,
    default=False,
    help="Emit the existing event-array JSON format",
)
@click.option("--attribution-overlay", type=click.Path(path_type=Path), multiple=True,
              help="Explicit verified attribution overlay; repeat for protected tails")
@click.option("--attribution-source", multiple=True, metavar="SOURCE_ID=PATH",
              help="Explicit frozen source snapshot; repeat for verified copies")
@click.option("--attributed-repo", default=None, help="Filter explicitly mapped repository in snapshot mode")
def list_cmd(type_, source, since, until, limit, output_json, attribution_overlay,
             attribution_source, attributed_repo) -> None:
    """List audit events newest first; --type accepts a full event type."""
    if attribution_overlay or attribution_source or attributed_repo is not None:
        from .attribution_listing import AttributionListingError, list_snapshots

        try:
            if not output_json:
                raise AttributionListingError("snapshot attribution requires --json")
            if since:
                validate_timestamp(since)
            if until:
                validate_timestamp(until)
            report = list_snapshots(attribution_overlay, attribution_source,
                                    attributed_repo=attributed_repo, type_=type_, source=source,
                                    since=since, until=until, limit=limit)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(json.dumps(report, sort_keys=True))
        return
    try:
        if since:
            validate_timestamp(since)
        if until:
            validate_timestamp(until)
        paths, conn = _open_db()
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    type_exists = None
    try:
        events = db.query_events(conn, type_=type_, source=source, since=since, until=until, limit=limit)
        if type_ is not None:
            type_exists = conn.execute(
                "SELECT 1 FROM audit_event WHERE type = ? LIMIT 1", (type_,)
            ).fetchone()
    finally:
        conn.close()
    if output_json:
        click.echo(json.dumps(events, sort_keys=True))
        return
    click.echo(_context_description(paths))
    if not events:
        if type_ is not None:
            if type_exists is None:
                raise AuditNotFound(
                    f"no audit events found for type {type_!r}; run `auditctl status` to see recent types"
                )
        click.echo("No audit events found.")
        return
    type_width = max(len("TYPE"), *(len(str(event["type"])) for event in events))
    source_width = max(len("SOURCE"), *(len(str(event["source"])) for event in events))
    actor_width = max(len("ACTOR"), *(len(str(event["actor"])) for event in events))
    click.echo(f"{'TS':20}  {'ID':29}  {'TYPE':{type_width}}  {'SOURCE':{source_width}}  {'ACTOR':{actor_width}}  SUMMARY")
    for event in events:
        click.echo(
            f"{event['ts']:20}  {event['id']:29}  {event['type']:{type_width}}  "
            f"{event['source']:{source_width}}  {event['actor']:{actor_width}}  {event['summary']}"
        )


@cli.command("render", short_help="Render audit events chronologically")
@click.option("--since", default=None, help="Inclusive ISO UTC lower bound")
@click.option("--until", default=None, help="Inclusive ISO UTC upper bound")
@click.option("--type", "type_", default=None, help="Filter by full event type")
@click.option("--source", default=None, help="Filter by publisher source")
@click.option(
    "--format",
    "format_",
    type=click.Choice(["text", "ndjson"]),
    default="text",
    show_default=True,
    help="Rendered output format",
)
@click.option("--limit", type=int, default=None, help="Maximum events to render")
def render_cmd(since, until, type_, source, format_, limit) -> None:
    """Render audit events chronologically."""
    try:
        if since:
            validate_timestamp(since)
        if until:
            validate_timestamp(until)
        _, conn = _open_db()
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    try:
        events = db.query_events(
            conn,
            type_=type_,
            source=source,
            since=since,
            until=until,
            limit=limit,
            ascending=True,
        )
    finally:
        conn.close()
    if format_ == "ndjson":
        for event in events:
            click.echo(canonical_json(event))
    else:
        rendered = render_text(events)
        if rendered:
            click.echo(rendered)


def _index_only_message(index_only, *, shard_count: int, shard_events: int) -> str:
    """Say exactly what is missing, so the operator can find the publisher."""

    sources = sorted({str(event.get("source") or "unknown") for event in index_only})
    dates = sorted({str(event.get("ts") or "")[:10] for event in index_only})
    sample = ", ".join(str(event["id"]) for event in index_only[:3])
    return (
        f"rebuild rejected [index_only_events]: the index holds {len(index_only)} "
        f"event(s) that no shard carries, so rebuilding from "
        f"{shard_count} shard(s) / {shard_events} event(s) would drop them.\n"
        f"  sources: {', '.join(sources)}\n"
        f"  dates:   {', '.join(dates)}\n"
        f"  first:   {sample}\n"
        "Shards are authoritative: find the publisher that indexed without "
        "appending and re-emit, or pass --allow-index-only to accept the loss."
    )


_DAMAGED_LEDGER_HINT = (
    "If the ledger file is damaged, stop its writers, move it and any -wal and -shm "
    "files beside it to another directory, and run rebuild again. Rows that no shard "
    "carries then exist only in the moved files. Keep them: shards with records from "
    "before origin_seq may not be enough to rebuild from."
)
_LEDGER_NEEDED_HINT = (
    "There is no ledger to read, and these shards do not hold its whole numbered stream. "
    "Shards alone cannot rebuild it. If you moved the ledger aside, put it back or "
    "restore a backup. Nothing was changed."
)
_REBUILD_HINTS = {
    "backup_failed": "The backup beside the ledger could not be written. Nothing was changed.",
    "destination_not_a_ledger": (
        "The file is a database of another application. Check AUDITCTL_DB. Nothing was changed."
    ),
    "destination_unreadable": "SQLite could not read the ledger. Nothing was changed.",
    "destination_unwritable": (
        "SQLite could not write the ledger or its backup, for example because the disk "
        "is full or the file is read-only. Nothing was changed."
    ),
}


def _rebuild_rejection(exc: ImportInputError | db.ImportValidationError) -> click.ClickException:
    message = f"rebuild rejected [{exc.code}]"
    if isinstance(exc, ImportInputError):
        message += f": {exc.location}"
    if getattr(exc, "damaged", False):
        message += f"\n{_DAMAGED_LEDGER_HINT}"
    elif getattr(exc, "ledger_needed", False):
        message += f"\n{_LEDGER_NEEDED_HINT}"
    elif exc.code in _REBUILD_HINTS:
        message += f"\n{_REBUILD_HINTS[exc.code]}"
    return click.ClickException(message)


@cli.command("rebuild", short_help="Rebuild sqlite from NDJSON shards")
@click.option("--from-ndjson", "from_ndjson", required=True, help="Shard file, directory, or glob")
@click.option("--replace", is_flag=True, default=False, help="Replace current sqlite db after creating a backup")
@click.option("--dry-run", is_flag=True, default=False, help="Validate only")
@click.option(
    "--allow-index-only",
    is_flag=True,
    default=False,
    help="Proceed even though the index holds events no shard carries (they are lost)",
)
def rebuild_cmd(from_ndjson, replace, dry_run, allow_index_only) -> None:
    """Rebuild sqlite from NDJSON shards."""
    try:
        paths = resolve_paths()
        input_paths = resolve_inputs(from_ndjson)
        if not input_paths:
            raise ValueError("no NDJSON shards matched")
        events = list(read_events(input_paths))
        # Coverage is a separate question from validity.  The batch validation
        # only inspects ids the batch names, so a shard that was never written
        # -- or a publisher that indexed without appending -- passes it while
        # the rebuild silently drops those events.  It is computed first because
        # those same events left holes in the sequence, and continuity may only
        # skip a hole the caller has explicitly accepted.
        index_only = db.index_only_events(paths.db_path, events)
        accepted_missing_seqs = frozenset(
            event["origin_seq"]
            for event in index_only
            if allow_index_only and event.get("origin_seq") is not None
        )
        # This is intentionally before --replace moves the current DB.  A rejected
        # batch is read-only with respect to its source, destination, and cursor.
        db.validate_import_batch(
            paths.db_path,
            events,
            against_existing=not replace,
            accepted_missing_seqs=accepted_missing_seqs,
        )
    except (ImportInputError, db.ImportValidationError) as exc:
        raise _rebuild_rejection(exc) from exc
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc

    if index_only and not allow_index_only:
        raise click.ClickException(
            _index_only_message(index_only, shard_count=len(input_paths), shard_events=len(events))
        )

    if dry_run:
        summary = f"Validated {len(input_paths)} shard(s): {len(events)} event(s)."
        if index_only:
            summary += f" WARNING: {len(index_only)} index-only event(s) will be lost."
        click.echo(summary)
        return

    try:
        if replace:
            imported, skipped = db.replace_events(
                paths.db_path,
                events,
                accepted_missing_seqs,
                accepted_index_only_ids=frozenset(event["id"] for event in index_only),
                stamp=_now().replace(":", "").replace("-", ""),
            )
        else:
            conn = db.connect(paths.db_path)
            try:
                db.init_db(conn)
                imported, skipped = db.import_events(conn, events, accepted_missing_seqs)
            finally:
                conn.close()
    except db.ImportValidationError as exc:
        raise _rebuild_rejection(exc) from exc
    except sqlite3.DatabaseError as exc:
        raise _rebuild_rejection(db.ledger_error(exc, "destination_unwritable")) from exc
    message = f"Rebuilt audit db from {len(input_paths)} shard(s): {imported} imported, {skipped} skipped."
    if index_only:
        message += f" {len(index_only)} index-only event(s) were discarded on request."
    click.echo(message)


if __name__ == "__main__":
    cli()
