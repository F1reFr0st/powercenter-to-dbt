"""Shared pytest configuration.

The end-to-end test (marker ``e2e``) runs ``dbt build`` and needs the reference material that
``scripts/fetch_reference.sh`` downloads. ``uv run pytest`` stays the fast unit run: e2e tests
are deselected unless a marker expression that mentions ``e2e`` is given
(``uv run pytest -m e2e``).
"""

from __future__ import annotations


def pytest_collection_modifyitems(config, items):
    if "e2e" in (config.getoption("-m") or ""):
        return
    selected = [item for item in items if "e2e" not in item.keywords]
    deselected = [item for item in items if "e2e" in item.keywords]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected
