"""The production image installs ``requirements.txt`` and nothing else. Everything the service imports must be in it.

The tests run with the development requirements, which are a superset, so a package that production code imports but
only the development file lists (``httpx`` and ``cryptography`` were exactly that) passes every test and then crashes
the first time the real image starts. This reads the code and the file and compares them.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# import name -> the distribution that provides it, where they differ
DISTRIBUTION = {
    "bs4": "beautifulsoup4",
    "docx": "python-docx",
    "psycopg_pool": "psycopg",  # installed by the psycopg[pool] extra
    "pydantic_settings": "pydantic-settings",
    "rapidocr_onnxruntime": "rapidocr-onnxruntime",
    "pymupdf": "pymupdf",
}
# Imported only inside a try/except that has a working fallback (the embedding client falls back to plain HTTP)
OPTIONAL = {"voyageai"}


def _declared() -> set[str]:
    names = set()
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line:
            names.add(re.split(r"[\[<>=!~; ]", line)[0].lower().replace("_", "-"))
    return names


def _imported() -> dict[str, str]:
    """Every third-party top-level module the service's own code imports, with one file that does."""
    found: dict[str, str] = {}
    for path in (ROOT / "govbid").rglob("*.py"):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for name in names:
                if name not in sys.stdlib_module_names and name != "govbid":
                    found.setdefault(name, str(path.relative_to(ROOT)))
    return found


def undeclared(declared: set[str], imported: dict[str, str]) -> dict[str, str]:
    return {
        name: where
        for name, where in imported.items()
        if name not in OPTIONAL
        and DISTRIBUTION.get(name, name).lower().replace("_", "-") not in declared
    }


def test_every_package_the_service_imports_is_in_requirements_txt():
    missing = undeclared(_declared(), _imported())
    assert not missing, (
        "imported by the service but not in requirements.txt (the production image would crash): "
        f"{missing}"
    )


def test_the_comparison_notices_a_package_that_is_missing():
    """Not vacuous: take the real declared set, remove what the crash was about, and it is reported."""
    imported = _imported()
    assert "httpx" in imported and "cryptography" in imported  # production code does import both
    for name in ("httpx", "cryptography"):
        assert name in undeclared(_declared() - {name}, imported)
    # and a dependency whose import name differs from its distribution name is still recognised
    assert "bs4" in imported and "bs4" not in undeclared(_declared(), imported)
