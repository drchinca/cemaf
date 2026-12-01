"""The `cemaf evidence verify` command: check a pack file and print each finding (SPEC-29)."""

from __future__ import annotations

import base64
import binascii
import json
from enum import IntEnum
from pathlib import Path

from cemaf.run_evidence.envelope import ED25519_KEY_LENGTH
from cemaf.run_evidence.verify import VerificationReport, verify_run_evidence

_SOURCE_SEPARATOR = "="


class ExitCode(IntEnum):
    TRUSTED = 0
    NOT_TRUSTED = 1
    UNREADABLE = 2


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
) -> tuple[ExitCode, str]:
    """Verify a pack file and return the exit code with the text to print."""
    try:
        report = verify_run_evidence(
            pack=_read_file(path=pack_path, role="pack"),
            public_key=read_public_key(path=public_key_path),
            sources=read_sources(arguments=source_arguments),
            output=None if output_path is None else _read_file(path=output_path, role="output"),
        )
    except UnreadableInput as error:
        return ExitCode.UNREADABLE, str(error)
    text = json.dumps(report.to_dict(), indent=2) if as_json else format_report(report=report)
    return (ExitCode.TRUSTED if report.trusted else ExitCode.NOT_TRUSTED), text


def _read_file(*, path: Path, role: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as error:
        raise UnreadableInput(f"{role} file {path} could not be read: {error.strerror}") from error
    except ValueError as error:
        raise UnreadableInput(f"{role} path is not a usable file name: {error}") from error
