"""Allowlisted software catalog loader and strict package validator."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from app.core.config import get_settings
from app.models.schemas import CatalogPackageSchema, EnvironmentProfileSchema


class CatalogValidationError(ValueError):
    """Raised when a requested software item or package ID is not allowlisted."""


class SoftwareCatalog:
    """In-memory interface to the allowlisted `software_catalog.yaml`."""

    def __init__(self, catalog_path: Path | None = None) -> None:
        settings = get_settings()
        self.catalog_path = catalog_path or settings.catalog_path
        self.packages: dict[str, CatalogPackageSchema] = {}
        self.environments: dict[str, EnvironmentProfileSchema] = {}
        self._allowed_package_ids: set[str] = set()
        self._load()

    def _load(self) -> None:
        if not self.catalog_path.exists():
            raise FileNotFoundError(f"Software catalog not found at {self.catalog_path}")

        with self.catalog_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

        raw_packages = raw.get("packages", {})
        for key, pkg_data in raw_packages.items():
            pkg = CatalogPackageSchema(**pkg_data)
            self.packages[key] = pkg
            self._allowed_package_ids.add(pkg.package_id)

        raw_envs = raw.get("environments", {})
        for env_key, env_data in raw_envs.items():
            self.environments[env_key] = EnvironmentProfileSchema(**env_data)

    def get_package(self, catalog_id: str) -> CatalogPackageSchema:
        """Return a catalog package by its internal catalog ID, or raise if unknown."""
        pkg = self.packages.get(catalog_id)
        if not pkg:
            raise CatalogValidationError(
                f"Catalog item '{catalog_id}' is not in the allowlisted software catalog."
            )
        return pkg

    def validate_package_id(self, catalog_id: str, package_id: str) -> CatalogPackageSchema:
        """Verify that both `catalog_id` and `package_id` match the exact allowlist."""
        pkg = self.get_package(catalog_id)
        if pkg.package_id != package_id or package_id not in self._allowed_package_ids:
            raise CatalogValidationError(
                f"Package ID '{package_id}' is not allowlisted for '{catalog_id}'."
            )
        return pkg

    def get_install_commands(self, catalog_id: str, target_os: str) -> list[list[str]]:
        """Return predefined OS-specific install commands for an allowlisted item."""
        pkg = self.get_package(catalog_id)
        commands = pkg.install_commands.get(target_os)
        if not commands:
            raise CatalogValidationError(
                f"No predefined install commands defined for '{catalog_id}' on OS '{target_os}'."
            )
        return [list(cmd) for cmd in commands]

    def resolve_environment_packages(
        self,
        environments: list[str],
        *,
        include_vscode: bool = True,
        cpp_toolchain: str = "gcc",
    ) -> list[str]:
        """Resolve ordered, deduplicated catalog IDs including dependencies."""
        requested: list[str] = []

        for env_name in environments:
            profile = self.environments.get(env_name)
            if not profile:
                continue

            if env_name == "cpp":
                toolchain_map = {
                    "gcc": "cpp_gcc",
                    "clang": "cpp_clang",
                    "msvc": "cpp_msvc",
                }
                requested.append(toolchain_map.get(cpp_toolchain, "cpp_gcc"))
            else:
                requested.extend(profile.required_packages)

            if include_vscode:
                requested.extend(profile.ide_packages)

        if include_vscode and "vscode" not in requested:
            requested.append("vscode")

        ordered: list[str] = []
        visited: set[str] = set()

        def _visit(item_id: str) -> None:
            if item_id in visited:
                return
            pkg = self.get_package(item_id)
            for dep in pkg.dependencies:
                _visit(dep)
            visited.add(item_id)
            ordered.append(item_id)

        for item in requested:
            _visit(item)

        return ordered

    def list_packages(self) -> list[CatalogPackageSchema]:
        """Return all allowlisted packages in catalog order."""
        return list(self.packages.values())


@lru_cache(maxsize=1)
def get_catalog() -> SoftwareCatalog:
    """Return a cached SoftwareCatalog instance."""
    return SoftwareCatalog()
