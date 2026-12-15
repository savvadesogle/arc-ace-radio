# ACE Music V1 Flash — official generation parameters for quality-first radio use

Research only. No app code, presets, servers, or processes were changed. This note answers:
what may be set, what the shipped defaults are, what each knob actually does inside this
build, and which quality-first settings are documented fact versus inference.

**Evidence labels used throughout**

- **[code]** — read in the installed runtime under
  `C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Lib\site-packages\acemusic\`
  (`options.py`, `solver.py`, `engine.py`, `lm\stages.py`, `lm\contract.py`, `timeline.py`,
  `pipeline.py`, `session.py`, `generate.py`, `backend\README.md`, `backend\audio.py`,
  `backend\pytorch\dit.py`, `backend\pytorch\dit_sampling.py`, `backend\mlx\dit.py`,
  `backend\cpp\worker.py`, `profile\runner.py`).
- **[official]** — ACE-Music-V1-Flash GitHub docs/README/RESULTS/API/PROMPTING (URLs cited).
- **[maintainer]** — maintainer statements in docs/benchmarks/code comments.
- **[community]** — user issue reports; treat as anecdote until reproduced.
- **[inference]** — my recommendation derived from the above; **not** a documented fact.

Cross-check: the upstream raw files `acemusic/options.py` and `acemusic/solver.py` on
`main` match the installed copies value-for-value
(<https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/acemusic/options.py>,
<https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/acemusic/solver.py>). **[official/code]**

---

## 1. Keep Flash separate from ACE-Step 1.5 / 1.0 (and YuE2)

Flash is its own three-model chain — looped LM (plan → optional ABC score → music tokens at
25 tokens/s) → DiT flow model → convolutional audio decoder. **[official]**
<https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md>

Documented boundaries that make parameter transfer unsafe:

- Duration: Flash accepts **0.08–600 s**; ACE-Step 1.5 accepts 10–600 s; ACE-Step 1.0
  accepts 10–240 s; YuE2 accepts 1–360 whole seconds. **[official]**
  <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md>
- Plan editing (`plan_caption`, `plan_caption_prompt`) requires Flash; the executor refuses
  it for the whole-song models. Direct reference-audio input requires ACE-Step 1.5; for
  Flash you follow a score instead. **[code]** `engine.py` `Executor._normalize`.
- Flash defaults to streaming windows; YuE2 and ACE-Step 1.0 always render the whole song. **[official]** API.md.
- Cross-model benchmark rows (e.g. ACE-Step 1.5 XL SongBench 5.899 vs Flash 6.782 on ASB)
  compare *systems*, not shared knobs. **[official]**
  <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/RESULTS.md>

**Rule:** never import ACE-Step 1.5/1.0 steps/guidance/duration habits into Flash. Everything
below is Flash unless explicitly marked as a contrast.

## 2. Exact options: allowed values, defaults, internal effects

Source: `options.py:validate_options` + `validate_sampling`, `solver.py`, `lm/contract.py`. **[code]**

| Option | Allowed | Default when omitted | Internal effect (verified) |
|---|---|---|---|
| `caption` | required; caption+lyrics ≤ 4096 chars | — | LM prompt `# Caption`; DiT condition via plan caption |
| `lyrics` | ≤ 4096 combined | `""` → `[Instrumental]` if empty/tags-only | Sung text; also DiT lyric condition |
| `duration`, `max_duration` | finite, ≥ 0.08 s; clamped to ≤ 600 | `None` = model chooses (see §6) | Music-token budget = `floor(seconds × 25)`; `duration = min(duration, max_duration)` |
| `bpm` | 0.08–300 | `None` | Written into plan as given value |
| `keyscale`, `timesignature` | single line, no model markers | `None` | Written into plan in field order |
| `language` | `[a-z]{2,3}` e.g. `en`, `ru`, `ko` | `None` | Forced plan field `language:` |
| `seed` | int ≥ 0; missing/empty/negative → random 32-bit drawn once and stored | random | LM stage seeds + DiT noise seed (§9) |
| `redo` | **12, 16, 32** frames only | **16** | Seam frames re-denoised/blended (§5) |
| `sampler` | `euler`, `euler50`, `euler16`, `ab3`, `midpoint` | **`midpoint`** (`DEFAULT_SAMPLER`) | DiT ODE solver (§3) |
| `steps` | integer 1–100 | per sampler (§3) | Solver intervals (session semantics) |
| `cfg_scale` | 1.0–20.0 | **1.0** (“evaluated: no guidance”) | DiT guidance; backend-dependent (§4) |
| `streaming` | bool-ish; `false/"false"/"off"/"0"/0` disables | **true** | Windows while tokens arrive vs whole-song render (§7) |
| `fixed_window` | only `true` is stored | unset (CLI forces true) | First window 768 frames instead of 256 (§7) |
| `concurrency` | 1–4 | **1** | Songs decoded together; changes results (§9) |
| `score_batch` | **4 or 8** bars | **4** | Validated/stored; see §5 caveat |
| `sampling.*` | §8 ranges | §8 defaults | Per-stage LM sampling |
| `flash_precision` | `BF16`, `8-bit`, `4-bit`, `FP8`, `MXFP8` (label only here) | set by executor from loaded worker | Revision/grouping key; actual width chosen at launch (§10) |
| `loop_depth` | 1, 2, 3 (env/launch, stored by executor) | **2** | Recurrent-block passes per LM token (§10) |

Other hard facts: plan fields are forced in the trained order
`bpm, caption, duration, keyscale, language, timesignature` **[code]** `lm/stages.py:PLAN_FIELDS`;
a supplied `score` (cover) forces `abc=true` and derives key/metre/tempo into the plan if not
already given. **[code]**

## 3. DiT sampler and steps — the comparison that matters

### 3.1 Naming trap: session `steps` ≠ model evaluations

` solver.py:evaluations()` is authoritative **[code]**:

- `midpoint`: NFE = **2 × steps** (two forwards per interval)
- `ab3`: NFE = **steps + 1** (only the first interval is doubled for midpoint startup)
- `euler` / `euler16` / `euler50`: NFE = **steps** (one forward per interval)

Defaults when `steps` is omitted (`solver.py:default_steps`): `ab3 → 15`, `euler50 → 50`,
everything else (`midpoint`, `euler`, `euler16`) → **16**. **[code]**

Consequences:

- Default `midpoint` + omitted steps = 16 intervals = **32 DiT forwards per window**.
- `ab3` + omitted steps = 15 intervals = **16 forwards** — this is the profile/benchmark
  recipe pinned in `profile/runner.py:RECIPE`. **[code]**
- `euler16` is just Euler with default 16 steps; `euler50` is Euler defaulting to 50.
  The name does **not** force the count: `euler50` with explicit `steps: 20` runs 20 Euler
  steps. **[code]** `options.py` (`raw_steps = values.get("steps") or default_steps(...)`)
- PyTorch maps `euler16`/`euler50` to native `euler`; native solvers are only
  `euler`, `ab3`, `midpoint` on a shifted time grid
  (`u=linspace(1,0)`; `t = shift·u/(1+(shift−1)·u)`, shift from checkpoint DiT config). **[code]**
  `backend/pytorch/dit_sampling.py`, `backend/pytorch/dit.py`
- MLX implements the same semantics directly; any sampler other than `midpoint`/`ab3`
  falls through to a plain Euler loop. **[code]** `backend/mlx/dit.py`
- Official docs describe the DiT as needing “16 evaluations per window” **[official]**
  HOW_IT_WORKS.md — consistent with the `ab3`/15-step evaluated recipe, **not** with
  interpreting “steps” as forwards for midpoint.

### 3.2 Quality ordering (inference, clearly marked)

No official listening A/B by sampler was found in the inspected docs. **[official — absence]**
What is documented: the API calls `ab3`/`euler16` the evaluated-recipe samplers, and the
benchmark profile pins `ab3`, steps 15, cfg 1.0. **[official/code]**

[inference, from solver order + NFE arithmetic]

- **ab3, steps 15 (16 NFE)** — third-order Adams–Bashforth with midpoint startup. Best
  accuracy-per-forward of the three families here; this is the recipe maintainers benchmark
  with. **Recommended quality default.**
- **midpoint, steps 16 (32 NFE)** — second-order, but pays double forwards. Shipped code
  default. Plausibly closer to the converged ODE than ab3/15 at 2× cost; no listening
  evidence either way. Acceptable, slower.
- **euler16 (16 NFE)** — first-order Euler. Same forward count as ab3/15 but lower order;
  treat as the speed baseline, not the quality pick.
- **euler / euler50 (50 NFE at default)** — brute-force first-order. More steps reduce error,
  but 50 Euler forwards buy less than switching order; use only if you specifically want the
  Euler trajectory. Raising `steps` for midpoint/ab3 far past defaults has diminishing
  returns once the ODE is resolved **[inference]**; `steps` above ~32–50 is compute spent
  chasing truncation error that the 25 fps music tokens and decoder cannot express.

**Practical radio rule:** set `sampler` and `steps` explicitly as a pair; never compare
recipes by steps alone — compare by NFE and order. Changing sampler at fixed NFE is a
different song, not a “faster/slower same song” toggle. **[inference from code]**

## 4. `cfg_scale` (guidance): 1.0 is the evaluated recipe

- Default **1.0**, comment in code: “evaluated: no guidance”. Allowed 1–20. **[code]**
- **PyTorch path refuses anything else:** `generate()` raises
  “The evaluated Flash DiT recipe uses guidance scale one” when `scale != 1.0`. **[code]**
  `backend/pytorch/dit.py` — on this backend `cfg_scale > 1` is not a quality dial, it is an error.
- MLX path implements guidance when the checkpoint’s sampler config allows it: conditional
  vs null-text forwards inside a cfg interval, in either plain `cfg` mode
  (`uncond + scale·(cond − uncond)`) or APG mode with momentum/eta/norm-threshold from the
  DiT `config.json` sampler block. At `scale == 1` it returns the conditional prediction
  directly. **[code]** `backend/mlx/dit.py` (interval/mode/shift values live in the checkpoint, not in `options.py`)
- C++ audio worker reports `guidance: "none"` and does not forward scale to the native
  program. **[code]** `backend/cpp/worker.py`
- Published quality tables state every model ran “with no classifier-free guidance”. **[official]** RESULTS.md

**When guidance helps/hurts [inference]:** because the evaluated recipe is unguided and the
PyTorch backend hard-refuses `> 1`, guidance is at best an unevaluated MLX-only experiment.
In flow models generally, pushing guidance trades diversity/naturalness for prompt sticking;
here there is no official evidence it improves Flash audio, and null-caption/lyric embeddings
exist in the checkpoint mainly to serve that optional path. **[code/inference]**
**Radio rule: keep `cfg_scale = 1.0` everywhere.** If the deployed backend is PyTorch or C++,
anything else is either an error or silently ignored — do not build presets on it.

## 5. `redo` and `score_batch`

### `redo` ∈ {12, 16, 32} frames (0.48 s / 0.64 s / 1.28 s at 25 fps), default 16 **[code]**

Streaming renders overlapping windows: 256-frame (10.24 s) acoustic context re-rendered,
512 new frames (20.48 s) per hop, 768-frame (30.72 s) window. **[code]** `timeline.py`
(`CONTEXT=256, HOP=512, WINDOW_FRAMES=768`), **[official]** HOW_IT_WORKS.md.

Mechanism **[code]** `timeline.py:Window`, `backend/pytorch/dit.py`, `backend/mlx/dit.py`:

- `locked = overlap − redo`: the first `locked` latent frames of the overlap are pinned to
  the previous window (interpolated toward the shared noise during denoising).
- The trailing `redo` frames are re-denoised and linearly blended (`lerp`, weight 0→1) into
  the new window, then cross-faded again in PCM by `Timeline.accept`.

Tradeoff **[inference]**: larger `redo` reworks more of the seam — smoother joins, but the
last 0.64–1.28 s you already heard is partially rewritten, so transients/lyrics in that tail
can drift or double-strike if the blend fights the locked context. Smaller `redo` maximally
preserves heard audio at higher seam-discontinuity risk. Whole-song rendering always uses
`redo = 0` (no seams to blend). **[code]** `pipeline.py:render_whole`

**Radio rule:** keep the evaluated **16**; try 32 only as a targeted fix for audible seam
clicks, and A/B by listening. There is no official redo listening comparison. **[official — absence]**

### `score_batch` ∈ {4, 8} bars, default 4 — quality-neutral in this runtime ⚠️

Validated with error text “ABC render batch must be 4 or 8 bars” and stored in options. **[code]**
Upstream API describes it as “bars per score update”. **[official]** API.md.
In the inspected installed runtime, the only consumers are validation/defaulting and the
profile recipe constant; no sampling, DiT, or pipeline code reads it. **[code — searched]**

**Radio rule:** set **4** and forget it. **[inference]** Treat any audible effect claimed for
`score_batch` with suspicion unless a specific frontend build is shown to chunk ABC
generation by it. It is not a model-quality knob in this code path.

## 6. Duration, `max_duration`, and structure

Exact mechanics **[code]** `lm/contract.py`, `options.py`, `lm/stages.py`:

- `MAX_DURATION_SECONDS = 600`; music tokens at **25/s**, vocab 32,768; budget =
  `floor(duration × 25)`, minimum 2 tokens. Validation floor is 0.08 s (= 2 tokens).
- Explicit `duration`: the plan is forced to carry it; conditioning duration is the plan’s
  own value (no 30 s floor). `max_duration` caps both explicit duration and the plan.
- Automatic (no `duration`): plan-chosen duration is clamped for conditioning to
  **[30 s, 600 s]** (`MIN_AUTOMATIC_DURATION_SECONDS`), while the decode ceiling is 600 s.
  The budget is a ceiling, not a promise: the LM emits EOS when the song ends, and docs warn
  it “can end a little before the requested duration”. **[official]** PROMPTING.md
- Structure drives automatic length: amount of lyrics + number of sections **[official]** PROMPTING.md.
  Too few lyrics for the requested duration → long instrumental passages or rushed singing;
  lyrics that don’t fit → rushed or unsung. **[official]** PROMPTING.md

Quality implications **[inference]**:

- **Short hooks:** set explicit `duration` (e.g. 30–60 s) *and* write only hook-sized
  material (repeated chorus lines written out). Sections without lines are instrumental
  interludes — use deliberately, not by under-writing lyrics.
- **Full songs:** either omit `duration` and write a full structure (two verses, pre-chorus,
  choruses, bridge — repeated choruses written out each time, since the model “does not
  repeat a chorus you wrote once” **[official]**), or set `duration` ≈ 150–300 s with matching
  lyric volume. Set `max_duration` when you want a hard ceiling on an automatic plan.
- Always write section tags with short arrangement notes
  (`[Chorus - Full Band, Stacked Harmonies]`) — documented as the most direct shaping tool. **[official]**
- Instrumental = empty lyrics or tags-only lines → normalized to `[Instrumental]`. **[code/official]**
  You can still structure it with tag lists (Intro/Groove/Hook/Breakdown/Outro). **[official]**

## 7. Streaming vs whole-song vs fixed window

All three are rendering strategies over the *same* music tokens; they change seams, first-audio
latency, memory, and padding — not the LM sampling. **[code]**

| Mode | How it renders | Quality-relevant facts |
|---|---|---|
| Streaming, default (`streaming=true`, no fixed window) **[code]** | First window 256 frames (10.24 s), then +512/hop with 256-frame overlap, `redo` blend | Earliest audio; seams every 20.48 s managed by lock+redo (§5). CLI `--whole-song` opts out. **[code]** `timeline.py`, `pipeline.py` |
| Streaming, fixed window (`fixed_window=true`; CLI `generate.py` forces it) **[code]** | Every window target is exactly 768 frames; first audio after 30.72 s of tokens | Same 512-frame hop after the first window; consistent window shapes (warmup/compile friendly). **[code]** `timeline.py:next_window`, `engine.py:check_warmup` |
| Whole-song (`streaming=false`) **[code]** | One DiT pass over all frames (`full_context`), `redo=0`, one decode; odd lengths get +1 silence/padding row with final token repeated | No internal seams **[inference: seam-free by construction]**; no audio until LM finishes; full-sequence attention memory. Official speed table: whole-song on M5 Max total RTF 0.192 vs streaming 0.252, but first audio only at completion. **[official]** RESULTS.md. No official quality A/B found. **[official — absence]** |

Separate concept: **`--staged`** (LM exits before audio workers start) is a memory mode, not a
quality mode; audio begins after the last token and every song pays both worker starts. **[code/official]**
backend README. Maintainer advice on the repeated-token failure (#17) suggests low-VRAM pause
or `--staged` to avoid concurrent-GPU NaN collapse — a stability fix, not a fidelity knob. **[maintainer/community]**
<https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/17>

**Radio rule [inference]:** stream with `fixed_window` for live radio (predictable windows,
seams handled by redo 16); use whole-song only for offline renders where first-audio latency
does not matter and memory allows. Do not expect a fidelity jump from whole-song without A/B proof.

## 8. LM sampling per stage (`plan` / `abc` / `music`)

Shared ranges for every stage **[code]** `options.py:SAMPLING_RANGES`:
temperature 0.05–2.0 · top_k 1–1000 (int) · top_p 0.01–1.0 · penalty 1.0–2.0 · window 0–100 (int).

Default (evaluated) values **[code/official]** — identical in `/api/info` `sampling_defaults` **[official]** API.md:

| Stage | temperature | top_k | top_p | penalty | window | Role |
|---|---|---|---|---|---|---|
| `plan` | 1.0 | 30 | 0.9 | 1.0 | 0 | bpm/caption/duration/key/language/metre YAML |
| `abc` | 0.7 | 30 | 0.9 | 1.005 | 100 | ABC melody+chords |
| `music` | 1.0 | 100 | 0.95 | 1.2 | 50 | 25 music tokens/s |

Penalty semantics **[code]** `options.py` comment: the logit of every token among the last
`window` stage tokens is divided by `penalty` once per occurrence; `window=0` disables it.
Stage limits: plan ≤1024 tokens, abc ≤8192, music = duration budget. **[code]** `lm/stages.py`
Malformed plans retry up to 5 attempts with derived seeds (§9); an unclosed score keeps
complete bars or falls back to music-without-abc. **[code]**

Safety net tied to sampling **[code]** `lm/stages.py:RepeatGuard` (issue #17 **[maintainer]**):
a music-stage run of one token id ≥16 trips the guard only when `penalty>1 and window>0`;
without a penalty the limit is 250 (≈10 s of one code). On trip, the run is rewound and the
music stage restarts (max 3 recoveries, §9). **Disabling the music penalty therefore also
disarms fast stall recovery** — quality-relevant even if the song later completes.

Official guidance is deliberately thin: defaults “are the evaluated settings; change them
only to experiment”; lower music temperature → safer/more repetitive, higher → more variety
and more mistakes. **[official]** PROMPTING.md. Everything finer below is **[inference]**.

### Conservative quality profiles [inference]

Keep `plan` at default unless you are deliberately re-rolling song structure; the plan locks
tempo/key/duration/language/caption that everything else follows.

- **Vocals ( intelligibility/stability first):** plan default · abc default (0.7 keeps the
  score coherent; touch only if melody wanders) · music **temp 0.85–0.95, top_k 50–100,
  top_p 0.92–0.95, penalty 1.15–1.25, window 50**. Slightly narrower than default trims
  low-probability token excursions (mispronunciations, timbre jumps) while penalty+window
  stay armed. Do not set `window=0`.
- **Instrumental:** plan default · abc default · music **keep default 1.0 / 100 / 0.95 / 1.2 / 50**;
  temp up to ~1.1 only if output feels canned. Instrumentals tolerate (and benefit from)
  variety more than sung lines.
- **Short hooks:** explicit duration + music **temp 0.8–0.9, top_k 40–80, top_p 0.9–0.95,
  penalty 1.2, window 50**. Fewer, more committing draws = hook repeats instead of paraphrases.
- **Full songs:** defaults, or music temp 0.9–0.95 if takes come out “generic/sloppy”;
  raise temp only to escape repetitiveness. Change **one** stage at a time and keep the seed
  fixed while you A/B (§9), otherwise you are comparing different songs, not settings.

Hard warnings: temperature →0.05 approaches greedy decoding (deterministic, loop-prone;
penalty becomes load-bearing). `top_p=1.0` removes the nucleus cutoff entirely. `top_k=1000`
is effectively “no k cutoff” at music vocab scale. All are legal; none are evaluated. **[code/inference]**

## 9. Seeds and reproducibility

Mechanics **[code]** `options.py:resolve_seed`, `lm/stages.py`, `pipeline.py`, `lm/contract.py`:

- Missing/empty/negative seed → one cryptographic random 32-bit draw, stored in the song’s
  options. Explicit ≥0 seed is kept verbatim. Batch requests use `seed, seed+1, …`. **[official]** API.md
- Stage seed derivation: plan uses `seed + attempt×1_000_003` on retries; abc uses `seed`;
  music uses `seed + 1 + repeat_recoveries`. Same base seed + different stage = different draws by design.
- **Every DiT window reuses the song seed** (“as the reference implementation does” **[code]**),
  and the decoder request also carries it. PyTorch noise is Threefry counter-based noise
  explicitly matched to MLX `mx.random.normal(key(seed))`, so MLX/PyTorch replay the same
  noise field for the same seed/frames. **[code]** `backend/pytorch/dit_noise.py`, `backend/mlx/dit.py`
- Retakes: new seed for the rewritten tail (audio retake) or regenerated score-dependent audio
  (score retake); prefix audio/tokens are copied, not resampled. **[code]** `session.py:fork/fork_score`

Reproducibility limits (documented, important) **[official/maintainer]**:

- “A seed reproduces a song only with the same weights, backend, precision and concurrency.” **[official]** PROMPTING.md
- “The same seed gives a different song on MLX, vLLM and C++.” **[official]** REPRODUCE.md (compare set means, not single songs)
- Concurrency >1 breaks same-seed identity: per-request seeds fix the draws, but batched
  logits differ from single-request logits in the last BF16 bits and near-ties flip. At
  concurrency 1 the same seed gives the same song every run. **[maintainer]** backend README
- vLLM split-vocab mode changes the song from the same seed; low-VRAM LM pause was measured
  bit-identical (tokens unchanged). **[maintainer]** backend README
- Draft-model (DSpark) speculation is exact by construction in the runtimes that implement
  it — verification keeps only tokens the target would have sampled — but cross-backend
  floating-point differences can still flip near-ties. **[maintainer/code]** backend README, `lm/stages.py`

**Radio seed strategy [inference]:** for repeatable quality iteration use `concurrency=1`,
pin backend+precision+loop_depth, log the resolved seed with sampler/steps/cfg/sampling.
Try several seeds before rewriting a nearly-right prompt **[official]** PROMPTING.md;
prefer retake-from-good-point over whole-song reseeds; treat any backend/precision switch as
a new seed effectively.

## 10. Loop depth and precision/bits

### Loop depth (LM recurrent passes): 1 / 2 / 3, default 2 **[code/official]**

Env `ACEMUSIC_LOOP_DEPTH`, launch `--loop-depth`/saved setting, precedence documented in
API.md. **[official]** Core layers 8–15 run once per pass with per-pass caches and orthogonal
injection; logical layers = 24 / 32 / 40. **[official]** HOW_IT_WORKS.md, backend README.

Official WildSongBench loop comparison (same prompts, score planning, best-of-2 by PER) **[official]** RESULTS.md:

| Passes | SongBench mus. | SongBench mean | SongEval mean | PQ | Q3O | PER ↓ |
|---|---|---|---|---|---|---|
| 1 | 5.629 | 6.463 | 4.256 | **8.216** | **4.787** | 0.0925 |
| 2 (default) | 5.658 | 6.484 | 4.286 | 8.207 | 4.741 | 0.0838 |
| 3 | **5.677** | **6.509** | **4.288** | 8.216 | 4.756 | **0.0831** |

Maintainers note resample SD ≈0.03 for SongBench mean — L1→L3 (+0.045) is small, “differences
of that size are level”. **[official]** REPRODUCE.md. **[inference]** Quality-first radio: **loop_depth 3**
if hardware allows (tiny benchmark edge, ~25% more logical layers than depth 2); depth 2 is
the proven evaluated default; depth 1 only for speed. Switching depth changes results —
executor stores it in the song revision and retakes preserve it. **[code]**

### Precision — four different knobs that are easy to confuse

1. **LM weights (`--bits` 4/8/16; labels BF16/8-bit/4-bit/FP8/MXFP8).** **[code]**
   Defaults are backend-specific: MLX/nanovllm default 4-bit packing; C++ loads the smallest
   installed GGUF (Q4_K_M → Q8_0 → F16) unless `--bits` names one; vLLM `--bits` selects a
   pre-quantized checkpoint directory (no silent quantization at load); Transformers runtime
   is BF16-only. **[code]** `backend/__init__.py`, `backend/README.md`
   Measured (nanovllm, maintainers): prefill-logit cosine vs BF16 = **0.9998 at 8-bit**
   (top-10 unchanged), **0.992 at 4-bit** (top-10 6–8/10, same argmax on 3 prompts);
   “the loss is in the logits, not in the song”. W8A8 activation quantization is worse
   (0.981–0.998, 1/6 argmax flips) — avoid for quality. **[maintainer]** backend README
   **C++ Q4_K_M vs BF16/F16:** no listening A/B found in inspected docs. **[official — absence]**
   [inference] Q8_0/F16 is the fidelity-safe choice when memory allows; Q4_K_M buys fit/speed
   (C++ LM is default-4-bit precisely because it shares the GPU with audio models **[code]**).
   Note the C++ **DiT/decoder GGUFs are F16 conversions regardless** — LM bits do not
   quantize the audio models there. **[code]** `backend/README.md` C++ section
2. **DiT text encoders (PyTorch path): `ACEMUSIC_ENCODER_BITS` ∈ {4 default, 8, 0=BF16}.** **[code]**
   Maintainer measurements: encoder-token cosine vs BF16 0.970 mean / 0.848 worst at 4-bit,
   0.997 / 0.973 at 8-bit (worst cases in prompt tower; lyric tower >0.9971 at both), yet
   sampled-latent cosine from identical seed = **0.999854 (4-bit) vs 0.999975 (8-bit)** —
   “that per-token loss does not reach the audio” measurably. **[maintainer]** backend README.
   [inference] Default 4 is fine; 8/0 only if chasing the last decimal with RAM to spare.
   (MLX text towers instead follow the LM `--bits` width. **[code]** `backend/mlx/dit.py`)
3. **Audio decoder math: float16 by default on GPU (`ACEMUSIC_DECODER_HALF=1`), float32 with `=0`.** **[code]**
   Maintainer-measured: not sample-identical (54.6 dB below float32 over 360 s, worst 5 s at
   49 dB) and **“not compared by listening.”** **[maintainer]** backend README.
   [inference] For quality-critical renders set `ACEMUSIC_DECODER_HALF=0` if speed/memory allow;
   keep float16 for live speed. Same honesty for `torch.compile` (41.9/51.7 dB class
   differences, not listening-compared **[maintainer]**) and low-VRAM decoder path
   (“not bit-identical to the default path” **[maintainer]**).
4. **vLLM compute dtype:** BF16, falling back to float16 below compute capability 8.0
   (`ACEMUSIC_VLLM_DTYPE` override). The T4 float16 run (#32) completed a 309 s song at
   RTF ~2.0 s/s with no perceptual comparison — **[community]** anecdote, not a quality endorsement.
   <https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/32>
   Recurrent state/KV cache stay float32-tolerant by design in the runtimes. **[code/maintainer]**

**Quality-first precision stack [inference]:** LM BF16 (or 8-bit/Q8_0 under memory pressure;
Q4 only to fit) · loop_depth 3 (2 if constrained) · encoders 8/BF16 on PyTorch if free ·
decoder float32 for final renders, float16 only for live preview · cfg 1.0 · concurrency 1.

## 11. Recommended quality ranges/profiles by use case

Documented anchors: defaults are the evaluated recipe **[official]**; lyrics/structure and
prompt wording dominate quality **[official]** PROMPTING.md (concrete sound words, section
tags with arrangement notes, English description + song-language lyrics “safest combination” **[official]**).
Sampling/sampler fine-tuning beyond defaults is **[inference]** throughout this section.

- **Vocals:** conservative music sampling (§8), abc on (score improves PER in benchmarks:
  Flash PER 0.0949 → 0.0812 with score on WSB **[official]** RESULTS.md), redo 16, ab3/15.
  Watch lyric line length (similar-length lines; long lines rush **[official]**) before touching temperature.
- **Instrumental:** abc on for structure, music sampling at default, lyrics empty/tags-only.
  Freedom is in the tag list and description, not in hotter sampling.
- **Short hooks:** explicit short duration, hook-only lyric sheet repeated verbatim,
  slightly cooler music sampling (§8), fixed seed tried several times before prompt surgery.
- **Full songs:** full lyric sheet sized to duration (or automatic with `max_duration` cap),
  defaults elsewhere; use retake at the first bad section instead of regenerating. **[official]** PROMPTING.md

## 12. Proposed radio defaults (proposal — inference unless marked documented)

Explicit-pair sampler/steps, cfg pinned at the evaluated 1.0 **[official/code]**.
Sampling numbers are the §8 conservative profiles **[inference]**; plan/abc stay at evaluated defaults **[official/code]**.

| Use case | sampler / steps (NFE) | cfg_scale | redo | score_batch | duration / streaming | sampling plan · abc · music (T / k / p / pen / win) | loop / precision | seed |
|---|---|---|---|---|---|---|---|---|
| **Vocal EN, full song** | `ab3` / 15 (16) | 1.0 | 16 | 4 | 120–240 s explicit or auto+`max_duration`; streaming, fixed window | plan default · abc default · music **0.90 / 80 / 0.95 / 1.2 / 50** | loop 3 if fits else 2 · LM BF16 or 8-bit/Q8_0 preferred, Q4 to fit | explicit, concurrency 1; try 3–5 seeds |
| **Vocal RU, full song** | `ab3` / 15 (16) | 1.0 | 16 | 4 | same as EN; set `language:"ru"` **[code]** | same numbers as EN (no RU-specific sampling is documented **[official — absence]**; PER scorer covers only ZH/EN **[official]** RESULTS.md — judge RU intelligibility by listening) | same as EN | same as EN |
| **Instrumental** | `ab3` / 15 (16) | 1.0 | 16 | 4 | 60–240 s; lyrics empty/tags-only → `[Instrumental]` **[code]** | plan default · abc default · music **default 1.0 / 100 / 0.95 / 1.2 / 50** | same as EN | same as EN |
| **Short hook (vocal EN/RU)** | `ab3` / 15 (16) | 1.0 | 16 | 4 | explicit **30–60 s**; hook-only lyrics written out | plan default · abc default · music **0.85 / 60 / 0.93 / 1.2 / 50** | same as EN | seed-surf first, rewrite second |

Documented-fact cells: sampler set/defaults and NFE arithmetic, cfg 1.0 evaluated (PyTorch refuses otherwise), redo/score_batch allowed sets, duration bounds/token budget, sampling defaults+ranges, loop-depth benchmark deltas, seed/reproducibility limits. Everything in the sampling-temperature cells, the loop-3 preference, and the precision preference stack is **[inference]** — reasonable, quality-first, and explicitly unevaluated upstream. Validate by single-seed A/B listening before locking presets.

## Sources

**Official Flash (github.com/ACE-Music/ACE-Music-V1-Flash)**

- README / architecture / loop passes: <https://github.com/ACE-Music/ACE-Music-V1-Flash>
- HOW_IT_WORKS (25 tok/s, 768-frame windows, 16 evaluations): <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md>
- PROMPTING (defaults evaluated, lyrics/duration structure, seed caveat): <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/PROMPTING.md>
- API (duration ranges per model, sampling_defaults, redo/score_batch fields, loop_depth setting): <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md>
- RESULTS (no-guidance benchmarks, abc PER effect, loop-depth table, speed incl. whole-song): <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/RESULTS.md>
- REPRODUCE (seed ≠ same song across backends; noise scale): <https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/REPRODUCE.md>
- Releases v0.1.0–v0.2.2: <https://github.com/ACE-Music/ACE-Music-V1-Flash/releases>
- Issue #17 repeated-token collapse (maintainer diagnosis): <https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/17>
- Issue #32 T4 FP16 run (community measurements, no listening test): <https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/32>
- Web search note: general engines were degraded during this research (blocked/irrelevant
  locale results); official pages were fetched directly from the repo linked in the installed
  backend README. Absence claims above mean “not in the inspected official docs/code”, not
  “proven nowhere”.

**Installed runtime (primary for exact values)** — paths in the header.
Key anchors: `options.py` (defaults/ranges/validation), `solver.py` (sampler NFE/default steps),
`timeline.py` (256/512/768, redo lock/blend), `lm/contract.py` (600 s, 30 s floor, 25 Hz),
`lm/stages.py` (stage seeds, RepeatGuard, plan forcing), `pipeline.py` (streaming vs whole-song),
`backend/pytorch/dit.py` (cfg refusal, euler16/50 aliasing), `backend/mlx/dit.py` (guidance modes),
`backend/README.md` (loop depth, precision cosines, concurrency/seed caveats, decoder-half honesty).
