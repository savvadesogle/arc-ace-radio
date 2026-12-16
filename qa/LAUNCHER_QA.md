# NOTE (SUPERSEDED): этот отчёт описывает старый лаунчер, который запускал acemusic.exe serve. Текущий лаунчер (headless, без acemusic.exe, GPU-воркеры поднимает server.py) — см. README.md, docs/ARCHITECTURE.md и qa/QA_CHECKLIST.md.

# LAUNCHER QA — start-radio.ps1 / stop-radio.ps1

- Date (UTC): 2026-12-15 23:04
- Checked (read-only): `ops/start-radio.ps1`, `ops/stop-radio.ps1`
- Method: static read + PowerShell parser (`[System.Management.Automation.Language.Parser]::ParseFile`). **Neither script was executed** (no start/stop run).
- Overall verdict: **PASS** (no FAIL; two caveats marked ⚠).

| # | Check | Verdict | Evidence (file:line) |
|---|---|---|---|
| 1a | 23765 pair: `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0` (2nd A770, no monitor, UUID …0500) — not swapped | **PASS** ⚠ | Default port `start-radio.ps1:64`; actual call `-GpuIndex '1' -AudioDevice 'xpu:0'` at `start-radio.ps1:322`; the function turns them into env (`start-radio.ps1:225`) and `--audio-device $AudioDevice` (`start-radio.ps1:216`). Docs/comment agree: `start-radio.ps1:9`, `start-radio.ps1:33` (SECOND A770, no monitor). ⚠ Caveat: the UUID suffix **…0500 does not appear literally** anywhere in either script (search for `0500`/`8500`/`UUID` = no hits) — the Vulkan1→UUID mapping is documentation only, not asserted/enforced in code. |
| 1b | 23766 pair: `GGML_VK_VISIBLE_DEVICES=0` + `--audio-device xpu:1` (1st A770, with monitor, UUID …8500) — not swapped | **PASS** ⚠ | Default port `start-radio.ps1:65`; Turbo-only call `-GpuIndex '0' -AudioDevice 'xpu:1' -OutDir $Ace2Out` at `start-radio.ps1:344`, gated by `if ($Turbo)` at `start-radio.ps1:328`. Docs agree: `start-radio.ps1:15-17`, `start-radio.ps1:36` (FIRST A770, with monitor). ⚠ Same caveat: **…8500 not literal** in code; mapping rests on Vulkan enumeration order. |
| 2 | `-Turbo` → radio gets `ACE_POOL` with **both** ports; without `-Turbo` → `ACE_BASE` with the **single** port | **PASS** | Turbo branch sets `ACE_POOL="http://127.0.0.1:$AcePort,http://127.0.0.1:$AcePort2"` and removes `ACE_BASE`: `start-radio.ps1:261-262`. Single branch sets `ACE_BASE="http://127.0.0.1:$AcePort"` and removes `ACE_POOL`: `start-radio.ps1:265-266`. Prior env is restored in `finally`: `start-radio.ps1:256-284`. |
| 3 | `-NoAceMusic` skips **both** AceMusic instances | **PASS** | Switch declared `start-radio.ps1:68`. Instance 1 skipped at `start-radio.ps1:307-308`; instance 2 (inside the Turbo block) skipped at `start-radio.ps1:329-330`. Radio env per `-Turbo` is still set (independent `Start-RadioProcess`, `start-radio.ps1:259-268`), as documented at `start-radio.ps1:44-45`. Neither instance is started or health-checked when the switch is present. |
| 4a | `stop-radio.ps1` by default does **not** kill AceMusic | **PASS** | `-StopAceMusic` is an opt-in switch (`stop-radio.ps1:38`); the whole AceMusic stop block is gated by `if ($StopAceMusic)` (`stop-radio.ps1:145`), and the else branch only prints "Untouched…" (`stop-radio.ps1:175`). Docs state default untouched: `stop-radio.ps1:3`, `stop-radio.ps1:8`. |
| 4b | With `-StopAceMusic`, exe path is verified before killing | **PASS** ⚠ | `Test-IsAceMusicProcess` requires `ExecutablePath -match 'ACE Music\\acemusic\.exe$'` (`stop-radio.ps1:84-89`); checked at `stop-radio.ps1:152`, refusal + `exit 1` otherwise (`stop-radio.ps1:168-170`); only then `taskkill /PID … /T /F` (`stop-radio.ps1:157-158`), for both ports (`stop-radio.ps1:146`). ⚠ Caveat: `-Force` (`stop-radio.ps1:39`) **bypasses** this check — `if ($isAce -or $Force)` at `stop-radio.ps1:153` with a warning (`stop-radio.ps1:154-155`). Intentional and documented (`stop-radio.ps1:22-23`), but a plain `-StopAceMusic -Force` run kills without the exe-path verification. |
| 5 | PowerShell syntax (parser, scripts not executed) | **PASS** | `[Parser]::ParseFile` → **0 errors** for `start-radio.ps1`; **0 errors** for `stop-radio.ps1`. |

## Summary

- Card pairing is correct and not swapped: **23765 = GGML 1 + xpu:0**, **23766 = GGML 0 + xpu:1** — in both the parameter help and the actual `Start-AceMusicProcess` calls.
- Turbo/single env selection (`ACE_POOL` both vs `ACE_BASE` single) is correct and mutually exclusive (the other var is removed).
- `-NoAceMusic` correctly skips both instances, including in Turbo mode.
- `stop-radio.ps1` leaves AceMusic alone by default; `-StopAceMusic` verifies `…\ACE Music\acemusic.exe` (unless `-Force` is also passed).
- Residual risks (not failures): (1) UUID→Vulkan-index mapping (…0500 / …8500) lives only in comments — if Vulkan enumeration order ever changes, the scripts cannot detect it; (2) `-Force` in stop-radio deliberately bypasses identity checks.

