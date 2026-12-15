# EpicWing node on Windows.
#
# The node runs in its own WSL 2 Linux (Debian, named "EpicWing") with Docker and
# the normal Linux agent, set up by install.sh. Windows only hosts it: this script
# prepares WSL, opens the game ports in the Hyper-V firewall and starts the node
# when Windows boots.
#
# Needs Windows 11 22H2 or newer, or Windows Server 2025, because game servers use
# UDP and only the mirrored network mode of WSL passes UDP from outside to WSL.
#
# Run it in PowerShell as administrator. The panel shows the full command when a
# node is added, for example:
#
#   $env:EPICWING_PANEL='https://panel.example.com'; $env:EPICWING_ENROLL_TOKEN='...';
#   $env:EPICWING_PORTS='25565-25600'
#   irm https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install-windows-wsl.ps1 | iex
#
# Other actions: set $env:EPICWING_ACTION to update, status or uninstall first.
# Optional: EPICWING_BIND_IP (address game servers listen on), EPICWING_WEB=1
# (web hosting with HTTPS on ports 80 and 443), EPICWING_WSL_MEMORY (for example
# 16GB, the default of WSL is half of the RAM), EPICWING_LOCATION (folder for the
# Linux disk, default C:\ProgramData\EpicWing\wsl).
#
# The script runs through "irm | iex", so it never calls exit: that would close
# the PowerShell window. Errors are thrown and end only this script.

function Invoke-EpicWingWindows {
    $ErrorActionPreference = 'Stop'
    Set-StrictMode -Version 2

    $Distro = 'EpicWing'
    $Base = Join-Path $env:ProgramData 'EpicWing'
    $Location = if ($env:EPICWING_LOCATION) { $env:EPICWING_LOCATION } else { Join-Path $Base 'wsl' }
    $InstallUrl = if ($env:EPICWING_INSTALL_URL) { $env:EPICWING_INSTALL_URL } else {
        'https://raw.githubusercontent.com/EpicWing/epicwing-panel/main/scripts/install.sh'
    }
    $TaskName = 'EpicWing node'
    # Fixed id of WSL in the Hyper-V firewall, documented by Microsoft.
    $WslCreatorId = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
    $MinBuild = 22621
    $MinWsl = [version]'2.4.4'
    $Action = if ($env:EPICWING_ACTION) { $env:EPICWING_ACTION.ToLowerInvariant() } else { 'install' }

    function Say([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }
    function Note([string]$Text) { Write-Host "    $Text" }
    function Warn([string]$Text) { Write-Host "Note: $Text" -ForegroundColor Yellow }

    # wsl.exe writes UTF-16 unless WSL_UTF8 is set. A plain function (no param block)
    # so arguments like --list reach wsl.exe instead of PowerShell's parameter binder.
    # Windows PowerShell turns stderr lines of native programs into errors, so the
    # error preference is relaxed while wsl.exe runs.
    function Wsl {
        $ErrorActionPreference = 'Continue'
        $env:WSL_UTF8 = '1'
        # Read the UTF-8 output as UTF-8, not in the console code page.
        $oldEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
        try {
            $output = & wsl.exe @args 2>&1 | ForEach-Object { "$_" }
            $code = $LASTEXITCODE
        } finally {
            [Console]::OutputEncoding = $oldEncoding
        }
        [pscustomobject]@{ Code = $code; Text = ($output -join "`n").Trim() }
    }

    # 3010 is ERROR_SUCCESS_REBOOT_REQUIRED: Windows turned on a feature for WSL
    # (for example the Virtual Machine Platform) and needs a restart.
    function Test-NeedsRestart($Result) {
        $Result.Code -eq 3010 -or $Result.Text -match 'reboot|restart|Neustart|neu gestartet'
    }

    function Test-Admin {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    }

    function Get-DistroNames {
        $list = Wsl --list --quiet
        if ($list.Code -ne 0) { return @() }
        @($list.Text -split "`n" | ForEach-Object { $_.Trim([char]0, ' ', "`r") } | Where-Object { $_ })
    }

    # Linux scripts are written below C:\ProgramData\EpicWing with LF line endings
    # and run from /mnt/c, so no quoting passes through wsl.exe.
    function Invoke-LinuxScript([string]$Name, [string]$Script, [string[]]$Pass = @()) {
        New-Item -ItemType Directory -Force -Path $Base | Out-Null
        $file = Join-Path $Base $Name
        [IO.File]::WriteAllText($file, $Script.Replace("`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
        $drive = $file.Substring(0, 1).ToLowerInvariant()
        $linux = '/mnt/' + $drive + $file.Substring(2).Replace('\', '/')
        $old = $env:WSLENV
        $env:WSLENV = (@($Pass | ForEach-Object { "$_/u" }) + @($old) | Where-Object { $_ }) -join ':'
        $env:WSL_UTF8 = '1'
        $ErrorActionPreference = 'Continue'
        $oldEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
        try {
            # Out-Host shows the output and keeps it out of the return value.
            & wsl.exe -d $Distro -u root --exec /bin/bash $linux | Out-Host
            $code = $LASTEXITCODE
        } finally {
            [Console]::OutputEncoding = $oldEncoding
            $env:WSLENV = $old
            Remove-Item -Force -ErrorAction SilentlyContinue $file
        }
        $code
    }

    function Get-PortRanges {
        $raw = $env:EPICWING_PORTS
        if (-not $raw) { return @() }
        $ranges = @()
        foreach ($part in ($raw -split '[,\s]+' | Where-Object { $_ })) {
            if ($part -notmatch '^\d{1,5}(-\d{1,5})?$') { throw "EPICWING_PORTS has an invalid entry: $part (use 25565-25600 or 25565,27015)" }
            $ranges += $part
        }
        $ranges
    }

    function Set-WslConfig {
        $path = Join-Path $env:USERPROFILE '.wslconfig'
        $lines = New-Object System.Collections.Generic.List[string]
        if (Test-Path $path) { (Get-Content -LiteralPath $path) | ForEach-Object { $lines.Add($_) } }
        $wsl2 = [ordered]@{ networkingMode = 'mirrored' }
        if ($env:EPICWING_WSL_MEMORY) {
            if ($env:EPICWING_WSL_MEMORY -notmatch '^\d+(GB|MB)$') { throw 'EPICWING_WSL_MEMORY must look like 16GB or 8192MB.' }
            $wsl2['memory'] = $env:EPICWING_WSL_MEMORY
        }
        # hostAddressLoopback lets Windows itself reach the game servers on its own LAN
        # address, so the owner can play on a server of this PC.
        $wanted = [ordered]@{
            'wsl2'         = $wsl2
            'experimental' = [ordered]@{ hostAddressLoopback = 'true' }
        }
        $changed = $false
        foreach ($section in $wanted.Keys) {
            $start = -1
            for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i].Trim() -ieq "[$section]") { $start = $i; break } }
            if ($start -lt 0) {
                if ($lines.Count -gt 0 -and $lines[$lines.Count - 1].Trim() -ne '') { $lines.Add('') }
                $lines.Add("[$section]"); $start = $lines.Count - 1
            }
            $end = $lines.Count
            for ($i = $start + 1; $i -lt $lines.Count; $i++) { if ($lines[$i].Trim().StartsWith('[')) { $end = $i; break } }
            # New keys go after the last non-empty line of the section.
            $insert = $end
            while ($insert -gt $start + 1 -and $lines[$insert - 1].Trim() -eq '') { $insert-- }
            foreach ($key in $wanted[$section].Keys) {
                $value = $wanted[$section][$key]
                $found = $false
                for ($i = $start + 1; $i -lt $end; $i++) {
                    if ($lines[$i] -match "^\s*$key\s*=\s*(.*)$") {
                        $found = $true
                        if ($Matches[1].Trim() -ne $value) { $lines[$i] = "$key=$value"; $changed = $true }
                    }
                }
                if (-not $found) { $lines.Insert($insert, "$key=$value"); $insert++; $end++; $changed = $true }
            }
        }
        if ($changed) {
            if (Test-Path $path) { Copy-Item -LiteralPath $path -Destination "$path.bak-$(Get-Date -Format yyyyMMdd-HHmmss)" }
            [IO.File]::WriteAllLines($path, $lines.ToArray())
        }
        $changed
    }

    function Add-FirewallRules {
        $ranges = @(Get-PortRanges)
        if ($env:EPICWING_WEB -eq '1') { $ranges += '80'; $ranges += '443' }
        if ($ranges.Count -eq 0) {
            Warn 'No ports given (EPICWING_PORTS), so no firewall rule was added. Players from outside cannot connect yet.'
            return
        }
        if (-not (Get-Command New-NetFirewallHyperVRule -ErrorAction SilentlyContinue)) {
            Warn 'This Windows has no Hyper-V firewall cmdlets. Install the latest updates, then run the script again.'
            return
        }
        Get-NetFirewallHyperVRule -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'EpicWing-*' } | Remove-NetFirewallHyperVRule
        foreach ($proto in 'TCP', 'UDP') {
            New-NetFirewallHyperVRule -Name "EpicWing-$proto" -DisplayName "EpicWing game ports ($proto)" `
                -Direction Inbound -VMCreatorId $WslCreatorId -Protocol $proto -LocalPorts $ranges -Action Allow | Out-Null
        }
        Note ("Hyper-V firewall open for TCP and UDP: " + ($ranges -join ', '))
        Note 'Ports must also be forwarded on your router if the node is at home.'
    }

    function Register-KeepAlive {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        $action = New-ScheduledTaskAction -Execute 'wsl.exe' -Argument "-d $Distro -u root --exec /bin/sleep infinity"
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries `
            -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
        Note 'The node should start when Windows boots, also when nobody is logged in.'
        Note 'For that the Task Scheduler needs the password of this Windows account. It is stored by Windows, not by EpicWing.'
        Note 'Press Cancel to start the node only when you log in.'
        $cred = $null
        try { $cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message 'Windows account that runs the EpicWing node' } catch { $cred = $null }
        if ($cred) {
            try {
                $trigger = New-ScheduledTaskTrigger -AtStartup
                # CIM cmdlets report errors as non-terminating, so -ErrorAction Stop is needed for the catch.
                Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
                    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Highest -ErrorAction Stop | Out-Null
                Note 'The node starts when Windows boots.'
            } catch {
                Warn "Windows did not accept the account ($($_.Exception.Message))."
                Note 'With a Microsoft account this is the password of the account, not the PIN.'
                $cred = $null
            }
        }
        if (-not $cred) {
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
            Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -RunLevel Highest -ErrorAction Stop | Out-Null
            Warn 'The node starts when you log in and stops when you log out.'
        }
        Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop
    }

    $setupScript = @'
#!/bin/bash
# Prepares the EpicWing WSL distribution. Written by install-windows-wsl.ps1.
set -euo pipefail
cat > /etc/wsl.conf <<'EOF'
# Written by the EpicWing Windows installer.
[boot]
systemd=true

[user]
default=root

[interop]
# Keeps Windows programs (for example docker.exe of Docker Desktop) out of PATH.
appendWindowsPath=false
EOF
# The agent reports the free space of this Windows drive when it is smaller than
# the free space of the Linux disk, which is a growing file on that drive.
case "${EPICWING_HOST_DISK:-}" in
  /mnt/[a-z])
    install -d -m 0755 /etc/epicwing-agent
    echo "$EPICWING_HOST_DISK" > /etc/epicwing-agent/host-disk
    chmod 644 /etc/epicwing-agent/host-disk
    ;;
esac
'@

    $nodeScript = @'
#!/bin/bash
# Installs the EpicWing node inside WSL. Written by install-windows-wsl.ps1.
set -euo pipefail
if [ "$(cat /proc/1/comm 2>/dev/null)" != "systemd" ]; then
  echo "systemd does not run in this WSL distribution. Run 'wsl --shutdown' and the script again." >&2
  exit 20
fi
export DEBIAN_FRONTEND=noninteractive
echo "==> Installing curl and the network tools"
apt-get update -qq
apt-get install -y -qq curl ca-certificates iproute2 python3 procps >/dev/null
args=(node --panel "$EPICWING_PANEL")
[ -n "${EPICWING_BIND_IP:-}" ] && args+=(--bind-ip "$EPICWING_BIND_IP")
[ "${EPICWING_WEB:-0}" = "1" ] || args+=(--no-web)
bash <(curl -fsSL "$EPICWING_INSTALL_URL") "${args[@]}"
'@

    $updateScript = @'
#!/bin/bash
# Updates the EpicWing node inside WSL. Written by install-windows-wsl.ps1.
set -euo pipefail
bash <(curl -fsSL "$EPICWING_INSTALL_URL") update node
'@

    $statusScript = @'
#!/bin/bash
echo "Agent:   $(systemctl is-active epicwing-agent 2>/dev/null || true) ($(/opt/epicwing/epicwing-agent version 2>/dev/null || echo not installed))"
echo "Docker:  $(systemctl is-active docker 2>/dev/null || true), $(docker ps -q 2>/dev/null | wc -l) containers running"
echo "Address: $(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}')"
'@

    if (-not (Test-Admin)) { throw 'Run PowerShell as administrator (right click, Run as administrator) and start the command again.' }

    switch ($Action) {
        'status' {
            if ((Get-DistroNames) -notcontains $Distro) { Say 'No EpicWing node is installed on this computer.'; return }
            $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
            Say ("Start task: " + $(if ($task) { $task.State } else { 'missing' }))
            Invoke-LinuxScript 'status.sh' $statusScript | Out-Null
            return
        }
        'update' {
            if ((Get-DistroNames) -notcontains $Distro) { throw 'No EpicWing node is installed on this computer.' }
            $env:EPICWING_INSTALL_URL = $InstallUrl
            $code = Invoke-LinuxScript 'update.sh' $updateScript @('EPICWING_INSTALL_URL')
            if ($code -ne 0) { throw "The update failed (exit code $code). The lines above say why." }
            if ($env:EPICWING_PORTS) { Add-FirewallRules }
            Say 'Node updated.'
            return
        }
        'uninstall' {
            if ((Get-DistroNames) -notcontains $Distro) { Say 'No EpicWing node is installed on this computer.'; return }
            Warn 'This deletes the EpicWing Linux with all servers, files and backups on this node. It cannot be undone.'
            $answer = Read-Host "Type $Distro to delete it"
            if ($answer -cne $Distro) { Say 'Nothing was deleted.'; return }
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
            Get-NetFirewallHyperVRule -ErrorAction SilentlyContinue | Where-Object { $_.Name -like 'EpicWing-*' } | Remove-NetFirewallHyperVRule
            $r = Wsl --unregister $Distro
            if ($r.Code -ne 0) { throw "wsl --unregister failed: $($r.Text)" }
            Say 'The node was removed. Remove it in the panel as well. .wslconfig was left as it is.'
            return
        }
        'install' { }
        default { throw "Unknown EPICWING_ACTION '$Action'. Use install, update, status or uninstall." }
    }

    if (-not $env:EPICWING_PANEL) { throw 'Set EPICWING_PANEL to the address of your panel, for example https://panel.example.com' }
    if ($env:EPICWING_PANEL -notmatch '^https://') { throw 'EPICWING_PANEL must start with https://' }
    if (-not $env:EPICWING_ENROLL_TOKEN) { throw 'Set EPICWING_ENROLL_TOKEN. The panel shows it when you add a node.' }
    $null = Get-PortRanges

    $build = [Environment]::OSVersion.Version.Build
    if ($build -lt $MinBuild) {
        throw "This Windows (build $build) is too old. EpicWing needs Windows 11 22H2 or newer, or Windows Server 2025: older versions cannot pass UDP game traffic to WSL."
    }

    Say 'Checking WSL'
    # "wsl --version" only works with the current WSL from the Microsoft Store, also
    # without any distribution. The old WSL built into Windows is updated first.
    $hasWsl = [bool](Get-Command wsl.exe -ErrorAction SilentlyContinue)
    if ($hasWsl -and (Wsl --version).Code -ne 0) {
        Say 'Updating WSL to the current version'
        Wsl --update | Out-Null
    }
    if (-not $hasWsl -or (Wsl --version).Code -ne 0) {
        Say 'Installing WSL. Windows has to restart afterwards.'
        $r = Wsl --install --no-distribution
        if ($r.Code -ne 0 -and -not (Test-NeedsRestart $r)) { throw "WSL could not be installed: $($r.Text)" }
        Warn 'Restart Windows, then run the same command again.'
        return
    }
    # WSL 2 runs a small virtual machine. Without the Virtual Machine Platform the
    # distribution cannot start (HCS_E_HYPERV_NOT_INSTALLED).
    $vmp = Get-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -ErrorAction SilentlyContinue
    if ($vmp -and $vmp.State -ne 'Enabled') {
        Say 'Turning on the Windows feature Virtual Machine Platform'
        $result = Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -All -NoRestart
        if ($result.RestartNeeded -or $vmp.State -eq 'Disabled') {
            Warn 'Restart Windows, then run the same command again.'
            return
        }
    }
    $firmware = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
    $hypervisor = (Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).HypervisorPresent
    if ($firmware -and -not $hypervisor -and -not $firmware.VirtualizationFirmwareEnabled) {
        throw 'Virtualization is turned off in the BIOS or UEFI of this computer. Turn on Intel VT-x or AMD SVM there (often under CPU or Advanced), then run the command again.'
    }
    $versionText = (Wsl --version).Text
    $current = if ($versionText -match '(\d+\.\d+\.\d+)') { [version]$Matches[1] } else { [version]'0.0.0' }
    if ($current -lt $MinWsl) {
        Say "Updating WSL ($current is older than $MinWsl)"
        $r = Wsl --update
        if ($r.Code -ne 0) { throw "wsl --update failed: $($r.Text)" }
    }

    if (Get-Service -Name 'com.docker.service' -ErrorAction SilentlyContinue) {
        Warn 'Docker Desktop is installed. EpicWing runs its own Docker inside its WSL Linux and does not use Docker Desktop.'
        Note 'Both can run, but they must not publish the same ports.'
    }

    Say 'Setting the WSL network to mirrored mode'
    if (Set-WslConfig) {
        $running = @((Wsl --list --running --quiet).Text -split "`n" | Where-Object { $_.Trim([char]0, ' ', "`r") })
        if ($running.Count -gt 0) {
            Warn ('WSL has to restart for this. Running Linux distributions stop: ' + ($running -join ', '))
            if ((Read-Host 'Type yes to restart WSL now') -ne 'yes') { Say 'Nothing else was changed. Run the command again when WSL may restart.'; return }
        }
        Wsl --shutdown | Out-Null
        Note "Written to $env:USERPROFILE\.wslconfig (a backup of the old file is next to it)"
    } else {
        Note 'Already set'
    }

    if ((Get-DistroNames) -contains $Distro) {
        Say "Using the existing WSL distribution $Distro"
    } else {
        Say "Creating the WSL distribution $Distro in $Location"
        New-Item -ItemType Directory -Force -Path $Location | Out-Null
        $r = Wsl --install Debian --name $Distro --location $Location --no-launch
        if ((Get-DistroNames) -notcontains $Distro) {
            if (Test-NeedsRestart $r) {
                Warn 'Windows turned on what WSL needs and has to restart. Restart Windows, then run the same command again.'
                return
            }
            throw "Debian could not be installed in WSL: $($r.Text)"
        }
    }

    Say 'Turning on systemd'
    $env:EPICWING_HOST_DISK = '/mnt/' + (Resolve-Path -LiteralPath $Location).Path.Substring(0, 1).ToLowerInvariant()
    if ((Invoke-LinuxScript 'setup.sh' $setupScript @('EPICWING_HOST_DISK')) -ne 0) { throw 'The WSL distribution could not be configured.' }
    Wsl --terminate $Distro | Out-Null

    Say 'Installing Docker and the EpicWing agent inside WSL (this takes a few minutes)'
    $env:EPICWING_INSTALL_URL = $InstallUrl
    $pass = @('EPICWING_PANEL', 'EPICWING_ENROLL_TOKEN', 'EPICWING_INSTALL_URL', 'EPICWING_BIND_IP', 'EPICWING_WEB')
    try {
        $code = Invoke-LinuxScript 'node.sh' $nodeScript $pass
    } finally {
        # The token is only valid once, but it should not stay in this session.
        Remove-Item Env:\EPICWING_ENROLL_TOKEN -ErrorAction SilentlyContinue
    }
    if ($code -ne 0) { throw "The node installation inside WSL failed (exit code $code). The lines above say why." }

    Say 'Opening the game ports'
    Add-FirewallRules

    Say 'Starting the node with Windows'
    Register-KeepAlive

    Say 'Done. The node shows up as online in the panel within a minute.'
    Note 'Check it later with: $env:EPICWING_ACTION=''status''; irm <same address> | iex'
}

try {
    Invoke-EpicWingWindows
} catch {
    Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    Remove-Item Env:\EPICWING_ACTION -ErrorAction SilentlyContinue
}
