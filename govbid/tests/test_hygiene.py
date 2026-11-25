"""Repository rules, enforced mechanically.

These are the Phase 0 exit rules and they must stay true in every later phase:
  * the test suite never rewrites the import system (no ``sys.modules`` tricks, no MagicMock'd modules);
  * the database is never mocked;
  * configuration is read in exactly one place and every setting is documented;
  * no test is silently skipped via an ImportError guard.
"""

from __future__ import annotations

import ast
import pathlib
import re

from govbid.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[2]
PKG = ROOT / "govbid"
TESTS = PKG / "tests"
THIS_FILE = pathlib.Path(__file__).resolve()


def _py(directory: pathlib.Path):
    return sorted(p for p in directory.rglob("*.py") if p != THIS_FILE)


def test_tests_never_touch_sys_modules_or_mock_the_database():
    offenders: list[str] = []
    for path in _py(TESTS):
        text = path.read_text("utf-8")
        for needle in (
            "sys.modules",
            'patch.dict("sys',
            "MockSupabase",
            "mock_supabase",
            "from supabase",
            "import supabase",
        ):
            if needle in text:
                offenders.append(f"{path.relative_to(ROOT)}: {needle}")
    assert offenders == []


def test_no_test_is_skipped_by_an_import_guard():
    offenders = [
        str(p.relative_to(ROOT))
        for p in _py(TESTS)
        if re.search(r"except\s+ImportError", p.read_text("utf-8"))
        and "pytest.skip" in p.read_text("utf-8")
    ]
    assert offenders == []


def test_no_unconditional_skips_and_xfails_are_strict_and_explained():
    for path in _py(TESTS):
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "skip"
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "mark"
            ):
                raise AssertionError(f"{path.name}: pytest.mark.skip is not allowed")
        text = path.read_text("utf-8")
        for m in re.finditer(r"pytest\.mark\.xfail\(([^)]*)\)", text):
            assert "strict=True" in m.group(1) and "reason=" in m.group(1), (path.name, m.group(0))


def test_application_code_reads_configuration_only_through_settings():
    offenders: list[str] = []
    for path in _py(PKG):
        if "tests" in path.parts or path.name == "config.py":
            continue
        text = path.read_text("utf-8")
        if re.search(r"os\.(getenv|environ)", text):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_every_setting_is_documented_in_env_example():
    documented = set(
        re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", (ROOT / ".env.example").read_text("utf-8"), re.M)
    )
    missing = set(Settings.model_fields) - documented
    assert missing == set(), f"undocumented settings: {sorted(missing)}"
    unknown = documented - set(Settings.model_fields)
    assert unknown == set(), f"documented but not real settings: {sorted(unknown)}"


def test_no_supabase_client_or_rest_layer_remains_in_application_code():
    offenders = [
        str(p.relative_to(ROOT))
        for p in _py(PKG)
        if "tests" not in p.parts
        and re.search(r"from supabase|import supabase|create_client", p.read_text("utf-8"))
    ]
    assert offenders == []


def test_requirements_do_not_pull_in_the_removed_client():
    assert "supabase" not in (ROOT / "requirements.txt").read_text("utf-8").lower()


def test_no_committed_dotenv_or_secret_like_values():
    assert not (ROOT / ".env").exists() or ".env" in (ROOT / ".gitignore").read_text("utf-8")
    pattern = re.compile(
        r"sk-ant-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    )
    hits = [
        str(p.relative_to(ROOT))
        for p in list(PKG.rglob("*.py")) + list(PKG.rglob("*.sql")) + [ROOT / ".env.example"]
        if pattern.search(p.read_text("utf-8", errors="ignore"))
    ]
    assert hits == []


def test_no_shared_api_key_mechanism_remains():
    """Phase 1 replaced the shared, optionally-unset API key with users and sessions."""
    offenders = [
        str(p.relative_to(ROOT))
        for p in _py(PKG)
        if "tests" not in p.parts
        and re.search(r"X-API-Key|settings\.API_KEY|cfg\.API_KEY", p.read_text("utf-8"))
    ]
    assert offenders == []
    assert "API_KEY=" not in re.sub(
        r"(ANTHROPIC|OPENAI|VOYAGE)_API_KEY=", "", (ROOT / ".env.example").read_text("utf-8")
    )


def test_agent_code_never_imports_the_approval_or_controls_write_paths():
    """Agents produce results; only the orchestrator/API touch approvals, stage state, controls."""
    forbidden = (
        "govbid.repo.approvals",
        "govbid.orchestrator.hitl",
        "govbid.safety.controls import update_controls",
    )
    offenders = []
    for path in sorted((PKG / "agents").glob("*.py")) + sorted((PKG / "tools").glob("*.py")):
        text = path.read_text("utf-8")
        for needle in forbidden:
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
    assert offenders == []
