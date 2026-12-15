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

     With -Turbo a SECOND AceMusic is started on -AcePort2 (default 23766) if that port is free (reused as-is if busy, never killed), using the FIRST Arc A770 (with monitor):
       GGML_VK_VISIBLE_DEVICES=0                 (LM on the FIRST Arc A770 = Vulkan0)
       acemusic.exe serve --port <AcePort2> --backend pytorch --lm-backend cpp --bits 4 --models <models> --audio-device xpu:1 --out <ace-radio>\ace2-outputs
     The separate --out folder isolates logs/sessions of the second instance. Its
     stdout/stderr go to ops\logs\acemusic-<AcePort2>-<timestamp>.{out,err}.log and
     readiness is polled the same way (180 s). -NoAceMusic skips BOTH AceMusic instances.

  2) Radio server (default port 23800, env RADIO_PORT): if the port is free, runs server.py (stdlib only) from the ace-radio folder with a minimized window, stdout/stderr redirected to ops\logs\radio-<port>-<timestamp>.{out,err}.log. Python lookup order: py -3, then python, then the AceMusic venv python as fallback. Readiness is polled on GET /api/radio/state (60 s timeout).
     If the port is already busy, nothing is started (assumed already running).

  3) Opens http://127.0.0.1:<RadioPort>/ in the default browser unless -NoBrowser.

  Nothing belonging to other processes is killed by this script.

.PARAMETER RadioPort
  Port for the radio server (passed as env RADIO_PORT). Default 23800.

.PARAMETER AcePort
  Port for the (first) AceMusic service - the SECOND Arc A770 (no monitor): GGML_VK_VISIBLE_DEVICES=1 + --audio-device xpu:0. Default 23765.

.PARAMETER AcePort2
  Port for the SECOND AceMusic service (Turbo mode only) - the FIRST Arc A770 (with monitor): GGML_VK_VISIBLE_DEVICES=0 + --audio-device xpu:1 + --out <ace-radio>\ace2-outputs. Default 23766.

.PARAMETER Turbo
  Turbo mode: start/reuse a second AceMusic on -AcePort2 and pass ACE_POOL="http://127.0.0.1:<AcePort>,http://127.0.0.1:<AcePort2>" to the radio server. Without -Turbo (single mode) the radio server gets ACE_BASE="http://127.0.0.1:<AcePort>".

.PARAMETER NoBrowser
  Do not open the browser.

.PARAMETER NoAceMusic
  Do not start/check AceMusic; assume it is already running (or managed separately). Skips BOTH AceMusic instances (also in Turbo mode); the radio env (ACE_POOL/ACE_BASE per -Turbo) is still set.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -NoBrowser

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -RadioPort 23800 -AcePort 23765 -NoAceMusic

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -Turbo

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\start-radio.ps1 -Turbo -AcePort 23765 -AcePort2 23766 -NoBrowser
#>
param(
    [Parameter()][ValidateRange(1,65535)][int]$RadioPort = 23800,
    [Parameter()][ValidateRange(1,65535)][int]$AcePort = 23765,
    [Parameter()][ValidateRange(1,65535)][int]$AcePort2 = 23766,
    [switch]$Turbo,
    [switch]$NoBrowser,
    [switch]$NoAceMusic
)

$ErrorActionPreference = 'Stop'

# --- Paths (fixed machine layout for this box) -------------------------------
$AceRadioDir = Split-Path -Parent $PSScriptRoot
$ServerPy    = Join-Path $AceRadioDir 'server.py'
$Ace2Out     = Join-Path $AceRadioDir 'ace2-outputs'
$LogDir      = Join-Path $PSScriptRoot 'logs'
$AceExe      = 'C:\Users\uuk\AppData\Local\ACE Music\acemusic.exe'
$AcePython   = 'C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Scripts\python.exe'
$ModelsDir   = 'C:\Users\uuk\.local\share\acemusic\models'

$RadioUrl       = "http://127.0.0.1:$RadioPort/"
$RadioStateUrl  = "http://127.0.0.1:$RadioPort/api/radio/state"
$AceInfoUrl     = "http://127.0.0.1:$AcePort/api/info"
$Ace2InfoUrl    = "http://127.0.0.1:$AcePort2/api/info"
$ModeName       = if ($Turbo) { 'turbo' } else { 'single' }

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
    param(
        [System.Diagnostics.Process]$Process,
        [int]$Port = $AcePort,
        [string]$InfoUrl = $AceInfoUrl
    )
    $deadline = (Get-Date).AddSeconds(180)
    $attempt = 0
    while ((Get-Date) -lt $deadline) {
        if ($null -ne $Process -and $Process.HasExited) {
            throw "AceMusic launcher process exited early (code $($Process.ExitCode)). See logs in $LogDir (acemusic-$Port-*.log)."
        }
        $attempt++
        $info = Invoke-JsonQuiet -Url $InfoUrl
        if ($null -ne $info) {
            $readiness = Get-Readiness -Info $info
            if ($readiness -eq 'failed') {
                throw "AceMusic reported readiness=failed on $InfoUrl. See AceMusic logs in $LogDir (acemusic-$Port-*.log)."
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
    param(
        [int]$Port = $AcePort,
        [string]$GpuIndex = '1',
        [string]$AudioDevice = 'xpu:0',
        [string]$OutDir = $null
    )
    if (-not (Test-Path -LiteralPath $AceExe)) {
        throw "acemusic.exe not found: $AceExe"
    }
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $outLog = Join-Path $LogDir "acemusic-$Port-$stamp.out.log"
    $errLog = Join-Path $LogDir "acemusic-$Port-$stamp.err.log"

    $aceArgs = "serve --port $Port --backend pytorch --lm-backend cpp --bits 4 --models '$ModelsDir' --audio-device $AudioDevice"
    if ($OutDir) {
        New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
        $aceArgs += " --out '$OutDir'"
    }

    # Environment is set inside the child shell command line (per spec), so the
    # AceMusic process tree inherits GGML_VK_VISIBLE_DEVICES / ACEMUSIC_PYTHON
    # plus OMP/MKL CPU thread limits (must be set before AceMusic starts, so its
    # workers do not oversubscribe all 72 logical CPUs / spin on barriers).
    $childParts = @(
        "`$env:GGML_VK_VISIBLE_DEVICES = '$GpuIndex'",
        "`$env:ACEMUSIC_PYTHON = '$AcePython'",
        "`$env:OMP_WAIT_POLICY = 'PASSIVE'",
        "`$env:OMP_NUM_THREADS = '36'",
        "`$env:MKL_NUM_THREADS = '36'",
        "& '$AceExe' $aceArgs"
    )
    $childCommand = $childParts -join '; '

    Write-Host '  Launching AceMusic in a separate minimized PowerShell:'
    Write-Host "    GGML_VK_VISIBLE_DEVICES=$GpuIndex ACEMUSIC_PYTHON=$AcePython"
    Write-Host "    & '$AceExe' $aceArgs"
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList "-NoProfile -NoLogo -ExecutionPolicy Bypass -Command $childCommand" -WindowStyle Minimized -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
    Write-Host "  AceMusic launcher PID $($proc.Id) (port $Port); stdout: $outLog; stderr: $errLog"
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
    $oldAcePool   = $env:ACE_POOL
    $oldAceBase   = $env:ACE_BASE
    try {
        $env:RADIO_PORT = [string]$RadioPort
        if ($Turbo) {
            $env:ACE_POOL = "http://127.0.0.1:$AcePort,http://127.0.0.1:$AcePort2"
            Remove-Item -Path 'Env:\ACE_BASE' -ErrorAction SilentlyContinue
            Write-Host "  Env for radio: ACE_POOL=$env:ACE_POOL"
        } else {
            $env:ACE_BASE = "http://127.0.0.1:$AcePort"
            Remove-Item -Path 'Env:\ACE_POOL' -ErrorAction SilentlyContinue
            Write-Host "  Env for radio: ACE_BASE=$env:ACE_BASE"
        }
        $proc = Start-Process -FilePath $Python.FilePath -ArgumentList $argList -WorkingDirectory $AceRadioDir -WindowStyle Minimized -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
    } finally {
        if ($null -eq $oldRadioPort) {
            Remove-Item -Path 'Env:\RADIO_PORT' -ErrorAction SilentlyContinue
        } else {
            $env:RADIO_PORT = $oldRadioPort
        }
        if ($null -eq $oldAcePool) {
            Remove-Item -Path 'Env:\ACE_POOL' -ErrorAction SilentlyContinue
        } else {
            $env:ACE_POOL = $oldAcePool
        }
        if ($null -eq $oldAceBase) {
            Remove-Item -Path 'Env:\ACE_BASE' -ErrorAction SilentlyContinue
        } else {
            $env:ACE_BASE = $oldAceBase
        }
    }
    Write-Host "  Radio server PID $($proc.Id); stdout: $outLog; stderr: $errLog"
    return $proc
}

# --- Main ---------------------------------------------------------------------

Write-Host '=== Ace Radio launcher ==='
if ($Turbo) {
    Write-Host " Mode: turbo (AceMusic ports $AcePort + $AcePort2)"
} else {
    Write-Host " Mode: single (AceMusic port $AcePort)"
}
Write-Host " AceMusic: http://127.0.0.1:$AcePort/  (/api/info)"
if ($Turbo) {
    Write-Host " AceMusic2: http://127.0.0.1:$AcePort2/  (/api/info, --out $Ace2Out)"
}
Write-Host " Radio:    $RadioUrl"
Write-Host ''

# Step 1: AceMusic (first instance: SECOND A770, GGML=1 + xpu:0)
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
    $aceProc = Start-AceMusicProcess -Port $AcePort -GpuIndex '1' -AudioDevice 'xpu:0'
    $readyState = Wait-AceMusicReady -Process $aceProc -Port $AcePort -InfoUrl $AceInfoUrl
    Write-Host '  AceMusic ready.'
}

# Step 1b: second AceMusic (Turbo only; FIRST A770 with monitor: GGML=0 + xpu:1 + --out ace2-outputs)
if ($Turbo) {
    if ($NoAceMusic) {
        Write-Host '[1b] AceMusic2 (turbo): skipped (-NoAceMusic). Assuming the second instance is already running.'
    } elseif (Test-PortListening -Port $AcePort2) {
        Write-Host "[1b] AceMusic2 (turbo): port $AcePort2 already listening - reusing it (never killed by this script)."
        $existingInfo2 = Invoke-JsonQuiet -Url $Ace2InfoUrl
        $existingReadiness2 = Get-Readiness -Info $existingInfo2
        if ($existingReadiness2 -eq 'failed') {
            Write-Warning "AceMusic2 is up but readiness=failed on $Ace2InfoUrl. Turbo pool member may be unusable until it is fixed/restarted manually."
        } elseif ($null -ne $existingReadiness2) {
            Write-Host "  AceMusic2 readiness: $existingReadiness2"
        } elseif ($null -eq $existingInfo2) {
            Write-Warning "Port $AcePort2 is listening but $Ace2InfoUrl did not answer - proceeding anyway (not ours to manage)."
        }
    } else {
        Write-Host "[1b] AceMusic2 (turbo): port $AcePort2 is free - starting second AceMusic (FIRST A770: LM on Vulkan0, audio xpu:1, --out $Ace2Out)."
        $ace2Proc = Start-AceMusicProcess -Port $AcePort2 -GpuIndex '0' -AudioDevice 'xpu:1' -OutDir $Ace2Out
        $readyState2 = Wait-AceMusicReady -Process $ace2Proc -Port $AcePort2 -InfoUrl $Ace2InfoUrl
        Write-Host '  AceMusic2 ready.'
    }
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
if ($Turbo) {
    Write-Host ('Stop (turbo): powershell -ExecutionPolicy Bypass -File "{0}\stop-radio.ps1" -RadioPort {1} -AcePort {2} -AcePort2 {3} -StopAceMusic' -f $PSScriptRoot, $RadioPort, $AcePort, $AcePort2)
} else {
    Write-Host ('Stop radio:  powershell -ExecutionPolicy Bypass -File "{0}\stop-radio.ps1" -RadioPort {1}' -f $PSScriptRoot, $RadioPort)
}
