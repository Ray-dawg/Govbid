"""Run the browser end-to-end suite against the stack built from the two Docker images.

    python scripts/e2e_images.py              # build, start, seed, run every spec, stop and delete everything
    python scripts/e2e_images.py --keep       # leave the stack running afterwards (E2E_REUSE=1 npm run e2e re-runs the specs)
    python scripts/e2e_images.py --no-build   # reuse images already built as govbid-api:local and govbid-web:local

This is `docker-compose.yml` (database, migration, the application's own login, API, worker, web) on throwaway
ports and a throwaway project, seeded with exactly the people and tenders the embedded stack has
(``scripts/e2e_stack.py --seed-only``), then the same Playwright specs. The specs do not know which stack they hit.

Nothing here can reach anything real: no model key, no mailbox, no WhatsApp; dry-run stays on and every budget stays 0.
It uses only its own compose project (``govbid-e2e``) and refuses to run if DATABASE_URL points anywhere.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "govbid-e2e"
API_PORT, WEB_PORT, DB_PORT = 8765, 3100, 55432
OWNER_URL = f"postgresql://govbid:govbid-dev-only@127.0.0.1:{DB_PORT}/govbid"


def run(cmd: list[str], *, env: dict[str, str], cwd: Path = ROOT, check: bool = True) -> int:
    print("+", " ".join(cmd), flush=True)
    done = subprocess.run(cmd, env=env, cwd=cwd, check=False)  # noqa: S603
    if check and done.returncode != 0:
        raise SystemExit(done.returncode)
    return done.returncode


def open_up(directory: Path) -> None:
    """The containers run as an unprivileged user (uid 10001), not as whoever runs this script. On Linux a bind-mounted
    directory keeps its owner, so without this the API could read what the seed wrote but could not write beside it.
    (It is a throwaway directory of synthetic demo files; nothing else is ever put in it.)"""
    for path in [directory, *directory.rglob("*")]:
        path.chmod(0o777 if path.is_dir() else 0o666)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="leave the stack running")
    parser.add_argument("--no-build", action="store_true", help="use images that are already built")
    parser.add_argument("specs", nargs="*", help="spec files or Playwright arguments")
    args = parser.parse_args()
    if os.environ.get("DATABASE_URL"):
        print("refusing to run: DATABASE_URL is set. This only ever uses its own containers.")
        return 2

    from cryptography.fernet import Fernet

    documents = ROOT / ".imagedata" / "documents"
    documents.mkdir(parents=True, exist_ok=True)
    key = os.environ.get("CREDENTIAL_ENCRYPTION_KEY") or Fernet.generate_key().decode()
    env = {
        **os.environ,
        "COMPOSE_PROJECT_NAME": PROJECT,
        "API_PORT": str(API_PORT),
        "WEB_PORT": str(WEB_PORT),
        "DB_PORT": str(DB_PORT),
        "CREDENTIAL_ENCRYPTION_KEY": key,
        "DOCUMENT_STORE_VOLUME": "./.imagedata/documents",
        # The suite signs in many times a minute from one address and a browser polls: raised on THIS throwaway stack
        # only (a real deployment keeps 5/minute and 120/minute; the backend suite tests the limits themselves).
        "RATE_LIMIT_LOGIN": "600/minute",
        "RATE_LIMIT_DEFAULT": "20000/minute",
    }
    compose = ["docker", "compose", "-f", str(ROOT / "docker-compose.yml")]
    status = 1
    try:
        run([*compose, "down", "-v", "--remove-orphans"], env=env, check=False)
        up = [*compose, "up", "-d", "--wait", "--wait-timeout", "600"]
        if not args.no_build:
            up.append("--build")
        run(up, env=env)
        run(
            [
                sys.executable,
                "scripts/e2e_stack.py",
                "--seed-only",
                OWNER_URL,
                "--documents",
                str(documents),
            ],
            env=env,
        )
        open_up(documents)
        npm = "npm.cmd" if os.name == "nt" else "npm"
        status = run(
            [npm, "run", "e2e", "--", *args.specs],
            env={**env, "E2E_REUSE": "1"},
            cwd=ROOT / "frontend",
            check=False,
        )
    finally:
        if args.keep:
            print(
                f"\nleft running: web http://127.0.0.1:{WEB_PORT}, api http://127.0.0.1:{API_PORT}/api/health"
            )
        else:
            run([*compose, "down", "-v", "--remove-orphans"], env=env, check=False)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
