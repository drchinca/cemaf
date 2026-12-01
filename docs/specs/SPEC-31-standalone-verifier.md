---
title: Standalone Run Evidence Verifier
spec_id: SPEC-31
status: Implemented
last_reviewed: 2026-12-01
owner: drchinca
parent: SPEC-29
depends_on: [SPEC-29, SPEC-30]
---

# SPEC-31: Standalone Run Evidence Verifier

> The verifier installs on its own: Python 3.11 or later, `cryptography`, and
> nothing from CEMAF.

## 1. Context

A checker should not have to install the system that produced the evidence.
Importing `cemaf.run_evidence.verify` loads the whole `cemaf` package and needs
Python 3.14. Auditors and customers run older interpreters and will not install
an agent framework to check a file. The verifier modules already import only
the standard library and `cryptography` (SPEC-29 Invariant 2); this spec turns
that into a package.

## 2. Interface Contract (MDE)

```bash
python standalone/run-evidence-verifier/build_package.py --out DIR   # DIR must not exist
pip install DIR                       # distribution: run-evidence-verifier
pip install 'DIR[timestamp]'          # adds rfc3161-client for the anchor finding
run-evidence verify PACK --public-key KEY [...]    # same arguments and exit codes as `cemaf evidence verify`
run-evidence timestamp PACK --authority URL [--out FILE]
python -m run_evidence_verifier verify ...
```

```python
from run_evidence_verifier import verify_run_evidence, VerificationReport, FindingName, FindingStatus
```

The build copies `format`, `reading`, `envelope`, `verify`, `command` and
`timestamp` from `src/cemaf/run_evidence/` and rewrites their sibling imports.
It uses the standard library only. The project it writes declares
`requires-python >= 3.11` and one dependency, `cryptography`.

The package verifies packs and adds timestamps. It does not build packs.

## 3. Invariants (DbC)

1. `THE built package SHALL NOT import cemaf`; the build fails when a copied module does.
2. `THE source of truth SHALL stay in src/cemaf/run_evidence/`; the standalone sources are generated and are not committed.
3. `THE standalone verifier SHALL report the expected findings for every published conformance vector` on Python 3.11, 3.12, 3.13 and 3.14.
4. `THE build SHALL refuse to write into a directory that exists.`
5. `Checking a pack without timestamps SHALL NOT require rfc3161-client.`

Budget: 5 invariants.

## 4. Acceptance Criteria (BDD)

```gherkin
Feature: Standalone verifier

  Scenario: The built package passes the conformance vectors without CEMAF
    Given the package built into a new directory
    When check_vectors.py runs with only that package on the path
    Then every vector matches and cemaf was not loaded

  Scenario: The command works as a module
    Given the built package and a sealed pack file
    When python -m run_evidence_verifier verify is run with the public key
    Then the exit code is 0 and the last line says trusted yes

  Scenario: A module that imports CEMAF stops the build
    Given a module list that includes one importing the rest of CEMAF
    When the build runs
    Then it fails naming that import and writes nothing usable

  Scenario: An existing directory is not overwritten
    When the build is pointed at a directory that exists
    Then it fails and the directory is unchanged
```

### 4b. Example (synthetic example; output captured from a real run)

**Input**: `python check_vectors.py docs/run-evidence/v0.1/vectors.json` in an
environment holding only the built package, on four interpreters.

**Stored before → after**: nothing is written; the vectors are read-only.

**Output**:

```text
python 3.11.14: 34 vectors, 0 mismatches; cemaf loaded: False
python 3.12.12: 34 vectors, 0 mismatches; cemaf loaded: False
python 3.13.7: 34 vectors, 0 mismatches; cemaf loaded: False
python 3.14.0: 34 vectors, 0 mismatches; cemaf loaded: False
```

**Error case**: building with `from_run` in the module list fails with
`from_run.py imports cemaf, which the standalone verifier does not ship`.

## 5. Out of Scope

- Publishing the package to an index, and its own repository. Both are release decisions.
- Building packs outside CEMAF.
- Python 3.10 and earlier (`enum.StrEnum` and `datetime.UTC` need 3.11).

## 6. Dependencies

- SPEC-29 and SPEC-30 for the modules and the vectors.
- `hatchling` to build the wheel; `cryptography` at run time; `rfc3161-client` only with the `timestamp` extra.

## 10. Test Coverage Update

- **Integration** (`tests/integration/test_standalone_verifier.py`): builds the package, runs the vector check
  and the module command in subprocesses with only the built sources on the path, and checks both build refusals.
- **CI** (`Standalone Verifier` job): builds the package, installs it into a clean environment on Python 3.11,
  3.12 and 3.13 without CEMAF, and runs every vector.
