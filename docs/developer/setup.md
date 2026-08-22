# Setup & contributing

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Docker.

**Step 1 — set up and start the app.** In your first terminal:

```bash
uv sync
uv run cli.py init-workspace   # creates .env with generated secrets
uv run cli.py compose-up       # db, ollama (models auto-pull), app on :8000
```

Leave this running. It stays in the foreground and prints the app's logs.

**Step 2 — create the accounts.** The stack is up but has no users yet, so
nobody can log in. Open a **second terminal** and run:

```bash
uv run cli.py manage seed_demo
```

**Step 3 — log in.** Open <http://127.0.0.1:8000> and sign in as **`admin`**.

**The password is in your `.env` file, on the `DEMO_PASSWORD` line.**
`init-workspace` generates a random one, so open `.env` and copy it. To use a
password you pick yourself, edit `DEMO_PASSWORD` in `.env` *before* step 2.

`compose-up` starts the whole dev stack in Docker — see
[Deployment](deployment.md) for what's running and how to work with it
(restarting the worker, running commands inside a container, and so on).

## What `init-workspace` does

`init-workspace` prepares your `.env` file. It is not just a file copy. It does
five things, in this order:

1. **It checks whether `.env` already exists.** If it does, the command stops
   and changes nothing. It will never overwrite a configured environment, so it
   is safe to run by mistake.
2. **It checks whether a database volume already exists.** If `hemdesk_pgdata`
   is present, the command stops. PostgreSQL sets its password when it first
   creates its data directory and never again, so an existing volume would
   reject the new password this command generates. The message names two ways
   forward: delete the volume and start with an empty database, or re-run with
   `--keep-volume` and change the existing database's password to match. With
   `--keep-volume`, any accounts already in that database keep their old
   passwords — the new `DEMO_PASSWORD` written to `.env` does not apply to
   them. Change one with `uv run cli.py manage changepassword admin`.
3. **It copies `.env.example` to `.env`.**
4. **It sets `ENVIRONMENT` to `development`.**
5. **It replaces three placeholder values with freshly generated secrets** —
   `SECRET_KEY`, `POSTGRES_PASSWORD` and `DEMO_PASSWORD`. Each new value is 50
   random characters.

Step 5 is the reason the command exists. `.env.example` is committed to the
repository, so its placeholder values are public. Generating real values at
setup time means every developer's machine, and every deployment, gets its own
secrets instead of the ones printed in the example file.

The generated characters deliberately exclude `$`, `#`, `!` and quote marks.
Those would either break how `.env` is read, be treated as a variable
reference by Docker Compose, or be changed by your shell when a command
containing the password is pasted into it.

### Why a volume may already exist

Every checkout on your machine shares one database. `cli.py` always runs
Docker with the project name `hemdesk`, so the folder you start the stack from
decides only which `.env` supplies the password — not which database it
reaches. A second clone, a git worktree, or a deleted `.env` therefore meets
the database the first one created.

If two checkouts disagree about `POSTGRES_PASSWORD`, only one of them can
start the stack. Copy the `POSTGRES_PASSWORD` line between their `.env` files
to make both work.

### What it does not do

`init-workspace` only prepares the configuration file. It is the first step of
setup, not the whole of it. After running it you still need to:

- start the stack — `uv run cli.py compose-up`. The database tables are created
  for you here: the app container runs the migrations itself as it starts.
- create the accounts — `uv run cli.py manage seed_demo` in development, or
  `uv run cli.py manage create_superuser` in production. Until you do this
  nobody can log in, because a fresh database has no users.

It also does not install dependencies. Run `uv sync` first, as the quick start
above shows.

## The demo accounts

`seed_demo` creates a full demo world — equipment, complaints, work orders,
PPM schedules — plus these accounts, which all share the `DEMO_PASSWORD` from
your `.env`:

| Username | Role | What it's for |
| --- | --- | --- |
| `admin` | Admin | The whole app, plus the Django admin at `/admin/` |
| `engineer1`, `engineer2`, `engineer3` | Biomedical Engineer | Queue, work orders, dashboard |
| `staff1` … `staff10` | Staff | Lodging and tracking their own complaints |

Log in as `admin` to see every sidebar link; the others are there so you can
check how each role's view differs.

!!! note
    `seed_demo` refuses to run if any equipment already exists, so it is a
    one-shot on a fresh database rather than something you re-run. To start
    over, delete the data and seed again:

    ```bash
    docker compose -f docker-compose.yml -f docker-compose.dev.yml -p hemdesk down -v
    uv run cli.py compose-up
    uv run cli.py manage seed_demo
    ```

These accounts are for development only — their password is shared and
well known, so never run `seed_demo` on a real deployment. Production creates
its admin a different way; see
[Deployment](deployment.md#create-the-first-admin-account).

## Two ways to run the app in development

Both serve the **same app against the same database** — the difference is
only where the Django process runs. You can switch between them any time.

### Option A — everything in Docker

```bash
uv run cli.py compose-up
```

Django (hot-reloading), the background worker, and Ollama all run as
containers; code edits reload automatically. App on <http://127.0.0.1:8000>.

**When to use it:** everyday development. One command, nothing else to
manage, and every feature works out of the box — background jobs, AI
assistant, model auto-download.

### Option B — Django on your machine, infrastructure in Docker

```bash
uv run cli.py compose-up -d db ollama   # just the infrastructure
uv run python manage.py migrate
uv run python manage.py seed_demo       # demo data + accounts (needed to log in)
uv run python manage.py runserver
```

Same app, same URL, same data.

**When to use it:** when you want your IDE's debugger attached to the
Django process — breakpoints, step-through, profiling — or you're iterating
on something where running Python directly feels quicker.

Two things to know in this mode:

- Background jobs (assistant answers, report generation, manual indexing)
  are processed by the worker, which isn't running yet — start it in a
  second terminal when you need those features:
  `uv run python manage.py procrastinate worker`
- Model downloads still happen automatically: add `ollama-init` to the
  `compose-up` line (or run the full stack once) to pull the AI models.

## Checks

- Tests: `uv run cli.py test` (needs the database container running). This
  command passes your `.env` values to pytest. Running `uv run pytest`
  directly does not — Django reads the database password from the
  environment, so a bare pytest run falls back to a default password and
  cannot connect.
- Lint: `uv run cli.py lint`
- Format: `uv run cli.py format`
- Docs: `uv run mkdocs serve`

## Cutting a release

A release is what publishes a production image. Tag a commit that is already on
`main`:

```bash
git tag v1.0.0
git push origin v1.0.0
```

The `Release` workflow builds the image and publishes it to
`ghcr.io/mhumzaarain/hemdesk` as `1.0.0`, and moves `latest` to it. Operators
then choose that release with the `IMAGE_TAG` line in their `.env` — see the
[deployment guide](deployment.md#which-image-production-runs).

The first release needs one manual step afterwards, once and never again. A
package published by a workflow starts out private, even from a public
repository. Open **Packages** on the account, choose `hemdesk`, then **Package
settings**, then **Change visibility**, and set it to public. Until that is
done, every pull fails with `denied: denied`, which looks like a broken
workflow but is not one.

## Conventions

For coding conventions and the pull request process, see [CONTRIBUTING.md on GitHub](https://github.com/mhumzaarain/HEMDesk/blob/main/CONTRIBUTING.md).

## Troubleshooting

### `password authentication failed for user "cmms"`

The app cannot log in to the database, and the message appears as the stack
starts. The database container looks healthy, because its health check
connects locally, where no password is required.

The database's password and the one in your `.env` disagree. This happens when
a `.env` is created after the database volume — see
[Why a volume may already exist](#why-a-volume-may-already-exist).

To fix it while keeping your data, start the database and change its password
to the one in your `.env`:

```bash
uv run cli.py compose-up -d db
docker compose -f docker-compose.yml -f docker-compose.dev.yml -p hemdesk exec db \
  psql -U cmms -d postgres -c "ALTER USER cmms WITH PASSWORD 'the value from .env'"
```

To fix it by starting with an empty database instead:

```bash
uv run cli.py compose-down
docker volume rm hemdesk_pgdata
uv run cli.py compose-up
uv run cli.py manage seed_demo
```
