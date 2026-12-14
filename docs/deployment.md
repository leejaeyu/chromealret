# Deployment

## Standard local-to-server workflow

The working rule for this project is: develop and verify locally, commit the verified
changes to Git, then deploy that commit to the existing Ubuntu server. The production
server is not the place to edit source files.

### 1. Work locally

```powershell
cd D:\chromeheart
./start.ps1
```

Use the local dashboard at `http://127.0.0.1:3001`. Before deploying, verify the feature
in the browser and run the same checks every time:

```powershell
pytest -q
python manage.py check
Push-Location frontend
npm run build
Pop-Location
```

Do not commit `.env`, anything under `data/` or `logs/`, `frontend/node_modules/`, or
`frontend/.next/`. The repository ignore rules already exclude them.

### 2. Commit the verified work

```powershell
git status
git diff
git add <changed-files>
git commit -m "feat: describe the verified change"
git log -1 --oneline
```

The repository uses `main` with `origin` at
<https://github.com/leejaeyu/chromealret.git>. After committing verified changes, push:

```powershell
git push origin main
```

Pushing to GitHub does not deploy the server. Deployment still transfers the local
committed tree directly over SSH and requires the server-side Compose checks below.
The GitHub repository is public: keep credentials, runtime databases, logs, and raw
research captures out of Git. Raw captures under `docs/research/captures/` are ignored
because downloaded HTML can contain embedded keys or session-specific values.

### 3. Deploy when the user says “서버에 배포해”

Connect with the saved workstation key:

```powershell
ssh -i "$env:USERPROFILE\.ssh\id_rsa" root@130.94.29.233
```

The target is `/opt/chromeheart`. A deployment transfers source and Docker files, but
preserves these server-only files:

- `/opt/chromeheart/.env`, host overrides and the Django encryption key
- `/opt/chromeheart/data/`, admin accounts, Telegram connection, settings, and databases
- `/opt/chromeheart/logs/`, runtime logs

Never overwrite those paths with the local development `.env` or database. The normal
server update is:

```bash
cd /opt/chromeheart
docker compose up -d --build
docker compose ps
docker compose logs --tail=80 backend
```

The backend migration runs when the container starts. If a deployment changes database
schema or persistent data, back up `/opt/chromeheart/data/` first and verify the backup
before restarting the services.

For a backend-only patch, compare the deployed source with the local committed tree
first. Reconcile any server-only fixes locally rather than overwriting them. Create
consistent backups of both SQLite databases with the SQLite backup API (copying just
the `.db` file while WAL is active is not sufficient), and preserve the server's secret
key and environment files. Transfer an explicit allowlist of committed source paths;
do not replace runtime data, Compose overrides, or frontend files for a backend fix.
Build with `docker compose build backend`, then restart only that service using
`docker compose up -d --no-deps backend`. Keep the previous image and source archive
until live health and real product observations are verified. Record the deployed
commit independently: this server's Git working tree is not a clean clone of origin.

For multi-product inventory fixes, verify each `stock_probe_jobs.product_key` has only
its own `stock_observations.variant_id`, and check for page-scan UNIQUE constraint
errors. Existing failed pages should recover through the normal scanner; do not clear
snapshots, connections, or notification history to force rediscovery.

### 4. Verify after deployment

The standard production URL is [http://130.94.29.233/login](http://130.94.29.233/login).
Port 3000 remains available for compatibility; both ports serve the same frontend.
Check all of the following before calling the deployment complete:

```bash
cd /opt/chromeheart
docker compose ps
curl -fsS http://127.0.0.1:8000/api/health/
curl -fsSI http://127.0.0.1:3000/login
docker compose logs --since=10m backend | grep -E "menu check (started|parsed|failed)"
```

Then open the production URL in the browser, confirm the login page, log in with the
existing operator account, check the dashboard's next check time and Telegram status, and
press `테스트 메시지` once. A successful test must appear in the bot chat before the
deployment is considered complete.

If the status says `CONNECTED` but the test says the Telegram connection is invalid, inspect
the server-only environment file first. `DJANGO_SECRET_KEY` must be one complete line, and
the container must be recreated after changing it:

```bash
awk '{print NR, length($0), index($0,"=")}' /opt/chromeheart/.env
docker compose up -d --force-recreate backend frontend
```

The Telegram token is encrypted in the Django database with this key. A malformed or
changed key makes the status look connected while token decryption returns an empty value.

### Deployment notes

- The current public binding is frontend `0.0.0.0:3000`; backend stays on `127.0.0.1:8000`.
- The current server has no HTTPS domain yet. Add Nginx or Caddy with TLS before exposing
  this to general users.
- Keep the SSH private key only on the workstation. Do not copy it to the server or image.

## Windows development

1. Copy `.env.example` to `.env` and set Telegram values if notifications are wanted.
2. Run `./start.ps1` in PowerShell.
3. Browse to `http://127.0.0.1:8000`.

## Linux with Docker

1. Copy `.env.example` to `.env` only when host-level overrides are needed; do not commit `.env`.
2. Run `docker compose up -d --build`.
3. Data and rotating logs are mounted in `./data` and `./logs`.

### Current Ubuntu server access

From Windows PowerShell, connect with the SSH key configured on the workstation:

```powershell
ssh -i "$env:USERPROFILE\.ssh\id_rsa" root@130.94.29.233
```

The deployed project lives at `/opt/chromeheart`. After connecting, use:

```bash
cd /opt/chromeheart
docker compose up -d --build
docker compose ps
docker compose logs -f backend
```

Keep the private key local and never copy it into the project or Docker image. The server's
`data/` directory is the persistent source of the Django database, encrypted Telegram
connection, runtime settings, and generated Django secret key; back it up before replacing
the directory.

The Compose configuration binds the dashboard to loopback only. Use an SSH tunnel for remote administration, for example `ssh -L 8000:127.0.0.1:8000 user@host`.

The service uses `restart: unless-stopped`. Inspect logs with `docker compose logs -f` or `logs/monitor.log` when using the shell launcher.

For a non-Docker Linux host, run `bash start.sh` under systemd or another process supervisor. Keep `HOST=127.0.0.1` unless the dashboard is protected by an authenticated reverse proxy.

## Django + Next.js control room

Create the first operator account with `python manage.py migrate` followed by `python manage.py createsuperuser`. Start Django with `bash start-django.sh` (or `./start-django.ps1` on Windows), then start the frontend with `cd frontend && npm install && npm run dev`. Open `http://localhost:3000`. Next.js proxies `/api/*` to Django, so session cookies and API calls work without exposing the backend publicly.

### Telegram cart flow worker

`dashboard.0003` and `dashboard.0004` create the per-member Chrome Hearts account,
cart-request state, and Telegram update offset. Compose runs migrations before the
backend starts. The backend process also starts a daemon cart poller that reads only
callback updates for connected member bots. Preserve `data/django.sqlite3` and
`data/django_secret.key` across deployments; replacing either will disconnect or
make stored Telegram/Chrome Hearts secrets undecryptable.

### Request latency and memory

Run a single Gunicorn process with four gthread request threads. Multiple worker processes would each start a monitor and Telegram poller. Threads allow login/status requests to proceed while a manual check waits for upstream pages. Access logs record method, path, status and elapsed seconds without query strings or credentials.

The UI fonts are bundled by next/font at build time and served by this application; browsers do not fetch Google Fonts during page navigation. Build hosts require access to Google Fonts.

Check free -h, swapon --show, vmstat 1 5 and /proc/pressure/memory before changing swap. This server already has approximately 4 GB swap; increasing swap is not a substitute for physical RAM or a remedy for network/request queue latency.
