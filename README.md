<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg">
    <img src="docs/assets/wordmark-light.svg" alt="EpicWing" width="320">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/EpicWing/epicwing-panel/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/EpicWing/epicwing-panel/ci.yml?branch=main&style=for-the-badge&label=tests" alt="Tests"></a>
  <a href="https://discord.gg/tc7xtNPsmh"><img src="https://img.shields.io/badge/discord-join-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Discord"></a>
  <a href="https://github.com/EpicWing/epicwing-panel/releases"><img src="https://img.shields.io/github/downloads/EpicWing/epicwing-panel/total?style=for-the-badge&label=downloads&color=f5a524" alt="Downloads"></a>
  <a href="https://github.com/EpicWing/epicwing-panel/releases"><img src="https://img.shields.io/github/v/release/EpicWing/epicwing-panel?style=for-the-badge&label=release&color=f5a524" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-3f3f46?style=for-the-badge" alt="MIT license"></a>
</p>

# EpicWing Panel

EpicWing is a self-hosted panel for anything that runs in a Docker container. You add your own
machines as nodes and start game servers, Discord bots, web apps or databases on them from one web
interface. Each server runs in its own isolated container, and a small Go agent on each node does
the work. Windows machines can be nodes too, without Docker, see
[docs/WINDOWS.md](docs/WINDOWS.md).

Coming from Pterodactyl or Pelican? EpicWing imports users, nodes, servers and eggs
([guide](docs/MIGRATING.md)).

**Status: 1.0.** Made for your own servers, a community or a small host. Large
multi-tenant hosting with many nodes is not the goal yet. See [Limitations](#limitations).

## Why EpicWing

- **Isolated by default:** on Linux nodes every server runs in its own Docker container, in a separate network with container-to-container traffic switched off
- **Image allowlist:** a node only starts images you allowed, and they can be pinned by digest
- **Limits:** memory and CPU per server, and memory and storage limits per node
- **Verified installs:** the installer checks a SHA-256 checksum of the agent binary before it installs it
- **Login everywhere:** every API route needs a login, with two-factor authentication and a password reset that does not skip it

## Requirements

- **Panel:** a fresh Debian 13 or Ubuntu 24.04 (x86_64) server with a domain or an IP, ports 80 and 443 open
- **Node:** Debian 13 or Ubuntu 24.04 (x86_64 or ARM64, e.g. Raspberry Pi 4/5 or Oracle Ampere) with Docker already installed (not the snap package), and the enrollment token from the admin area
- **Windows node (optional):** Windows 10 1809 or newer, Windows 11 or Windows Server 2019 or newer (64-bit), an administrator account. No Docker needed, see [docs/WINDOWS.md](docs/WINDOWS.md)
- Everything else (PostgreSQL, nginx, TLS, the agent) is set up by the installer

## Installation

Tested on Debian 13 and Ubuntu 24.04 (x86_64). On a fresh machine, as root:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh)
```

The script asks whether to install the panel or a node. The panel installer sets up
PostgreSQL, nginx, TLS and the first administrator. For a node you need the enrollment
token from the admin area, and Docker must already be installed. You can also name the
target directly:

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh) node --panel https://panel.example.com
```

A Windows PC, Windows Server or Windows VPS can be a node too. Game servers run
there as Windows programs with Windows eggs, see [docs/WINDOWS.md](docs/WINDOWS.md).

Options, the manual installation, updating and troubleshooting are in
[docs/INSTALL.md](docs/INSTALL.md).

## Screenshots

<p>
<a href="docs/assets/screenshot-admin.png"><img src="docs/assets/screenshot-admin.png" alt="Admin overview with node load" width="98%"></a>
<a href="docs/assets/screenshot-servers.png"><img src="docs/assets/screenshot-servers.png" alt="Servers" width="49%"></a>
<a href="docs/assets/screenshot-console.png"><img src="docs/assets/screenshot-console.png" alt="Console and live usage" width="49%"></a>
<a href="docs/assets/screenshot-marketplace.png"><img src="docs/assets/screenshot-marketplace.png" alt="Marketplace" width="49%"></a>
<a href="docs/assets/screenshot-traffic.png"><img src="docs/assets/screenshot-traffic.png" alt="Live traffic and alerts" width="49%"></a>
</p>

## Bundled eggs

Discord bots (Python, Node.js), Unturned, Minecraft (Vanilla, Paper, Purpur, Fabric) and a static website. More templates come from the marketplace, and Pterodactyl-format egg files can be imported for everything else.

## Components

- **Panel backend:** FastAPI (Python 3.13), PostgreSQL or MariaDB, Alembic migrations
- **Panel frontend:** Vue 3, Vite, Tailwind
- **Agent:** Go, runs on every node and controls Docker, files, backups and SFTP

## Features

- Users, roles, 2FA (TOTP), API keys and SSH keys
- Nodes with Ed25519 agent authentication
- Servers, nests and eggs (imports and exports Pterodactyl-format egg files)
- Install, start, stop, restart, live console, auto restart
- File manager with direct transfers, SFTP
- Backups on the node or in S3-compatible storage (AWS, Cloudflare R2, Backblaze B2, Hetzner, Wasabi, MinIO), schedules, databases per server
- Notifications through Discord and email
- Traffic guard: detection of unusual incoming traffic and console floods with alerts
- In-panel guide for administrators
- Marketplace for server templates from reviewed catalogs
- Import from Pterodactyl and Pelican, passwords keep working ([guide](docs/MIGRATING.md))

## Documentation

- [Installation, updating and troubleshooting](docs/INSTALL.md)
- [Agent protocol](docs/agent-protocol.md)
- [Installer security](docs/installer-security.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md)

## Limitations

- **DDoS:** EpicWing only detects and reports unusual traffic. It blocks nothing, so use
  your provider's protection or a firewall for that.
- Tested on Debian 13 and Ubuntu 24.04 (x86_64) with systemd and Docker only. The installer also accepts newer Ubuntu releases, but those are not tested.
- The panel runs as a single process. Schedules, rate limits and action locks
  are kept in memory, so do not run several workers.
- The storage limit of a server counts towards the limit of its node, but it does not stop
  a server from writing more. Keep an eye on the disk usage in the panel.
- Backups between nodes can only be moved through the object storage, not copied directly.
- Web hosting is basic: a server can get domains with HTTPS through a small Caddy proxy
  on the node. There is no DNS management and no mail hosting.
- On ARM64 nodes, only eggs with ARM images run. Minecraft works, most SteamCMD games
  (for example Unturned) are x86_64 only.
- Only the Minecraft EULA is handled. When a server stops because it is not accepted,
  the console offers a dialog that links the EULA and sets `eula=true` after a click.
  The panel does not record who accepted.
- On Linux nodes the agent needs access to the Docker socket, which is equivalent to
  root on the node. Run nodes on dedicated machines.
- Windows nodes only run Windows eggs (Paper, Vanilla Minecraft, Discord bot with
  Node.js). Linux and Pterodactyl eggs do not run there, see the list in
  [docs/WINDOWS.md](docs/WINDOWS.md). The panel itself needs Linux.
- On Windows nodes there is no Docker: game servers run as normal programs under the
  agent's service account (LocalSystem), limited in memory and CPU but not isolated
  from each other or from the machine. Use Windows nodes for your own servers, not
  for servers of people you do not trust.

## Development

See `scripts/dev.sh` for local work. Checks that CI runs:

- Backend: `ruff check .`, `ruff format --check .`, `python -m pytest -q`
- Agent: `go vet ./...`, `go test ./...`
- Frontend: `npx vue-tsc --noEmit`, `npm run build`

Bug reports and pull requests are welcome, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contact

- Support: [support@epicwing.de](mailto:support@epicwing.de)
- Abuse reports: [abuse@epicwing.de](mailto:abuse@epicwing.de)
- General questions and other inquiries: [GitHub Discussions](https://github.com/EpicWing/epicwing-panel/discussions)
- Community: [Discord server](https://discord.gg/tc7xtNPsmh)

Bugs and feature requests belong in the [issue tracker](https://github.com/EpicWing/epicwing-panel/issues).

## Security

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## How EpicWing is built

EpicWing is built by me and contributors. AI coding tools, mainly Claude, are used for parts of the work, especially more complex changes. Every change is reviewed and tested before it ships.

## Name and logo

The EpicWing name and logo belong to Epic IT-Solutions and are not covered by the MIT license. You may use them to refer to EpicWing, but not for your own projects, forks or accounts in a way that suggests they are EpicWing or made by us.

The only official Discord account of the EpicWing owner is Epic (@the_epic_flash). Other accounts using the EpicWing name or logo do not speak for the project.

Details: [TRADEMARK.md](TRADEMARK.md).

## License

[MIT](LICENSE). EpicWing imports Pterodactyl-format egg files for compatibility.
It is not affiliated with Pterodactyl. See `docs/LICENSING_AND_ATTRIBUTION.md`.
