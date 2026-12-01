"""The evidence commands: check a pack file, or add a timestamp to one (SPEC-29, SPEC-30).

Imports only the standard library and sibling modules, so it also serves a verifier shipped on its own.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import sys
from collections.abc import Sequence
from datetime import timedelta
from enum import IntEnum
from pathlib import Path

from cemaf.run_evidence.envelope import ED25519_KEY_LENGTH, SealedPack
from cemaf.run_evidence.format import MalformedRunEvidence
from cemaf.run_evidence.verify import VerificationReport, verify_run_evidence

_SOURCE_SEPARATOR = "="


class ExitCode(IntEnum):
    TRUSTED = 0
    NOT_TRUSTED = 1
    UNREADABLE = 2


VERIFY_COMMAND = "verify"
TIMESTAMP_COMMAND = "timestamp"


class UnreadableInput(ValueError):
    """A file named on the command line could not be read or parsed."""


def read_public_key(*, path: Path) -> bytes:
    """Read 32 raw Ed25519 public key bytes, or their base64, from a file."""
    data = _read_file(path=path, role="public key")
    if len(data) == ED25519_KEY_LENGTH:
        return data
    try:
        decoded = base64.b64decode(data.strip(), validate=True)
    except (binascii.Error, ValueError) as error:
        raise UnreadableInput(f"public key file {path} is neither 32 raw bytes nor base64") from error
    if len(decoded) != ED25519_KEY_LENGTH:
        raise UnreadableInput(f"public key file {path} decodes to {len(decoded)} bytes, expected 32")
    return decoded


def read_sources(*, arguments: list[str]) -> dict[str, bytes]:
    """Read each SOURCE_ID=FILE argument, split at its last "=", into a mapping of source id to bytes."""
    sources: dict[str, bytes] = {}
    for argument in arguments:
        source_id, separator, file_name = argument.rpartition(_SOURCE_SEPARATOR)
        if not separator or not source_id or not file_name:
            raise UnreadableInput(f"--source expects SOURCE_ID=FILE, got {argument!r}")
        if source_id in sources:
            raise UnreadableInput(f"--source names {source_id!r} more than once")
        sources[source_id] = _read_file(path=Path(file_name), role=f"source {source_id!r}")
    return sources


def format_report(*, report: VerificationReport) -> str:
    """Render one line per finding, then the trusted verdict."""
    width = max(len(finding.check.value) for finding in report.findings)
    lines = [
        f"{finding.check.value:<{width}}  {finding.status.value:<11}  {finding.detail}"
        for finding in report.findings
    ]
    lines.append(f"{'trusted':<{width}}  {'yes' if report.trusted else 'no'}")
    return "\n".join(lines)


def verify_pack_file(
    *,
    pack_path: Path,
    public_key_path: Path,
    source_arguments: list[str],
    output_path: Path | None,
    as_json: bool,
    timestamp_certificates_path: Path | None = None,
    max_timestamp_delay_seconds: int | None = None,
) -> tuple[ExitCode, str]:
    """Verify a pack file and return the exit code with the text to print."""
    try:
        if max_timestamp_delay_seconds is not None and max_timestamp_delay_seconds < 0:
            raise UnreadableInput("--max-timestamp-delay must not be negative")
        report = verify_run_evidence(
            pack=_read_file(path=pack_path, role="pack"),
            public_key=read_public_key(path=public_key_path),
            sources=read_sources(arguments=source_arguments),
            output=None if output_path is None else _read_file(path=output_path, role="output"),
            timestamp_certificates=None
            if timestamp_certificates_path is None
            else _read_file(path=timestamp_certificates_path, role="timestamp certificates"),
            max_timestamp_delay=None
            if max_timestamp_delay_seconds is None
            else timedelta(seconds=max_timestamp_delay_seconds),
        )
    except UnreadableInput as error:
        return ExitCode.UNREADABLE, str(error)
    text = json.dumps(report.to_dict(), indent=2) if as_json else format_report(report=report)
    return (ExitCode.TRUSTED if report.trusted else ExitCode.NOT_TRUSTED), text


def timestamp_pack_file(
    *, pack_path: Path, authority_url: str, out_path: Path | None
) -> tuple[ExitCode, str]:
    """Add a timestamp from an RFC 3161 authority to a pack file; nothing is written unless it is granted."""
    try:
        sealed = SealedPack.from_json(data=_read_file(path=pack_path, role="pack"))
        from cemaf.run_evidence.timestamp import (  # noqa: PLC0415 - needs the optional timestamp extra
            Rfc3161TimestampAuthority,
            TimestampUnavailable,
            add_timestamp,
        )
    except (UnreadableInput, MalformedRunEvidence) as error:
        return ExitCode.UNREADABLE, f"pack file {pack_path} is not usable: {error}"
    except ImportError:
        return ExitCode.UNREADABLE, "timestamps need the timestamp extra (rfc3161-client)"
    try:
        anchored = add_timestamp(pack=sealed, authority=Rfc3161TimestampAuthority(url=authority_url))
    except (TimestampUnavailable, ValueError) as error:
        return ExitCode.UNREADABLE, f"no timestamp was added: {error}"
    target = pack_path if out_path is None else out_path
    try:
        target.write_bytes(anchored.to_json())
    except (OSError, ValueError) as error:
        return ExitCode.UNREADABLE, f"{target} could not be written: {error}"
    return ExitCode.TRUSTED, f"timestamp added: {target} now carries {len(anchored.timestamps)}"


def add_evidence_commands(*, parser: argparse.ArgumentParser) -> None:
    """Declare the verify and timestamp commands under a parser."""
    commands = parser.add_subparsers(dest="evidence_command")
    verify = commands.add_parser(
        VERIFY_COMMAND, help="Verify a pack file: exit 0 trusted, 1 not trusted, 2 a file could not be read"
    )
    verify.add_argument("pack", help="Run evidence pack file (DSSE envelope JSON)")
    verify.add_argument(
        "--public-key", required=True, help="File with the 32 raw Ed25519 public key bytes or their base64"
    )
    verify.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="SOURCE_ID=FILE",
        help="Bytes of one recorded source, to check its digest and quoted spans (repeatable)",
    )
    verify.add_argument("--output", help="File with the run output, to check against the subject digest")
    verify.add_argument(
        "--timestamp-certificates",
        metavar="PEMFILE",
        help="Certificates of the timestamp authority you trust, to check the pack's timestamps",
    )
    verify.add_argument(
        "--max-timestamp-delay",
        type=int,
        metavar="SECONDS",
        help="Fail the anchor when a timestamp is later than sealed_at by more than this",
    )
    verify.add_argument("--json", action="store_true", help="Print the report as JSON")
    stamp = commands.add_parser(
        TIMESTAMP_COMMAND, help="Add an RFC 3161 timestamp to a pack file: exit 0 written, 2 not written"
    )
    stamp.add_argument("pack", help="Run evidence pack file to timestamp")
    stamp.add_argument("--authority", required=True, metavar="URL", help="RFC 3161 timestamp authority")
    stamp.add_argument("--out", metavar="FILE", help="Write the timestamped pack here instead of in place")


def run_evidence_command(*, arguments: argparse.Namespace) -> int | None:
    """Run the chosen evidence command and print its result; None when no command was chosen."""
    command = getattr(arguments, "evidence_command", None)
    if command == VERIFY_COMMAND:
        exit_code, text = verify_pack_file(
            pack_path=Path(arguments.pack),
            public_key_path=Path(arguments.public_key),
            source_arguments=arguments.source,
            output_path=None if arguments.output is None else Path(arguments.output),
            as_json=arguments.json,
            timestamp_certificates_path=None
            if arguments.timestamp_certificates is None
            else Path(arguments.timestamp_certificates),
            max_timestamp_delay_seconds=arguments.max_timestamp_delay,
        )
    elif command == TIMESTAMP_COMMAND:
        exit_code, text = timestamp_pack_file(
            pack_path=Path(arguments.pack),
            authority_url=arguments.authority,
            out_path=None if arguments.out is None else Path(arguments.out),
        )
    else:
        return None
    stream = sys.stderr if exit_code is ExitCode.UNREADABLE else sys.stdout
    encoding = stream.encoding or "utf-8"
    print(text.encode(encoding, errors="backslashreplace").decode(encoding), file=stream)
    return int(exit_code)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for a verifier installed on its own."""
    parser = argparse.ArgumentParser(
        prog="run-evidence", description="Check a run evidence pack offline with only a public key"
    )
    add_evidence_commands(parser=parser)
    exit_code = run_evidence_command(arguments=parser.parse_args(argv))
    if exit_code is None:
        parser.print_help()
        return int(ExitCode.UNREADABLE)
    return exit_code


def _read_file(*, path: Path, role: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise UnreadableInput(f"{role} file {path} could not be read: {error.strerror}") from error
    except ValueError as error:
        raise UnreadableInput(f"{role} path is not a usable file name: {error}") from error
