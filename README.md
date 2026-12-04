<p align="center">
  <img src="docs/assets/banner-dark.svg" alt="EpicWing: self-hosted panel for anything that runs in Docker" width="100%">
</p>

<p align="center">
  <a href="https://github.com/EpicWing/epicwing-panel/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/EpicWing/epicwing-panel/ci.yml?branch=main&style=flat-square&label=CI&labelColor=18181b" alt="CI"></a>
  <a href="https://github.com/EpicWing/epicwing-panel/releases"><img src="https://img.shields.io/github/v/release/EpicWing/epicwing-panel?include_prereleases&style=flat-square&label=release&labelColor=18181b&color=f5a524" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-3f3f46?style=flat-square&labelColor=18181b" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/Debian-13-A81D33?style=flat-square&logo=debian&logoColor=white&labelColor=18181b" alt="Debian 13">
  <a href="https://discord.gg/tc7xtNPsmh"><img src="https://img.shields.io/badge/Discord-join-5865F2?style=flat-square&logo=discord&logoColor=white&labelColor=18181b" alt="Discord"></a>
  <a href="https://github.com/EpicWing/epicwing-panel/stargazers"><img src="https://img.shields.io/github/stars/EpicWing/epicwing-panel?style=flat-square&labelColor=18181b&color=f5a524" alt="Stars"></a>
</p>

<p align="center">
  <b>
  <a href="#installation">Installation</a> &nbsp;•&nbsp;
  <a href="#features">Features</a> &nbsp;•&nbsp;
  <a href="#documentation">Documentation</a> &nbsp;•&nbsp;
  <a href="#limitations">Limitations</a> &nbsp;•&nbsp;
  <a href="CHANGELOG.md">Changelog</a>
  </b>
</p>

<p align="center">
  <img src="docs/assets/screenshot-admin.png" alt="EpicWing admin overview" width="90%">
</p>

EpicWing is a self-hosted panel for anything that runs in a Docker container. You add your own
machines as nodes and start game servers, Discord bots, web apps or databases on them from one web
interface. Each server runs in its own isolated container, and a small Go agent on each node does
the work.

Coming from Pterodactyl or Pelican? EpicWing imports users, nodes, servers and eggs
([guide](docs/MIGRATING.md)).

**Status: beta.** Fine for small setups, not ready for large or multi-tenant hosting.
See [Limitations](#limitations).

## Why EpicWing

- **Isolated by default:** every server runs in its own Docker container, in a separate network with container-to-container traffic switched off
- **Image allowlist:** a node only starts images you allowed, and they can be pinned by digest
- **Limits:** memory, swap and storage per server, and memory and storage limits per node
- **Verified installs:** the installer checks a SHA-256 checksum of the agent binary before it installs it
- **Login everywhere:** every API route needs a login, with two-factor authentication and a password reset that does not skip it

## Requirements

- **Panel:** a fresh Debian 13 or Ubuntu 24.04 (x86_64) server with a domain or an IP, ports 80 and 443 open
- **Node:** Debian 13 or Ubuntu 24.04 (x86_64 or ARM64, e.g. Raspberry Pi 4/5 or Oracle Ampere) with Docker already installed (not the snap package), and the enrollment token from the admin area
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

Options, the manual installation, updating and troubleshooting are in
[docs/INSTALL.md](docs/INSTALL.md).

## Screenshots

<p>
<a href="docs/assets/screenshot-servers.png"><img src="docs/assets/screenshot-servers.png" alt="Servers" width="49%"></a>
<a href="docs/assets/screenshot-console.png"><img src="docs/assets/screenshot-console.png" alt="Console and live usage" width="49%"></a>
<a href="docs/assets/screenshot-marketplace.png"><img src="docs/assets/screenshot-marketplace.png" alt="Marketplace" width="49%"></a>
<a href="docs/assets/screenshot-ddos.png"><img src="docs/assets/screenshot-ddos.png" alt="Live traffic and DDoS alerts" width="49%"></a>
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
- Backups between nodes can only be moved through the object storage, not copied directly.
- No built-in web hosting features (domains, vhosts, TLS). A site or app can run as a
  container if you have an egg for it, but you set up the reverse proxy and certificates yourself.
- On ARM64 nodes, only eggs with ARM images run. Minecraft works, most SteamCMD games
  (for example Unturned) are x86_64 only.
- Only the Minecraft EULA is handled. When a server stops because it is not accepted,
  the console offers a dialog that links the EULA and sets `eula=true` after a click.
  The panel does not record who accepted.
- The agent needs access to the Docker socket, which is equivalent to root on the
  node. Run nodes on dedicated machines.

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
