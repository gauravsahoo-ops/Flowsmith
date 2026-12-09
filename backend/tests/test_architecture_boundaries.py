"""Architecture guardrail: domain modules must not import ``app.api``."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"
REPO_ROOT = BACKEND_ROOT.parent

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.check_architecture import check  # noqa: E402

DOMAIN_PACKAGES = ("platform", "orchestration", "tools", "agents", "approvals", "repositories")


def test_domain_packages_do_not_import_api_layer() -> None:
    violations = check(APP_ROOT)
    assert violations == [], "Architecture boundary violations:\n" + "\n".join(
        violations
    )


def test_checker_reports_control_plane_imports(tmp_path: Path) -> None:
    for package in DOMAIN_PACKAGES:
        (tmp_path / package).mkdir()
    (tmp_path / "platform" / "bad.py").write_text(
        "from app.api import auth\n", encoding="utf-8"
    )

    violations = check(tmp_path)

    assert len(violations) == 1
    assert "bad.py:1" in violations[0]
    assert "app.api" in violations[0]


def _fastapi_import_lines(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "fastapi" or alias.name.startswith("fastapi."):
                    lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "fastapi" or module.startswith("fastapi."):
                lines.append(node.lineno)
    return lines


def test_repositories_do_not_import_fastapi() -> None:
    package = APP_ROOT / "repositories"
    offenders: list[str] = []
    for path in sorted(package.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        for line in _fastapi_import_lines(path):
            offenders.append(f"{path.relative_to(APP_ROOT).as_posix()}:{line}")

    assert offenders == [], "app.repositories must not import fastapi:\n" + "\n".join(
        offenders
    )


def test_workspace_access_services_and_nodes_do_not_import_api() -> None:
    targets = (
        APP_ROOT / "services" / "workspace_access.py",
        APP_ROOT / "services" / "file_access.py",
        APP_ROOT / "nodes" / "data_table.py",
    )
    offenders: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "app.api" or alias.name.startswith("app.api."):
                        offenders.append(f"{path.relative_to(APP_ROOT).as_posix()}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == "app.api" or module.startswith("app.api."):
                    offenders.append(f"{path.relative_to(APP_ROOT).as_posix()}:{node.lineno}")

    assert offenders == [], "workspace_access/file_access/data_table must not import app.api:\n" + "\n".join(
        offenders
    )


def test_standalone_type_registry_import_has_no_circular_errors() -> None:
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from app.credentials.type_registry import get_credential_type_registry; "
                "from app.nodes.registry import NODE_REGISTRY; "
                "reg = get_credential_type_registry(); "
                "assert len(reg.list()) > 0 and len(NODE_REGISTRY) > 0"
            ),
        ],
        cwd=str(BACKEND_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    combined = proc.stdout + proc.stderr
    assert "native alias registration failed" not in combined
    assert "native trigger alias registration failed" not in combined
    assert "ImportError" not in combined
