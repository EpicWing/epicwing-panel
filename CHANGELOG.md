# Changelog

## 1.0.0 (2027-01-01)

The first stable release. Windows machines can be nodes, deleted servers can be restored, and several servers can be moved to another node at once.

### What's new

- Deleted servers can be restored. They stay in a list for 7 days with their ports, databases and settings, then they are removed for good. `EPICWING_DELETED_SERVER_DAYS` changes the number of days, `0` deletes at once. Servers that were never installed are still removed right away
- Several servers can be moved to another node at once: select them under Admin, All servers. They are moved one after the other, running servers are stopped and started again. If a move fails, the server starts again on the old node
- Deleting a server in the admin list asks for its name
- Windows nodes: a Windows PC, Windows Server 2019 or newer, or a Windows VPS can be a node. `scripts/install-windows.ps1` installs the agent as a Windows service, without WSL or Docker. Game servers run as Windows programs with memory and CPU limits, Java and Node.js are downloaded when an egg needs them. Three Windows eggs come with the panel: Paper, Vanilla Minecraft and a Node.js Discord bot. When adding a node, the install command can be switched to Windows, and the panel only offers eggs that fit the node. See `docs/WINDOWS.md`
- Linux eggs on a Windows 11 PC: `scripts/install-windows-wsl.ps1` sets up WSL 2 with Docker and the normal Linux agent. See `docs/WINDOWS-WSL.md`
- The node installer checks WSL: systemd has to run, the data folder must not be on a Windows drive, and WSL must use the mirrored network mode
- Server settings are one column: general, then restarts and limits, then the danger zone with moving, reinstalling and deleting. The Transfer tab is gone, moving to another node is in Settings. The SFTP details are under Files
- Scheduled backups rotate: when the backup limit of the server is reached, the new backup replaces the oldest one that is not locked. Before, every scheduled backup failed from then on. The old one is only deleted after the new one is finished, so for that time the node needs room for one more. Lock the backups you want to keep
- The DDoS tab is called Traffic
- Files: the SFTP access is a button next to New Folder and opens in a dialog, instead of a box below the file list

### Fixed

- The config files of an egg are applied before every start, as Pterodactyl does: for example the port of the allocation goes into `server.properties`, so a Minecraft server on another port than 25565 is reachable. Supported are the parsers properties, ini, file, json and yaml. xml (Space Engineers) is not supported yet and is skipped. If a file cannot be read or written, the server still starts and the panel log says why
- Agent: after the panel moved to another address, the agent could stay on a connection to the old machine and not reconnect. Every attempt now opens a new connection and looks up the name again
- Starting a server could show "The container was removed" for a moment: the panel removes and recreates the container on every start, and the agent's report of that removal sometimes came after the status had already changed to starting. The panel now ignores the removals it asked for itself
- Panel installer on a fresh Debian or Ubuntu: the nginx site was written to `conf.d` and also linked into `sites-enabled`, so nginx loaded it twice and warned about a conflicting server name. The installer now picks the place after nginx is installed. On a panel that already shows the warning, `rm /etc/nginx/sites-enabled/epicwing-panel && systemctl reload nginx` removes the second copy
- Scheduled backups failed when more than two on one node started at the same time. They now wait for their turn, for up to two hours
- A very large YAML config file of a server could stop the whole panel for some seconds at every start
- Windows nodes: a server that left a background program behind stayed on "Running"

### Security

- New nodes run the web proxy with Caddy 2.11.9 instead of 2.10. A node that is already installed keeps its version: put the `PROXY_IMAGE` from `scripts/install-node.sh` into `web.proxy_image` in `/etc/epicwing-agent/policy.json` and run `systemctl restart epicwing-agent`. Game servers keep running
- Windows nodes: the folders for servers, runtimes and backups were writable for every local user of the machine, and game servers run as SYSTEM. The installer now restricts them to SYSTEM and administrators

- The release page has a `SHA256SUMS` file for the agent binaries. `scripts/agent-checksums.sh` builds the agent like the release and writes the checksums into the installers, the release checks that they match
- The status "beta" is gone from the README, the limitations describe what 1.0 does and does not do

### Update

Update the panel first, then the nodes, the same way as before:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

This version has two database migrations. They only add a column to servers (for deleted servers) and one to nodes (Linux or Windows). Existing nodes count as Linux nodes until their agent reports otherwise.

## 0.5.2-beta (2026-12-22)

A security and stability release. Update the panel and every node.

### Security

- The agent is built with Go 1.26.12, which fixes four vulnerabilities in the HTTP code of the standard library
- Moving a server to another node ignored the memory and storage limits of that node, so the owner of a server could get around them
- Only administrators can change the email address of another account. With the permission `users.manage` alone, a changed address and "forgot password" were enough to take over a normal account

### Fixed

- While a server was being installed or a new image was downloaded, every other server on the same node had to wait: start, status and console could time out for up to 30 minutes. Installations no longer block other servers, two of them run at the same time per node
- A server stayed on "Installing" forever when the panel was restarted during the installation or the node did not answer in time. It now shows an error and can be installed again. An installer that was cut off is also ended on the node
- Clicking install twice could run the install script twice in the same folder

### Update

On the panel, and then on every node:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

There are no database changes. Running game servers keep running while the agent is updated.

## 0.5.1-beta (2026-12-15)

A small release: Java servers get more room outside the heap, and nodes are ready for the updated marketplace.

### What's new

- Minecraft eggs start Java with `-XX:MaxRAMPercentage=80.0` instead of `95.0`. Containers run without swap, so at 95 % there was too little memory left for Metaspace and network buffers and a busy server could be killed with exit code 137. A migration changes existing eggs that still use `MaxRAMPercentage=95.0` or `-Xmx{{SERVER_MEMORY}}M` (the whole limit). Servers keep their own startup command, so running servers are not touched. To change one, edit its startup command under Launch and restart it
- The Pterodactyl egg images moved from `ghcr.io/ptero-eggs` to `ghcr.io/pterodactyl`, the old place is archived and gets no updates. New nodes allow both. `install.sh update node` adds `ghcr.io/pterodactyl/*` to `allowed_images` in an existing `policy.json` (with a backup of the file) and restarts the agent
- Phones: larger touch targets, and inputs use 16px text so the browser does not zoom in

### Marketplace

The official catalog was updated at the same time. It is loaded by every panel, so this needs no panel update, but installing from it needs the node update above.

- 42 templates follow the Pterodactyl eggs to the new image place and get a new patch version
- New: Minecraft Paper, Purpur, Fabric, NeoForge, Velocity and Bedrock, Unturned, Don't Starve Together and Arma Reforger
- Java templates use 80 % of the memory limit for the heap
- The Velocity template creates a random forwarding secret. Upstream derives it from the install time, which can be guessed

### Update

Panel (makes a database backup first). This release has one database migration, it only changes the startup command of eggs.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

Nodes, so they can run templates with the new images:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

The agent itself has no changes.

## 0.5.0-beta (2026-12-09)

### What's new

- SCP: Secret Laboratory servers that ask "Do you accept the EULA?" in the console now show the same accept dialog as Minecraft. Accepting answers `yes` in the console, the server keeps running
- Console input works while a server is starting, not only once it runs. Games that wait for an answer during start (like the SCP: SL EULA) can be answered by hand. Input stays locked while a server installs
- Marketplace works on a new panel without extra setup: when `EPICWING_MARKETPLACE_REGISTRIES` is not set, the official catalog `EpicWing/epicwing-catalog` is used. Set it to `off` or leave it empty to turn the marketplace off, or to `owner/repository` (comma separated) for other catalogs. Panels that already set it keep their value
- The console keeps the connection state and the server state apart. A server that reports an error no longer looks like a lost connection, and a lost connection shows as closed instead of the last server state

### Security

- A proxy or CDN in front of nginx no longer puts every user into one address: the panel installer can write `set_real_ip_from` and `real_ip_header` (`--real-ip-from`, `--real-ip-header`), so per-IP limits and the audit log see the real client. Directly behind nginx nothing changes. See `docs/INSTALL.md`
- Password reset requests that really send a mail no longer use up the per-IP budget of the address: probes and sent mails have separate budgets, and every input still gets the same answer
- `/api/` answers now carry HSTS, `X-Frame-Options`, `X-Content-Type-Options` and `Referrer-Policy` as well, and the panel ships a Content-Security-Policy
- The panel writes a warning to its log when `EPICWING_ENCRYPTION_KEY` is shorter than 32 characters (it protects the stored SMTP, database and two-factor secrets)
- The client address is resolved in one function instead of five copies, so the rule cannot drift between modules
- The panel gets its own service user `epicwing-panel` on new installations. Before, it shared the user `epicwing` with the agent, which is in the docker group, so on a machine that is panel and node at once the panel had Docker rights and could write the agent binary. Only `/opt/epicwing/backend` belongs to the panel user
- `install.sh update panel` runs pip, python and alembic of the panel's virtual environment as the panel user instead of root. It takes the user from the owner of `/opt/epicwing/backend`, so older installations keep `epicwing` and installations moved by hand to another user keep theirs
- Frontend: `vue-i18n` and `@intlify/*` 11.4.26 with a security fix

### Also

- `backend/requirements.lock` pins the packages of a verified run; the installer still installs from `pyproject.toml`
- Backend: needs fastapi 0.166 or newer. The cap on opentelemetry-api is gone, 0.166 works with 1.46. The lock file now has fastapi 0.166, SQLAlchemy 2.1.10, psycopg 3.3.10 and uvicorn 0.56
- Agent: golang.org/x/crypto 0.61, x/sys 0.51, pkg/sftp 1.13.13 and coder/websocket 1.8.16
- Frontend: Vue 3.5.47, Vite 8.4, Tailwind 4.3.5, vue-tsc 3.4 and the other packages within their current major version
- `docs/INSTALL.md` explains why the backend must run as one process, and `docs/SECURITY-REVIEW-2026-12.md` records the review, its findings and the open points

### Update

Panel (makes a database backup first). This release has no database migration.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

The agent only has newer libraries. Updating the nodes is recommended, older agents keep working with this panel.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.4.0-beta (2026-12-02)

### What's new

- Web hosting: servers can get their own domains with HTTPS. Each node runs one small Caddy proxy that gets and renews Let's Encrypt certificates for these domains. Web hosting is off until an administrator turns it on for a node
- A new Domains tab on the server page: add a domain, see what DNS record it needs, check it and remove it. The panel only hands a domain to the proxy after its DNS points to the node, which keeps Let's Encrypt limits safe
- A domain belongs to one server across the whole panel. Wildcards and DNS-01 are not supported in this release
- Web servers publish no ports. They sit in their own internal network that only the proxy joins, next to the usual server network
- Nodes have a new Web hosting tab for administrators: turn it on, set the public IPv4 (and IPv6) address and choose staging or production certificates
- New permission "Manage domains" for members of a server, and a Domains group in the server activity
- Certificates that run out in less than 14 days raise a notification
- New bundled egg "Website with HTTPS": serves the files in the www folder of the server through the web proxy. Eggs can mark themselves as web eggs with a `web` section in their config, which survives export and import
- The agent refuses to create or start a server when the server network is missing, so nothing ends up in Docker's default bridge
- Creating a server pulls a missing image first with its own long timeout. Before, `docker create` pulled it under the 60 second limit and large images (over 1 GB) failed on nodes that did not have them yet
- The node installer writes a web section into policy.json. It checks that ports 80 and 443 are free and leaves web hosting off when they are not. `install.sh update node` adds the section to an existing policy.json without touching other settings

### Update

Panel (makes a database backup first). This release has the database migration `0034`. It adds the tables `node_web_settings` and `server_domains`; existing nodes and servers are not changed and web hosting stays off.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

This release changes the agent, so update your nodes too. Web hosting needs agent 0.4.0; older agents keep working with this panel, they only cannot host domains.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

The node update also writes the web section into policy.json. After that, turn on web hosting per node in the panel.

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.6-beta (2026-11-29)

### What's new

- Server cards can now show a background picture behind the name and the usage bars. A dark shade on top keeps the text readable, and offline servers show the picture greyed out
- Each server has a card background setting in its Settings tab (for admins and members who may change settings): Automatic, a preset, an own image or the standard background
- Automatic uses the picture set on the egg. Eggs have a new "Card background" field. The bundled Discord bots and the static website use the circuit picture, all other eggs show the EpicWing standard background. An egg that already has a choice is never changed
- Two pictures ship with the panel: the EpicWing standard background and Circuit. Both are calm and dark, so the status and the bars stay the first thing you see
- Own images: PNG, JPEG or WebP up to 8 MB. The panel scales them to card size, stores a small WebP copy and removes the metadata
- More pictures can be added without touching code: put one image into `backend/card_backgrounds` and add an entry to its `manifest.json`
- Pictures load lazily and the browser caches them, so the overview stays quick with many servers
- Phones and small screens: the sidebar opens as a menu from the top bar, dialogs scroll instead of running off the screen, and the file manager and the server page fit the narrow width

### Update

Panel (makes a database backup first). This release has database migrations up to `0033`. They add the card background columns on `eggs` and `servers` and a table `server_card_images`; existing servers start on Automatic and need no changes. The new Python dependency Pillow is installed by the update. Without it the panel still runs, only uploading an own image is refused.

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

Updating the nodes is optional: the agent is the same as in 0.3.5-beta, only its version number changes. Nodes on 0.3.5-beta keep working with this panel. If you want the same version everywhere:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.5-beta (2026-11-24)

### What's new

- Panel update: the update now waits until the panel answers on `/api/health` before it counts as done. Before, any answer counted, even an error page, so a broken update could stay in place
- Panel update: files that a release removed are now deleted from `/opt/epicwing/backend`, so no old code or old migrations stay behind. `.env` and the Python environment are kept
- Panel update: if the new panel does not start, the old code is now restored cleanly, without files from the new release left in between
- Panel update: rsync is now installed with the package manager of your system when it is missing. Before, this only worked on Debian and Ubuntu
- Appearance settings: the texts now come from the language file like all other texts
- Code comments and test messages are now all in English
- `scripts/update-frontend.sh` (for developers): only deploys a clean checkout of `origin/main`. Use `--force` to deploy something else on purpose

### Update

Panel (makes a database backup first, no database migration in this release):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

Updating the nodes is optional: the agent is the same as in 0.3.4-beta, only its version number changes. Nodes on 0.3.4-beta keep working with this panel. If you want the same version everywhere:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.4-beta (2026-11-23)

### What's new

- New file editor: search and replace (Ctrl+F, Ctrl+H), code folding, matching brackets, several cursors with Alt+click and a highlighted current line. Ctrl+S still saves. The editor only loads when you open a file, so the server page does not get slower
- Password generator: when you create a user or reset a password, "Generate" fills in a strong 20-character password and shows it, so you can copy it right away
- Panel installer: now also runs on Rocky Linux, AlmaLinux and Fedora, Arch Linux and openSUSE, next to Debian and Ubuntu. Where the system ships an older Python or Node.js, the installer adds a current one, and it sets up PostgreSQL, nginx and SELinux the way each system needs
- Node installer: installs Docker by itself when it is missing. Pass `--skip-docker` if you prefer to manage Docker yourself
- Remote backups: the agent no longer follows redirects from the backup storage, so a backup only ever goes to the address you set

### Update

Panel (makes a database backup first, no database migration in this release):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

This release changes the agent, so please update your nodes as well:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.3-beta (2026-11-21)

### What's new

- New server cards: a cleaner look with a status pill, icons for CPU, RAM and disk, and a small bar under each value that shows how close the server is to its CPU, RAM and disk limit. A value with no set limit shows no bar.
- The activity log now shows a user's chosen display name instead of the name taken from their e-mail address.

### Update

Panel (makes a database backup first, no database migration in this release):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

The agent has no changes in this release, so updating the nodes is optional:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.2-beta (2026-11-19)

### What's new

- Help right where you need it: the pages for SSH keys, API keys, SFTP, access and backups open a short guide the first time you visit them. You can open it again any time with the help link on the page
- When your session ends, the panel takes you to the login page with a short note, instead of showing errors. After signing in you are back on the page you were on
- Tabs in the background no longer ask the panel for updates every few seconds. They refresh again as soon as you switch back. This takes load off the panel when many people have it open
- Node installer: when the panel can't be reached, it now says why. With an IP address instead of the domain, it tells you to use the domain name, because the certificate only fits the domain
- Panel installer: shows a warning when you install with an IP address only, because nodes need a domain name with a Let's Encrypt certificate
- From now on, releases are full releases instead of pre-releases

### Update

Panel (makes a database backup first, no database migration in this release):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

Nodes (run on every node):

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

The agent has no changes in this release, so updating the nodes is optional.

### New install

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) panel
```

Use a domain name for the panel, not an IP address, and give an e-mail for Let's Encrypt when the installer asks. Nodes need this to connect.

## 0.3.1-beta (2026-11-18)

- Move a server to another node: new Transfer tab on the server page. The old node packs the files, the panel passes them on, the new node checks the SHA-256 sum and unpacks them. The database only switches to the new node at the very end, so a failed move leaves the server where it was. The files on the old node stay until you delete them. Extra ports have to be added again on the new node
- The move needs `EPICWING_PUBLIC_URL` in the panel's `.env` and agent 0.3.0 or newer on both nodes. The panel says so before it starts
- New server permissions "Delete server" and "Move to another node". Before, only admins could do both. Server owners have them like every other permission. API keys can do neither
- Every user can set a name under Settings → Profile. It is shown instead of the email address in the access list and the user list
- Agent: `allowed_images` in `/etc/epicwing-agent/policy.json` accepts entries that end in `/*`. `"ghcr.io/ptero-eggs/*"` allows every image from the Pterodactyl egg repositories, so marketplace templates no longer need one entry per image. Entries like `ghcr.io/*` are too broad and ignored. New nodes get the ptero-eggs entry by default

### Update

Panel. It makes a database backup first and runs the database migration 0030:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel
```

Every node:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update node
```

To allow all ptero-eggs images on a node that already exists, add `"ghcr.io/ptero-eggs/*"` to `allowed_images` in `/etc/epicwing-agent/policy.json` and restart the agent:

```bash
systemctl restart epicwing-agent
```

## 0.3.0-beta (2026-11-15)

- Backups in S3-compatible object storage (Admin → Infrastructure → Backup storage). Finished backups are uploaded in parts, restores download them first, downloads come straight from the bucket. The S3 keys stay in the panel, nodes only get presigned links that expire. Needs the new agent and the database migration 0027
- Docs: ARM64 nodes (Raspberry Pi 4/5, Oracle Ampere) are listed as supported. Eggs need images for ARM, SteamCMD games are usually x86_64 only
- Import from Pterodactyl and Pelican: `python -m app.cli import-pterodactyl` copies users, nodes, allocations, eggs, servers, server variables and subusers. Servers keep their UUID. Dry run by default, see [docs/MIGRATING.md](docs/MIGRATING.md)
- Login accepts bcrypt password hashes from Pterodactyl and Pelican and replaces them with argon2 at the first login
- Marketplace: install server templates (eggs) from reviewed catalogs that are pinned to a commit and checked by SHA-256. Areas for games, bots, apps, databases and voice, with search, sorting, tags, grid and list view. Installed templates show an update button when the catalog has a newer version. New templates are sent to support@epicwing.de and reviewed
- UI: no staggered page animation, no glowing status dots, no lifting cards, neutral help links, one card radius
- Colors `ink-500`, `ink-200` and `accent-300` are defined now. Before, texts with these classes showed in full brightness
- Official catalog: 43 server templates from the Pterodactyl egg repositories (MIT), among them SCP:SL, Rust, Counter-Strike 2, Valheim, Terraria, Palworld, Uptime Kuma, Gitea, MariaDB, PostgreSQL, Redis and TeamSpeak 6. They keep a link to their source
- Server settings: admins can delete a stopped server after typing its name. The container, files and databases are removed, the ports become free
- Command palette with Ctrl+K: jump to servers, nodes and pages, run actions and open GitHub, the docs and Discord
- Icons per type (game, bot, app, database, voice) in their own colors
- Update the panel with `bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel`. It makes a database backup first and runs the new database migrations
- Nodes: run `install.sh update node` on every node. The new agent is needed for backups in S3 storage
- Marketplace templates need their Docker images in `allowed_images` in `/etc/epicwing-agent/policy.json` on the node. The catalog repository lists them in `images.txt`

## 0.2.4-beta (2026-11-10)

- Server console: the output of a stopped server stays until the next start, so the reason for a quick crash is still visible. Before, it was cleared as soon as the container exited
- Servers that stop because the Minecraft EULA is not accepted show a dialog with an "Accept and start" button
- Access: panel admins see all eligible users when they add a user to a server and can filter by part of the email address. Other users still need the full email address. The dialog explains this now, instead of saying that no users are available
- Server page: CPU, RAM and uptime show right after a reload, not only with the next update
- Charts: the RAM and CPU charts follow the data instead of the memory limit and a fixed 1 percent, so small processes stay visible
- Update the panel with `bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) update panel`. It makes a database backup first. This release has no new database migration
- Nodes: the agent has no changes, so no node update is needed

## 0.2.3-beta (2026-11-10)

- Installer: Ubuntu 24.04 works now, next to Debian 13. Newer Ubuntu releases are accepted, but not tested
- Panel installer: on Ubuntu, needrestart no longer stops apt with a question. A warning shows when ufw is on and may block ports 80 and 443
- Node installer: a warning shows on systems that are not Debian or Ubuntu. The installer stops when Docker comes from snap
- Bug report template: the example system is now Debian 13 or Ubuntu 24.04
- The version numbers in the frontend and the backend were still 0.2.1-beta. They are 0.2.3-beta now

## 0.2.2-beta (2026-11-09)

- Server list: no colored edge on the cards, click the address to copy it, quieter labels, softer hover, more padding. The status glow is only on the status dot
- Server list: stopped servers show "Offline" instead of 0 cores and 0 MiB
- Server page: one status line instead of pills and tiles, a smaller title, and Stop is no longer the main button
- Sidebar: the main sidebar uses the same style as the server sidebar, without the colored left edge
- Charts: one theme-aware color palette (orange CPU, rose RAM, green download, violet upload) instead of scattered colors
- DDoS chart: hover with a dot on the line, a guide line and a tooltip with the full date and time. The time range is a dropdown now
- Light mode: better contrast for server names and the filter badge
- Panel: the Discord webhook URL is checked when the message is sent
- Panel: a failed database create no longer drops existing databases, and database, user and host names are matched completely
- CI: the workflow token is limited to read access

## 0.2.1-beta (2026-11-08)

- Node.js Discord bot egg: the Node.js 22 and 24 images are now in the default node policy, pinned by digest. Before, a Node.js bot could not start on a fresh node because its images were not allowed
- Node.js 20 is removed from the egg, it is end of life
- Existing nodes keep their old `policy.json`. Add `ghcr.io/ptero-eggs/yolks:nodejs_22` and `ghcr.io/ptero-eggs/yolks:nodejs_24` to `allowed_images` in `/etc/epicwing-agent/policy.json` and run `systemctl restart epicwing-agent`. Pinning them in `image_digests` is optional
- Agent: the "not on the allowlist" error now says that the image has to be added to `allowed_images` in `policy.json`
- Creating a node or issuing a new token now shows a ready install command with the token inside, instead of the bare token. The panel address in the command comes from the address bar, so open the panel through its real domain. The command needs this release or newer
- `install-node.sh` also reads the token from the `EPICWING_ENROLL_TOKEN` environment variable
- Admin guide: the node steps describe the new install command

## 0.2.0-beta (2026-11-07)

- Node limits: set a memory limit and a storage limit (GB) per node in the node settings. Empty means unlimited. The panel refuses new servers and limit changes that would go over what is left on the node, also when several requests arrive at the same time
- New database migration (0023): run `alembic upgrade head` when you update, and make a backup first
- Server settings: admins can edit memory, CPU and storage of a server
- Light mode with a theme switch (light, dark or system), plus several rounds of contrast and colour fixes
- Console: the output is cleared when the container exits and the offline line shows up on a stopped server
- Admin overview: stat cards link to their pages
- Admin activity page: shown inside the app layout again, so the sidebar and header are there
- Settings and server settings use two columns on wide screens
- Database pool settings are documented in `.env.example`, and the server and node lists support limit and offset
- Game servers now run in their own Docker network (`epicwing-servers`) with container-to-container traffic switched off. Ports and internet access work as before
- Servers get a swap limit equal to their memory limit, so they can't use more RAM than they were given
- Container logs are capped at 3 files of 10 MB
- All API routes now check for a login
- The agent is built with Go 1.26.10, x/crypto is updated
- Network, swap and log settings only apply to containers created after the update. Existing servers keep their old settings until they are recreated, a normal restart is not enough
- Not done yet: the admin overview doesn't show the node limits, and you can't set them while creating a node, only afterwards in the settings

## 0.1.7-beta (2026-11-03)

- Password reset by e-mail: a "Forgot password?" link on the sign-in page. It only shows up when the e-mail settings are saved and `EPICWING_PUBLIC_URL` is set
- The reset link works for 30 minutes and only once, signs out every session of the account and does not skip 2FA. The answer is the same for known and unknown addresses, and requests are rate limited
- New database migration (0021): run `alembic upgrade head` when you update
- Server page: click the address to copy it (also works without HTTPS)
- Admin guide: new part about the password reset
- Version numbers in the panel, the backend and the frontend match the release

## 0.1.6-beta (2026-11-02)

- Settings: list of active sessions (without IP addresses), aligned cards
- Access tab: permission presets in the form, tabs and settings buttons are hidden without permission, clearer manager preset and admin hint
- Agent: golang.org/x/crypto updated to 0.52.0
- All code comments in English, empty architecture doc removed
- Docs: Discord link, contact addresses and badges, README requirements
- Installer and docs point to v0.1.6-beta

## 0.1.5-beta (2026-11-01)

- The agent reports its real version (set at build time from the git tag), `update-agent.sh` does the same
- Admin overview: shows "unlimited" for empty totals, tighter spacing
- Issue and pull request templates
- Installer and docs point to v0.1.5-beta

## 0.1.4-beta (2026-11-01)

- Admin guide: friendlier texts, line icons, tip boxes, copy button
- Admin overview: help buttons back in the grid, singular wording fixed
- Installer and docs point to v0.1.4-beta

## 0.1.3-beta (2026-11-01)

Also covers 0.1.2-beta.

- In-panel guide for administrators
- All messages in the seed command, scripts, CLI and tests, and all code comments, in English
- Docs: CONTRIBUTING added, licensing and attribution shortened, credit for the bundled eggs, note on container images
- Internal planning files removed from the repository

## 0.1.1-beta (2026-10-31)

- One-command panel installer and node installer, one-line installer `scripts/install.sh`
- README shortened, details moved to `docs/INSTALL.md`, example command for the node installer
- New passwords need at least 8 characters
- Admin overview links to the docs and GitHub
- CLI messages in English, installer errors point to `docs/INSTALL.md`

## 0.1.0-beta (2026-11-01)

First public beta.

- Panel, Go agent and Vue frontend
- Users, roles, 2FA, API keys, SSH keys
- Nodes, servers, eggs, install, console, files, SFTP, backups, schedules
- Databases per server, notifications, auto restart
- Traffic guard with 60 minute history (detection and alerts only)
- Production mode disables the API documentation endpoints
