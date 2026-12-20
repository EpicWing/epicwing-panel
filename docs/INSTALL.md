# Installing EpicWing

The short version is in the [README](../README.md). This page has the details.

# Installation

Tested on Debian 13 and Ubuntu 24.04 with systemd. You need Python 3.11 or newer (tested with 3.13), Node.js 20 or newer,
PostgreSQL 16 or newer and a reverse proxy (nginx) with a TLS certificate. Nodes need Docker.
The paths below are examples, adjust them to your setup.

## Quick install

The installer sets up PostgreSQL, nginx, the backend, the frontend, a systemd service,
TLS and the first administrator on a fresh machine. It is tested on Debian 13 and Ubuntu 24.04 (x86_64).
Run it once as root, from a checkout or an extracted release archive:

```bash
sudo bash scripts/install-panel.sh
```

It asks for the domain (or IP), the administrator e-mail and an optional e-mail for
Let's Encrypt. You can also pass them as options:

```bash
sudo bash scripts/install-panel.sh --domain panel.example.com --admin-email you@example.com --email you@example.com
```

For a Let's Encrypt certificate the domain must point to the machine and port 80 must be
reachable. Without `--email` the installer creates a self-signed certificate and browsers
show a warning. Do not run it on a machine that already runs EpicWing: it stops when it
finds an existing installation. The package output goes to `/var/log/epicwing-install.log`.
Add nodes afterwards with `scripts/install-node.sh`.

Passwords need at least 8 characters. Choose a long, unique one, because the
administrator account controls your servers.

### Installation failed, what now?

The installer does not undo a partial installation. Read the end of
`/var/log/epicwing-install.log` and the message on screen, fix the cause, then remove
the leftovers and run the installer again:

```bash
systemctl stop epicwing-panel 2>/dev/null; systemctl disable epicwing-panel 2>/dev/null
runuser -u postgres -- psql -c 'DROP DATABASE IF EXISTS epicwing' -c 'DROP USER IF EXISTS epicwing'
rm -rf /opt/epicwing /var/www/epicwing-panel /etc/ssl/epicwing /etc/systemd/system/epicwing-panel.service \
  /etc/nginx/sites-available/epicwing-panel /etc/nginx/sites-enabled/epicwing-panel \
  /etc/nginx/conf.d/epicwing-panel.conf
systemctl daemon-reload && systemctl reload nginx
```

## Manual installation

The steps below do the same by hand.

## 1. Database

Create a PostgreSQL database and a user for the panel (pick your own password):

```bash
sudo -u postgres psql -c "CREATE USER forge WITH PASSWORD 'CHANGE_ME';" -c "CREATE DATABASE forge OWNER forge;"
```

On a normal installation PostgreSQL listens on port 5432, so use
`DATABASE_URL=postgresql+psycopg://forge:CHANGE_ME@localhost:5432/forge`.
The port 5433 in `.env.example` belongs to `deploy/docker-compose.dev.yml`, which starts a database for development.

## 2. Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install .
cp ../.env.example .env
```

The backend reads `.env` from its working directory. Fill in at least:

- `DATABASE_URL`
- `EPICWING_SECRET_KEY` and `EPICWING_ENCRYPTION_KEY` (the generator commands are in `.env.example`)
  The encryption key protects the stored secrets (SMTP password, database passwords,
  two-factor secrets) and should be at least 32 characters; a shorter value works but
  the panel writes a warning to its log at every start. Do not change it later without
  entering those secrets again: a new key cannot read the old data.
- `EPICWING_ENV=production`
- `EPICWING_PUBLIC_URL`, the public address of the panel, e.g. `https://panel.example.com`

Without `EPICWING_PUBLIC_URL`, logins are rejected with "Origin not allowed." in production.

Create the tables and the first administrator:

```bash
.venv/bin/alembic upgrade head
.venv/bin/python -m app.cli create-admin --email you@example.com
```

The second command asks for the password twice.

Migrations don't run on their own, see [Updating](#updating).

## 3. Frontend

```bash
cd frontend
npm ci
npm run build
```

Copy the contents of `frontend/dist` to the directory nginx serves, e.g. `/var/www/epicwing-panel`.

## 4. Run the panel

Create the unprivileged user and give it the code. Do not use the user
`epicwing`: that is the agent's user on a node and is in the docker group.

```bash
useradd --system --user-group --home-dir /opt/epicwing/backend --no-create-home --shell /usr/sbin/nologin epicwing-panel
chown -R epicwing-panel:epicwing-panel /opt/epicwing/backend
```

Run the backend as a systemd service under that user. Use a single process, do not add
workers: the limits for sign-in attempts and the one-time tickets for the console and
the direct file transfers live in the memory of that process, so a second worker would
double every limit and a restart clears them.

```ini
[Unit]
Description=EpicWing panel
After=network-online.target
Wants=network-online.target

[Service]
User=epicwing-panel
WorkingDirectory=/opt/epicwing/backend
ExecStart=/opt/epicwing/backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8010
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

## 5. Reverse proxy

nginx serves the frontend and forwards `/api/` to the backend. The console and the
agents use WebSockets, so the upgrade headers and the long timeouts are required.

```nginx
map $http_upgrade $epicwing_upgrade {
    default upgrade;
    ''      close;
}

# Only needed when another proxy or a CDN sits in front of nginx (see below).
# set_real_ip_from 173.245.48.0/20;
# real_ip_header CF-Connecting-IP;
# real_ip_recursive on;

server {
    listen 80;
    server_name panel.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name panel.example.com;
    # ssl_certificate and ssl_certificate_key go here

    root /var/www/epicwing-panel;
    index index.html;
    client_max_body_size 16m;

    location /api/ {
        proxy_pass http://127.0.0.1:8010;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $epicwing_upgrade;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Host $host;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        # nginx does not inherit add_header into a location that sets its own, so the
        # full set is repeated here.
        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Frame-Options "DENY" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' https: wss:" always;
    }

    location / {
        add_header Cache-Control "no-cache";
        add_header Strict-Transport-Security "max-age=31536000" always;
        add_header X-Frame-Options "DENY" always;
        add_header X-Content-Type-Options "nosniff" always;
        add_header Referrer-Policy "strict-origin-when-cross-origin" always;
        add_header Content-Security-Policy "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' https: wss:" always;
        try_files $uri /index.html;
    }
}
```

### Behind a CDN or another proxy

The panel takes the client address from the connection; uvicorn replaces it with
`X-Forwarded-For` for connections from `127.0.0.1`, so directly behind this nginx the
real client is already seen. If Cloudflare, a load balancer or a second proxy is in
front, nginx must be told to trust it, otherwise every user shows up with the address
of the CDN: the per-IP limits for sign-in and password reset then share one bucket for
all users and the audit log records the wrong address.

```bash
# Cloudflare ranges: https://www.cloudflare.com/ips/
bash scripts/install-panel.sh --real-ip-from "173.245.48.0/20,103.21.244.0/22,..." \
  --real-ip-header CF-Connecting-IP
```

Both values may also come from the environment (`EPICWING_REAL_IP_FROM`,
`EPICWING_REAL_IP_HEADER`). Only known header names are accepted
(`CF-Connecting-IP`, `X-Forwarded-For`, `X-Real-IP`, `True-Client-IP`) and the list is
checked for addresses before it reaches the nginx file.

## 6. Nodes

Add a node in the admin area. `scripts/install-node.sh` installs the agent on the node.
The agent binary (`epicwing-agent-linux-amd64`) and its checksum file `SHA256SUMS` are attached to each
GitHub release. Install with `--url <release asset url> --sha256 <hash>`, or download the file
yourself and pass it with `--binary`.

The quickest way is `install.sh node`, see the README: it downloads the agent of the
release and checks it. Manually, for example with release v1.0.0 (run as root on the
node, it asks for the enrollment token shown in the admin area). Take the checksum from
`SHA256SUMS` on the release page:

```bash
sudo bash scripts/install-node.sh --panel https://panel.example.com \
  --url https://github.com/EpicWing/epicwing-panel/releases/download/v1.0.0/epicwing-agent-linux-amd64 \
  --sha256 <checksum of epicwing-agent-linux-amd64 from SHA256SUMS>
```

Docker must already be installed on the node.

### Windows nodes

Windows 10 1809 or newer, Windows 11 and Windows Server 2019 or newer (64-bit) can be
nodes, without Docker or WSL. In the admin area add a node, switch the install command
to Windows and run it in PowerShell as administrator. The agent runs as the Windows
service `EpicWingAgent`, servers live in `C:\ProgramData\EpicWing\servers`. Only
Windows eggs run there. Details, the list of eggs and what is different from Linux are
in [WINDOWS.md](WINDOWS.md).

# Updating

With the installer (panel first, then every node):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

Windows nodes, in PowerShell as administrator:

```powershell
$env:EPICWING_ACTION='update'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
```

## Manual update

Back up the database first.

```bash
sudo -u postgres pg_dump -Fc YOUR_DB > /var/backups/epicwing-$(date +%F).dump
```

Then update the code and run this in `backend`, as the panel's user, not as root:

```bash
chown -R epicwing-panel:epicwing-panel /opt/epicwing/backend
runuser -u epicwing-panel -- env HOME=/opt/epicwing/backend .venv/bin/pip install --no-cache-dir .
runuser -u epicwing-panel -- .venv/bin/alembic upgrade head
systemctl restart epicwing-panel
```

Rebuild the frontend and copy `frontend/dist` to the nginx directory again. Update the
agent on your nodes so it matches the panel version.

To roll back, go back to the previous code and restore the dump:

```bash
systemctl stop epicwing-panel
sudo -u postgres pg_restore --clean --if-exists -d YOUR_DB /var/backups/epicwing-DATE.dump
```

Start the panel again afterwards. Everything created after the backup is gone.

# Troubleshooting

**Where are the logs?**
Panel: `journalctl -u epicwing-panel -n 200`. Linux node: `journalctl -u epicwing-agent -n 200`.
Windows node: `C:\ProgramData\EpicWing\agent\agent.log`. Installer: `/var/log/epicwing-install.log`.

**A node stays offline.**
The agent connects to the panel over HTTPS (`/api/agent/ws`), the panel never connects to
the node. Check on the node that the panel address is reachable
(`curl -I https://panel.example.com/api/health`) and read the agent log. If nginx only
lets known addresses reach `/api/agent/`, add the address of the node. A wrong system
time breaks TLS, check it with `timedatectl`.

**Enrolling fails.**
An enrollment token works once and expires. Create the node again in the panel and
copy the new command. A 403 while enrolling usually comes from the nginx allow list
above.

**"The checksum of the agent does not match".**
The download is broken or does not belong to this version of the installer. Run the
command again. If it keeps failing, do not install the file and open an issue.

**A server starts, but nobody can connect.**
The server listens on the port of its allocation. Open that port (TCP and UDP) in the
firewall of the node and, at home, forward it on the router. Minecraft gets the port
written into `server.properties` before every start. If the address of the allocation
is not the public address of the node, players have to use the public one.

**A server stops with exit code 137.**
It ran out of memory: give it more memory in its settings, or lower the Java heap in
the startup command. Eggs start Java with 80 % of the limit for the heap.

**A backup or an install fails with "no space left".**
The disk of the node is full. Free space or delete old backups. The node page shows how
full the disk is.

**Windows node: servers do not start after a Windows update.**
They start again by themselves once the service runs. Check with
`Get-Service EpicWingAgent` and the agent log.

# Production notes

- `EPICWING_ENV=production` also turns off `/docs` and `/openapi.json`.
- `EPICWING_DELETED_SERVER_DAYS` sets how many days a deleted server can be restored (default 7, `0` deletes at once).
- `EPICWING_ALLOWED_ORIGINS` is only needed if the panel is reachable under more than one address.
- Use HTTPS only.
