"""Unit tests for the allowlisted SoftwareCatalog and dependency resolution."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.catalog import CatalogValidationError, SoftwareCatalog


def test_catalog_loads_all_core_packages() -> None:
    catalog = SoftwareCatalog()
    packages = {p.id for p in catalog.list_packages()}
    assert {"python", "vscode", "jdk", "cpp_gcc", "cpp_clang", "cpp_msvc"}.issubset(packages)
    assert {"vscode_ext_python", "vscode_ext_java", "vscode_ext_cpp"}.issubset(packages)


def test_catalog_blocks_unallowlisted_package_id() -> None:
    catalog = SoftwareCatalog()
    with pytest.raises(CatalogValidationError):
        catalog.validate_package_id("python", "Evil.Malware.Package")

    with pytest.raises(CatalogValidationError):
        catalog.get_package("arbitrary_tool")


def test_dependency_resolution_orders_dependencies_first() -> None:
    catalog = SoftwareCatalog()
    resolved = catalog.resolve_environment_packages(["java"], include_vscode=True)
    # vscode and jdk must appear before vscode_ext_java
    assert resolved.index("vscode") < resolved.index("vscode_ext_java")
    assert resolved.index("jdk") < resolved.index("vscode_ext_java")


def test_cpp_toolchain_selection() -> None:
    catalog = SoftwareCatalog()
    gcc_ids = catalog.resolve_environment_packages(["cpp"], include_vscode=False, cpp_toolchain="gcc")
    clang_ids = catalog.resolve_environment_packages(["cpp"], include_vscode=False, cpp_toolchain="clang")
    msvc_ids = catalog.resolve_environment_packages(["cpp"], include_vscode=False, cpp_toolchain="msvc")

    assert "cpp_gcc" in gcc_ids
    assert "cpp_clang" in clang_ids
    assert "cpp_msvc" in msvc_ids
