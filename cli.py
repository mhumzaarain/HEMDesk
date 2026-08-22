#!/usr/bin/env python3
"""Developer/operator CLI — one place for the docker and dev
workflows. Run `uv run cli.py --help` for the command list."""

import os
import secrets
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import typer

app = typer.Typer(
    context_settings={"help_option_names": ["-h", "--help"]},
    no_args_is_help=True,
)

ROOT = Path(__file__).resolve().parent
STACK_NAME = "hemdesk"
DEV_LAYERING = "-f docker-compose.yml -f docker-compose.dev.yml"
PROD_LAYERING = "-c docker-compose.yml -c docker-compose.prod.yml"


def _run(cmd: str, env: dict | None = None) -> None:
    """Every shell-out goes through here — tests fake it."""
    print(f"$ {cmd}")
    result = subprocess.run(
        cmd, shell=True, cwd=ROOT, env={**os.environ, **(env or {})}
    )
    if result.returncode:
        raise typer.Exit(result.returncode)


def _capture(cmd: str) -> str:
    """Captured shell-out (container lookups) — tests fake it."""
    result = subprocess.run(
        cmd, shell=True, cwd=ROOT, capture_output=True, text=True
    )
    return result.stdout.strip()


def read_env_file() -> dict[str, str]:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        sys.exit("No .env file — run: uv run cli.py init-workspace")
    values: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip()
    return values


def environment() -> str:
    return read_env_file().get("ENVIRONMENT", "development")


def _dev_compose() -> str:
    return f"docker compose {DEV_LAYERING} -p {STACK_NAME}"


def _generate_secret(length: int = 50) -> str:
    chars = "abcdefghijklmnopqrstuvwxyz0123456789@%^*(-_=+)"
    return "".join(secrets.choice(chars) for _ in range(length))


def _set_env_key(env_path: Path, key: str, value: str) -> None:
    lines = env_path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@app.command()
def init_workspace(
    keep_volume: bool = typer.Option(
        False,
        "--keep-volume",
        help="Proceed even though a database volume already exists",
    ),
):
    """Create .env from .env.example with freshly generated secrets."""
    env_path = ROOT / ".env"
    if env_path.is_file():
        sys.exit(".env already exists — refusing to overwrite it.")
    volume = _pgdata_volume()
    if volume and not keep_volume:
        sys.exit(
            f"A database volume already exists: {volume}\n\n"
            "PostgreSQL reads POSTGRES_PASSWORD only when it first creates\n"
            "its data directory. That volume already has a password, and it\n"
            "will reject the new one this command would generate.\n\n"
            "To start over, which deletes everything in that database:\n"
            f"    {_dev_compose()} down\n"
            f"    docker volume rm {volume}\n"
            "    uv run cli.py init-workspace\n\n"
            "To keep the data:\n"
            "    uv run cli.py init-workspace --keep-volume"
        )
    shutil.copy(ROOT / ".env.example", env_path)
    _set_env_key(env_path, "ENVIRONMENT", "development")
    generated = {}
    for key in ("SECRET_KEY", "POSTGRES_PASSWORD", "DEMO_PASSWORD"):
        generated[key] = _generate_secret()
        _set_env_key(env_path, key, generated[key])
    print("Initialized .env with generated secrets.")
    if volume:
        print(
            f"\n{volume} still uses the old password. Start the database,\n"
            "then run this once to change it to the new one:\n\n"
            "    uv run cli.py compose-up -d db\n"
            f"    {_dev_compose()} exec db psql -U cmms -d postgres "
            f"-c \"ALTER USER cmms WITH PASSWORD "
            f"'{generated['POSTGRES_PASSWORD']}'\"\n\n"
            "Any accounts already in that database keep their old passwords —\n"
            "the DEMO_PASSWORD just written to .env does not apply to them. To\n"
            "change one, run:\n\n"
            "    uv run cli.py manage changepassword admin"
        )


@app.command()
def compose_up(
    detach: bool = typer.Option(False, "--detach", "-d", help="Run in background"),
    services: list[str] | None = typer.Argument(
        None, help="Only start these services (default: the whole stack)"
    ),
):
    """Start the development stack (hot-reloading runserver on :8000)."""
    if environment() == "production":
        sys.exit(
            "compose-up is development-only — this .env says "
            "ENVIRONMENT=production. Use stack-deploy."
        )
    cmd = f"{_dev_compose()} up"
    if detach:
        cmd += " -d"
    if services:
        cmd += " " + " ".join(services)
    _run(cmd)


@app.command()
def restart(service: str = typer.Argument("worker", help="Service to restart")):
    """Restart a dev-stack service (e.g. the worker after task-code changes)."""
    if environment() == "production":
        sys.exit("restart is development-only — Swarm restarts services itself.")
    _run(f"{_dev_compose()} restart {service}")


@app.command()
def compose_down():
    """Stop the development stack."""
    if environment() == "production":
        sys.exit("compose-down is development-only. Use stack-rm.")
    _run(f"{_dev_compose()} down")


@app.command()
def compose_build():
    """Build the production images locally, under the published image's name.

    Used only when the node cannot reach the registry or is not amd64 —
    normal deploys pull the published image instead. Also doubles as the
    pre-PR smoke build.
    """
    environment()  # touch .env so the missing-file hint fires early
    _run(f"docker compose -f docker-compose.yml -p {STACK_NAME} build")


def _quoted_env_keys(values: dict[str, str]) -> list[str]:
    return [
        key
        for key, value in values.items()
        if value and (value[0] in "'\"" or value[-1] in "'\"")
    ]


@app.command()
def stack_deploy():
    """Deploy the production stack to a single-node Docker Swarm."""
    values = read_env_file()
    if values.get("ENVIRONMENT", "development") != "production":
        sys.exit(
            "stack-deploy is production-only — set ENVIRONMENT=production in .env."
        )
    quoted = _quoted_env_keys(values)
    if quoted:
        sys.exit(
            "Quoted values in .env: " + ", ".join(quoted) + ". Swarm passes "
            "env values to containers verbatim (quotes included) — remove them."
        )
    if _capture("docker info --format {{.Swarm.LocalNodeState}}") != "active":
        sys.exit("Docker Swarm is not active on this node — run: docker swarm init")
    # --resolve-image never: Swarm's default ("always") re-resolves the tag to
    # a registry digest and pins the service to that digest, ignoring any
    # image already on the node. That breaks the ARM/offline path (a locally
    # built image gets silently replaced by the pulled amd64 digest) and it
    # means a local `compose-build` cannot actually be used to run a build
    # before it is pushed. On a single node there is nothing to gain from
    # digest pinning, so always deploy exactly the image present on this node.
    # Do not remove this flag.
    _run(
        f"docker stack deploy --detach --resolve-image never "
        f"{PROD_LAYERING} {STACK_NAME}",
        env=values,
    )


@app.command()
def stack_rm():
    """Remove the production stack."""
    _run(f"docker stack rm {STACK_NAME}")


def _pgdata_volume() -> str:
    """The database volume's name, or "" when it does not exist.

    Also "" when docker is unreachable — _capture swallows the error. That
    is deliberate: preparing .env before installing docker stays possible.
    """
    return _capture(
        f"docker volume inspect {STACK_NAME}_pgdata --format {{{{.Name}}}}"
    )


def _find_container(service: str) -> str:
    if environment() == "production":
        sep = "_"
    else:
        sep = "-"
        if service == "web":
            service = "runserver"  # dev stack runs runserver instead of web
    found = _capture(
        f"docker ps -q -f name={STACK_NAME}{sep}{service} -f status=running"
    ).splitlines()
    if not found:
        sys.exit(f"No running {service} container found for stack {STACK_NAME}.")
    return found[0]


@app.command()
def shell():
    """Django shell inside the running web container."""
    _run(f"docker exec -it {_find_container('web')} python manage.py shell")


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def manage(ctx: typer.Context):
    """Run a manage.py command inside the running web container."""
    _run(
        f"docker exec -it {_find_container('web')} python manage.py "
        f"{' '.join(ctx.args)}"
    )


@app.command()
def logs(service: str = typer.Argument("web", help="Service name")):
    """Tail a running service's logs."""
    _run(f"docker logs -f --tail 100 {_find_container(service)}")


@app.command()
def db_backup(file: str = typer.Argument(None, help="Target file (default backups/)")):
    """pg_dump the database (works in dev and prod)."""
    values = read_env_file()
    user = values.get("POSTGRES_USER", "cmms")
    database = values.get("POSTGRES_DB", "cmms")
    target = (
        Path(file)
        if file
        else ROOT / "backups" / f"hemdesk-{date.today():%Y-%m-%d}.dump"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    container = _find_container("db")
    _run(
        f"docker exec {container} pg_dump -U {user} -Fc -f "
        f"/tmp/hemdesk-backup.dump {database}"
    )
    _run(f'docker cp {container}:/tmp/hemdesk-backup.dump "{target}"')
    _run(f"docker exec {container} rm /tmp/hemdesk-backup.dump")
    print(f"Backup written to {target}")


@app.command()
def db_restore(
    file: str,
    yes: bool = typer.Option(False, "--yes", help="Confirm replacing the database"),
):
    """Restore a pg_dump backup (DESTRUCTIVE — replaces current data)."""
    if not yes:
        sys.exit("db-restore replaces the current database. Re-run with --yes.")
    values = read_env_file()
    user = values.get("POSTGRES_USER", "cmms")
    database = values.get("POSTGRES_DB", "cmms")
    container = _find_container("db")
    _run(f'docker cp "{file}" {container}:/tmp/hemdesk-restore.dump')
    _run(
        f"docker exec {container} pg_restore --clean --if-exists "
        f"-U {user} -d {database} /tmp/hemdesk-restore.dump"
    )
    _run(f"docker exec {container} rm /tmp/hemdesk-restore.dump")


@app.command(
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def test(ctx: typer.Context):
    """Run the test suite."""
    # pytest does not go through manage.py, so nothing loads .env for it
    # (see the comment in manage.py). Pass the values in ourselves, the
    # way stack_deploy does — the settings modules read os.environ only.
    _run(
        "uv run pytest" + (" " + " ".join(ctx.args) if ctx.args else ""),
        env=read_env_file(),
    )


@app.command()
def lint():
    """Ruff check."""
    _run("uv run ruff check .")


@app.command()
def format():
    """Ruff format + import sort."""
    _run("uv run ruff format .")
    _run("uv run ruff check . --fix --select I")


if __name__ == "__main__":
    app()
