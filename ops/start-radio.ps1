<#
.SYNOPSIS
  Starts AceMusic (correct reversed Vulkan mode for Radio) and the ace-radio server, then opens the browser.

.DESCRIPTION
  Idempotent launcher for the "Radio" front-end in the ace-radio folder.

  1) AceMusic (default port 23765): if something already listens on -AcePort it is reused as-is and never killed. Otherwise it is started as a separate minimized PowerShell process with the environment set inside the child command line:
       GGML_VK_VISIBLE_DEVICES=1                 (LM on the SECOND Arc A770 = Vulkan1)
       ACEMUSIC_PYTHON=<AceMusic venv python>
       acemusic.exe serve --port <AcePort> --backend pytorch --lm-backend cpp --bits 4 --models <models> --audio-device xpu:0
     NOTE the reversed mapping for Radio: here xpu:0 is used for audio while the LM goes to Vulkan1. (The standalone AceMusic mode uses the opposite mapping: GGML_VK_VISIBLE_DEVICES=0 with --audio-device xpu:1.) Skip this step with -NoAceMusic.
     Readiness is polled on GET /api/info until readiness != "failed" (180 s timeout, 3 s interval); readiness=failed aborts immediately.

  2) Radio server (default port 23800, env RADIO_PORT): if the port is free, runs server.py (stdlib only) from the ace-radio folder with a minimized window, stdout/stderr redirected to ops\logs\radio-<port>-<timestamp>.{out,err}.log. Python lookup order: py -3, then python, then the AceMusic venv python as fallback. Readiness is polled on GET /api/radio/state (60 s timeout).
     If the port is already busy, nothing is started (assumed already running).

  3) Opens http://127.0.0.1:<RadioPort>/ in the default browser unless -NoBrowser.

  Nothing belonging to other processes is killed by this script.

.PARAMETER RadioPort
  Port for the radio server (passed as env RADIO_PORT). Default 23800.

.PARAMETER AcePort
  Port for the AceMusic service. Default 23765.

.PARAMETER NoBrowser
  Do not open the browser.

.PARAMETER NoAceMusic
  Do not start/check AceMusic; assume it is already running (or managed separately).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -NoBrowser

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -RadioPort 23800 -AcePort 23765 -NoAceMusic
#>
param(
    [Parameter()][ValidateRange(1,65535)][int]$RadioPort = 23800,
    [Parameter()][ValidateRange(1,65535)][int]$AcePort = 23765,
    [switch]$NoBrowser,
    [switch]$NoAceMusic
)

$ErrorActionPreference = 'Stop'

# --- Paths (fixed machine layout for this box) -------------------------------
$AceRadioDir = Split-Path -Parent $PSScriptRoot
$ServerPy    = Join-Path $AceRadioDir 'server.py'
$LogDir      = Join-Path $PSScriptRoot 'logs'
$AceExe      = 'C:\Users\uuk\AppData\Local\ACE Music\acemusic.exe'
$AcePython   = 'C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Scripts\python.exe'
$ModelsDir   = 'C:\Users\uuk\.local\share\acemusic\models'

$RadioUrl       = "http://127.0.0.1:$RadioPort/"
$RadioStateUrl  = "http://127.0.0.1:$RadioPort/api/radio/state"
$AceInfoUrl     = "http://127.0.0.1:$AcePort/api/info"

# --- Helpers ------------------------------------------------------------------

function Test-PortListening {
    param([Parameter(Mandatory = $true)][int]$Port)
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop
        if ($null -ne $conns -and @($conns).Count -gt 0) { return $true }
        return $false
    } catch {
        # Fallback: raw TCP connect probe.
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $async = $client.BeginConnect('127.0.0.1', $Port, $null, $null)
            $connected = $async.AsyncWaitHandle.WaitOne(500)
            $isConnected = $connected -and $client.Connected
            $client.Close()
            return $isConnected
        } catch {
            return $false
        }
    }
}

function Invoke-JsonQuiet {
    param([Parameter(Mandatory = $true)][string]$Url)
    try {
        return Invoke-RestMethod -Uri $Url -Method Get -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
    } catch {
        return $null
    }
}

function Get-Readiness {
    param($Info)
    if ($null -eq $Info) { return $null }
    if ($Info.PSObject.Properties.Name -contains 'readiness') { return $Info.readiness }
    return $null
}

function Wait-AceMusicReady {
    param([System.Diagnostics.Process]$Process)
    $deadline = (Get-Date).AddSeconds(180)
    $attempt = 0
    while ((Get-Date) -lt $deadline) {
        if ($null -ne $Process -and $Process.HasExited) {
            throw "AceMusic launcher process exited early (code $($Process.ExitCode)). See logs in $LogDir (acemusic-$AcePort-*.log)."
        }
        $attempt++
        $info = Invoke-JsonQuiet -Url $AceInfoUrl
        if ($null -ne $info) {
            $readiness = Get-Readiness -Info $info
            if ($readiness -eq 'failed') {
                throw "AceMusic reported readiness=failed on $AceInfoUrl. See AceMusic logs in $LogDir (acemusic-$AcePort-*.log)."
            }
            if ($null -ne $readiness) {
                Write-Host "  AceMusic /api/info readiness: $readiness"
                return $readiness
            }
            Write-Host '  AceMusic /api/info responded (no readiness field) - treating as ready.'
            return 'ready'
        }
        if (($attempt % 6) -eq 1) { Write-Host "  Waiting for AceMusic on $AceInfoUrl ..." }
        Start-Sleep -Seconds 3
    }
    throw "Timed out after 180 s waiting for AceMusic readiness at $AceInfoUrl. See logs in $LogDir."
}

function Wait-RadioReady {
    param([Parameter(Mandatory = $true)][System.Diagnostics.Process]$Process)
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) {
            throw "Radio server exited early (exit code $($Process.ExitCode)). See logs in $LogDir (radio-$RadioPort-*.log)."
        }
        $state = Invoke-JsonQuiet -Url $RadioStateUrl
        if ($null -ne $state) {
            Write-Host "  Radio $RadioStateUrl responded."
            return
        }
        Start-Sleep -Seconds 2
    }
    throw "Timed out after 60 s waiting for radio at $RadioStateUrl. See logs in $LogDir (radio-$RadioPort-*.log)."
}

function Resolve-Python {
    # 1) py launcher with Python 3
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $py) {
        try {
            & py -3 -c "import sys" 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                return @{ FilePath = 'py'; ArgsPrefix = @('-3') }
            }
        } catch {
            # fall through to the next candidate
        }
    }
    # 2) python on PATH
    $pythonCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $pythonCmd) {
        return @{ FilePath = $pythonCmd.Source; ArgsPrefix = @() }
    }
    # 3) AceMusic venv python as fallback
    if (Test-Path -LiteralPath $AcePython) {
        return @{ FilePath = $AcePython; ArgsPrefix = @() }
    }
    throw "Python not found. Tried: py -3, python (PATH), AceMusic venv python: $AcePython"
}

function Start-AceMusicProcess {
    if (-not (Test-Path -LiteralPath $AceExe)) {
        throw "acemusic.exe not found: $AceExe"
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $outLog = Join-Path $LogDir "acemusic-$AcePort-$stamp.out.log"
    $errLog = Join-Path $LogDir "acemusic-$AcePort-$stamp.err.log"

    # Environment is set inside the child shell command line (per spec), so the
    # AceMusic process tree inherits GGML_VK_VISIBLE_DEVICES=1 / ACEMUSIC_PYTHON.
    $childParts = @(
        "`$env:GGML_VK_VISIBLE_DEVICES = '1'",
        "`$env:ACEMUSIC_PYTHON = '$AcePython'",
        "& '$AceExe' serve --port $AcePort --backend pytorch --lm-backend cpp --bits 4 --models '$ModelsDir' --audio-device xpu:0"
    )
    $childCommand = $childParts -join '; '

    Write-Host '  Launching AceMusic in a separate minimized PowerShell:'
    Write-Host "    GGML_VK_VISIBLE_DEVICES=1 ACEMUSIC_PYTHON=$AcePython"
    Write-Host "    & '$AceExe' serve --port $AcePort --backend pytorch --lm-backend cpp --bits 4 --models '$ModelsDir' --audio-device xpu:0"
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -NoLogo -ExecutionPolicy Bypass -Command $childCommand" -WindowStyle Minimized -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
    Write-Host "  AceMusic launcher PID $($proc.Id); stdout: $outLog; stderr: $errLog"
    return $proc
}

function Start-RadioProcess {
    param([Parameter(Mandatory = $true)][hashtable]$Python)
    if (-not (Test-Path -LiteralPath $ServerPy)) {
        throw "Radio server not found: $ServerPy (expected: python server.py inside $AceRadioDir)"
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $outLog = Join-Path $LogDir "radio-$RadioPort-$stamp.out.log"
    $errLog = Join-Path $LogDir "radio-$RadioPort-$stamp.err.log"

    $argList = @()
    if (@($Python.ArgsPrefix).Count -gt 0) { $argList += @($Python.ArgsPrefix) }
    # Full path to server.py on purpose: makes the process command line contain
    # "ace-radio\server.py", which stop-radio.ps1 uses for identity verification.
    $argList += $ServerPy

    $oldRadioPort = $env:RADIO_PORT
    try {
        $env:RADIO_PORT = [string]$RadioPort
        $proc = Start-Process -FilePath $Python.FilePath -ArgumentList $argList -WorkingDirectory $AceRadioDir -WindowStyle Minimized -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
    } finally {
        if ($null -eq $oldRadioPort) {
            Remove-Item -Path 'Env:\RADIO_PORT' -ErrorAction SilentlyContinue
        } else {
            $env:RADIO_PORT = $oldRadioPort
        }
    }
    Write-Host "  Radio server PID $($proc.Id); stdout: $outLog; stderr: $errLog"
    return $proc
}

# --- Main ---------------------------------------------------------------------

Write-Host '=== Ace Radio launcher ==='
Write-Host " AceMusic: http://127.0.0.1:$AcePort/  (/api/info)"
Write-Host " Radio:    $RadioUrl"
Write-Host ''

# Step 1: AceMusic
if ($NoAceMusic) {
    Write-Host '[1/3] AceMusic: skipped (-NoAceMusic). Assuming it is already running under your own control.'
} elseif (Test-PortListening -Port $AcePort) {
    Write-Host "[1/3] AceMusic: port $AcePort already listening - reusing it (this script never stops AceMusic)."
    $existingInfo = Invoke-JsonQuiet -Url $AceInfoUrl
    $existingReadiness = Get-Readiness -Info $existingInfo
    if ($existingReadiness -eq 'failed') {
        Write-Warning 'AceMusic is up but readiness=failed. Radio may not work until AceMusic is fixed/restarted manually.'
    } elseif ($null -ne $existingReadiness) {
        Write-Host "  AceMusic readiness: $existingReadiness"
    } elseif ($null -eq $existingInfo) {
        Write-Warning "Port $AcePort is listening but $AceInfoUrl did not answer - proceeding anyway (not ours to manage)."
    }
} else {
    Write-Host "[1/3] AceMusic: port $AcePort is free - starting AceMusic (reversed Vulkan mode: LM on Vulkan1, audio xpu:0)."
    $aceProc = Start-AceMusicProcess
    $readyState = Wait-AceMusicReady -Process $aceProc
    Write-Host '  AceMusic ready.'
}

# Step 2: radio server
if (Test-PortListening -Port $RadioPort) {
    Write-Host "[2/3] Radio: port $RadioPort already busy - assuming radio is already running, not starting another."
    $existingState = Invoke-JsonQuiet -Url $RadioStateUrl
    if ($null -eq $existingState) {
        Write-Warning "Port $RadioPort is busy but $RadioStateUrl did not answer - something else may own it."
    }
} else {
    Write-Host "[2/3] Radio: port $RadioPort is free - starting server.py ..."
    $python = Resolve-Python
    $pythonDesc = $python.FilePath
    if (@($python.ArgsPrefix).Count -gt 0) { $pythonDesc = "$pythonDesc $(@($python.ArgsPrefix) -join ' ')" }
    Write-Host "  Python: $pythonDesc"
    $radioProc = Start-RadioProcess -Python $python
    Wait-RadioReady -Process $radioProc
    Write-Host '  Radio ready.'
}

# Step 3: browser
if ($NoBrowser) {
    Write-Host "[3/3] Browser: skipped (-NoBrowser). Open manually: $RadioUrl"
} else {
    Write-Host "[3/3] Opening browser: $RadioUrl"
    Start-Process $RadioUrl
}

Write-Host ''
Write-Host "Done. Radio: $RadioUrl"
Write-Host "Logs: $LogDir"
Write-Host ('Stop radio:  powershell -ExecutionPolicy Bypass -File "{0}\stop-radio.ps1" -RadioPort {1}' -f $PSScriptRoot, $RadioPort)
