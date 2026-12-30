"""Mehfil PostgreSQL 17 raw async SQL database layer (zero ORM)."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, tuple[str, str]] = {
    "DEFAULT_MIGRATIONS_DIR": ("mehfil.db.migrate", "DEFAULT_MIGRATIONS_DIR"),
    "MigrationChecksumError": ("mehfil.db.migrate", "MigrationChecksumError"),
    "MigrationSummary": ("mehfil.db.migrate", "MigrationSummary"),
    "apply_migrations": ("mehfil.db.migrate", "apply_migrations"),
    "compute_checksum": ("mehfil.db.migrate", "compute_checksum"),
    "discover_migrations": ("mehfil.db.migrate", "discover_migrations"),
    "get_applied_migrations": ("mehfil.db.migrate", "get_applied_migrations"),
    "create_pool": ("mehfil.db.pool", "create_pool"),
    "open_listen_connection": ("mehfil.db.pool", "open_listen_connection"),
    "open_pool_with_migrations": ("mehfil.db.pool", "open_pool_with_migrations"),
    "RRFConfig": ("mehfil.db.search", "RRFConfig"),
    "SearchResponse": ("mehfil.db.search", "SearchResponse"),
    "SearchResultRow": ("mehfil.db.search", "SearchResultRow"),
    "SearchXRay": ("mehfil.db.search", "SearchXRay"),
    "SimilarItemRow": ("mehfil.db.search", "SimilarItemRow"),
    "SimilarResponse": ("mehfil.db.search", "SimilarResponse"),
    "explain_hybrid_search": ("mehfil.db.search", "explain_hybrid_search"),
    "find_similar_items": ("mehfil.db.search", "find_similar_items"),
    "hybrid_search": ("mehfil.db.search", "hybrid_search"),
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _EXPORTS:
        mod_name, attr_name = _EXPORTS[name]
        module = import_module(mod_name)
        value = getattr(module, attr_name)
        globals()[name] = value
        return value
    raise AttributeError(f"module 'mehfil.db' has no attribute {name!r}")
