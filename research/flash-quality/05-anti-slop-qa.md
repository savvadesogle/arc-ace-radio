# 05 — Anti-Slop QA for ACE Music V1 Flash: recognizing, fixing, and A/B-testing quality

Scope: local radio stack — `ace-radio` producer/UI on top of the installed
AceMusic Flash service (`acemusic serve`, port 23765). Research only; no
generation was run for this note. Every sonic cause below is therefore a
**prior to test**, not a measurement on this install.

Evidence labels used throughout:

- **[D]** documented upstream (ACE-Step 1.5 repo/tutorial/papers, GitHub
  issues, platform loudness docs).
- **[L]** observed in local code on this machine (2026-12-15): `ace-radio/*`
  and the installed `acemusic` package in the AppData runtime.
- **[H]** hypothesis or proposed local protocol/threshold. Treat as unproven
  until it survives the A/B protocol in section 5.

Web search from this machine was degraded during research (one engine
blocked, the other returned off-topic results), so primary sources were
fetched directly. URLs are in the References section.

---

## 1. What can actually be controlled (local inventory)

Getting the knobs right matters more than opinions about them. Several
knobs people expect to find do not reach the model from the radio UI, and
two of them are launch-time settings, not per-track settings.

### 1.1 Per-request controls the radio actually sends [L]

`ace-radio/server.py` (`generate_one_track`) posts to `POST /api/sessions`:

`caption, lyrics, abc=false, music=true, streaming=false, duration, seed,
sampler, steps, redo, score_batch, cfg_scale, concurrency=1, batch=1`.

Radio defaults (`ace-radio/presets.py` `DEFAULT_SETTINGS`):
`seed=-1` (random), `sampler=ab3`, `steps=15`, `redo=16`, `score_batch=4`,
`cfg_scale=1.0`, `duration=120`.

UI exposure (`ace-radio/index.html`, `app.js`): seed, sampler
(AB3/Midpoint/Euler16), steps, redo (12/16/32 frames), score_batch (4/8
bars), duration (90/120/150/180 s). `cfg_scale` is accepted by the server
mode API but has no UI control.

Not sent by the radio at all (accepted upstream, see 1.2): `bpm`,
`keyscale`, `timesignature`, `language`, `sampling.*`, `plan_caption`,
`flash_precision`, `fixed_window`. Any A/B test of those must go through
the AceMusic API directly, or wait for radio wiring (out of scope here).

Tracking gap [L]: the radio track record stores title/genre/goal/lang/
bpm/duration/caption/lyrics/status/ace_id/error/source — but **not** the
resolved seed or the settings snapshot used. Log lines include only
genre/lang/title/caption. For reproducible QA, record
`seed + sampler + steps + cfg + duration + caption + lyrics hash + ace_id`
in the QA sheet manually until/unless the track record grows those fields.

Sampler-name caution [L][H]: upstream validation accepts exactly
`euler, euler50, euler16, ab3, midpoint` (lowercase). `presets.py` uses
lowercase `ab3`, but the UI select sends `AB3/Midpoint/Euler16`. Whether
the service layer normalizes case before validation was not verified
locally — verify before trusting a sampler A/B run (a validation failure
announces itself as a session-creation error, not a quality change).

### 1.2 Upstream request validation (`acemusic/options.py`) [L]

| Control | Allowed / default | Notes |
|---|---|---|
| `caption` + `lyrics` | combined ≤ 4096 chars, caption required | Empty lyrics allowed; model writes its own from caption/lang. |
| `sampler` | `euler, euler50, euler16, ab3, midpoint`; default steps ab3=15, euler50=50, others=16 | `solver.py`: midpoint = 2 model evals per step, ab3 = steps+1 evals, euler = steps evals. |
| `steps` | integer 1–100 | DiT solver steps. |
| `cfg_scale` | 1.0–20, default 1.0 ("evaluated: no guidance") | Whether >1 does anything on this Flash/DiT variant is **unknown** — see uncertainty note below. |
| `redo` | only 12, 16, 32 (frames) | See 1.3 — irrelevant in whole-song mode. |
| `score_batch` | only 4 or 8 (bars) | Validated upstream; no consumer was found in the LM code during inspection. Treat its audible effect as **unknown** [L][H]. |
| `sampling.plan` | temp 1.0, top_k 30, top_p 0.9, penalty 1.0, window 0 | LM planning stage (metas/caption expansion/code plan). |
| `sampling.abc` | temp 0.7, top_k 30, top_p 0.9, penalty 1.005, window 100 | LM score/ABC stage. |
| `sampling.music` | temp 1.0, top_k 100, top_p 0.95, penalty 1.2, window 50 | LM music-token stage. Ranges: temp 0.05–2.0, top_k 1–1000, top_p 0.01–1.0, penalty 1.0–2.0, window 0–100. Penalty definition [L]: multiplies (negative) or divides (positive) the logit of every token among the last `window` tokens, once per occurrence; window 0 disables it — i.e. a repetition-suppression knob over recent tokens. |
| `duration` / `max_duration` | seconds, capped by model max | Guidance, not exact [D]. |
| `bpm` | 0.08–300 as float | Upstream advice: set tempo/key/time-sig as metadata, **not inside the caption** [D]. The local radio recipe puts `<bpm> BPM` in the caption and sends no `bpm` field — a documented-vs-local conflict worth one A/B cell (section 5). |
| `language` | 2–3 letter code (`en`, `ko`, …) | Vocal language for the plan. |
| `plan_caption` | ≤2048 chars, real description required | Replaces the LM-written plan caption; DiT conditions on it [L]. |
| `flash_precision` | `BF16, 8-bit, 4-bit, FP8, MXFP8` accepted by options validation | But engine code states this service cannot change model precision per request [L]; the radio launcher starts the service with `--bits 4` [L: `ops/start-radio.ps1`]. Treat bits/precision as **launch-time**, not a per-track preset lever. |
| `streaming` | default true upstream; radio hard-codes false | Decisive for `redo` (1.3) and for early-reject auditioning (section 6). |
| `concurrency` | 1–4 | Radio uses 1. Affects LM batching, not per-song quality intent. |

Loop depth (`ACEMUSIC_LOOP_DEPTH=1|2|3`, default 2) is a **launch-time LM
architecture setting** read from the environment [L: `lm/loop_config.py`],
not a request field. It is listed in failure-mode causes only as a
whole-service experiment; changing it requires a service restart and
re-validation, so it should never be a first corrective move.

### 1.3 Pipeline facts that change how knobs behave [L]

- **Stages**: plan → abc/music tokens (LM, 5 Hz semantic codes) → DiT
  denoising → decoder → stereo master. The DiT is conditioned on the
  plan's caption/lyrics/language (`lm/conditions.py`); languages with no
  words outside `[section]` tags become instrumental (`zxx`), otherwise
  the plan's language code wins, else a language-ID classifier guesses
  from the lyrics. Caption/lyrics language mismatches can therefore steer
  the vocal language astray [L] — consistent with upstream reports of
  mixed-language vocal artifacts (issue #484) [D].
- **Whole-song vs streaming**: with `streaming=false` (what the radio
  sends) the pipeline renders **one DiT pass over the whole song**
  (`render_whole`, `redo=0`, full context) [L: `pipeline.py`]. The
  `redo` knob (12/16/32 frames of editable overlap at window seams,
  `locked = overlap − redo`, linear fade over the locked overlap
  [L: `timeline.py`]) only bites in streaming mode (768-frame ≈30.7 s
  windows, 512-frame ≈20.5 s hop, 256-frame context [L]) or on retakes.
  **Consequence: a redo A/B through the radio UI is expected to be a
  null result.** Test redo via direct API with `streaming=true`.
- **Output chain**: 48 kHz stereo; gain staging to **−16 LUFS integrated**
  (BS.1770-style K-weighted gating over 400 ms blocks), then an
  oversampled soft-clip knee (threshold ≈ −0.01 dB, knee ≈ −2 dB) and a
  hard sample bound at ±1.0; WAV export is 24-bit [L: `audio_output.py`].
  Two consequences: (a) exported tracks arrive loudness-matched, which
  helps blind A/B fairness; (b) exported sample peaks are ≤0 dBFS **by
  construction**, so "peak in the WAV" cannot detect pre-limiter
  overload — audible crunch and flattened crest are the detectors.
- **CFG uncertainty**: upstream 1.5 docs say CFG guidance applies to the
  Base/SFT models (default 7.0) and Turbo models are distilled without
  CFG [D]. This install runs the proprietary "flash" model string
  (step-DIT variants exist in data but the engine selects `flash` when
  not step-DIT [L]), so whether `cfg_scale > 1` changes anything here is
  an open empirical question — exactly what the CFG matrix cell is for.
  Do not ship a preset that *depends* on cfg>1 working.
- **Steps uncertainty**: upstream Turbo models are distilled for 8 steps;
  SFT uses 50 and the tutorial warns more steps can accumulate error and
  slightly reduce clarity on some variants [D]. The radio default is 15
  with AB3. Whether 8/12/15/24 differs audibly on Flash is unmeasured —
  again, a matrix cell, not an assumption.
- **Cost model** [L: `ace-radio/perf/ANALYSIS.md`]: nominal wall time for
  a 120 s track ≈166 s at 15 steps (LM ≈50 s + DiT 4 windows ≈86 s +
  decoder ≈20 s + plan ≈10 s; RTF ≈0.72). Steps scale DiT linearly
  (8 steps ≈126 s, 12 ≈149 s, 16 ≈172 s per 120 s track). That analysis
  claims solver choice does not change cost at equal steps, but
  `solver.py` counts midpoint at 2 evals/step [L] — resolve the
  discrepancy by measurement (per-window `nfe`/seconds are logged) before
  budgeting a midpoint preset. Treat midpoint cost as **up to ~2× DiT
  time** until measured.

### 1.4 Caption and lyrics: documented behaviour [D]

From the ACE-Step 1.5 tutorial (primary source):

- Caption is the single most important input. **Specific beats vague**;
  combine dimensions (genre + emotion + instruments + timbre texture +
  vocal character + tempo feel + structure hints). Texture words
  (warm/crisp/punchy/airy/polished/raw) measurably steer mix tendencies.
- **Conflicting words degrade output** ("classical strings" + "hardcore
  metal" fuses into mess). Fix conflicts by removing one side or by
  sequencing them in time ("starts with…, becomes…, ends with…").
- Lyrics are the **temporal script**: structure tags (`[Verse]`,
  `[Chorus]`, `[Bridge]`, `[Build]`, `[Drop]`, `[Instrumental]`,
  `[Fade Out]`, vocal/energy qualifiers) control form and delivery.
  Keep tags concise — stacking many qualifiers risks the model singing
  the tag text and confuses delivery. Caption and lyrics must tell the
  same story; contradictions (caption violin, lyrics guitar solo) hurt.
- **6–10 syllables per line** aligns best to beats; keep line lengths
  similar at the same position across sections (±1–2). Uppercase =
  stronger sung intensity; parentheses = background vocals/harmonies.
- Duration metadata is guidance: short (30–60 s) and medium (2–4 min)
  are stable; very long generation risks repetition/structure problems.
  BPM is an anchor, not a metronome click; extreme tempos have thin
  training data.
- Randomness vs tuning: "tuning factors and random factors sometimes
  have comparable influence" — fix the seed when measuring a parameter,
  vary it when exploring [D]. Upstream recommends batch generation +
  automatic scoring (their favourite: DiT Lyrics Alignment Score) for
  screening, then manual selection [D]. Note: that scorer is an
  upstream-Gradio feature; it is **not** exposed by the local radio or
  profile metrics [L].

Local recipe [L: `ace-radio/content/caption_tags.md`]: one English line,
genre first, numeric BPM, 2–4 instruments, goal energy, exactly one
vocal slot (or `instrumental, no vocals`), ~120–180 chars, **no negation
lists** (negative genre enumerations get read as genre tags), no prose.
Where local recipe and upstream tutorial disagree (BPM inside caption;
negation handling), the A/B matrix decides (section 5).

---

## 2. Failure-mode catalogue: symptom → likely cause → first fix

How to use: identify the **dominant** symptom in one listen, apply only
the first corrective change, regenerate with the same seed, re-listen.
One variable at a time — otherwise you cannot attribute the change
(upstream warns random factors rival tuning factors [D]).

Evidence column: D = documented, L = local code, H = hypothesis.

| # | Symptom (what you hear) | Likely causes, ranked | First corrective change | Evidence |
|---|---|---|---|---|
| 1 | Mushy / washed-out mix: everything smeared, no edges, vocals buried in a haze | Caption density too high or conflicting (many instruments + contradictory timbres); reverb-heavy texture words ("spacious", "lush", "ambient") on a vocal track; lyrics dense so vocal energy spreads thin; too few DiT steps for detail | Cut caption to the local recipe skeleton (genre, BPM, 2–3 instruments, energy, one vocal slot) and remove space/reverb adjectives; same seed | D (conflicts, texture words), H (steps) |
| 2 | Excessive reverb / bathroom vocal | Caption asks for space implicitly (ambient/hall/church/live tags) or combined with "expressive" delivery; music-stage sampling wandering into wet textures | Add explicit dry/close texture words to caption ("close-mic, dry, upfront vocal, studio-polished") and drop spatial adjectives; do not add negation lists | D (texture words steer mix), H (dry wording) |
| 3 | Phasey / chorused textures: swirling, seasick pads, double-image instruments | Dense stacked synth/pad tags with chorus-like descriptors; seam artifacts in streaming mode if editable overlap is large relative to content; mono-fooled width from the decoder | Remove chorus/flanger/ensemble-style adjectives and duplicate pad layers from caption (one pad, named once); if streaming was on, test redo=12 | H (caption), L (redo/fade mechanics) |
| 4 | Clipping / crunch distortion, especially loud dense sections | Many simultaneous loud instruments (upstream issue: clipping artifacts in heavy-metal/hard-rock dense mixes [D, issue #494]); caption encouraging "distorted/maximum/loud" everything; soft-clip knee being driven hard by hot decoder output (export still peaks ≤0 dBFS, so listen, don't meter-guess) | Thin the arrangement in the caption: drop 1–2 sources, keep rhythm section + one lead timbre; avoid "distorted" on non-guitar parts. Retest before touching steps | D (#494), L (soft-clip is downstream, fixes level not overload audibility) |
| 5 | Harsh sibilance / spitty highs | Bright/harsh texture words stacked; powerful/belting delivery tags on every line; dense lyrics forcing fast consonant work | Soften vocal descriptor ("warm and expressive" over "powerful") and reduce lyric syllable density per line toward 6–8; keep caption otherwise fixed | D (syllable alignment), H (descriptor) |
| 6 | Weak or muddy low end: bass absent, or boomy blur swallowing kick | Caption with no low-end anchor (no bass/kick named) → weak; or competing sub sources named (808 + synth bass + acoustic bass + kick emphasis) → muddy; long-reverb low content | Name exactly one bass source and the kick role ("deep bass, punchy kick"); delete rival sub sources from caption | H |
| 7 | Off-pitch / warbly vocals: melisma that melts, chorus out of tune | Difficult delivery tags (falsetto/belting extremes) beyond the model's comfort; very long sung lines with no breath room; high music temperature destabilizing token choices; cover-strength-style drift (n/a in text2music) | Simplify delivery to one plain qualifier ("clear and expressive"), shorten lines, lower only `sampling.music.temperature` by ~0.15 as the single change | D (temperature = randomness), H (magnitude) |
| 8 | Unintelligible lyrics: mumbling, wrong-language phonetics, words smeared | Caption/lyrics language conflict (DiT language resolution can pick plan code or classifier guess [L]); lines too long/fast (>10 syllables, no breaths); too many sections crammed into duration; upstream reports mixed-language artifacts and reduced intelligibility after updates [D, issue #484] | Align everything to one language: caption vocal slot, `language` field (direct API), and lyric text all say the same language; cut lyric density (fewer lines, 6–10 syllables); if still garbled twice, regenerate the *idea*, not just parameters | L (language resolution), D (#484, syllables) |
| 9 | Robotic timing: metronomic, quantized feel, no push/pull | Caption/production words implying click-perfect EDM grid on a genre that wants feel; uniform line lengths with no variation; low sampling temperature making every choice safest | For groove genres, swap grid-implying words for feel words ("laid-back drums, swinging, loose pocket") where genre-appropriate; keep tempos in the genre's normal band | H |
| 10 | Repetitive loops: same 4 bars forever, model stuck | Duration long relative to structural plan; low `sampling.music.penalty` (repetition suppression off/weak — window 50 default penalizes recent tokens [L]); lyric sections that repeat identical lines; very low temperatures | Raise only `sampling.music.penalty` (e.g. 1.2 → 1.4, window stays 50) via direct API; alternatively shorten duration. Do not raise temperature first — it trades loopiness for chaos | L (penalty semantics), H (step size) |
| 11 | No section contrast: verse = chorus = bridge energy | Lyrics without structure/energy tags, or tags stacked so densely they cancel ("don't stack too many tags" [D]); caption describing one static mood with no build hint; duration too short for the plan | Give lyrics a minimal arc: `[Verse]` → `[Pre-Chorus - building]` → `[Chorus - powerful]` → `[Bridge - stripped]`; one qualifier per tag max | D |
| 12 | Abrupt ending: cut off mid-phrase/bar, no tail | Duration ceiling hit before the plan's outro; no `[Outro]`/`[Fade Out]` in lyrics; very short durations (30–60 s are stable but tight for full songs [D]) | Add an explicit ending tag (`[Outro - fade out]` or final chorus repeat + outro) and/or +30 s duration — change one: try the tag first, it's free | D |
| 13 | Overlong intro: 20+ s before anything happens | Caption/lyric plan front-loads atmosphere ("building intro", ambient openers); `[Intro]` section with sung lines; slow genres at low BPM with sparse captions | Constrain the opening in lyrics (`[Intro - short]`/instrumental stab) or add an early hook descriptor to caption ("catchy opening hook"); test before cutting duration | H |
| 14 | Fake crowd / applause / venue noise nobody asked for | Live/concert/stage caption associations ("live recording", "hands-up", "anthemic" without restraint) leaking audience texture; LoRA/labelling-style hallucinations are documented upstream in adjacent tooling [D, issue #681 — LoRA context, weak evidence for text2music] | Remove live/audience-adjacent words from caption ("studio recording", not "live"); if the track is a keeper otherwise, regenerate — crowd texture rarely survives parameter tweaks | H (cause), D (hallucination reports, adjacent) |
| 15 | Watermark-like artifacts: faint repeating tones/voices under the music, "underwater" ghosting | Decoder/codec artifacts are a known class in token-based generation; upstream v1 paper frames structural artifacts as the LLM-path failure mode [D]. No local switch removes them; low bits/precision or loop-depth changes are launch-level experiments, not fixes | Treat as a generation-quality lottery outcome: new seed first. Only if it recurs across seeds on this install, schedule a whole-service precision/loop-depth check (restart + full re-validation) — never as a per-track fix | D (artifact class), L (launch-level controls), H (recurrence test) |
| 16 | Mono collapse: width vanishes, track sounds narrow/phone-speaker | Caption naming only centred sources (solo piano/vocal) with no stereo descriptors; "mono/vintage/lo-fi single mic" style words; playback chain (check headphones fold-down isn't the player EQ) | Add one stereo texture source to caption ("wide synth pads, stereo piano"); verify on headphones before regenerating twice | H |
| 17 | Over-compression / flat dynamics: loud all the way, no peaks or valleys | Dense always-on arrangement (every section full band); energy words at maximum throughout ("high energy" in caption *and* every lyric tag); the −16 LUFS output gain staging [L] faithfully preserves flatness — it doesn't create it | Rebuild the arc in lyrics (quiet verse → peak chorus) and drop blanket maximum-energy wording; keep steps/sampler untouched | D (tag restraint), L (gain staging preserves dynamics), H |

General rules that cut across rows:

- **Caption first, parameters second.** Upstream ranks caption as the
  dominant input and prompting as the highest-return lever [D]. Most
  "mix" symptoms are caption problems wearing parameter clothing.
- **One change, same seed, immediate re-listen.** If the symptom persists
  across two seeds with the fix applied, the fix (or the caption/idea
  itself) is wrong — change the idea, not a third knob.
- **Negation lists backfire** [L local recipe; consistent with D
  conflict guidance]: don't write "no reverb, no crowd, no distortion".
  Say what you want positively, once.
- **Precision/bits and loop depth are last-resort, whole-service
  experiments** [L]. They confound every other variable and require
  restarts; never tune them per-symptom.

---

## 3. Listening QA rubric (1–5, anchored)

Score immediately after one full listen, headphones or neutral speakers,
normal volume — not while scrubbing. Use the fast screen (below) for
candidate rejection, the full rubric for keepers and A/B decisions.
Instrumental tracks: mark Vocal/Intelligibility **n/a** and re-weight;
never score them 0.

| Dimension | 1 — reject | 3 — acceptable radio filler | 5 — keeper |
|---|---|---|---|
| Hook | Nothing memorable; can't hum anything after | Serviceable motif, forgettable | Immediate, singable hook; chorus lands |
| Melody | Meandering, wrong turns, no contour | Coherent but generic | Distinct melody with satisfying arc |
| Vocals & intelligibility | Garbled/wrong language/off-pitch; <50% words recoverable | Words mostly recoverable; minor warble/mumble | Clear diction, in tune, expressive; ≥90% words recoverable |
| Groove | No pulse, dragging or lurching | Steady but stiff | Pocket you can tap to; kick/bass lock |
| Mix clarity | Washed/muddy or harsh; elements mask each other | Verdict: "fine on laptop speakers" | Every element placed; transients clean; no crunch |
| Dynamics | Flat wall or random lurches | Some movement, sections blur | Verse/chorus contrast you can feel |
| Arrangement | One texture start-to-finish, or cluttered pile-up | Sections exist but same density | Layers enter/leave with intent; space where needed |
| Ending | Cut-off, loop-death, or fake-applause tack-on | Ends, unremarkably | Resolved outro/fade that feels finished |
| Replayability | Skip instantly | Plays through once | You'd queue it again tonight |

Scoring guidance [H thresholds — calibrate after ~20 scored tracks]:

- **Fast screen (reject/keep-for-full-listen, ~45 s of listening):**
  0–20 s intro/hook promise · one mid-track verse/section for diction ·
  final 15 s for the ending. Any hard fail (garbled vocals on a vocal
  preset, clipping crunch, abrupt cut, unasked crowd) = reject without a
  full listen.
- **Keeper bar:** mean ≥3.5 across scored dimensions, no dimension at 1,
  and Vocal ≥3 on vocal presets / Ending ≥3 on all presets.
- **A/B differences** are judged on the pre-declared primary dimension
  (section 5), not on the grand mean alone.

---

## 4. Objective checks: what exists locally vs what does not

Honesty rule: do not gate on metrics the stack does not compute. Status
is marked per check.

| Check | Status | Detail |
|---|---|---|
| Session status = complete; no `error` events | **Exists** [L] | Radio producer polls events, raises on `error`, requires `complete`, else track = `failed`. Profile metrics classify failures (oom vs error) [L: `profile/metrics.py`]. |
| Duration sanity | **Exists** [L] | Radio computes WAV duration via stdlib `wave` (frames/rate) when metadata lacks it; metadata duration (events) may supply it first. Both are stored as `duration_sec`. Actual duration may differ slightly from target [D] — gate on a tolerance band (section 7), not equality. |
| Loudness target | **Applied, not reported** [L] | Output gain-stages to −16 LUFS integrated with BS.1770-style gating [L: `audio_output.py`]. The applied gain is computed internally but not stored on the radio track, and the radio exposes no LUFS readout. External reference: Spotify normalizes playback to −14 LUFS (ITU BS.1770) and advises masters ≤−1 dB true-peak (≤−2 dBTP if louder than −14) [D]. A true-peak/LUFS meter is **not** part of this stack today; if QA wants a number, it needs a small offline WAV script (proposed, not built) — until then loudness QA = "matched by construction + ear". |
| Clipping peaks | **Not a usable gate on exports** [L] | Soft-clip + ±1.0 bound guarantee exported sample peaks ≤0 dBFS. Counting full-scale samples in the WAV detects almost nothing; pre-limiter overload is audible only. (A future offline script could report crest factor / % samples above −1 dB as a *softness* smell-test — proposed, unbuilt.) |
| Silence (head/tail/mid gaps) | **Not computed** [L] | No silence analysis exists in radio or profile code. Proposed offline check (unbuilt): leading silence >2 s or a >1.5 s mid-track gap = flag. Do not claim this gate until the script exists. |
| Stereo integrity | **Format exists, width unmeasured** [L] | Output is 48 kHz stereo 24-bit WAV [L]. Mono-collapse detection today = ears only (rubric Mix clarity). A side-energy script is proposed, unbuilt. |
| BPM / metadata presence | **Partial** [L] | BPM/duration/title/caption are harvested from `metadata` events when present; BPM is often `None`. Title falls back to a generated phrase, so "title present" always passes — a weak gate. Caption present is guaranteed upstream (required field) [L]. |
| Generation timing / failures | **Exists** [L] | `profile/metrics.py` session samples: per-stage tokens/sec, DiT/decoder windows, first-PCM time, warnings list, oom-vs-error classification. Useful for cost budgeting and for spotting degraded runs; contains **no audio-quality metrics** (no FAD/CLAP-style scores) [L]. |
| Automatic lyrics-alignment scoring | **Upstream only** [D][L] | Documented for ACE-Step 1.5 Gradio (DiT Lyrics Alignment Score) [D]; not wired into this radio/profile stack [L]. Unavailable for local seed screening today. |

---

## 5. A/B protocol (evidence-based parameter choices)

Design principles, adapted from upstream tuning advice [D] and standard
blind-listening practice [H]:

1. **Fix everything, vary one thing.** Same caption, lyrics, duration,
   sampler family baseline, and explicit seed(s). Vary exactly the
   parameter under test. Record the full settings tuple per file
   (section 1.1 tracking gap) — an A/B without provenance is just vibes.
2. **Replicate across seeds.** A single-seed win is indistinguishable
   from luck (random factors rival tuning factors [D]). Screening:
   3 seeds × 1 render per cell. Confirmation of a winner: 5 **fresh**
   seeds never used for selection (holdout), to avoid seed-overfitting.
3. **Blind naming.** Export renders under randomized IDs (e.g. `QT-###`),
   shuffled playback order, key file kept aside. Listener scores before
   the reveal. Local −16 LUFS matching [L] removes the cheapest bias
   (louder ≠ better); keep playback volume fixed during a session.
4. **Pre-declare the primary dimension.** Each cell names the rubric
   dimension it must move (e.g. steps → Mix clarity; penalty →
   Arrangement/repetition). Secondary movements are reported, not
   cherry-picked after the fact.
5. **Decision thresholds [H — proposed starting values, recalibrate]:**
   adopt a change only if, on holdout seeds, (a) median paired
   improvement on the primary dimension ≥ +1 rubric point, (b) no
   safety dimension (Vocals, Mix clarity, Ending) drops by ≥1 median
   point, and (c) blind pairwise win rate ≥60% across listeners/renders.
   Below that: keep the cheaper/simpler baseline. If results are mixed
   across seeds, the honest conclusion is "seed lottery dominates" —
   spend compute on seed selection (section 6) instead of parameter lore.
6. **Session hygiene [H]:** max ~45 min of scoring per session, breaks
   between blocks, same playback chain, score fast-screen rejects
   immediately and only full-listen finalists. Log listener ID per sheet;
   one listener's taste is a measurement of that listener (upstream:
   taste sits outside the model's average by design [D]).

### 5.1 Small test matrix (screening)

Baseline **B0** = current radio defaults with a fixed test prompt:
`ab3 / steps15 / cfg1.0 / redo16 / score_batch4 / duration120`, local-
recipe caption, compact structured lyrics. Screening renders at
**duration 90 s** to cut cost (nominal ≈127 s/render vs ≈166 s at 120 s
[L]); winners re-confirm at the preset's real duration.

| Cell | Varies (one thing) | Levels | Primary dimension | Notes |
|---|---|---|---|---|
| S1 Sampler | `sampler` (+ its default steps) | ab3@15 (B0) · midpoint@16 · euler16@16 | Mix clarity | Watch eval-count cost: midpoint may cost ~2× DiT [L]. Verify name casing first (1.1). |
| S2 Steps | `steps` at ab3 | 8 · 15 (B0) · 24 | Mix clarity, Vocals | Upstream Turbo is distilled at 8 [D]; >8 benefit on Flash unknown [H]. |
| S3 CFG | `cfg_scale` | 1.0 (B0) · 2.0 · 4.0 | Caption adherence ≈ Arrangement fit (score "does it sound like the caption") | May be a null knob on Flash [D][L uncertainty]. A null result is a valid, valuable outcome — then stop shipping cfg>1 presets. |
| S4 Redo | `redo` **via direct API, `streaming=true`** | 12 · 16 · 32 | Ending/section seams (listen at ~20.5 s multiples) | Through the radio (`streaming=false`, whole-song, redo=0) expect no difference [L] — don't waste renders proving it twice; one sanity pair suffices. |
| S5 Music temp | `sampling.music.temperature` (direct API) | 0.85 · 1.0 (B0 default) · 1.15 | Vocals (pitch stability) / Repetition | Plan/ABC sampling untouched. Lower = more conservative choices [D]. |
| S6 Music penalty | `sampling.music.penalty`, window fixed 50 | 1.05 · 1.2 (B0) · 1.45 | Arrangement (loop-breaking) vs Vocals safety | Penalty semantics [L] (1.2). Direct API only. |
| S7 Music top_k | `sampling.music.top_k` | 50 · 100 (B0) | (exploratory) Hook | Only run if S5 shows temperature sensitivity; top_k is the blunter instrument. |
| S8 Caption density | Caption length/composition | short (genre+vocal) · local recipe ~120–180 chars (B0) · dense ~300+ chars (6+ instruments, stacked adjectives) | Mix clarity | Directly tests the local recipe vs upstream "more dimensions" advice [D][L]. Keep lyric text identical. |
| S9 Lyric density | Lyrics given to same caption | empty (model writes) · compact structured 6–10 syllables/line (B0) · dense (long lines, many sections squeezed in) | Vocals & intelligibility | Empty-lyrics is the radio fallback path [L]; structured is the NeuralDeep path [L]. |
| S10 Tempo route (optional) | BPM placement | `"<n> BPM"` in caption (B0) · same words without BPM + `bpm=` metadata field (direct API) | Groove (tempo accuracy) + Mix | Tests local recipe against upstream guidance [D][L]. |

Screening cost estimate [L cost model]: ~10 cells × 2 alternate levels ×
3 seeds ≈ 60 renders… plus B0 shared renders (3 seeds). At 90 s
(≈127 s each) that is ≈2.1 hours of GPU time; at 120 s ≈2.8 hours. Trim
by dropping S7/S10 first, or screening on 2 seeds and accepting weaker
evidence. Do not trim by dropping to 1 seed — that voids the protocol.

---

## 6. Seed selection / rejection for radio

Reality check [L]: generation is serial (concurrency=1) and slow
relative to playback (RTF <1). A 120 s track costs ≈166 s nominal.
Seed-shopping is therefore a **budget decision**, not a free lottery.

Recommended policy [H, with documented upstream support for
batch+score+select workflow [D], adapted to local serial cost]:

1. **Default: 1 candidate per slot.** Fast-screen it (section 3). If it
   passes the keeper bar, queue it — done.
2. **Retry only on fast-screen failure**, max 1 extra candidate with a
   **new seed** (same caption/lyrics/settings). Two failures in a row
   → regenerate the *idea* (new caption/lyrics) rather than burning a
   third seed on a broken prompt. Cap: never more than 2 candidates per
   slot in normal radio operation.
3. **Keep-best-of-3 is a special-occasion mode** (e.g. building a Sleep
   block overnight). Illustrative math [H, assumes independent
   candidates with pass probability p=0.6]: keep-1 passes 60% of slots;
   best-of-3 passes ≥1 ≈ 94% — but costs 3× compute (≈8.3 min per 120 s
   slot) and silently shifts the catalogue toward one listener's taste.
   Decide explicitly; don't drift into it.
4. **Winner's-curse guard:** a seed that won a fast screen owes a full
   listen before queueing. Fast screens over-reward loud/intro-strong
   renders; endings and mid-track diction are where lottery winners
   regress.
5. **Early abort [H — verify before relying]:** in streaming mode the
   pipeline publishes windowed audio as tokens arrive [L], so a direct-API
   streaming render could in principle be auditioned at ~20–30 s and
   cancelled (sessions support cancellation [L]) before paying for later
   windows. LM plan cost is already sunk. The radio's whole-song mode
   cannot do this [L]. Measure actual savings before budgeting around it.
6. **Log every candidate**, kept or rejected: seed, settings, ace_id,
   fast-screen verdict, failure symptom (section 2 numbering). After
   ~30 slots the log answers "is our pass rate 40% or 70%?" — which sets
   whether seed-shopping or caption-fixing deserves the next hour.

What seed-shopping cannot fix: systematically garbled language (prompt
problem [D][L]), dense-arrangement clipping (caption problem [D]),
missing endings (structure problem [D]). Those repeat across seeds;
recognizing repetition **is** the rejection strategy.

---

## 7. Acceptance gates before the ready queue

Two tiers. Hard gates are machine-checkable today [L]; soft gates are
human [H thresholds]. A track must pass all hard gates and the soft
gates for its preset.

### Hard gates (reject/quarantine on any fail)

- Session `status == complete` and zero `error` events [L — already
  enforced by the producer; a track in `ready` passed by construction].
- WAV file exists, non-empty, opens as 48 kHz stereo WAV [L format;
  open-check is the only part needing a trivial script if not already
  implied by download]. Non-finite PCM is already rejected upstream [L].
- Duration sanity: actual WAV duration within ±15% of target (and ≥30 s
  absolute floor) [H band; "may vary slightly" is documented [D], exact
  spread unmeasured locally — tighten once QA logs accumulate].
- Metadata completeness: title non-empty (fallback guarantees it [L] —
  weak but harmless), caption non-empty (upstream-required [L]),
  `lang ∈ {ru, en, instrumental}`, genre/goal present. Lyrics may be
  empty on vocal tracks (fallback path lets the model write them [L]) —
  do **not** hard-gate on lyrics.
- Provenance [H, process gate]: QA log row exists with seed + settings +
  ace_id. (The radio track record alone cannot satisfy this today [L]
  — see 1.1. Until it can, the log sheet is the provenance.)

### Soft gates (human, per preset)

- Fast-screen pass (no hard-fail symptom from section 2).
- Rubric keeper bar (section 3): mean ≥3.5, no dimension =1,
  Vocals ≥3 (vocal presets), Ending ≥3 (all presets).
- Preset-specific: no unasked crowd/applause/ghost-voice artifacts;
  intro promise inside the preset's tolerance (Sleep tolerates long
  intros; Workout does not).

Explicitly **not** gates today: numeric LUFS/true-peak values (applied
but unreported [L]), silence metrics (unbuilt [L]), automatic quality
scores (upstream-only [D][L]), caption-adherence scores. Adding any of
these starts with building the offline WAV script — a separate task,
not a preset tweak.

---

## 8. Proposed quality preset profiles (starting points, not truths)

All values below are **[H] starting points** anchored to the documented
and local facts cited. "Radio today" marks whether the radio UI/server
can send the value now; sampling deviations require the direct AceMusic
API until the radio wires them through. CFG and steps carry the
uncertainties from 1.3 — the matrix (section 5) may invalidate them.

Common defaults kept unless stated: `score_batch=4`, `concurrency=1`,
caption = local recipe (1.4), one vocal slot max, no negation lists.

| Preset | sampler / steps | cfg | redo (streaming only) | duration | Sampling (music stage) | Caption / lyric emphasis | Radio today? |
|---|---|---|---|---|---|---|---|
| Safe Vocal | ab3 / 15 | 1.0 | 16 | 120 s | temp 0.85, top_k 100, penalty 1.2 | Dry/close vocal words; compact lyrics 6–10 syllables, clear `[Verse]/[Chorus]` arc | Mostly (temp needs direct API) |
| Instrumental Focus | ab3 / 12 | 1.0 | 16 | 150 s | temp 0.9, top_k 100, penalty 1.15 | `instrumental, no vocals`, 2–3 named sources, sparse `[Instrumental]` structure | Mostly |
| High-Energy Workout | ab3 / 15 | 1.0 | 16 | 90 s | temp 1.0, top_k 100, penalty 1.3 | Upper-band BPM, punchy kit + one bass, short hook lines, `[Chorus - powerful]` once | Yes (penalty via API) |
| Night Drive | ab3 / 15 | 1.0 | 16 | 120 s | temp 1.0, top_k 100, penalty 1.2 | Driving mid-tempo, one arp/bass signature, forward-motion words, no crowd/live words | Yes |
| Sleep | ab3 / 12 | 1.0 | 12 | 180 s | temp 0.85, top_k 80, penalty 1.1 | Low-band BPM, 2 soft sources, empty or whisper-sparse lyrics, `[Outro - fade out]` planned | Mostly (duration 180 in UI ✓) |

### Safe Vocal — intelligibility first

- **Rationale:** every documented intelligibility lever pulled at once:
  single-language consistency across caption/`language`/lyrics [L][D],
  6–10-syllable lines [D], dry/close texture words steering the mix
  forward [D], restrained delivery tag [D]. Slightly conservative music
  temperature (0.85 vs default 1.0) as a *hypothesis* for steadier
  tokens [H].
- **Uncertainty:** if cell S5 shows temperature has no intelligibility
  effect on Flash, drop the deviation and keep defaults (simpler =
  fewer surprises). If S9 shows empty-lyrics renders as intelligible as
  structured ones for this repertoire, let the model write (cheaper
  pipeline) — but re-check per language; Russian diction is the
  higher-risk case given documented language-artifact reports [D].

### Instrumental Focus — texture without distraction

- **Rationale:** no vocal language risk at all (`zxx` path [L]); fewer
  steps (12) trades a little detail for ~10% wall time [L cost model];
  150 s amortizes plan overhead [L]. Sparse source list guards against
  dense-mix clipping [D].
- **Uncertainty:** steps=12 is a cost detail-loss gamble until S2
  reports. The real risk is arrangement boredom over 150 s — mitigate
  with structure tags (`[Main Theme]`, `[Breakdown]`) rather than more
  instruments [H].

### High-Energy Workout — impact without overload

- **Rationale:** short duration keeps energy density high and renders
  cheap (≈127 s at 90 s [L]); one hook line shape repeated is a feature
  here, not loop-slop — but penalty 1.3 (vs 1.2 default) insures against
  the model freezing on it [L semantics, H magnitude]. Dense-instrument
  clipping is the documented failure to avoid [D, #494]: cap the caption
  at kit + one bass + one lead timbre.
- **Uncertainty:** midpoint@16 is the tempting "groomed" alternative but
  may double DiT cost [L discrepancy] and its benefit is unproven —
  S1 decides. Keep ab3 until then.

### Night Drive — forward motion, mid dynamics

- **Rationale:** baseline-safe settings; all the work is in caption
  verbs (driving, pulsing, forward) and one signature source. No
  live/crowd vocabulary, no maximum-energy stacking (flatness guard,
  symptom 17).
- **Uncertainty:** synthwave-flavoured captions are the local default
  repertoire; phasey-pad risk (symptom 3) applies — prefer named
  arpeggio/bass sources over generic "wide pads" [H].

### Sleep — long, soft, uneventful on purpose

- **Rationale:** 180 s amortizes cost best and suits low skip rates
  [L perf analysis]; steps=12 saves wall time on a long render; soft/
  sparse caption + fade-out tag pre-empts abrupt endings (symptom 12).
  `redo=12` (smallest editable seam overlap [L]) is a minor preference
  for seamlessness that only matters if streaming is ever enabled [H].
- **Uncertainty:** the −16 LUFS output staging [L] will bring quiet
  renders up to the catalogue level — Sleep tracks will **not** be
  quieter masters than Workout tracks, only sparser ones. If absolute
  softness matters, that is a post-gain feature request, not a preset
  parameter. Also: first-track wait for 180 s ≈4 min nominal [L] —
  cold-start the block with a shorter track.

Launch-level experiments (precision/bits, loop depth) are deliberately
absent from every preset: they are service-wide, restart-gated [L], and
no documented evidence ties them to the symptoms above. Revisit only
if symptom 15 (watermark-like artifacts) recurs across seeds (2, row 15).

---

## 9. Verification backlog (what would change these recommendations)

1. S1–S3 results (sampler/steps/CFG on Flash) — may retire or promote
   cfg/steps deviations across all presets.
2. Sampler-name casing check (1.1) and midpoint eval-cost measurement
   (`nfe` per window [L]) — resolves the cost-model discrepancy.
3. `score_batch` consumer hunt in the full LM/audio code — currently
   validated-but-unexplained [L]; if truly inert, remove it from QA
   attention (not from code, out of scope).
4. Duration spread measurement (target vs actual over ~20 renders) —
   replaces the ±15% [H] gate band with a measured one.
5. Offline WAV script (duration/silence/crest/side-energy) — promotes
   section 4's proposed checks from prose to gates.
6. Streaming-mode early-abort timing test [H] — decides whether
   seed-shopping gets cheaper.
7. Per-language intelligibility spot-checks (ru vs en Safe Vocal) —
   weighted by upstream language-artifact reports [D].

---

## References

Documented externals:

- ACE-Step 1.5 repo — architecture, model zoo (Turbo 8 steps/no CFG,
  SFT 50 steps/CFG), features incl. automatic quality scoring:
  https://github.com/ACE-Music/ACE-Step-1.5
- ACE-Step 1.5 Ultimate Guide / Tutorial — caption primacy, conflicts,
  lyrics-as-temporal-script, syllable guidance, fixed-seed tuning,
  batch+score workflow, inference defaults:
  https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/Tutorial.md
- ACE-Step technical report (v1) — LLM-path structural artifacts vs
  diffusion long-range coherence trade-off:
  https://arxiv.org/abs/2506.00045
- ACE-Step 1.5 technical report — LM-as-planner hybrid, intrinsic RL
  alignment, evaluation framing:
  https://arxiv.org/abs/2602.00744
- MusicGen (Adi et al.) — combined automatic + human evaluation
  precedent for music generation quality claims:
  https://arxiv.org/abs/2306.05284
- GitHub issue #494 — audio clipping artifacts in many-instrument
  (metal/hard-rock) songs; reporter states prior fix was reverted:
  https://github.com/ACE-Music/ACE-Step-1.5/issues/494
- GitHub issue #484 — vocal pronunciation/intelligibility regression,
  mixed-language artifacts after update (Dutch case):
  https://github.com/ACE-Music/ACE-Step-1.5/issues/484
- GitHub issue #681 — labelling hallucinates lyrics/language (LoRA
  training context; adjacent evidence only):
  https://github.com/ACE-Music/ACE-Step-1.5/issues/681
- Spotify loudness normalization — −14 LUFS playback (ITU BS.1770),
  ≤−1 dBTP advice (≤−2 dBTP for louder masters):
  https://support.spotify.com/us/artists/article/loudness-normalization/
- ITU-R BS.1770 — loudness and true-peak measurement algorithms:
  https://www.itu.int/rec/R-REC-BS.1770/en

Local code inspected (no edits made):

- `ace-radio/presets.py`, `ace-radio/server.py`, `ace-radio/neuraldeep.py`,
  `ace-radio/content/caption_tags.md`, `ace-radio/index.html`,
  `ace-radio/app.js`, `ace-radio/ops/start-radio.ps1`,
  `ace-radio/perf/ANALYSIS.md`, `ace-radio/qa/QA_CHECKLIST.md`,
  `ace-radio/docs/ARCHITECTURE.md`
- Installed `acemusic` package (AppData runtime): `options.py`,
  `solver.py`, `engine.py`, `pipeline.py`, `timeline.py`,
  `audio_output.py`, `session.py`, `lm/conditions.py`,
  `lm/loop_config.py`, `lm/flash_loop.py`, `profile/metrics.py`,
  `backend/audio.py`, `data/step15_dit.json`
