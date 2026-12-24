"""A failed connection is reported without anything the driver says about it."""
from __future__ import annotations

import logging
import traceback

import pytest

from auditctl import central_schema
from auditctl.validation import with_observation_envelope
from auditctl.vuoro_adapter import VuoroAuditAdapter

psycopg = pytest.importorskip("psycopg")

# Made up. Each one is read differently by a URI or a key=value parser.
PASSWORDS = [
    "zQ7%kWv9pLmX", "zQ7kWv9pLmX%", "zQ7k@Wv9pLmX", "zQ7k/Wv9pLmX", "zQ7k:Wv9@pLmX",
    "zQ7k'Wv9pLmX", "zQ7k Wv9pLmX", "zQ7k#Wv9pLmX", "zQ7k?Wv9pLmX", "zQ7k@[Wv9pLmX",
    "zQ7k\\Wv9pLmX", "zQ7k\nWv9pLmX", "zQ7k=Wv9pLmX", "zQ7k\u00e5Wv9pLmX",
]
FORMS = [
    "postgresql://auditor:{}@127.0.0.1:1/audit?connect_timeout=2",
    "host=127.0.0.1 port=1 connect_timeout=2 user=auditor password={} dbname=audit",
    "host=127.0.0.1 port=1 connect_timeout=2 user=auditor password='{}' dbname=audit",
]
CASES = [(password, form.format(password)) for password in PASSWORDS for form in FORMS]
COMMANDS = [
    ["migrate", "--migration-role", "m", "--runtime-role", "r"],
    ["check-compatibility"],
]


def fragments(password: str, text: str) -> set[str]:
    pieces = {password[at : at + 4] for at in range(len(password) - 3)}
    return {piece for piece in pieces if piece in text or repr(piece)[1:-1] in text}


def everything(exc: BaseException) -> str:
    """The error as printed, and the errors attached to it even if not printed."""
    text = "".join(traceback.format_exception(exc)) + repr(exc)
    for attached in (exc.__cause__, exc.__context__):
        if attached is not None:
            text += everything(attached)
    return text


OBSERVATION = with_observation_envelope(
    {
        "id": "ad:01ARZ3NDEKTSV4RRFFQ69G5FAV", "ts": "2026-07-21T12:00:00Z", "type": "t",
        "actor": "a", "summary": "s", "detail": None, "refs": [], "source": "x", "metadata": {},
        "created_at": "2026-07-21T12:00:01Z",
    },
    origin_stream_id="00000000-0000-4000-8000-000000000001",
    origin_seq=1,
)


class Rejected(Exception):
    pass


def test_the_cases_are_awkward_for_the_driver() -> None:
    """Control: without it the tests below could pass on harmless values."""
    awkward = 0
    for password, dsn in CASES:
        with pytest.raises(psycopg.Error) as caught:
            psycopg.connect(dsn)
        awkward += bool(fragments(password, str(caught.value)))
    assert awkward >= 5


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: command[0])
def test_schema_commands(command, monkeypatch, capsys) -> None:
    for password, dsn in CASES:
        monkeypatch.setenv("TEST_DSN", dsn)
        assert central_schema.main([*command, "--dsn-env", "TEST_DSN"]) == 1
        output = capsys.readouterr()
        assert output.out == ""
        assert output.err.startswith("error: cannot connect to the central database (")
        assert not fragments(password, output.err)

        with pytest.raises(central_schema.CentralSchemaError) as caught:
            central_schema._connect(dsn)
        assert not fragments(password, everything(caught.value))


@pytest.mark.parametrize("command", COMMANDS, ids=lambda command: command[0])
def test_unset_variable_is_not_named(command, capsys) -> None:
    for password, dsn in CASES:
        assert central_schema.main([*command, "--dsn-env", dsn]) == 1
        assert not fragments(password, capsys.readouterr().err)


@pytest.mark.parametrize(
    "arguments",
    [
        ["{}"],
        ["--dsn-env", "{}", "migrate"],
        ["--dsn={}", "migrate"],
        ["--{}"],
        ["migrate", "{}"],
        ["migrate", "--help={}"],
        ["migrate", "--{}"],
        ["migrate", "--target-version", "{}"],
        ["migrate", "--target-version={}"],
        ["migrate", "--migration-role", "m", "--runtime-role", "r", "{}"],
        ["migrate", "--migration-role", "m", "--runtime-role", "r", "--password", "{}"],
        ["check-compatibility", "{}"],
        ["check-compatibility", "--expected-role-kind", "{}"],
        ["check-compatibility", "--expected-role-kind={}"],
        ["check-compatibility", "--s={}", "--{}"],
    ],
    ids=" ".join,
)
def test_misplaced_values_are_not_repeated(arguments, capsys, monkeypatch) -> None:
    monkeypatch.delenv("AUDITCTL_CENTRAL_MIGRATION_DSN", raising=False)
    monkeypatch.delenv("AUDITCTL_CENTRAL_RUNTIME_DSN", raising=False)
    for password, dsn in CASES:
        with pytest.raises(SystemExit) as caught:
            central_schema.main([argument.format(dsn) for argument in arguments])
        output = capsys.readouterr()
        assert caught.value.code == 2
        assert "error: " in output.err
        assert not fragments(password, output.out + output.err)


def test_missing_options_are_still_named(capsys) -> None:
    with pytest.raises(SystemExit):
        central_schema.main(["migrate", "--migration-role", "m"])
    assert "arguments are required: --runtime-role" in capsys.readouterr().err


def test_names_are_refused_without_their_value(monkeypatch) -> None:
    """The names are checked before the first statement, so no database is needed."""
    for password, dsn in CASES:
        for names in ({"schema": dsn}, {"migration_role": dsn}, {"runtime_role": dsn}):
            arguments = {"schema": "audit", "migration_role": "m", "runtime_role": "r", **names}
            with pytest.raises(ValueError) as caught:
                central_schema.migrate(None, **arguments)
            assert not fragments(password, everything(caught.value))


def test_any_kind_of_error_while_connecting(monkeypatch, capsys) -> None:
    def refuse(dsn, **_):
        raise ValueError(f"cannot read {dsn}")

    monkeypatch.setattr(psycopg, "connect", refuse)
    monkeypatch.setenv("TEST_DSN", CASES[0][1])
    assert central_schema.main(["check-compatibility", "--dsn-env", "TEST_DSN"]) == 1
    assert capsys.readouterr().err == "error: cannot connect to the central database (ValueError)\n"


@pytest.mark.parametrize("opens", ["in the factory", "on enter"])
@pytest.mark.parametrize("raised", ["driver", ValueError])
def test_adapter_operations(opens, raised, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    stream = "00000000-0000-4000-8000-000000000001"

    class Context:
        idempotency_key = "key"

    for password, dsn in CASES:

        def connect():
            if raised is ValueError:
                raise ValueError(f"port could not be read from {dsn}")
            return psycopg.connect(dsn)

        class Opens:
            def __enter__(self):
                return connect()

            def __exit__(self, *_):
                raise AssertionError("a connection that never opened was closed")

        adapter = VuoroAuditAdapter(
            connection_factory=connect if opens == "in the factory" else Opens,
            rejection_factory=lambda code, message, status: Rejected(code, message, status),
        )
        for call in (
            lambda: adapter.submit_observation({"observation": OBSERVATION}, Context()),
            lambda: adapter.lookup_receipt({"event_id": "ad:01ARZ3NDEKTSV4RRFFQ69G5FAV"}, None),
            lambda: adapter.read_observations({}, None),
            lambda: adapter.stream_status({"origin_stream_id": stream}, None),
            adapter.compatibility,
        ):
            with pytest.raises(Rejected) as caught:
                call()
            assert caught.value.args[0] == "audit-database-unavailable"
            assert caught.value.args[2] == 503
            assert not fragments(password, everything(caught.value))
        assert not fragments(password, caplog.text)


@pytest.mark.parametrize("swallows", [False, True])
@pytest.mark.parametrize("error", [KeyError("later"), KeyboardInterrupt()], ids=["error", "interrupt"])
def test_adapter_closes_the_connection_and_keeps_later_errors(swallows, error) -> None:
    seen = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, kind, value, trace):
            seen.append((kind, value, trace is not None))
            return swallows

    adapter = VuoroAuditAdapter(connection_factory=Connection)
    with adapter._connection() as conn:
        assert isinstance(conn, Connection)
    assert seen.pop() == (None, None, False)
    if swallows:
        with adapter._connection():
            raise error
    else:
        with pytest.raises(type(error)) as caught:
            with adapter._connection():
                raise error
        assert caught.value is error
    assert seen == [(type(error), error, True)]


def test_a_driver_error_during_an_operation_is_not_repeated(monkeypatch) -> None:
    said = "zQ7kWv9pLmX"
    closed = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, kind, *_):
            closed.append(kind)

    def fails(*_args, **_kwargs):
        raise psycopg.OperationalError(f"the server said {said}")

    for name in (
        "ingest_observation", "get_receipt", "list_observations", "get_stream_status", "check_compatibility"
    ):
        monkeypatch.setattr(f"auditctl.vuoro_adapter.{name}", fails)
    adapter = VuoroAuditAdapter(
        connection_factory=Connection,
        rejection_factory=lambda code, message, status: Rejected(code, message, status),
    )

    class Context:
        idempotency_key = "key"

    reading = "the audit database did not complete the request (OperationalError)"
    storing = "the submission may have been stored; send the same record again (OperationalError)"
    for text, call in (
        (storing, lambda: adapter.submit_observation({"observation": OBSERVATION}, Context())),
        (reading, lambda: adapter.lookup_receipt({"event_id": OBSERVATION["id"]}, None)),
        (reading, lambda: adapter.read_observations({}, None)),
        (reading, lambda: adapter.stream_status({"origin_stream_id": OBSERVATION["origin_stream_id"]}, None)),
        (reading, lambda: adapter.schema_compatibility({}, None)),
    ):
        with pytest.raises(Rejected) as caught:
            call()
        assert caught.value.args == ("audit-database-unavailable", text, 503)
        assert not fragments(said, everything(caught.value))
    assert closed == [psycopg.OperationalError] * 5
