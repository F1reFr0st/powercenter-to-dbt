"""CLAUDE.md hard rule: nothing in ``src/`` may mention a name from the sample XML.

The forbidden list is derived from the sample at test time, so it follows the sample if it
changes. Matching is case-insensitive on whole identifiers (``order_id`` matches, ``reorder_ids``
does not) and covers code, strings, comments and docstrings alike.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "input" / "FLOWLINE_DEMO_JAFFLESHOP.xml"
SRC = ROOT / "src"

# Object kinds whose names are always forbidden, whatever they look like.
OBJECT_TAGS = [
    "FOLDER",
    "REPOSITORY",
    "SOURCE",
    "TARGET",
    "MAPPING",
    "TRANSFORMATION",
    "INSTANCE",
    "SESSION",
    "WORKFLOW",
    "MAPPINGVARIABLE",
    "GROUP",
]
# Column / port names: forbidden only when "distinctive" (see is_distinctive_field).
FIELD_TAGS = ["SOURCEFIELD", "TARGETFIELD", "TRANSFORMFIELD"]

# Names that are legitimately needed by a generic converter, or are plain English/SQL words.
# Everything here is excluded from the scan; keep the reason next to each entry.
EXCLUDED = {
    # --- PowerCenter keywords / generated defaults, not sample-specific ---
    "INPUT",  # group name and port type keyword
    "OUTPUT",  # group name and port type keyword
    "DEFAULT1",  # name PowerCenter generates for every Router default group
    # --- generic words that double as object or group names in the sample ---
    "STANDARD",  # router group; ordinary English word
    "CUSTOMERS",  # target tables that are plain plural nouns: likely in prose/docstrings
    "ORDERS",
    "PRODUCTS",
    "SUPPLIES",
    # --- single-word columns: generic, or also SQL/PowerCenter vocabulary ---
    "ID",
    "NAME",  # XML attribute NAME
    "TYPE",  # XML attribute TYPE
    "DESCRIPTION",  # XML attribute DESCRIPTION
    "COST",
    "PRICE",
    "REGION",
    "CUSTOMER",
    "REVENUE",
    "SUBTOTAL",
    "PERISHABLE",
    "SKU",
    "COGS",
}


def names_of(xml: str, tag: str) -> set[str]:
    return set(re.findall(rf"<{tag}\s[^>]*?\bNAME\s*=\s*\"([^\"]+)\"", xml))


def is_distinctive_field(name: str) -> bool:
    """Multi-word column/port names (``TAX_RATE``, ``v_PREV_DAY``) are sample-specific.

    Single-word names (``ID``, ``NAME``, ``COST``, ``REGION1``) are too generic to forbid and
    are skipped; the ones seen in the sample are also listed in EXCLUDED for documentation.
    """
    return "_" in name and len(name) >= 6


def forbidden_names() -> list[str]:
    xml = SAMPLE.read_text(encoding="cp1252")
    names: set[str] = set()
    for tag in OBJECT_TAGS:
        names |= {n.lstrip("$") for n in names_of(xml, tag)}
    for tag in FIELD_TAGS:
        names |= {n for n in names_of(xml, tag) if is_distinctive_field(n)}
    excluded = {e.upper() for e in EXCLUDED}
    return sorted(n for n in names if n.upper() not in excluded and len(n) >= 4)


def source_files() -> list[Path]:
    return sorted(p for p in SRC.rglob("*") if p.is_file() and p.suffix in {".py", ".sql", ".j2"})


def test_forbidden_list_is_derived_from_the_sample():
    names = forbidden_names()
    # sanity: the list covers every kind of object (3 mappings, 16 targets, ~85 transformations)
    assert len(names) > 250
    xml = SAMPLE.read_text(encoding="cp1252")
    for tag in ["SOURCE", "MAPPING", "TRANSFORMATION"]:
        assert names_of(xml, tag) - EXCLUDED <= set(names)
    assert not set(names) & EXCLUDED


def test_src_has_python_files_to_scan():
    assert [p for p in source_files() if p.name != "__init__.py"], "src/ has no modules yet"


def test_src_does_not_mention_sample_names():
    names = forbidden_names()
    pattern = re.compile(
        r"(?<![A-Za-z0-9_])(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )
    hits = []
    for path in source_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in pattern.finditer(line):
                hits.append(f"{path.relative_to(ROOT)}:{number}: {match.group(1)}")
    assert not hits, "sample names found in src/:\n" + "\n".join(hits)


@pytest.mark.parametrize("name", ["input", "output", "name", "type", "id", "orders"])
def test_generic_words_are_not_forbidden(name):
    assert name.upper() not in {n.upper() for n in forbidden_names()}
