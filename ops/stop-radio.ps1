<#
.SYNOPSIS
  Stops ONLY the ace-radio server.py process listening on -RadioPort. AceMusic is untouched unless -StopAceMusic is given.

.DESCRIPTION
  Finds the owner PID of -RadioPort via Get-NetTCPConnection (State=Listen) and verifies it is really our radio server: the executable is python* and the command line contains both "ace-radio" and "server.py". Only then is the process stopped (Stop-Process -Force). If the identity cannot be confirmed the script refuses to kill anything; pass -Force only if you are sure the port owner is the radio server.

  AceMusic (default port 23765) is NOT touched by default. With -StopAceMusic, the owners of -AcePort and -AcePort2 are verified (executable path must contain "ACE Music\acemusic.exe") and their whole process trees are killed with: taskkill /PID <owner> /T /F.

.PARAMETER RadioPort
  Port of the radio server to stop. Default 23800.

.PARAMETER AcePort
  Port of the first AceMusic service (only used with -StopAceMusic). Default 23765.

.PARAMETER AcePort2
  Port of the second AceMusic service, Turbo mode (only used with -StopAceMusic). Default 23766.

.PARAMETER StopAceMusic
  Also stop the AceMusic process trees owning -AcePort and -AcePort2. Off by default.

.PARAMETER Force
  Bypass identity checks (radio python/server.py match, acemusic.exe match). Use only if you are sure.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\stop-radio.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\stop-radio.ps1 -StopAceMusic

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\stop-radio.ps1 -RadioPort 23800 -AcePort 23765 -StopAceMusic
#>
param(
    [Parameter()][ValidateRange(1,65535)][int]$RadioPort = 23800,
    [Parameter()][ValidateRange(1,65535)][int]$AcePort = 23765,
    [Parameter()][ValidateRange(1,65535)][int]$AcePort2 = 23766,
    [switch]$StopAceMusic,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# --- Helpers ------------------------------------------------------------------

function Get-PortOwner {
    param([Parameter(Mandatory = $true)][int]$Port)
    $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($null -eq $conns) { return $null }
    $pidList = @($conns | ForEach-Object { $_.OwningProcess } | Where-Object { $_ -and ($_ -ne 0) } | Select-Object -Unique)
    if ($pidList.Count -eq 0) { return $null }
    $ownerPid = [int]$pidList[0]
    $procInfo = Get-CimInstance Win32_Process -Filter "ProcessId=$ownerPid" -ErrorAction SilentlyContinue
    $name = $null
    $exe = $null
    $cmd = $null
    if ($null -ne $procInfo) {
        $name = $procInfo.Name
        $exe = $procInfo.ExecutablePath
        $cmd = $procInfo.CommandLine
    }
    return [pscustomobject]@{
        Pid            = $ownerPid
        Name           = $name
        ExecutablePath = $exe
        CommandLine    = $cmd
        AllPids        = $pidList
    }
}

function Test-IsRadioProcess {
    param($OwnerInfo)
    if ($null -eq $OwnerInfo) { return $false }
    $exeText = ''
    if ($OwnerInfo.ExecutablePath) { $exeText = $OwnerInfo.ExecutablePath }
    elseif ($OwnerInfo.Name) { $exeText = $OwnerInfo.Name }
    if ($exeText -notmatch 'python') { return $false }
    if ($OwnerInfo.CommandLine -and ($OwnerInfo.CommandLine -match 'ace-radio') -and ($OwnerInfo.CommandLine -match 'server\.py')) {
        return $true
    }
    return $false
}

function Test-IsAceMusicProcess {
    param($OwnerInfo)
    if ($null -eq $OwnerInfo) { return $false }
    # Strict check (per spec): only the real AceMusic binary is ever killed.
    if ($OwnerInfo.ExecutablePath -and ($OwnerInfo.ExecutablePath -match 'ACE Music\\acemusic\.exe$')) { return $true }
    return $false
}

function Wait-PortFree {
    param(
        [Parameter(Mandatory = $true)][int]$Port,
        [int]$TimeoutSeconds = 10
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($null -eq (Get-PortOwner -Port $Port)) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return ($null -eq (Get-PortOwner -Port $Port))
}

# --- Main ---------------------------------------------------------------------

Write-Host '=== Stop Ace Radio ==='
Write-Host " Radio port: $RadioPort"
Write-Host " AceMusic ports: $AcePort/$AcePort2 (touched only with -StopAceMusic)"
Write-Host ''

# Radio: stop only the verified owner of -RadioPort.
$radioOwner = Get-PortOwner -Port $RadioPort
if ($null -eq $radioOwner) {
    Write-Host "[radio] Port $RadioPort`: nothing listening - nothing to stop."
} else {
    Write-Host "[radio] Owner of port $($RadioPort): PID $($radioOwner.Pid) $($radioOwner.Name) $($radioOwner.ExecutablePath)"
    if ($radioOwner.CommandLine) {
        Write-Host "  CommandLine: $($radioOwner.CommandLine)"
    } else {
        Write-Host '  CommandLine: <unavailable>'
    }
    $isRadio = Test-IsRadioProcess -OwnerInfo $radioOwner
    if ($isRadio -or $Force) {
        if ($Force -and -not $isRadio) {
            Write-Warning 'Radio identity check did not confirm ace-radio server.py; -Force given, stopping anyway.'
        }
        Write-Host "  Stopping PID $($radioOwner.Pid) ..."
        Stop-Process -Id $radioOwner.Pid -Force -ErrorAction Stop
        if (Wait-PortFree -Port $RadioPort) {
            Write-Host "  Radio stopped; port $RadioPort is free."
        } else {
            Write-Warning "  Port $RadioPort still busy after stop - check manually."
        }
    } else {
        Write-Warning "Refusing to kill PID $($radioOwner.Pid): not confirmed as the ace-radio python server.py process (executable must be python* and command line must contain ace-radio and server.py)."
        Write-Warning 'If you are sure this PID is the radio server, re-run with -Force.'
        exit 1
    }
}

# AceMusic: untouched unless explicitly requested. With -StopAceMusic both
# AceMusic owners (-AcePort and -AcePort2) are checked; a process tree is only
# killed after its executable path is confirmed to contain ACE Music\acemusic.exe.
if ($StopAceMusic) {
    foreach ($acePortToStop in @($AcePort, $AcePort2)) {
        $aceOwner = Get-PortOwner -Port $acePortToStop
        if ($null -eq $aceOwner) {
            Write-Host "[acemusic] Port $acePortToStop`: nothing listening - nothing to stop."
        } else {
            Write-Host "[acemusic] Owner of port $($acePortToStop): PID $($aceOwner.Pid) $($aceOwner.Name) $($aceOwner.ExecutablePath)"
            $isAce = Test-IsAceMusicProcess -OwnerInfo $aceOwner
            if ($isAce -or $Force) {
                if ($Force -and -not $isAce) {
                    Write-Warning 'AceMusic identity check did not confirm ACE Music\acemusic.exe; -Force given, stopping anyway.'
                }
                Write-Host "  Stopping AceMusic tree (taskkill /PID $($aceOwner.Pid) /T /F) ..."
                & taskkill.exe /PID $aceOwner.Pid /T /F
                if ($LASTEXITCODE -ne 0) {
                    Write-Warning "taskkill exited with code $LASTEXITCODE."
                }
                if (Wait-PortFree -Port $acePortToStop) {
                    Write-Host "  AceMusic stopped; port $acePortToStop is free."
                } else {
                    Write-Warning "  Port $acePortToStop still busy after stop - check manually."
                }
            } else {
                Write-Warning "Refusing to kill PID $($aceOwner.Pid): port $acePortToStop owner exe path does not contain 'ACE Music\acemusic.exe' ($($aceOwner.ExecutablePath))."
                Write-Warning 'If you are sure, re-run with -Force.'
                exit 1
            }
        }
    }
} else {
    Write-Host "[acemusic] Untouched. Pass -StopAceMusic to also stop AceMusic on ports $AcePort/$AcePort2."
}

Write-Host 'Done.'
