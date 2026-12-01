"""SPEC-29: the `cemaf evidence verify` command on real pack and key files."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path

import pytest

from cemaf.cli import main
from cemaf.run_evidence import SealedPack
from cemaf.run_evidence.command import main as evidence_main
from cemaf.run_evidence.command import read_sources
from tests.unit.run_evidence.conftest import (
    CERTIFICATES,
    OUTPUT,
    RECORDED_TIMESTAMP,
    SOURCE_A,
    SOURCE_B,
    anchored_pack,
    sample_sealed_bytes,
    sample_signer,
)


def _run(*, monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["cemaf", "evidence", "verify", *arguments])
    with pytest.raises(SystemExit) as exit_info:
        main()
    return int(exit_info.value.code)


@pytest.fixture
def pack_file(tmp_path: Path) -> Path:
    path = tmp_path / "run.evidence.json"
    path.write_bytes(sample_sealed_bytes())
    return path


@pytest.fixture
def key_file(tmp_path: Path) -> Path:
    path = tmp_path / "signer.pub"
    path.write_bytes(sample_signer().public_key)
    return path


def test_a_good_pack_exits_zero_and_prints_every_finding(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pack_file: Path, key_file: Path
) -> None:
    code = _run(monkeypatch=monkeypatch, arguments=[str(pack_file), "--public-key", str(key_file)])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert lines[0].split()[:2] == ["signature", "verified"]
    assert lines[3].split()[:2] == ["source_bytes", "not_checked"]
    assert lines[-1].split() == ["trusted", "yes"]


def test_sources_and_output_files_are_checked(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    pack_file: Path,
    key_file: Path,
) -> None:
    (tmp_path / "a.txt").write_bytes(SOURCE_A)
    (tmp_path / "b.txt").write_bytes(SOURCE_B)
    (tmp_path / "out.txt").write_bytes(OUTPUT)

    code = _run(
        monkeypatch=monkeypatch,
        arguments=[
            str(pack_file),
            "--public-key",
            str(key_file),
            "--source",
            f"doc-a={tmp_path / 'a.txt'}",
            "--source",
            f"doc-b={tmp_path / 'b.txt'}",
            "--output",
            str(tmp_path / "out.txt"),
            "--json",
        ],
    )

    report = json.loads(capsys.readouterr().out)
    statuses = {finding["check"]: finding["status"] for finding in report["findings"]}
    assert code == 0
    assert report["trusted"] is True
    assert statuses["source_bytes"] == "verified"
    assert statuses["output"] == "verified"


def test_a_tampered_pack_exits_one_and_says_the_signature_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pack_file: Path, key_file: Path
) -> None:
    sealed = SealedPack.from_json(data=pack_file.read_bytes())
    edited = SealedPack(
        payload_type=sealed.payload_type,
        payload=sealed.payload.replace(b'"cited":2', b'"cited":1'),
        signatures=sealed.signatures,
    )
    pack_file.write_bytes(edited.to_json())

    code = _run(monkeypatch=monkeypatch, arguments=[str(pack_file), "--public-key", str(key_file)])

    lines = capsys.readouterr().out.splitlines()
    assert code == 1
    assert lines[0].split()[:2] == ["signature", "failed"]
    assert lines[-1].split() == ["trusted", "no"]


def test_a_changed_source_file_exits_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pack_file: Path, key_file: Path
) -> None:
    (tmp_path / "a.txt").write_bytes(b"The cap is 90 units per day.")

    code = _run(
        monkeypatch=monkeypatch,
        arguments=[str(pack_file), "--public-key", str(key_file), "--source", f"doc-a={tmp_path / 'a.txt'}"],
    )

    assert code == 1


def test_a_base64_public_key_file_is_accepted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pack_file: Path
) -> None:
    key_file = tmp_path / "signer.pub.b64"
    key_file.write_bytes(base64.b64encode(sample_signer().public_key) + b"\n")

    assert _run(monkeypatch=monkeypatch, arguments=[str(pack_file), "--public-key", str(key_file)]) == 0


@pytest.mark.parametrize(
    "arguments",
    [
        ["missing.json", "--public-key", "{key}"],
        ["{pack}", "--public-key", "missing.pub"],
        ["{pack}", "--public-key", "{key}", "--source", "doc-a"],
        ["{pack}", "--public-key", "{key}", "--source", "doc-a=missing.txt"],
        ["{pack}", "--public-key", "{key}", "--source", "doc-a={pack}", "--source", "doc-a={key}"],
        ["{pack}", "--public-key", "{key}", "--source", "=file"],
        ["{pack}", "--public-key", "{pack}"],
    ],
)
def test_an_unreadable_input_exits_two(
    monkeypatch: pytest.MonkeyPatch, pack_file: Path, key_file: Path, arguments: list[str]
) -> None:
    filled = [argument.format(pack=pack_file, key=key_file) for argument in arguments]

    assert _run(monkeypatch=monkeypatch, arguments=filled) == 2


def test_an_unreadable_input_is_reported_on_standard_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pack_file: Path
) -> None:
    code = _run(monkeypatch=monkeypatch, arguments=[str(pack_file), "--public-key", "missing.pub"])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "public key file" in captured.err


def test_a_source_id_may_contain_an_equals_sign(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(SOURCE_A)

    assert read_sources(arguments=[f"kb://doc?rev=7={tmp_path / 'a.txt'}"]) == {"kb://doc?rev=7": SOURCE_A}


def test_a_pack_that_is_not_an_envelope_is_not_trusted_rather_than_unreadable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pack_file: Path, key_file: Path
) -> None:
    pack_file.write_bytes(b"{")

    code = _run(monkeypatch=monkeypatch, arguments=[str(pack_file), "--public-key", str(key_file)])

    assert code == 1
    assert capsys.readouterr().out.splitlines()[0].split()[:2] == ["signature", "failed"]


@pytest.fixture
def anchored_file(tmp_path: Path) -> Path:
    path = tmp_path / "anchored.evidence.json"
    path.write_bytes(anchored_pack().to_json())
    return path


@pytest.fixture
def certificates_file(tmp_path: Path) -> Path:
    path = tmp_path / "authority.pem"
    path.write_bytes(CERTIFICATES)
    return path


def test_timestamp_certificates_verify_the_anchor_on_the_command_line(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    anchored_file: Path,
    key_file: Path,
    certificates_file: Path,
) -> None:
    code = _run(
        monkeypatch=monkeypatch,
        arguments=[
            str(anchored_file),
            "--public-key",
            str(key_file),
            "--timestamp-certificates",
            str(certificates_file),
        ],
    )

    anchor = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("anchor"))
    assert code == 0
    assert anchor.split()[1] == "verified"
    assert RECORDED_TIMESTAMP["captured_time"] in anchor


def test_a_timestamp_later_than_the_allowed_delay_exits_one(
    monkeypatch: pytest.MonkeyPatch, anchored_file: Path, key_file: Path, certificates_file: Path
) -> None:
    arguments = [
        str(anchored_file),
        "--public-key",
        str(key_file),
        "--timestamp-certificates",
        str(certificates_file),
    ]

    assert _run(monkeypatch=monkeypatch, arguments=[*arguments, "--max-timestamp-delay", "86400"]) == 0
    assert _run(monkeypatch=monkeypatch, arguments=[*arguments, "--max-timestamp-delay", "3600"]) == 1
    assert _run(monkeypatch=monkeypatch, arguments=[*arguments, "--max-timestamp-delay", "-1"]) == 2


def _run_timestamp(*, monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["cemaf", "evidence", "timestamp", *arguments])
    with pytest.raises(SystemExit) as exit_info:
        main()
    return int(exit_info.value.code)


def test_an_unreachable_authority_exits_two_and_leaves_the_pack_file_untouched(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pack_file: Path
) -> None:
    before = pack_file.read_bytes()

    code = _run_timestamp(
        monkeypatch=monkeypatch, arguments=[str(pack_file), "--authority", "http://127.0.0.1:9/timestamp"]
    )

    assert code == 2
    assert "no timestamp was added" in capsys.readouterr().err
    assert pack_file.read_bytes() == before


@pytest.mark.parametrize("authority", ["file:///etc/passwd", "not a url"])
def test_an_authority_that_is_not_an_http_address_exits_two(
    monkeypatch: pytest.MonkeyPatch, pack_file: Path, authority: str
) -> None:
    assert _run_timestamp(monkeypatch=monkeypatch, arguments=[str(pack_file), "--authority", authority]) == 2


def test_a_file_that_is_not_a_pack_cannot_be_timestamped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    not_a_pack = tmp_path / "notes.json"
    not_a_pack.write_bytes(b"{}")

    code = _run_timestamp(
        monkeypatch=monkeypatch, arguments=[str(not_a_pack), "--authority", "http://127.0.0.1:9/timestamp"]
    )

    assert code == 2
    assert "is not usable" in capsys.readouterr().err


def test_the_standalone_entry_point_verifies_and_returns_the_exit_code(
    capsys: pytest.CaptureFixture[str], pack_file: Path, key_file: Path
) -> None:
    assert evidence_main(["verify", str(pack_file), "--public-key", str(key_file)]) == 0
    assert capsys.readouterr().out.splitlines()[-1].split() == ["trusted", "yes"]
    assert evidence_main([]) == 2


@pytest.mark.skipif(
    os.environ.get("CEMAF_LIVE_TIMESTAMP") != "1",
    reason="set CEMAF_LIVE_TIMESTAMP=1 to call a public authority",
)
def test_the_timestamp_command_adds_a_timestamp_from_a_public_authority(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pack_file: Path, key_file: Path, certificates_file: Path
) -> None:
    out_file = tmp_path / "anchored.json"

    code = _run_timestamp(
        monkeypatch=monkeypatch,
        arguments=[
            str(pack_file),
            "--authority",
            RECORDED_TIMESTAMP["authority_url"],
            "--out",
            str(out_file),
        ],
    )

    assert code == 0
    assert len(SealedPack.from_json(data=out_file.read_bytes()).timestamps) == 1
    assert (
        _run(
            monkeypatch=monkeypatch,
            arguments=[
                str(out_file),
                "--public-key",
                str(key_file),
                "--timestamp-certificates",
                str(certificates_file),
            ],
        )
        == 0
    )
