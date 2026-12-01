"""Integration: the verifier built as its own package checks packs without loading CEMAF (SPEC-31).

Real build, real subprocesses. The child process sees only the built sources (plus
the environment's third-party packages), and reports whether `cemaf` was imported.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tests.unit.run_evidence.conftest import sample_sealed_bytes, sample_signer

_REPOSITORY = Path(__file__).resolve().parents[2]
_STANDALONE = _REPOSITORY / "standalone" / "run-evidence-verifier"
_VECTORS = _REPOSITORY / "docs" / "run-evidence" / "v0.1" / "vectors.json"


def _builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "standalone_build_package", _STANDALONE / "build_package.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_with_only_the_built_package(
    *, project: Path, arguments: list[str]
) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "PYTHONPATH": str(project / "src")}
    return subprocess.run(  # noqa: S603 - fixed interpreter, test-controlled arguments
        [sys.executable, *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        cwd=project,
        env=environment,
    )


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _builder().build(out=tmp_path_factory.mktemp("standalone") / "project")


def test_the_built_package_passes_every_vector_without_loading_cemaf(project: Path) -> None:
    result = _run_with_only_the_built_package(
        project=project, arguments=[str(_STANDALONE / "check_vectors.py"), str(_VECTORS)]
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert " 0 mismatches; cemaf loaded: False" in result.stdout
    assert "34 vectors" in result.stdout


def test_the_command_runs_as_a_module_on_a_real_pack_file(project: Path, tmp_path: Path) -> None:
    pack_file = tmp_path / "run.evidence.json"
    key_file = tmp_path / "signer.pub"
    pack_file.write_bytes(sample_sealed_bytes())
    key_file.write_bytes(sample_signer().public_key)

    result = _run_with_only_the_built_package(
        project=project,
        arguments=["-m", "run_evidence_verifier", "verify", str(pack_file), "--public-key", str(key_file)],
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[0].split()[:2] == ["signature", "verified"]
    assert result.stdout.splitlines()[-1].split() == ["trusted", "yes"]


def test_no_built_module_imports_cemaf(project: Path) -> None:
    sources = sorted((project / "src" / "run_evidence_verifier").glob("*.py"))

    assert [source.name for source in sources] == [
        "__init__.py",
        "__main__.py",
        "command.py",
        "envelope.py",
        "format.py",
        "reading.py",
        "timestamp.py",
        "verify.py",
    ]
    for source in sources:
        text = source.read_text(encoding="utf-8")
        assert "import cemaf" not in text and "from cemaf" not in text, source.name
    assert 'requires-python = ">=3.11"' in (project / "pyproject.toml").read_text(encoding="utf-8")


def test_a_module_that_imports_the_rest_of_cemaf_stops_the_build() -> None:
    builder = _builder()

    with pytest.raises(builder.LeftoverImport, match="from_run.py imports cemaf"):
        builder.standalone_source(module="from_run")


def test_an_existing_directory_is_not_overwritten(tmp_path: Path) -> None:
    keep = tmp_path / "keep.txt"
    keep.write_text("mine", encoding="utf-8")

    with pytest.raises(FileExistsError):
        _builder().build(out=tmp_path)

    assert keep.read_text(encoding="utf-8") == "mine"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["keep.txt"]
