<#
.SYNOPSIS
  Stops ONLY the ace-radio server.py process listening on -RadioPort. AceMusic is untouched unless -StopAceMusic is given.

.DESCRIPTION
  Finds the owner PID of -RadioPort via Get-NetTCPConnection (State=Listen) and verifies it is really our radio server: the executable is python* and the command line contains both "ace-radio" and "server.py". Only then is the process stopped (Stop-Process -Force). If the identity cannot be confirmed the script refuses to kill anything; pass -Force only if you are sure the port owner is the radio server.

  AceMusic (default port 23765) is NOT touched by default. With -StopAceMusic, the owner of -AcePort is verified to look like acemusic.exe and its whole process tree is killed with: taskkill /PID <owner> /T /F.

.PARAMETER RadioPort
  Port of the radio server to stop. Default 23800.

.PARAMETER AcePort
  Port of the AceMusic service (only used with -StopAceMusic). Default 23765.

.PARAMETER StopAceMusic
  Also stop the AceMusic process tree owning -AcePort. Off by default.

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
    if ($OwnerInfo.ExecutablePath -and ($OwnerInfo.ExecutablePath -match 'acemusic')) { return $true }
    if ($OwnerInfo.Name -and ($OwnerInfo.Name -match 'acemusic')) { return $true }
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
Write-Host " AceMusic port: $AcePort (touched only with -StopAceMusic)"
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

# AceMusic: untouched unless explicitly requested.
if ($StopAceMusic) {
    $aceOwner = Get-PortOwner -Port $AcePort
    if ($null -eq $aceOwner) {
        Write-Host "[acemusic] Port $AcePort`: nothing listening - nothing to stop."
    } else {
        Write-Host "[acemusic] Owner of port $($AcePort): PID $($aceOwner.Pid) $($aceOwner.Name) $($aceOwner.ExecutablePath)"
        $isAce = Test-IsAceMusicProcess -OwnerInfo $aceOwner
        if ($isAce -or $Force) {
            if ($Force -and -not $isAce) {
                Write-Warning 'AceMusic identity check did not confirm acemusic.exe; -Force given, stopping anyway.'
            }
            Write-Host "  Stopping AceMusic tree (taskkill /PID $($aceOwner.Pid) /T /F) ..."
            & taskkill.exe /PID $aceOwner.Pid /T /F
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "taskkill exited with code $LASTEXITCODE."
            }
            if (Wait-PortFree -Port $AcePort) {
                Write-Host "  AceMusic stopped; port $AcePort is free."
            } else {
                Write-Warning "  Port $AcePort still busy after stop - check manually."
            }
        } else {
            Write-Warning "Refusing to kill PID $($aceOwner.Pid): port $AcePort owner does not look like acemusic.exe."
            Write-Warning 'If you are sure, re-run with -Force.'
            exit 1
        }
    }
} else {
    Write-Host "[acemusic] Untouched. Pass -StopAceMusic to also stop AceMusic on port $AcePort."
}

Write-Host 'Done.'
