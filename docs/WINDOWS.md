# Windows nodes

A Windows PC, a Windows Server or a Windows VPS can be a node. The agent runs as
the Windows service `EpicWingAgent`, and every game server runs as a normal Windows
program in its own folder. Memory and CPU limits work like on Linux: each server
runs in a Windows job object, and when it stops, everything it started stops too.

There is no WSL, no Docker and no restart. The panel itself still needs a Linux
machine.

Windows nodes run Windows eggs. You find them in the nest "Windows" and in the
marketplace: Paper and Vanilla Minecraft, and a Discord bot with Node.js. Their
image is `epicwing/windows:...`, for example `epicwing/windows:java21`. The agent
downloads Java or Node.js the first time an egg needs it (from Adoptium and
nodejs.org, checked against the published checksum). Linux eggs cannot run on a
Windows node, the panel only offers the eggs that fit. For Linux eggs on a Windows
11 PC there is a second way with WSL, see [WINDOWS-WSL.md](WINDOWS-WSL.md).

## Which eggs run on Windows

Only eggs with an `epicwing/windows:...` image run on a Windows node. The panel
refuses every other image there. This is the list of the bundled eggs:

| Egg | Windows node | Note |
|---|---|---|
| Paper for Windows | yes | Java 25 by default, also Java 8, 17 and 21 |
| Vanilla Minecraft for Windows | yes | Java 25 by default, also Java 8, 17 and 21 |
| Discord Bot Node.js for Windows | yes | Node.js 22 or 24 |
| Paper, Vanilla Minecraft | no | Linux image, use the Windows eggs above |
| Fabric, Purpur | no | No Windows egg yet |
| Discord Bot Node.js | no | Linux image, use the Windows egg above |
| Discord Bot Python | no | No Python runtime for Windows yet |
| Static Website, Website with HTTPS | no | Linux image (Python) |
| Unturned | no | No SteamCMD for Windows yet |

Eggs imported from Pterodactyl or other panels use Linux images and do not run on
a Windows node either.

## Requirements

- Windows 10 1809 or newer, Windows 11, or Windows Server 2019 or newer, 64-bit
- An administrator account to run the installer
- Enough disk space on the drive of `C:\ProgramData\EpicWing`, or another folder
  set with `EPICWING_DATA`

## Install

1. In the panel, add a node under Admin, Nodes. In the install command, switch to
   Windows and copy it.
2. Open PowerShell as administrator (right click on Start, Terminal (Admin)).
3. Paste the command and press Enter.

The command looks like this:

```powershell
$env:EPICWING_PANEL='https://panel.example.com'; $env:EPICWING_ENROLL_TOKEN='...'; $env:EPICWING_PORTS='25000-25999'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
```

What it does:

1. Downloads the agent to `C:\ProgramData\EpicWing\agent` and checks its checksum.
   Only SYSTEM and administrators can read that folder, it holds the key of the node
2. Connects the node to the panel
3. Opens the ports from `EPICWING_PORTS` for TCP and UDP in the Windows firewall
4. Installs and starts the service `EpicWingAgent`. It starts with Windows, also
   when nobody is logged in, and starts again by itself if it ever crashes

Servers that were running come back after a restart of Windows.

Optional settings, set them the same way before `irm`:

| Variable | Meaning |
|---|---|
| `EPICWING_BIND_IP` | Address the game servers listen on. Default: all addresses |
| `EPICWING_DATA` | Folder for the servers, default `C:\ProgramData\EpicWing\servers` |

## At home

A node at home also needs the ports forwarded on the router to the Windows PC, and
the PC should not go to sleep. Most home connections change their address from time
to time, so players connect to a domain with dynamic DNS rather than to an address.
Some home connections (DS-Lite, common with cable) have no own IPv4 address at all.
Then the router has no port forwarding, and the provider has to switch the line to
dual stack first.

If nginx in front of the panel lets only known node addresses reach `/api/agent/`,
add the address of the Windows machine there too, otherwise enrolling fails with
403.

## Update, status, remove

Run in PowerShell as administrator:

```powershell
$env:EPICWING_ACTION='update'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
$env:EPICWING_ACTION='status'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
$env:EPICWING_ACTION='uninstall'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
```

An update restarts the service, running servers stop and start again. `uninstall`
removes the service, the firewall rules and the agent, but keeps the server files.
Set `$env:EPICWING_DELETE_DATA='1'` as well to delete them too. Remove the node in
the panel as well.

## Good to know

- The log of the agent is `C:\ProgramData\EpicWing\agent\agent.log`
- The servers are normal folders under `C:\ProgramData\EpicWing\servers`. The file
  manager, backups and the live console work as on Linux. SFTP is off on Windows
  nodes and has not been tested there yet
- Game servers on Windows are not isolated the way Docker containers are: they run
  under the service account of the agent (LocalSystem), so a plugin or mod can do
  anything on the machine. That is fine for your own servers. For servers of
  people you do not trust, use a Linux node
- Windows updates that restart the machine stop the servers for that time. They
  start again by themselves afterwards
