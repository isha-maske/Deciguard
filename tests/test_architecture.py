"""The architecture is a test, not a diagram.

Runs the import-linter contracts from `.importlinter` as part of the normal
test suite, so `make test` fails on an architectural violation exactly as it
fails on a broken function. The sponsor methodology is explicit: a governance
claim that is not in CI does not exist.

Note on the invocation: this calls the installed `lint-imports` console script
rather than `python -m importlinter.cli`. The module form exits 0 without
running anything, which would make this test pass no matter what — a test that
cannot fail is not a test. If you change this call, re-verify it by adding a
deliberate violating import and checking that this test goes red.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_import_contracts_hold() -> None:
    lint_imports = shutil.which("lint-imports")
    assert (
        lint_imports is not None
    ), "`lint-imports` is not on PATH. Run `poetry install` and use `make test`."

    result = subprocess.run(
        [lint_imports],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert (
        result.returncode == 0
    ), f"Architectural import contracts are broken.\n\n{result.stdout}\n{result.stderr}"
