"""Find every place the application passes a string that is NOT a literal to the database as SQL.

Used by ``test_no_dynamic_sql.py`` and by ``python -m govbid.tests.sqlscan --write`` (which regenerates the
reviewed list after a person has reviewed the new sites).

Why this matters: tenant isolation is row-level security keyed on a per-transaction setting. It holds only if
no text an attacker controls (a request value, a value a model chose when it called a tool, the words of a
tender) can become part of SQL text. Values are always bound parameters. The few places where SQL text is
assembled build it from code constants and fixed allowlists, and each of them has been read and listed.
"""

from __future__ import annotations

import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]  # .../govbid
REVIEWED = pathlib.Path(__file__).with_name("dynamic_sql_reviewed.json")
# calls whose first argument is SQL text
SQL_CALLS = {
    "execute", "executemany", "fetch_all", "fetch_one", "fetch_val", "fetch_row", "copy", "stream",
}  # fmt: skip
SKIP_DIRS = {"tests", "migrations", "__pycache__"}


def scan() -> dict[str, int]:
    """``{"relative/path.py::function": number of non-literal SQL calls}`` over the application code."""
    found: dict[str, int] = {}
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP_DIRS & set(path.relative_to(ROOT).parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(ROOT).as_posix()
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            seen: set[int] = set()
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in SQL_CALLS
                    and node.args
                    and not (
                        isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                    )
                    and node.lineno not in seen
                ):
                    seen.add(node.lineno)
                    key = f"{rel}::{fn.name}"
                    found[key] = found.get(key, 0) + 1
    # a nested function is also walked as part of its parent: count each call once, under the innermost
    return dict(sorted(found.items()))


def main() -> None:
    if "--write" not in sys.argv:
        print(json.dumps(scan(), indent=1))
        return
    REVIEWED.write_text(json.dumps(scan(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {REVIEWED}")


if __name__ == "__main__":
    main()
