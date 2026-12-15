# Windows nodes with WSL (Linux eggs)

This is the second way to run a node on Windows, for when you need the normal Linux
eggs on a Windows 11 PC. For most cases the native Windows node in
[WINDOWS.md](WINDOWS.md) is simpler: no WSL, no restart, and it works on a VPS too.

Here the game servers do not run on Windows itself: the installer creates a small Linux inside WSL 2 (Debian, named
`EpicWing`) with its own Docker and the normal Linux agent. Windows only starts it
and lets the game traffic through. The panel itself still needs a Linux machine.

## Requirements

- Windows 11 22H2 or newer, or Windows Server 2025. Older versions (Windows 10,
  Server 2022) cannot pass UDP traffic from outside into WSL, so most game servers
  would not be reachable
- Virtualization turned on in the BIOS or UEFI (the same thing WSL always needs).
  Most Windows VPS cannot run WSL 2, because they are virtual machines themselves
  and nested virtualization is off. A real PC or a dedicated server works
- An administrator account with a password if the node should start when nobody
  is logged in (see below)
- Enough disk space on the drive of `C:\ProgramData\EpicWing`, or another folder
  set with `EPICWING_LOCATION`

## Install

1. In the panel, add a node under Admin, Nodes. In the install command, switch to
   Windows and copy it. Replace `install-windows.ps1` at the end with
   `install-windows-wsl.ps1`.
2. Open PowerShell as administrator (right click on Start, Terminal (Admin)).
3. Paste the command and press Enter.

The command looks like this:

```powershell
$env:EPICWING_PANEL='https://panel.example.com'; $env:EPICWING_ENROLL_TOKEN='...'; $env:EPICWING_PORTS='25000-25999'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows-wsl.ps1 | iex
```

What it does, in this order:

1. Installs WSL if it is missing. Windows has to restart then, run the command
   again afterwards
2. Updates WSL to 2.4.4 or newer
3. Sets `networkingMode=mirrored` and `hostAddressLoopback=true` in `.wslconfig`
   in your user folder (a backup of the old file stays next to it). The second one
   lets this PC reach its own game servers, so you can play on them yourself. If other WSL distributions are running, it asks
   before WSL restarts
4. Creates the WSL distribution `EpicWing` and turns on systemd in it
5. Runs the normal Linux installer inside it: Docker, the agent, enrollment
6. Opens the ports from `EPICWING_PORTS` for TCP and UDP in the Hyper-V firewall,
   which is the firewall in front of WSL
7. Adds the task `EpicWing node` to the Task Scheduler, so the node starts with
   Windows

For step 7 Windows asks for the password of your account, because a task that runs
without anybody logged in needs it. Windows keeps it, EpicWing never sees it. If you
press Cancel, the node only runs while you are logged in.

Optional settings, set them the same way before `irm`:

| Variable | Meaning |
|---|---|
| `EPICWING_BIND_IP` | Address the game servers listen on. Default: the address Windows uses for the internet |
| `EPICWING_WEB` | `1` turns on web hosting with HTTPS (ports 80 and 443 must be free on Windows) |
| `EPICWING_WSL_MEMORY` | RAM for WSL, for example `16GB`. WSL takes half of the RAM by default |
| `EPICWING_LOCATION` | Folder for the Linux disk |

## At home

A node at home also needs the ports forwarded on the router to the Windows PC, and
the PC should not go to sleep. Most home connections change their address from time
to time, so players connect to a domain with dynamic DNS rather than to an address.

If nginx in front of the panel lets only known node addresses reach `/api/agent/`,
add the address of the Windows PC there too, otherwise enrolling fails with 403. At
home that address changes from time to time.

## Update, status, remove

Run in PowerShell as administrator:

```powershell
$env:EPICWING_ACTION='update'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows-wsl.ps1 | iex
$env:EPICWING_ACTION='status'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows-wsl.ps1 | iex
$env:EPICWING_ACTION='uninstall'; irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows-wsl.ps1 | iex
```

`uninstall` deletes the WSL distribution with all servers, files and local backups
of this node. It asks you to type `EpicWing` first. Remove the node in the panel as
well. `.wslconfig` stays as it is.

## Good to know

- Docker Desktop is not needed and not used. If it is installed, both can run, but
  they must not publish the same ports
- The files of the servers are inside the Linux disk (a `.vhdx` file in the install
  folder), not in a normal Windows folder. Use the file manager or SFTP of the panel
- Windows updates that restart the PC stop the servers for that time. With the
  password given in step 7 the node comes back by itself after the restart
- Inside WSL everything is the same as on a Linux node, for example
  `wsl -d EpicWing systemctl status epicwing-agent` or
  `wsl -d EpicWing journalctl -u epicwing-agent -n 50`
