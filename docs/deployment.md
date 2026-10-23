# Deployment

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
ssh -i "$env:USERPROFILE\\.ssh\\id_rsa" root@130.94.29.233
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
