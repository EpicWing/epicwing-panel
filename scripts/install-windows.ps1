# EpicWing node on Windows.
#
# Installs the agent as the Windows service "EpicWingAgent". Game servers run as
# normal Windows processes, each in a job object with its own memory and CPU limit.
# No WSL, no Docker, no restart. Works on Windows 10/11 and Windows Server 2019 or
# newer, also on a VPS.
#
# Windows nodes run Windows eggs (image epicwing/windows:...). For Linux eggs on a
# Windows 11 PC see install-windows-wsl.ps1.
#
# Run it in PowerShell as administrator. The panel shows the full command when a
# node is added, for example:
#
#   $env:EPICWING_PANEL='https://panel.example.com'; $env:EPICWING_ENROLL_TOKEN='...';
#   $env:EPICWING_PORTS='25565-25600'
#   irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows.ps1 | iex
#
# Other actions: set $env:EPICWING_ACTION to update, status or uninstall first.
# Optional: EPICWING_BIND_IP (address game servers listen on), EPICWING_DATA (folder
# for the servers, default C:\ProgramData\EpicWing\servers).
#
# The script runs through "irm | iex", so it never calls exit: that would close
# the PowerShell window. Errors are thrown and end only this script.

function Invoke-EpicWingNode {
    $ErrorActionPreference = 'Stop'
    Set-StrictMode -Version 2
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

    # Set by the release, like the checksums in install.sh.
    $Version = '1.0.0'
    $AgentUrl = "https://github.com/EpicWing/epicwing-panel/releases/download/v$Version/epicwing-agent-windows-amd64.exe"
    $AgentSha256 = '9fc3e981ff5088e201939590a7557910b928ebadbbc8b0a4ad0d008fc16f111f'

    $ServiceName = 'EpicWingAgent'
    $Base = Join-Path $env:ProgramData 'EpicWing'
    $AgentDir = Join-Path $Base 'agent'
    $Exe = Join-Path $AgentDir 'epicwing-agent.exe'
    $Config = Join-Path $AgentDir 'config.json'
    $Policy = Join-Path $AgentDir 'policy.json'
    $DataDir = if ($env:EPICWING_DATA) { $env:EPICWING_DATA } else { Join-Path $Base 'servers' }
    $Action = if ($env:EPICWING_ACTION) { $env:EPICWING_ACTION.ToLowerInvariant() } else { 'install' }

    function Say([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
    function Note([string]$Text) { Write-Host "    $Text" }
    function Warn([string]$Text) { Write-Host "Note: $Text" -ForegroundColor Yellow }

    function Test-Admin {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    }

    function Get-PortRanges {
        $ranges = @()
        if (-not $env:EPICWING_PORTS) { return $ranges }
        foreach ($part in ($env:EPICWING_PORTS -split ',')) {
            $part = $part.Trim()
            if ($part -notmatch '^\d{1,5}(-\d{1,5})?$') { throw "EPICWING_PORTS has an invalid entry: $part (use 25565-25600 or 25565,27015)" }
            $ranges += $part
        }
        $ranges
    }

    # Windows keeps an exe locked for a moment after its process ended, so the
    # replace is tried for up to 15 seconds.
    function Set-File([string]$From, [string]$To) {
        for ($i = 0; ; $i++) {
            try {
                if (Test-Path -LiteralPath $To) { Remove-Item -LiteralPath $To -Force }
                Move-Item -LiteralPath $From -Destination $To
                return
            } catch {
                if ($i -ge 30) { throw }
                Start-Sleep -Milliseconds 500
            }
        }
    }

    # SHA-256 with .NET only: Get-FileHash needs a module that is not always loaded.
    function Get-Sha256([string]$Path) {
        $sha = [Security.Cryptography.SHA256]::Create()
        $stream = [IO.File]::OpenRead($Path)
        try { return -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('X2') }) }
        finally { $stream.Dispose(); $sha.Dispose() }
    }

    # Downloads the agent, or takes EPICWING_AGENT_FILE (tests, offline installs), and
    # checks it against the checksum of this release.
    function Get-Agent([string]$Target) {
        $tmp = "$Target.new"
        if ($env:EPICWING_AGENT_FILE) {
            Copy-Item -LiteralPath $env:EPICWING_AGENT_FILE -Destination $tmp -Force
        } else {
            $url = if ($env:EPICWING_AGENT_URL) { $env:EPICWING_AGENT_URL } else { $AgentUrl }
            Say "Downloading the agent"
            $old = $ProgressPreference
            $ProgressPreference = 'SilentlyContinue'
            try { Invoke-WebRequest -Uri $url -OutFile $tmp -UseBasicParsing } finally { $ProgressPreference = $old }
        }
        $want = if ($env:EPICWING_AGENT_SHA256) { $env:EPICWING_AGENT_SHA256 } else { $AgentSha256 }
        if ($want) {
            $got = Get-Sha256 $tmp
            if ($got -ne $want.ToUpperInvariant()) {
                Remove-Item -LiteralPath $tmp -Force
                throw "The checksum of the agent does not match (got $got)."
            }
        } elseif (-not $env:EPICWING_AGENT_FILE) {
            Warn 'This build has no checksum, the download is not verified.'
        }
        Set-File $tmp $Target
    }

    # Only SYSTEM and administrators may read the agent folder: config.json holds
    # the key the node logs in with.
    function Protect-Folder([string]$Path) {
        # icacls instead of Set-Acl: the security module of PowerShell does not always
        # load, for example when Windows PowerShell is started from PowerShell 7.
        & icacls.exe $Path /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not protect $Path (icacls exit code $LASTEXITCODE)." }
    }

    function Protect-ServerFolders([string]$Data) {
        Protect-Folder $Data
        $parent = Split-Path -Parent $Data
        foreach ($name in 'runtimes', 'backups') {
            $dir = Join-Path $parent $name
            # With an own EPICWING_DATA, a folder that is already there may belong to
            # something else, so its rights stay as they are.
            if ((Test-Path -LiteralPath $dir) -and $parent -ne $Base) { continue }
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
            Protect-Folder $dir
        }
    }

    function Write-Policy {
        if (Test-Path -LiteralPath $Policy) {
            Note "Keeping $Policy"
            return
        }
        $p = [ordered]@{
            runtime        = 'process'
            allowed_images = @('epicwing/windows:*')
            port_min       = 1024
            port_max       = 65535
            data_dir       = $DataDir
        }
        if ($env:EPICWING_BIND_IP) { $p['bind_ip'] = $env:EPICWING_BIND_IP }
        [IO.File]::WriteAllText($Policy, ($p | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))
    }

    function Set-FirewallRules {
        $ranges = @(Get-PortRanges)
        Get-NetFirewallRule -Group 'EpicWing' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        if ($ranges.Count -eq 0) {
            Warn 'No ports given (EPICWING_PORTS), so no firewall rule was added. Players from outside cannot connect yet.'
            return
        }
        foreach ($proto in 'TCP', 'UDP') {
            New-NetFirewallRule -Name "EpicWing-$proto" -DisplayName "EpicWing game ports ($proto)" -Group 'EpicWing' `
                -Direction Inbound -Protocol $proto -LocalPort $ranges -Action Allow -Profile Any | Out-Null
        }
        Note ("Firewall open for TCP and UDP: " + ($ranges -join ', '))
    }

    function Install-Service {
        $existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
        if (-not $existing) {
            New-Service -Name $ServiceName -DisplayName 'EpicWing node agent' `
                -Description 'Runs the game servers of this EpicWing node.' `
                -BinaryPathName "`"$Exe`" run" -StartupType Automatic | Out-Null
        }
        # Start again after a crash: after 5 s, 30 s and then every minute.
        & sc.exe failure $ServiceName reset= 86400 actions= restart/5000/restart/30000/restart/60000 | Out-Null
    }

    function Wait-Running {
        for ($i = 0; $i -lt 20; $i++) {
            if ((Get-Service -Name $ServiceName).Status -eq 'Running') { return $true }
            Start-Sleep -Milliseconds 500
        }
        $false
    }

    function Show-LogTail {
        $log = Join-Path $AgentDir 'agent.log'
        if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Tail 15 | ForEach-Object { Note $_ } }
    }

    if (-not (Test-Admin)) { throw 'Run PowerShell as administrator (right click, Run as administrator) and start the command again.' }
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'EpicWing needs a 64-bit Windows.' }
    $build = [Environment]::OSVersion.Version.Build
    if ($build -lt 17763) { throw "This Windows is too old (build $build). Windows 10 1809 or Windows Server 2019 is the minimum." }

    switch ($Action) {
        'status' {
            $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
            if (-not $svc) { Say 'No EpicWing node is installed on this computer.'; return }
            Say "Service: $($svc.Status)"
            if (Test-Path -LiteralPath $Exe) { Note ("Agent:   " + (& $Exe version)) }
            Note "Servers: $DataDir"
            Show-LogTail
            return
        }
        'update' {
            if (-not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) { throw 'No EpicWing node is installed on this computer.' }
            Get-Agent "$Exe.update"
            Say 'Restarting the agent (running servers stop and start again)'
            Stop-Service -Name $ServiceName -Force
            Set-File "$Exe.update" $Exe
            Start-Service -Name $ServiceName
            if ($env:EPICWING_PORTS) { Set-FirewallRules }
            Say ("Node updated to " + (& $Exe version))
            return
        }
        'uninstall' {
            $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
            if ($svc) {
                Say 'Stopping and removing the service'
                Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
                & sc.exe delete $ServiceName | Out-Null
            }
            Get-NetFirewallRule -Group 'EpicWing' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
            if (Test-Path -LiteralPath $AgentDir) { Remove-Item -LiteralPath $AgentDir -Recurse -Force }
            if ($env:EPICWING_DELETE_DATA -eq '1') {
                Remove-Item -LiteralPath $Base -Recurse -Force -ErrorAction SilentlyContinue
                Say 'The node and all server files were removed. Remove the node in the panel as well.'
            } else {
                Say "The node was removed. The server files are still in $DataDir. Remove the node in the panel as well."
            }
            return
        }
        'install' { }
        default { throw "Unknown EPICWING_ACTION '$Action' (use install, update, status or uninstall)." }
    }

    $panel = $env:EPICWING_PANEL
    if (-not $panel) { throw 'EPICWING_PANEL is missing. Copy the full command from the panel (Nodes, add node, Windows).' }
    $enrolled = Test-Path -LiteralPath $Config
    if (-not $enrolled -and -not $env:EPICWING_ENROLL_TOKEN) { throw 'EPICWING_ENROLL_TOKEN is missing. Copy the full command from the panel.' }
    $null = Get-PortRanges

    Say 'Preparing the folders'
    foreach ($dir in $Base, $AgentDir, $DataDir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    Protect-Folder $AgentDir
    # Every local user may create files below ProgramData. Game servers run as SYSTEM, so
    # a file placed in a server or runtime folder would run with full rights.
    Protect-ServerFolders $DataDir

    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($svc -and $svc.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force }
    Get-Agent $Exe
    Note ("Agent " + (& $Exe version))
    Write-Policy

    if ($enrolled) {
        Say "Already enrolled, keeping $Config"
    } else {
        Say 'Connecting the node to the panel'
        # The token goes through the environment, not the command line.
        $env:EPICWING_AGENT_CONFIG = $Config
        & $Exe enroll --panel $panel --config $Config
        $code = $LASTEXITCODE
        Remove-Item Env:\EPICWING_AGENT_CONFIG -ErrorAction SilentlyContinue
        if ($code -ne 0) { throw 'Enrolling failed, the line above says why. Create a new node in the panel if the token is used up.' }
    }
    Remove-Item Env:\EPICWING_ENROLL_TOKEN -ErrorAction SilentlyContinue

    Say 'Opening the game ports'
    Set-FirewallRules

    Say 'Starting the service'
    Install-Service
    Start-Service -Name $ServiceName
    # A service that stops again right away (wrong config, no network) shows up
    # here and not only later in the panel.
    if ((Wait-Running)) { Start-Sleep -Seconds 3 }
    if ((Get-Service -Name $ServiceName).Status -ne 'Running') {
        Show-LogTail
        throw 'The service did not start. The log above says why.'
    }
    Say 'Done. The node shows up as online in the panel within a few seconds.'
    Note "Status:    `$env:EPICWING_ACTION='status'; irm <same address> | iex"
    Note "Log:       $(Join-Path $AgentDir 'agent.log')"
    Note "Servers:   $DataDir"
}

Invoke-EpicWingNode
