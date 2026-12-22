"""Assemble the standalone run evidence verifier from CEMAF's own modules (SPEC-31).

The verifier's source of truth stays in `src/cemaf/run_evidence/`. This script
copies the modules that need nothing else from CEMAF into a package of their
own, `run_evidence_verifier`, installable on Python 3.11+ with only
`cryptography`. It uses the standard library only, so any Python can run it.

    python standalone/run-evidence-verifier/build_package.py --out build/run-evidence-verifier
    pip install build/run-evidence-verifier
"""

from __future__ import annotations

import argparse
import ast
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
SOURCE = REPOSITORY / "src" / "cemaf" / "run_evidence"
SOURCE_PACKAGE = "cemaf.run_evidence"
PACKAGE = "run_evidence_verifier"
DISTRIBUTION = "run-evidence-verifier"
VERSION = "0.1.0"
MODULES = ("format", "reading", "envelope", "verify", "command", "timestamp")

INIT = f'''"""Check a run evidence pack offline with only a public key."""

from {PACKAGE}.envelope import SealedPack, is_weak_public_key, key_fingerprint
from {PACKAGE}.format import FORMAT_VERSION, PREDICATE_TYPE, MalformedRunEvidence
from {PACKAGE}.verify import Finding, FindingName, FindingStatus, VerificationReport, verify_run_evidence

__version__ = "{VERSION}"

__all__ = [
    "FORMAT_VERSION",
    "PREDICATE_TYPE",
    "Finding",
    "FindingName",
    "FindingStatus",
    "MalformedRunEvidence",
    "SealedPack",
    "VerificationReport",
    "is_weak_public_key",
    "key_fingerprint",
    "verify_run_evidence",
]
'''

MAIN = f'''"""`python -m {PACKAGE}`: the same commands as the `run-evidence` script."""

import sys

from {PACKAGE}.command import main

sys.exit(main())
'''

PYPROJECT = f'''[project]
name = "{DISTRIBUTION}"
version = "{VERSION}"
description = "Check a run evidence pack offline with only a public key"
readme = "README.md"
requires-python = ">=3.11"
license = "LicenseRef-MITNC-1.0-Additional-Terms"
license-files = ["LICENSE"]
dependencies = ["cryptography>=42.0"]

[project.optional-dependencies]
timestamp = ["rfc3161-client>=1.0"]

[project.scripts]
run-evidence = "{PACKAGE}.command:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/{PACKAGE}"]
'''


class LeftoverImport(RuntimeError):
    """A copied module still imports something from CEMAF."""


def standalone_source(*, module: str) -> str:
    """One module's text with its sibling imports pointed at the standalone package."""
    text = (SOURCE / f"{module}.py").read_text(encoding="utf-8").replace(f"{SOURCE_PACKAGE}.", f"{PACKAGE}.")
    for node in ast.walk(ast.parse(text)):
        names = (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
        for name in names:
            if name.split(".")[0] == SOURCE_PACKAGE.split(".")[0]:
                raise LeftoverImport(
                    f"{module}.py imports {name}, which the standalone verifier does not ship"
                )
    return text


def build(*, out: Path) -> Path:
    """Write the installable project into a new directory and return it."""
    if out.exists():
        raise FileExistsError(f"{out} already exists; choose a new directory")
    package = out / "src" / PACKAGE
    package.mkdir(parents=True)
    for module in MODULES:
        (package / f"{module}.py").write_text(standalone_source(module=module), encoding="utf-8")
    (package / "__init__.py").write_text(INIT, encoding="utf-8")
    (package / "__main__.py").write_text(MAIN, encoding="utf-8")
    (package / "py.typed").write_text("", encoding="utf-8")
    (out / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    shutil.copyfile(HERE / "README.md", out / "README.md")
    shutil.copyfile(REPOSITORY / "LICENSE", out / "LICENSE")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--out", required=True, help="New directory to write the project into")
    arguments = parser.parse_args()
    try:
        project = build(out=Path(arguments.out))
    except (FileExistsError, LeftoverImport) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"wrote {DISTRIBUTION} {VERSION} → {project}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
