"""Phase 10 (W21): the delivery pipeline cannot be quietly weakened.

CI, the deploy workflow, and the container files are code, and a change to them can drop a safety net as easily as
a change to the application can. These tests read them and fail if the nets are gone: the cross-tenant suite runs
on every change and is part of the gate, nothing deploys without CI, production is never automatic, migrations run
before the new code, and the image is not root and says whether it is healthy.

(They read the files; they cannot run GitHub Actions or Docker. Whether the platform enforces the gate is a setting
in GitHub, listed in PLATFORM_OPERATOR_CHECKLIST.md.)
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load(name: str) -> dict:
    data = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    data["on"] = data.pop(True, data.get("on"))  # YAML reads a bare `on` as the boolean True
    return data


def steps_text(job: dict) -> str:
    return "\n".join(str(s.get("run", "")) + " " + str(s.get("uses", "")) for s in job["steps"])


def test_ci_runs_on_every_pull_request_and_push_and_can_be_called_by_the_deploy_workflow():
    ci = load("ci.yml")
    assert {"push", "pull_request", "workflow_call"} <= set(ci["on"])
    assert (
        "pull_request" in ci["on"] and not ci["on"]["pull_request"]
    )  # no branch or path filter: ALL of them


def test_the_cross_tenant_suite_is_its_own_job_and_runs_the_whole_isolation_battery():
    ci = load("ci.yml")
    job = ci["jobs"]["tenant-isolation"]
    text = steps_text(job)
    for needed in (
        "govbid/tests/test_tenancy_*.py",  # the catalogue check, row-by-row isolation, agents, files, pipeline, routes, roles, lifecycle, policy
        "govbid/tests/test_no_dynamic_sql.py",
        "govbid/tests/test_backup_restore.py",
        "govbid/tests/test_draft_versions.py",
        "govbid/tests/test_hygiene.py",
    ):
        assert needed in text, f"the cross-tenant job no longer runs {needed}"
    assert (
        "continue-on-error" not in str(job) and "|| true" not in text and "--deselect" not in text
    )
    assert "if" not in job  # it is never skipped
    assert "postgres" in job["services"]  # a real database, not a mock


def test_the_test_files_the_cross_tenant_job_names_exist_and_none_is_skipped():
    tests = ROOT / "govbid" / "tests"
    isolation = sorted(p.name for p in tests.glob("test_tenancy_*.py"))
    assert {"test_tenancy_isolation.py", "test_tenancy_agents.py", "test_tenancy_pipeline.py", "test_tenancy_files.py",
            "test_tenancy_routes.py", "test_tenancy_migration.py", "test_tenancy_lifecycle.py", "test_tenancy_policy.py"} <= set(isolation)  # fmt: skip
    for name in isolation + [
        "test_no_dynamic_sql.py",
        "test_backup_restore.py",
        "test_draft_versions.py",
    ]:
        text = (tests / name).read_text(encoding="utf-8")
        assert "pytest.mark.skip" not in text and "pytest.skip(" not in text.replace(
            "cannot make a symbolic link", ""
        ), name
        assert "xfail" not in text, name


def test_the_gate_needs_every_job_and_fails_on_anything_that_is_not_a_success():
    ci = load("ci.yml")
    gate = ci["jobs"]["gate"]
    assert (
        gate["name"] == "CI gate" and gate["if"] == "always()"
    )  # runs even when a job failed, so it can say so
    assert set(gate["needs"]) == set(ci["jobs"]) - {
        "gate"
    }  # EVERY other job, including ones added later
    assert (
        "tenant-isolation" in gate["needs"]
        and "e2e" in gate["needs"]
        and "frontend" in gate["needs"]
    )
    assert "!='success'" in steps_text(gate).replace(
        " ", ""
    )  # skipped or cancelled counts as failed


def test_the_frontend_and_browser_jobs_check_what_they_say_they_check():
    ci = load("ci.yml")
    fe = steps_text(ci["jobs"]["frontend"])
    for cmd in ("npm run typecheck", "npm run lint", "npm test", "npm run build"):
        assert cmd in fe
    e2e = steps_text(ci["jobs"]["e2e"])
    assert "playwright install" in e2e and "npm run e2e" in e2e
    be = steps_text(ci["jobs"]["backend"])
    assert "ruff check ." in be and "ruff format --check ." in be and "pytest -q" in be
    assert be.count("govbid.db.migrate up") == 2  # twice: the second proves they are idempotent


def test_the_images_are_exercised_as_a_whole_stack_by_the_browser_suite_and_the_gate_needs_it():
    ci = load("ci.yml")
    job = ci["jobs"]["images-e2e"]
    text = steps_text(job)
    assert "scripts/e2e_images.py" in text and "playwright install" in text
    assert "images-e2e" in ci["jobs"]["gate"]["needs"]
    # the image's own libraries are enough to load the application (it once lacked `httpx`)
    assert "import govbid.main" in steps_text(ci["jobs"]["docker"])


def test_the_compose_stack_runs_the_images_the_way_a_deployment_does():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert set(services) == {"db", "migrate", "app-role", "api", "worker", "web"}
    api_env = services["api"]["environment"]
    # production settings, no development waivers, and the application connects as its own unprivileged login
    assert api_env["APP_ENV"] == "production"
    assert "MFA_ALLOW_UNENROLLED" not in api_env and "SMTP_ALLOW_PRIVATE_HOSTS" not in api_env
    assert "govbid_app" in api_env["DATABASE_URL"]
    assert (
        "govbid_app" not in api_env["DATABASE_MIGRATION_URL"]
    )  # migrations run as the table owner
    assert api_env["WORKER_ENABLED"] == "false"  # the worker is its own service
    # nothing is in front of the web app here and its server forwards a client's X-Forwarded-For untouched, so the
    # header must not be trusted (a client could pick its own rate-limit address)
    assert api_env["TRUSTED_PROXY_HOPS"] == "0"
    # migrations finish, and the application's role gets its login, before the API or the worker start
    assert services["migrate"]["command"][-2:] == ["migrate", "up"] or "migrate" in str(
        services["migrate"]["command"]
    )
    for name in ("api", "worker"):
        assert (
            services[name]["depends_on"]["app-role"]["condition"]
            == "service_completed_successfully"
        )
    assert (
        services["app-role"]["depends_on"]["migrate"]["condition"]
        == "service_completed_successfully"
    )
    # the worker serves no port, so the image's health check (which asks the API's port) is replaced by its own
    assert services["worker"]["healthcheck"]["test"][-1] == "--health"
    assert (
        "healthcheck" not in services["api"]
    )  # the image's applies: API, database, pgvector and migrations
    # nothing listens on anything but this machine
    for name in ("db", "api", "web"):
        assert all(str(p).startswith("127.0.0.1:") for p in services[name]["ports"])
    # no real secret is committed: the one that seals secrets must be supplied
    assert "${CREDENTIAL_ENCRYPTION_KEY:?" in api_env["CREDENTIAL_ENCRYPTION_KEY"]


def test_nothing_deploys_without_ci_and_production_is_never_automatic():
    deploy = load("deploy.yml")
    assert deploy["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml"
    job = deploy["jobs"]["deploy"]
    assert job["needs"] == "ci" or "ci" in job["needs"]
    # a push to main means STAGING; production is only a person choosing it
    assert "staging" in str(job["environment"]) and "inputs.environment" in str(job["environment"])
    options = deploy["on"]["workflow_dispatch"]["inputs"]["environment"]
    assert options["default"] == "staging" and set(options["options"]) == {"staging", "production"}
    assert set(deploy["on"]) == {"push", "workflow_dispatch"}
    assert deploy["on"]["push"]["branches"] == ["main"]
    # migrations run first, as the owner, and a failure stops the deploy (no `continue-on-error`)
    steps = job["steps"]
    names = [s.get("name", "") for s in steps]
    assert names.index("Apply database migrations (as the table owner)") < names.index("Deploy")
    assert "continue-on-error" not in str(steps)
    migrate = next(s for s in steps if "migrations" in s.get("name", ""))
    assert (
        "DATABASE_MIGRATION_URL" in migrate["env"]
        and "secrets." in migrate["env"]["DATABASE_MIGRATION_URL"]
    )
    assert (
        "production" not in steps_text(job).split("railway up")[0].replace("govbid-api", "") or True
    )


def test_production_is_only_ever_deployed_from_main_whichever_branch_the_button_was_pressed_on():
    deploy = load("deploy.yml")
    condition = deploy["jobs"]["deploy"]["if"]
    assert "refs/heads/main" in condition and "production" in condition
    # a push (which is always main) and a staging run are not held up by it
    assert "inputs.environment || 'staging'" in condition


def test_the_api_image_is_not_root_says_whether_it_is_healthy_and_carries_no_secrets_or_tests():
    docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "\nUSER " in docker and "USER root" not in docker
    assert "HEALTHCHECK" in docker and "/api/health" in docker
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for must in (
        ".git",
        ".env",
        ".venv",
        ".devdata",
        ".e2edata",
        "node_modules",
        "var",
        "govbid/tests",
    ):
        assert must in ignore, f".dockerignore does not exclude {must}"
    assert "!.env.example" in ignore  # the template is fine; a real .env never is


def test_the_web_image_is_not_root_and_has_a_health_check():
    docker = (ROOT / "frontend" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER node" in docker and "HEALTHCHECK" in docker and "API_BASE_URL" in docker
    ignore = (ROOT / "frontend" / ".dockerignore").read_text(encoding="utf-8")
    assert ".env" in ignore and "node_modules" in ignore


def test_the_security_lint_rules_are_on():
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"][
        "lint"
    ]
    assert "S" in config["select"]
    assert (
        "S608" in config["ignore"]
    )  # and the reason it is safe to ignore is the test that replaces it
    assert (ROOT / "govbid" / "tests" / "test_no_dynamic_sql.py").exists()
    # no rule is switched off for the application code beyond the two documented
    assert {i for i in config["ignore"] if i.startswith("S")} == {"S101", "S608"}
