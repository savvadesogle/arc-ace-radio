<#
.SYNOPSIS
  Checks that the local Intel Arc (A770) patches are present in the installed AceMusic package.

.DESCRIPTION
  Looks for the marker lines of every local patch (see docs\ARC_PATCHES.md) inside
  <venv>\Lib\site-packages\acemusic of the AceMusic runtime and prints PASS or FAIL for each
  one. Exit code is 0 when every required local patch is found and 1 otherwise, so the script
  can be wired into a startup check or a post-update routine.

  The package folder is resolved in this order:
    1. -PackageRoot, when given;
    2. the venv that owns -AcePython (default: $env:ACE_PYTHON);
    3. the active runtime in %LOCALAPPDATA%\acemusic\runtime (hash read from the "ready" file,
       falling back to the hash this script was written against).

  Two sections are reported:
    Local Arc patches (required)  - our own edits to the package. A FAIL here means an
                                    AceMusic update or a rebuilt runtime wiped them: re-apply
                                    them as described in docs\ARC_PATCHES.md. A FAIL makes the
                                    script exit 1.
    Upstream XPU support (info)   - XPU/iGPU code that ships with the package itself
                                    (index_on_cpu, is_integrated_gpu, float16 decoder, ...).
                                    Missing markers are reported but do not change the exit
                                    code; they only hint that the wording moved in a new
                                    AceMusic version and docs\ARC_PATCHES.md needs a refresh.

.PARAMETER AcePython
  Path to the AceMusic venv python.exe (venv\Scripts\python.exe). Defaults to $env:ACE_PYTHON.

.PARAMETER PackageRoot
  Explicit path to the acemusic package folder (the one that contains backend\, host\, ...).
  Overrides -AcePython and the runtime lookup.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\ops\check-arc-patches.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\ops\check-arc-patches.ps1 -AcePython 'C:\Users\uuk\AppData\Local\acemusic\runtime\<hash>\venv\Scripts\python.exe'

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\ops\check-arc-patches.ps1 -PackageRoot 'C:\Users\uuk\AppData\Local\acemusic\runtime\<hash>\venv\Lib\site-packages\acemusic'
#>
param(
    [Parameter()][string]$AcePython = $env:ACE_PYTHON,
    [Parameter()][string]$PackageRoot
)

$ErrorActionPreference = 'Stop'

# Runtime the patches were inventoried against (see docs\ARC_PATCHES.md). Only a fallback:
# the "ready" file of the runtime folder names the currently installed one.
$DefaultRuntimeHash = 'a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2'

# Marker lines of the local patches. Every pattern is matched against the whole file text,
# so "\s+" may span the line break between a condition and the line it guards.
$LocalChecks = @(
    @{ File = 'backend\__init__.py';            Pattern = 'FIND_XPU\s*=';                                                                   What = 'XPU probe constant FIND_XPU' }
    @{ File = 'backend\__init__.py';            Pattern = 'def xpu_available\(python\):';                                                 What = 'xpu_available(python) helper' }
    @{ File = 'backend\__init__.py';            Pattern = 'Local fix for Intel Arc on Windows';                                            What = 'comment: vLLM XPU needs Linux-only wheel, prefer transformers' }
    @{ File = 'backend\__init__.py';            Pattern = 'if xpu_available\(python\):\s+return "transformers"';                           What = 'language_model_default prefers transformers on XPU' }
    @{ File = 'backend\__init__.py';            Pattern = 'elif xpu_available\(args\.ar_python\):\s+lm_worker\.extend\(\["--device", "xpu"\]\)'; What = 'LM worker gets --device xpu' }
    @{ File = 'backend\pytorch\worker.py';      Pattern = 'hasattr\(torch, "xpu"\) and torch\.xpu\.is_available\(\):\s+return torch\.device\("xpu"\)'; What = 'select_device picks xpu between cuda and mps' }
    @{ File = 'backend\pytorch\lm_transformers.py'; Pattern = 'hasattr\(torch, "xpu"\) and torch\.xpu\.is_available\(\):\s+self\.device = torch\.device\("xpu"\)'; What = 'LM device autoselect includes xpu' }
)

# XPU/iGPU code that ships with AceMusic itself: informational, not fatal.
$UpstreamChecks = @(
    @{ File = 'backend\pytorch\worker.py';      Pattern = 'def index_on_cpu\(\):';                                   What = 'index_on_cpu() driver workaround' }
    @{ File = 'backend\pytorch\worker.py';      Pattern = 'library\.impl\("index\.Tensor", index, "XPU"\)';           What = 'aten::index overridden for XPU' }
    @{ File = 'backend\pytorch\worker.py';      Pattern = 'ACEMUSIC_XPU_INDEX_ON_CPU';                                What = 'ACEMUSIC_XPU_INDEX_ON_CPU switch' }
    @{ File = 'backend\pytorch\dit.py';         Pattern = 'is_integrated_gpu';                                        What = 'is_integrated_gpu detection' }
    @{ File = 'backend\pytorch\dit.py';         Pattern = 'def shared_memory\(device\):';                              What = 'shared_memory() for integrated GPU' }
    @{ File = 'backend\pytorch\audio_decoder.py'; Pattern = 'ACEMUSIC_DECODER_HALF';                                  What = 'float16 decoder switch ACEMUSIC_DECODER_HALF' }
    @{ File = 'host\accelerator.py';            Pattern = 'return torch\.xpu if kind == "xpu" else torch\.cuda';     What = 'gpu_api("xpu") returns torch.xpu' }
)

function Resolve-AceMusicPackage {
    param([string]$Python, [string]$Root)

    if ($Root) {
        if (-not (Test-Path -LiteralPath $Root)) { throw "Package folder not found: $Root" }
        return (Resolve-Path -LiteralPath $Root).Path
    }

    if ($Python) {
        $py = $Python.Trim()
        if (-not (Test-Path -LiteralPath $py)) { throw "ACE_PYTHON points at a missing file: $py" }
        # <venv>\Scripts\python.exe -> <venv>
        $venv = Split-Path -Parent (Split-Path -Parent $py)
        $candidate = Join-Path $venv 'Lib\site-packages\acemusic'
        if (-not (Test-Path -LiteralPath $candidate)) {
            throw "acemusic package not found next to $py (expected $candidate)"
        }
        return (Resolve-Path -LiteralPath $candidate).Path
    }

    $runtimeBase = Join-Path $env:LOCALAPPDATA 'acemusic\runtime'
    if (-not (Test-Path -LiteralPath $runtimeBase)) { throw "AceMusic runtime folder not found: $runtimeBase" }

    $hash = $DefaultRuntimeHash
    $ready = Join-Path $runtimeBase 'ready'
    if (Test-Path -LiteralPath $ready) {
        $fromReady = Get-Content -LiteralPath $ready -TotalCount 1 -ErrorAction SilentlyContinue
        if ($fromReady -and $fromReady.Trim()) { $hash = $fromReady.Trim() }
    }

    $candidate = Join-Path $runtimeBase (Join-Path $hash 'venv\Lib\site-packages\acemusic')
    if (-not (Test-Path -LiteralPath $candidate)) {
        throw "acemusic package not found under $runtimeBase (runtime $hash). Pass -AcePython or -PackageRoot."
    }
    return (Resolve-Path -LiteralPath $candidate).Path
}

function Get-LineNumber {
    param([string]$Text, [int]$Index)
    if ($Index -lt 0) { return 0 }
    return ([regex]::Matches($Text.Substring(0, $Index), "`n")).Count + 1
}

# Reads each file once and reports where a pattern is found.
function Invoke-Check {
    param(
        [hashtable]$Check,
        [string]$Package,
        [hashtable]$Texts
    )

    $path = Join-Path $Package $Check.File
    if (-not $Texts.ContainsKey($path)) {
        $Texts[$path] = if (Test-Path -LiteralPath $path) { Get-Content -LiteralPath $path -Raw -Encoding UTF8 } else { $null }
    }
    $text = $Texts[$path]
    if ($null -eq $text) {
        return [pscustomobject]@{ Found = $false; Line = 0; Check = $Check }
    }
    $match = [regex]::Match($text, $Check.Pattern, [System.Text.RegularExpressions.RegexOptions]::Singleline)
    return [pscustomobject]@{ Found = $match.Success; Line = (Get-LineNumber -Text $text -Index $(if ($match.Success) { $match.Index } else { -1 })); Check = $Check }
}

$package = Resolve-AceMusicPackage -Python $AcePython -Root $PackageRoot
Write-Host "AceMusic package: $package"

$texts = @{}
$failed = 0

Write-Host ''
Write-Host 'Local Arc patches (required):'
foreach ($check in $LocalChecks) {
    $result = Invoke-Check -Check $check -Package $package -Texts $texts
    if ($result.Found) {
        Write-Host ("  PASS  {0}:{1,-4} {2}" -f $check.File, $result.Line, $check.What)
    } else {
        $failed++
        Write-Host ("  FAIL  {0,-30} {1}" -f $check.File, $check.What)
    }
}

$missingUpstream = 0
Write-Host ''
Write-Host 'Upstream XPU support (informational, does not change the exit code):'
foreach ($check in $UpstreamChecks) {
    $result = Invoke-Check -Check $check -Package $package -Texts $texts
    if ($result.Found) {
        Write-Host ("  PASS  {0}:{1,-4} {2}" -f $check.File, $result.Line, $check.What)
    } else {
        $missingUpstream++
        Write-Host ("  MISS  {0,-30} {1}" -f $check.File, $check.What)
    }
}

Write-Host ''
if ($failed -eq 0) {
    Write-Host ("OK: all {0} local Arc patches are in place ({1} informational markers missing)." -f $LocalChecks.Count, $missingUpstream)
    exit 0
}

Write-Host ("FAILED: {0} of {1} local Arc patches are missing. Re-apply them as described in docs\ARC_PATCHES.md." -f $failed, $LocalChecks.Count)
exit 1
