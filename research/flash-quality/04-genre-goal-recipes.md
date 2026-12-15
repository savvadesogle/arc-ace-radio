# ACE Music V1 Flash — genre × goal quality recipes

Research only. No app code or presets changed by this document.
Local alignment sources: `ace-radio/content/caption_tags.md`,
`ace-radio/content/themes.json`, `ace-radio/presets.py`,
`ace-radio/sequencing/PLAYBOOK.md`, `ace-radio/docs/ARCHITECTURE.md` §7,
`ace-radio/perf/ANALYSIS.md`.

Purpose: make the radio sound varied and purposeful — each genre carries a
recognisable identity (instruments, rhythm, era/texture, production), and
each listening goal curates genres, tempo, vocals and duration. Nothing
here is a hard ban: user-pinned genre/language always overrides pools
(local contract, PLAYBOOK §4.5), and "contraindications" below are soft
curation weights.

## How to read confidence labels

| Label | Meaning |
|---|---|
| `[LOCAL]` | Taken verbatim from local files (caption_tags.md / themes.json / presets.py / PLAYBOOK). |
| `[DOC]` | Stated in ACE Music V1 Flash official prompting docs or repo. |
| `[WEB]` | Genre tempo/instrumentation reference (Wikipedia genre articles, fetched directly). |
| `[HYP]` | Plausible generation bias, **not documented per genre**. Must be A/B-tested before adoption. |

Genre rows: **High** = local 11 genres (caption + band already in use);
**Med** = new genres with documented tempo/texture but untested in Flash;
bias column is `[HYP]` for every genre unless marked `[DOC]`.

---

## 0. Flash mechanics that shape every recipe `[DOC]`

Source: ACE-Music-V1-Flash `docs/PROMPTING.md` and repo README.

1. **Pipeline.** A looped language model reads `# Caption {description}`
   + `# Lyric {lyrics}`, writes a **plan** (tempo, key, metre, duration,
   language, restated caption), optionally an **ABC score**, then music
   tokens; a 2B DiT + decoder render 30.72 s windows. Everything after
   the plan follows the plan — so caption contradictions poison the whole
   track. Avoid pairs like "slow, high-energy dance track".
2. **Caption = description.** "Say what a listener would hear." Order of
   effect: genre/style → voice → instruments → mood/energy → production →
   tempo words. Be specific ("honky tonk", "synthwave", "metalcore",
   "bossa nova" beat generic "rock"/"electronic"). Blends work
   ("ambient with chiptune undertones") if one style anchors.
3. **Length budget.** Description + lyrics ≤ 4,096 characters. Built-in
   example descriptions run ~30–600 chars, median ~350. Local radio
   captions are shorter (~120–180 chars, one tag line) `[LOCAL]` —
   treat the local line as the terse end of the documented range.
   Room to add **one** production-texture phrase; not room for prose.
4. **Tempo/key/metre as settings beat words** `[DOC]`: `bpm`,
   `keyscale`, `timesignature` (beats per bar: 3/4/6), `duration`,
   `abc: true`, `score`, `seed` write values into the plan directly.
   Local rule already requires an explicit `<bpm> BPM` number in the
   caption `[LOCAL]` — keep both (number in caption; setting if the
   API surface is used by the server).
5. **Lyrics section tags carry arrangement** `[DOC]`: `[Intro]`,
   `[Verse 1 - Piano Only]`, `[Chorus - Full Band, Stacked Harmonies]`,
   `[Guitar Solo - ...]`. Sections without lines are instrumental
   passages. **Repeat chorus words every time** — the model does not
   repeat a chorus you wrote once. Lines of similar length per section;
   very long lines get rushed. Background vocals/ad-libs in parentheses.
   Empty/tag-only lyrics become `[Instrumental]`.
6. **Sampling is per stage** (plan / score / music); defaults are the
   evaluated settings — change only to experiment. Documented direction:
   **lower music temperature → safer, more repetitive; higher → more
   variety and more mistakes** `[DOC]`.
7. **Score-first (`--abc`)** writes melody/chords in ABC before audio;
   `--score` follows a given score. This is the documented lever when
   melody/form must hold still (classical, chanson, bard, blues form).
8. **Seeds** reproduce a song only with same weights/backend/precision/
   concurrency `[DOC]` — log those when A/B-testing.
9. **Duration**: native up to 600 s; plan picks ≥30 s from lyric amount
   when no duration is set. Local radio durations are 90/120/150/180 s
   `[LOCAL, ARCHITECTURE §7]`.

### Local generation baseline (all genres start here) `[LOCAL]`

From `presets.py` `DEFAULT_SETTINGS` / `ARCHITECTURE.md` §7:

| Knob | Default | Alternatives known locally |
|---|---|---|
| sampler (DiT solver) | `ab3` | Midpoint, Euler16 |
| steps | 15 | perf note: 15 vs 16 ≈ +3.5% wall; 12 ≈ −10% wall; solver name does not change cost at equal steps (`perf/ANALYSIS.md`) |
| cfg_scale | 1.0 | — |
| redo | 16 | — |
| score_batch | 4 | — |
| duration | 120 s | 90 / 120 / 150 / 180 |

**No official per-genre sampler/steps/cfg table exists** `[DOC]` (Flash
docs expose sampling per stage, not per genre). Every per-genre bias in
§1 is therefore a hypothesis to A/B (§5), starting from the baseline
above. Caption subtraction (fewer instruments/tags) is always the first
fix for density; knobs second.

### Local caption assembly (unchanged by this research) `[LOCAL]`

```
caption = f"{genres[g].caption_en}, {energy_en[goal]}, {vocal_en}"
# genre slot already contains: genre, <bpm> BPM, 2–4 instruments, texture
energy_en: themes.json (mix/workout/focus/chill/drive/party/sleep strings)
vocal_en: exactly one vocal slot, or "instrumental, no vocals"
```

Hard local rules: one English tag line; first tag = one anchor genre;
explicit BPM number inside the genre band; **no negation lists**
(`not rock, no rap…` reads as genre tags and mixes styles); never mix
`instrumental` with any vocal description. BPM shift by goal: workout →
upper band, party → upper-middle, drive → middle, mix → base, focus →
lower-middle, chill → base/−5, sleep → lower bound (never below band min).

---

## 1. Genre recipes (28)

Existing 11 genres keep their `themes.json` caption_core verbatim.
New 17 genres: caption cores are proposals following the same 5-slot
shape; suggested ids are given for a future preset sync (not applied).

### 1A. Identity: caption core, tempo/meter, vocal policy

| # | Genre (suggested id) | Caption core (English, paste-ready genre slot) | BPM band (base) + meter tendency | Vocal approach / instrumental suitability |
|---:|---|---|---|---|
| 1 | pop (`pop`) `[LOCAL]` | `modern pop, 105 BPM, polished synths, punchy drums, bright piano and bass guitar, catchy and uplifting` | 98–115 (105), 4/4, chorus lift | `[LOCAL]` Sung lead, RU/EN equally strong; powerful for workout/party, soft for chill. Instrumental variant viable. |
| 2 | rock (`rock`) `[LOCAL]` | `energetic rock, 128 BPM, distorted electric guitars, driving bass and live drums, powerful and rebellious` | 115–140 (128), 4/4 driving backbeat. Power-ballad subtype 70–90 must be named. | Sung, powerful/belted. Instrumental band-track variant viable. |
| 3 | hip-hop (`hiphop`) `[LOCAL]` | `hip-hop, 92 BPM, deep 808 bass, crisp hi-hats, chopped sample and synth stabs, confident and rhythmic` | 85–100 (92) boom-bap pocket. Trap subtype = 130–150 grid, half-time feel — name it, don't blend. | Rap delivery, RU/EN; sung-hook variant OK. Instrumental beat variant native. Keep lines short (see pitfalls). |
| 4 | synthwave (`synthwave`) `[LOCAL]` | `synthwave, 102 BPM, analog synth arpeggios, pulsing bassline, gated drums, nostalgic neon mood` | Local 95–115 (102). `[WEB]` Common tempos 80–118; upbeat 128–140. 4/4. | `[WEB]` Primarily instrumental genre. Occasional sung hook OK, don't build verses around it. |
| 5 | lo-fi (`lofi`) `[LOCAL]` | `lo-fi hip-hop, 75 BPM, dusty piano chords, soft vinyl crackle, mellow drums and warm bass, cozy and nostalgic` | 70–82 (75), 4/4 laid-back, loosely quantized feel. | Instrumental native. Soft sung/R&B-touch vocal variant OK. |
| 6 | house (`house`) `[LOCAL]` | `house music, 124 BPM, four-on-the-floor kick, deep rolling bassline, bright piano chords, euphoric and danceable` | Local 120–128 (124). `[WEB]` 115–130, four-on-the-floor. | Instrumental native; diva sung hook variant. |
| 7 | drum & bass (`dnb`) `[LOCAL]` | `drum and bass, 174 BPM, fast breakbeats, deep sub-bass, atmospheric pads, intense and futuristic` | Local 168–180 (174). `[WEB]` 165–185, syncopated breakbeats. | Instrumental native. At most a sparse sung/pad hook; dense verses fight the tempo. |
| 8 | jazz (`jazz`) `[LOCAL]` | `jazz, 92 BPM, walking bass, brushed drums, saxophone and piano, swinging and smoky` | 80–100 (92), swung 4/4 (3/4 waltz subtype named separately). | Instrumental native (trio/quartet). Warm crooner or scat vocal variant. |
| 9 | indie folk (`indiefolk`) `[LOCAL]` | `indie folk, 98 BPM, fingerpicked acoustic guitar, soft piano, brushed drums, warm and heartfelt` | 90–110 (98), 4/4 or gentle 3/4. | Intimate sung lead, RU/EN. Instrumental guitar-led variant viable. |
| 10 | ambient (`ambient`) `[LOCAL]` | `ambient, 60 BPM, soft synth pads, gentle piano notes, airy textures, spacious and serene` | 55–70 (60). `[WEB]` Tone/atmosphere over rhythm/structure — often pulse-less; BPM is a pacing hint only. | Instrumental only in pure recipe. Sung version = "ambient pop", a different anchor. |
| 11 | orchestral / cinematic (`orchestral`) `[LOCAL]` | `orchestral cinematic music, 88 BPM, sweeping strings, brass fanfares, piano and timpani, epic and emotional` | 75–100 (88). Meter varies — fix with `timesignature` setting if it must be exact `[DOC]`. | Instrumental native. Wordless choir/voice-pad variant OK. |
| 12 | metal (`metal`) — new | `heavy metal, 120 BPM, distorted electric guitars, driving bass and double-kick drums, powerful and anthemic` | Trad metal 100–130; thrash/speed 140–175. **Subtype is the anchor**: say `thrash metal` / `symphonic metal` / `power metal` first. 4/4, gallop subtype named. | Sung powerful lead; shouted gang hooks in chorus OK. Instrumental guitar-led variant viable. |
| 13 | punk (`punk`) — new | `punk rock, 165 BPM, fast distorted guitars, driving bass and fast drums, raw and rebellious` | 150–180 radio band (naturally short forms). Below ~130 is mid-tempo/Oi! — name that subtype instead. 4/4, count-in start. | Shouted-sung, gang-vocal hooks. Instrumental = rehearsal-tape feel, below genre core. |
| 14 | indie / alternative (`indiealt`) — new | `indie alternative rock, 118 BPM, jangly electric guitars, melodic bass and live drums, bittersweet and catchy` | 95–135 wide (dream-pop end 80–105). 4/4 quiet–loud dynamics `[WEB: alt-rock from punk/post-punk]`. | Sung, matter-of-fact delivery. Instrumental post-rock variant viable. Distinct from indie folk: electric anchor vs acoustic. |
| 15 | R&B / soul (`rnb`) — new | `contemporary R&B, 80 BPM, warm electric piano, smooth bassline and soft drums, silky and romantic` | Contemporary slow jam 65–85 (half-time grid 130–170 — say half-time). Classic soul 95–115 with horns. **Pick one anchor per track.** | Sung lead + stacked harmonies, RU/EN. Instrumental smooth variant viable. |
| 16 | funk / disco (`funk`, `disco`) — new, split recommended | Funk: `funk, 102 BPM, slap bass guitar, tight drums and clavinet, grooving and playful` · Disco: `disco, 118 BPM, four-on-the-floor kick, octave bass and string stabs, glittering and danceable` | Funk 90–115 `[WEB]` groove-first, often slower than pop. Disco 110–130. One anchor per track — never both first. | Hook/shout vocals, or instrumental jam (both native). Disco sung lead OK. |
| 17 | reggae (`reggae`) — new | `roots reggae, 68 BPM, offbeat guitar skank, deep bass and one-drop drums, laid-back and warm` | 60–80 roots, one-drop 4/4 (half-time feel). Dancehall subtype 85–105 — name it. | Laid-back sung or toasted delivery. Instrumental dub-leaning variant viable. |
| 18 | blues (`blues`) — new | `electric blues shuffle, 95 BPM, twangy electric guitar, walking bass and shuffling drums, gritty and soulful` | Slow blues 55–75; mid shuffle 85–110; boogie 120–150. 12-bar form is the identity. | Emotive sung lead with guitar answers. Instrumental guitar blues viable. |
| 19 | country (`country`) — new | `honky-tonk country, 112 BPM, fiddle and pedal steel guitar, walking bass and shuffling drums, warm and toe-tapping` | Ballad 65–85; two-step/honky-tonk 105–130; outlaw mid 90–115. | Sung story lead, tight stacked harmonies `[DOC example]`. Instrumental fiddle/steel-led viable. |
| 20 | chanson (`chanson`) — new | `French chanson, 88 BPM, accordion and piano, upright bass and brushed drums, intimate and theatrical` | 70–110; musette/waltz 3/4 or cabaret 4/4. | `[WEB]` Lyric-driven French song `[DOC]` ~30 languages incl. French `[WEB: ACE-Step top-10 incl. FR]`. Expressive diction, theatrical. Instrumental musette variant viable. |
| 21 | autorskaya pesnya / bard song (`bardsong`) — new | `author song, bard song, 85 BPM, fingerpicked acoustic guitar, intimate confessional vocals, poetic and warm` | 70–105, 4/4 or 3/4 guitar pulse. | `[WEB]` Native form: singer-songwriter with own guitar+vocals, RU tradition `[WEB: Bard (Soviet Union)]`. RU core; EN variant = "folk singer-songwriter" anchor instead. Instrumental guitar solo loses genre core. |
| 22 | children's (`children`) — new | `children's song, 112 BPM, bright piano and ukulele, hand-clap rhythm and simple melody, cheerful and playful` | 90–125, 2/4 march or bouncy 4/4, heavy repetition. | Bright sung lead, simple repetitive lines. Instrumental piano/music-box variant overlaps lullaby (see sleep). |
| 23 | techno (`techno`) — new | `techno, 132 BPM, four-on-the-floor kick, rolling bassline and crisp hi-hats, hypnotic and driving` | Radio 122–140. `[WEB]` 120–150, common-time 4/4 four-on-the-floor, made for continuous DJ sets. | Instrumental native. Vocal stabs/chants only — full sung verses fight the genre. |
| 24 | trance (`trance`) — new | `uplifting trance, 138 BPM, supersaw arpeggios, four-on-the-floor kick and rolling bassline, euphoric and soaring` | Radio 128–142. `[WEB]` 120–150, repeating melodic phrases, build→breakdown→drop form. | `[WEB]` Mostly instrumental. Vocal variant: ethereal soprano lead, no verse/chorus grind. |
| 25 | dubstep (`dubstep`) — new | `dubstep, 140 BPM, half-time drums, wobble sub-bass and clipped samples, dark and massive` | 140–150 grid **with "half-time" stated** — `[WEB]` sparse pattern implies ~71 BPM half-time over a 142 pulse. | Instrumental native; occasional hook sample only. |
| 26 | classical (`classical`) — new | `classical adagio, 66 BPM, solo strings and piano, elegant and lyrical` | By tempo word: adagio 55–75, andante 76–108, allegro 112–156. Meter varies; set `timesignature` (3/4/6) `[DOC]` when exact. | Instrumental native `[WEB]` written, formal tradition. Sung = "art song/choral" — different anchor. |
| 27 | latin (`latin`) — new, narrow per track | Bossa: `bossa nova, 124 BPM, nylon guitar and soft percussion, smooth and breezy` · Salsa: `salsa, 155 BPM, piano montuno, brass stabs and congas, hot and danceable` · Reggaeton: `reggaeton, 90 BPM, dembow rhythm, deep bass and bright synths, rhythmic and catchy` · Latin pop: `latin pop, 102 BPM, nylon guitar, punchy drums and brass, warm and uplifting` | Bossa 115–135; salsa 140–175; reggaeton 84–96; latin pop 92–115. `[WEB]` "Latin" alone is an industry umbrella (ES/PT) — never caption with the umbrella only. | Sung ES/PT `[WEB: ACE-Step top-10 incl. ES/PT]`. Instrumental variants viable for all four anchors. |
| 28 | piano solo (`piano`) — new | `solo piano, 72 BPM, expressive grand piano, rubato phrasing and lyrical melody, intimate and reflective` | 60–100 average pacing, **rubato** stated. Free/rubato or lyrical 3/4–4/4. | Instrumental only. Sung version = rename anchor "piano ballad". |

Confidence: rows 1–11 High `[LOCAL]`; rows 12–28 Med for tempo/texture
`[WEB]`+production knowledge, untested in Flash until QA (§5).

### 1B. Anti-slop arrangement, pitfalls, generation bias

Baseline for every row: AB3 / steps 15 / cfg 1.0 / redo 16 / score_batch 4
`[LOCAL]`. Bias column = deviation to *test*, never assumed improvement.

| # | Genre | Anti-slop arrangement / dynamics cue | Pitfalls & conflicting tags | Generation bias (hypothesis unless `[DOC]`) |
|---:|---|---|---|---|
| 1 | pop | Sparse piano-only verse → full chorus; one hook riff/melody repeated verbatim in lyrics. | Genre pile-ups (`pop rock jazz house…`) read as mixed anchor `[LOCAL]`. Rap verse unless explicitly fused. | Default. `[HYP]` cfg 1.0–1.15 only if style drifts across seeds. |
| 2 | rock | Riff-first intro (≤4 bars), quiet verse / loud chorus contrast; solo as its own `[Guitar Solo]` section `[DOC]`. | Ballad tempo + "rebellious/powerful" sprint tags; synth-pop textures unless named. | Default `[LOCAL]` proven in radio use. |
| 3 | hip-hop | Loop + pocket: drums/bass sparse under vocal; short lines, similar lengths `[DOC]`. | Double-time dense bars at 90 BPM get rushed `[DOC]`; live rock kit + 808 stack muddies pocket. | `[HYP]` Shorten lyric lines before touching knobs. Default sampling. |
| 4 | synthwave | Arpeggio spine from bar 1; kick/bass enter alone, pad/solo late. | Trap hats, modern supersaw wall, full brass stack — era clash. Sung verse-heavy structure. | Default. Instrumental-first. |
| 5 | lo-fi | One chord loop all track; tape hiss/vinyl crackle texture `[WEB]`; no drum fills that demand attention. | "Crisp/sharp/polished" mastering words fight the texture; ≥3 chord changes tagged. | `[HYP]` Keep cfg ≤1.0 — forcing fidelity fights lo-fi texture; fix by removing bright tags. Lower music temp = safer loop `[DOC direction]`. |
| 6 | house | Kick+bass-only intro `[DOC-style section tags]`, piano stab as signature; breakdown drops kick for contrast. | Breakbeat drums in same track as four-on-floor; >130 BPM drifts to techno (`[WEB]` ranges overlap — anchor word matters). | `[HYP]` Lower music temp for loop safety `[DOC direction]`; steps default. |
| 7 | drum & bass | Pad-only intro → break drop; **one** contrast event, not constant intensity. Sub-bass carries identity. | Half-time drums; dense sung verses (rushing `[DOC]`); orchestral hits stacked on breaks. | `[HYP, low conf]` A/B steps 15 vs 18 for break coherence; do not raise cfg before removing layers. |
| 8 | jazz | Trio head–solos–head; brushed drums leave air; `[Interlude]` for solo feature `[DOC]`. | Quantized EDM kick; distorted guitars; "catchy chorus" pop tags. | Default. `[HYP]` Score-first `[DOC lever]` if melody must survive long improv feel. |
| 9 | indie folk | Fingerpick pattern is the signature — state it first; quiet–loud dynamics, drums enter late. | 808/heavy kit; synth wall; festival-anthem energy words in chill contexts. | Default. |
| 10 | ambient | Layer accretion, no beat/drop; crossfade-style ending (no hard outro). Long `[Intro]`/`[Outro]` tags safe `[DOC]`. | Any drum/bass-drop/chorus tags — structure contradiction; "high-energy" energy slot. | `[HYP]` Default steps; cfg ≤1.0. Density fix = caption subtraction only. |
| 11 | orchestral | Sparse piano/strings intro → **one** brass climax; silence before final swell. | Drum kit + 808 + full brass + timpani all-max at once = over-dense slop; pop verse tags. | `[HYP]` A/B steps 15 vs 16–18 for large-ensemble coherence; prefer removing a layer over raising steps. |
| 12 | metal | Signature riff intro; verse/chorus dynamics; exactly one solo section `[DOC]`. | Ballad BPM + blast-beat tags; dubstep wobble unless named fusion; symphonic stack unless `symphonic metal` anchor. | `[HYP]` Default-to-16 steps A/B (as rock). Name subtype or tempos/textures smear. |
| 13 | punk | Count-in → riff, no sprawl; verses ≤8 lines; gang hook repeats. Duration target 90–120 s. | "Polished synths/production" tags contradict raw anchor; long prog solo sections; slow BPM without subtype name. | `[HYP]` Lower music temp direction `[DOC]` suits deliberate repetition. Default steps. |
| 14 | indie/alternative | Quiet–loud contrast is the arrangement; jangle riff signature; bridge strips to voice+guitar. | Metal-grade distortion stack; EDM sidechain/pumping tags. | Default. |
| 15 | R&B/soul | Rhodes/electric-piano + bass pocket first; drums sparse; harmony lift only in chorus `[DOC: stacked harmonies]`. | Rap verses unless fused; rock guitars; >120 BPM against slow-jam tags. Mixing `contemporary R&B` + `classic soul` anchors in one caption. | Default. Keep one vocal slot; harmonies via lyrics parentheses `[DOC]` sparingly. |
| 16 | funk / disco | Funk `[WEB]`: bass+drums groove in bar 1, interlocking parts, horns as section markers. Disco: octave bass + string sweep into chorus. | Funk+disco double anchor; trap half-time drums; rock backbeat slam; ballad energy words. | `[HYP]` Default; loop genres tolerate lower-temp direction `[DOC]`. |
| 17 | reggae | Offbeat skank + melodic bass lead; spacious gaps are content, not emptiness. | Four-on-the-floor kick; fast rock drums; dark/minor menace tags on roots anchor. | Default. State "one-drop" — it is the drum identity. |
| 18 | blues | Call-and-response: vocal line ↔ guitar answer; turnaround at form joints. 12-bar stated in caption. | Pop verse/chorus tags; synths; metronomic grid feel words ("quantized"). | `[HYP]` Score-first `[DOC lever]` candidate for 12-bar adherence. |
| 19 | country | Fiddle answers vocal lines; steel swells in turnarounds `[DOC example: barroom country]`. Toe-tap → full line-dance final chorus arc stated once. | 808/EDM drops unless country-rap named; metal guitars. | Default. The Flash doc's own example is this genre — following its shape is `[DOC]`-aligned. |
| 20 | chanson | Accordion/piano motif intro; vocal-forward sparse verses, swell only at chorus; lines short enough to sing `[DOC]`. | Dense pop backing under diction; electronic drums unless electro-chanson named; EN lyrics under FR anchor (language mismatch). | Default sampling. Language from lyrics `[DOC]` — FR lyrics required for FR result. |
| 21 | bard song | Guitar+voice only in verses; refrain lift via dynamics, not added band. Room intimacy > production. | Full-band/EDM tags contradict genre core `[WEB]`; polished pop chorus stack. | `[HYP]` Score-first `[DOC]` candidate for singable melody. Keep RU lyrics for RU anchor. |
| 22 | children's | Melody repeats immediately; call-and-response; no harmonic surprises; hand-claps mark beat. | Syncopation density, minor-key complexity, adult lyric themes (curation). | `[HYP]` Lower music temp direction `[DOC]` = predictability. Default steps. |
| 23 | techno | Kick-only sparse intro (DJ-mix friendly `[WEB]`), hat/filter builds, one stab signature. `[Breakdown]` removes kick `[DOC]`. | Acoustic drums; sung verse/chorus grind; DnB breaks. | `[HYP]` Lower music temp loop direction `[DOC]`; steps default. |
| 24 | trance | Build → breakdown (melody alone) → drop `[WEB form]`; compress arc into 150–180 s for radio `[HYP]`. | Half-time drums; lo-fi sparsity tags; punk-length sections. | `[HYP]` Duration 150–180 preferred; A/B steps 15 vs 16 only after duration fix. |
| 25 | dubstep | Empty sparse intro → wobble drop is the whole contrast; keep intro truly empty. | "140 BPM, four-on-the-floor, energetic" (wrong feel — caption must say half-time `[WEB]`); pop choruses over the drop; orchestral stack. | `[HYP, low conf]` Default. Raise cfg only if drop identity is weak across seeds — test, don't assume. |
| 26 | classical | Single melodic line + accompaniment; formal phrases; dynamic waves, silence allowed. | Drum kit/808/bass drops; "catchy hook" tags; pop-verse structure. | `[DOC lever]` Score-first is strongest here (notation-native). Fix metre via `timesignature` `[DOC]`, not words. |
| 27 | latin | Percussion/clave pattern stated as first instrument; subgenre anchor decides everything else. | Umbrella-only caption; bossa softness + dembow + salsa brass in one track. | Default. Percussion coherence is the `[HYP]` steps A/B candidate. |
| 28 | piano solo | One instrument carries melody+accompaniment; sustain/pedal haze; dynamic waves instead of sections. | Any drum/bass/ensemble tags (direct contradiction); "metronomic/quantized" vs rubato. | `[HYP]` Default everything. Sparsity via subtraction; never raise steps "for complexity". |

Sampler note for all rows: keep `ab3` until A/B shows otherwise.
`[LOCAL]` perf data: wall time tracks steps × windows, not solver name —
Midpoint/Euler16 at 15 steps cost the same, so sampler choice is a
quality-only experiment (§5).

---

## 2. Cousin disambiguation (same-family anchors that must not blend)

| Family | Differentiate by anchor + first instrument | Wrong blend symptom |
|---|---|---|
| Acoustic lyric-led: indie folk vs chanson vs bard song vs country ballad | EN + fingerpicked guitar (indie folk) · FR + accordion/piano (chanson) · RU + solo guitar, confessional (bard) · EN + fiddle/steel (country) | Generic "acoustic singer-songwriter" mush; language/diction mismatch. |
| Four-on-floor: house vs techno vs trance vs disco | Piano stabs + warmth (house) · hypnotic tools, no melody obligation (techno) · supersaw melody + breakdown/drop (trance) · octave bass + strings (disco) | EDM-average slop: correct kick, no genre identity. |
| Fast breaks: drum & bass vs dubstep | 170s breakbeats, no half-time word needed (dnb) · 140 grid **half-time** + wobble sub (dubstep) | Dubstep captioned at 140 "energetic" reads as slow house; dnb at 87 half-time reads as trap. |
| Slow sung: R&B vs soul vs lo-fi vocal | Electric piano pocket + harmonies (R&B) · horns + gospel lift (classic soul) · dusty piano + crackle (lo-fi) | "Smooth pop" with no pocket/horns/texture. |
| Formal instrumental: ambient vs classical vs piano solo vs orchestral | Pulse-less pads (ambient) · dated tempo word + strings/piano (classical adagio etc.) · one piano, rubato (piano solo) · full ensemble climax (orchestral) | Pads-under-everything; BPM number without tempo word/meter on classical. |

## 3. Caption & lyric templates

### T1. Local assembly (current production shape) `[LOCAL]`

```
{genre.caption_en}, {themes.energy_en[goal]}, {one vocal slot}
```
BPM inside `caption_en` shifted by goal within band (workout ↑, party
↑-mid, drive mid, mix base, focus ↓-mid, chill base/−5, sleep ↓ floor).

### T2. Flash-extended one-liner (still one line, ≤ ~350 chars) `[DOC-aligned]`

```
{specific genre/subtype anchor}, {bpm} BPM, {2–4 carrier instruments},
{production texture}, {mood arc in ≤6 words}, {one vocal slot}
```
Example (country, from Flash's own worked example shape `[DOC]`):
`honky-tonk country, 112 BPM, fiddle and pedal steel guitar, walking bass and shuffling drums, warm toe-tapping build to final chorus, male vocals with stacked harmonies on the hook`

Rules: one anchor genre first; tempo as number; ≤4 instruments; one
texture phrase max ("vinyl crackle", "wide spacious mix", "dry close room");
mood arc as energy_en goal slot already provides — don't duplicate.
Arrangement detail belongs in lyric section tags (T3), not caption bloat.

### T3. Lyric section skeletons `[DOC]`

Song form (pop/rock/R&B/folk/chanson/bard/country/metal/punk/hip-hop):
```
[Intro - {sparse carrier, e.g. Piano Only}]
[Verse 1 - {voice + backing}]
[Pre-Chorus - {riser}]
[Chorus - {full texture / harmonies}]        ← write chorus words out
[Verse 2 - {reduced texture}]
[Chorus - {full texture}]                      ← written out again
[Bridge - {contrast}] / [{Solo} - {instrument}]  ← solo sections have no lines
[Final Chorus - {max texture}]
[Outro - {fade/carrier only}]
```
Loop/electronic instrumental (synthwave/house/techno/trance/dubstep/dnb):
```
[Intro - {kick+bass only}]
[Groove A - {signature pattern}]
[Breakdown - {melody/pad alone}]
[Drop - {full groove}]
[Groove B - {variation}]
[Outro - {beat drops out}]
```
Sparse instrumental (ambient/classical/piano/orchestral/jazz):
```
[Intro - {single-line fragment}]
[Theme - {carrier enters}]
[Variation - {counterline / ensemble layer}]
[Climax - {one peak only}]      ← orchestral/trance peaks: once
[Outro - {melody fades}]
```
Empty lines under a tag = instrumental passage `[DOC]`; tag-only lyric
sheets become `[Instrumental]` overall when no sung lines exist.

### T4. Vocal slots (extend local table, still exactly one) `[LOCAL]+new proposals`

| Case | Slot |
|---|---|
| Female RU / Male RU / Female EN / Male EN | as local (`clear and expressive` / `warm and expressive` / `expressive`) `[LOCAL]` |
| Workout/rock power | append `powerful` `[LOCAL tone note]` |
| Chill/sleep/jazz softness | append `breathy` or `soft` `[LOCAL tone note]` |
| Chanson (proposal) | `female French vocals, expressive and theatrical` / male equivalent |
| Bard song (proposal) | `male Russian vocals, intimate and confessional, close and dry` (gender per pick) |
| Latin (proposal) | `female Spanish vocals, warm and rhythmic` (language follows anchor) |
| Children's (proposal) | `cheerful female vocals, simple singalong melody` — do not stack choir+lead slots |
| Rap (proposal) | `male Russian rap vocals, confident and rhythmic` — gender+role in the one slot |
| Instrumental | `instrumental, no vocals` — and nothing else vocal `[LOCAL]` |

---

## 4. Goal maps (curation, not bans)

Baselines from `presets.py` pools + PLAYBOOK arcs/lang-mixes `[LOCAL]`;
extensions with new genres are proposals. Energy scale 0–4 (PLAYBOOK §0).
BPM fraction = position inside genre band (PLAYBOOK §2: E0 .15 … E4 .85,
workout/party peak .92, sleep capped .35 + non-rising within genre).

### 4.1 Master goal table

| Goal | Preferred genres: core → accents (proposal beyond `[LOCAL]` pool marked +) | Energy / BPM band | Vocal / instrumental policy `[LOCAL]` | Duration `[LOCAL options]` | Diversity notes |
|---|---|---|---|---|---|
| **workout** | Core: pop, rock, house, dnb, hiphop, synthwave → Accents: +metal, +punk (short), +techno, +trance peaks, +dubstep peaks, +funk warm-up | Arc `2,3,4,4,4,2,3,4`; frac .50–.92 (upper band) | ~90% vocal (.45 RU / .45 EN / .10 instr); powerful tone | 120–150 s | No same-genre repeat; cooldown −2 ×.15, −3 ×.45 `[LOCAL]`. Proposal: family cooldown — avoid 3 four-on-floor-family tracks (house/techno/trance) in a row. |
| **focus** | Core: lofi, ambient, jazz, orchestral, indiefolk → Accents: +piano solo, +classical adagio/andante, +bossa nova soft, +instrumental musette/guitar variants | Flat arc `1,1,2,1,1,2,1,1`; frac .15–.35 (lower-mid band) | Instrumental-preferring: .70 instr / .15 RU / .15 EN (PLAYBOOK); presets weights instr 3 : ru 1 : en 1 | 150–180 s (fewer transitions) | `[LOCAL]` Repeat allowed once (×.55), third banned — evenness beats variety here. |
| **chill** | Core: lofi, jazz, indiefolk, ambient, pop, synthwave → Accents: +R&B slow, +reggae roots, +blues acoustic/slow, +country ballad, +chanson, +piano solo | Descending arc `2,1,1,1,0,0,1,0`; frac ~.35–.50 (base/−5) | Mixed .40/.40/.20 | 120–150 s | Evening descent: avoid re-spiking to energy 4 mid-tail. |
| **drive** | Core: rock, synthwave, pop, house, indiefolk → Accents: +country, +blues shuffle/rock, +funk/disco, +indie/alternative, +reggae sunny, +latin pop | Steady `2,3,2,2,3,2,2,3`; frac ~.50 (mid band) | RU-tilted vocal .54/.36/.10 | 120–180 s | Steady pulse, no whiplash (ambient→dnb adjacency). Synthwave/rock weighted up `[LOCAL]`. |
| **party** | Core: pop, house, dnb, hiphop, synthwave → Accents: +funk/disco, +latin (salsa/reggaeton/latin pop), +techno, +trance, +punk short bursts, soul-upbeat R&B | Arc `3,4,4,3,2,4,4,3`; frac .70–.92 | `[LOCAL]` Vocal-only RU/EN 50/50 in presets; local caption example allows instrumental synthwave — proposal: ≤20% instrumental hooks | 120–150 s (punk accents 90–120) | Peak–breather alternation; hooks must land ≤30 s `[HYP]` (section tags: chorus/drop early). |
| **sleep** | Core: ambient, lofi, orchestral (low), jazz (soft) → Accents: +piano solo slow, +classical adagio, +gentle instrumental textures | Descent `1,1,0,0,0,0,0,0`; frac ≤.35 cap, BPM non-rising within genre, floor-clamped `[LOCAL]` | `[LOCAL]` 100% instrumental at lang=all; user-pinned RU/EN overrides by design | 150–180 s | No sudden loud/drops; trend matters, not pair-wise monotonicity across genre changes `[LOCAL]`. |
| **mix** | All 28; discovery surface for new genres at moderate weight until QA | Random walk ±1 clamped 0–4 `[LOCAL]` | .40 RU / .40 EN / .20 instr | Rotate 90–180 by genre nature (punk/children short; trance/ambient long) | Full cooldowns `[LOCAL]` + proposed family cooldown; language 3-in-a-row ban; gender alternation .85/.15 `[LOCAL]`. |

### 4.2 Soft contraindications (curation weights ≈0.1–0.25, never bans)

| Combo | Why (radio logic) | Handling |
|---|---|---|
| dubstep / dnb / techno / trance → sleep, focus | Sub drops, wobble/break density, build-drop peaks disrupt sleep/focus states | Weight ~0.1; liquid/ambient-dnb subtype only if explicitly anchored; pinned genre overrides. |
| metal / punk → sleep, chill tail, focus | Distortion density + shouted delivery; no quiet texture to descend into | Weight ~0.1; power-ballad subtype (`metal ballad, 75 BPM`) is the acceptable form. |
| children's singalong → workout, focus (adult radio) | Tone/audience mismatch: bouncy instructional register vs training/deep-work intent | Weight ~0.15 in those pools; instrumental piano-lullaby texture remains valid for sleep/chill — distinguish lyric singalong from gentle texture. |
| chanson / bard / country story vocals → focus, workout-peak | Lyric-dense narrative competes with reading/work or drains peak exertion `[HYP]` (semantic-load reasoning, untested locally) | Prefer instrumental variants (musette, solo guitar) in focus; in workout keep to warm-up energy 2 only. |
| hip-hop dense rap → sleep; ambient flatness → drive | Dense syllables at sleep onset; near-zero pulse at drive (drowsiness mismatch) | Weight ~0.15; instrumental hip-hop beat form is focus/sleep-safe. |
| classical allegro / orchestral climax → sleep | Fast formal motion and brass peaks contradict descent arc | Adagio/andante subtypes only; climax-once rule (§1B). |
| vocal hooks of any genre → sleep at lang=all | Words anchor attention `[LOCAL policy already 100% instrumental]` | Keep local policy; pinned RU/EN is user intent, never overridden. |

General rule: contraindication = down-weight and/or subtype restriction,
resolved by user pin. It is never a generator-level prohibition.

---

## 5. A/B verification protocol for every `[HYP]` bias

1. Freeze caption+lyrics; vary **one** knob: steps {12, 15, 18} or
   cfg {0.9, 1.0, 1.15} or music temperature {low, default, high}
   (documented direction only `[DOC]`). Sampler {ab3, midpoint, euler16}
   at fixed steps 15 (cost-equal `[LOCAL perf]`).
2. Log weights/backend/precision/concurrency with seed — reproduction
   requires all four `[DOC]`.
3. Judge in order: (a) genre identity in first 10 s, (b) BPM adherence,
   (c) vocal intelligibility/one-slot purity, (d) density vs caption
   instrument count, (e) section contrast present (sparse→full event).
   Fail (a) ⇒ fix anchor/subtype wording before any knob change.
4. Adopt a bias only if it wins on ≥3 seeds of the same prompt class;
   record result here before touching presets. Cost check: steps are
   the wall-time lever `[LOCAL]`; buffer depth does not fix slow steps.

## 6. Local alignment: what exists vs proposed additions

`[LOCAL]` In use today (11 genres): pop, rock, hiphop, synthwave, lofi,
house, dnb, jazz, indiefolk, ambient, orchestral — caption_en, topics,
title seeds in `themes.json`; pools/weights in `presets.py` +
PLAYBOOK §5; caption rules in `caption_tags.md`.

Proposed new ids (this research only, **not applied**): `metal`, `punk`,
`indiealt`, `rnb`, `funk` + `disco` (split recommended over one merged
id), `reggae`, `blues`, `country`, `chanson`, `bardsong`, `children`,
`techno`, `trance`, `dubstep`, `classical`, `latin` (umbrella id with
mandatory subtype anchor; consider `bossa`/`salsa`/`reggaeton` ids
later), `piano`. Each needs, before any preset sync: caption_en
(§1A proposal), RU/EN topics, title seeds, goal-pool weights, and §5 QA.

## Sources

Local (highest authority for radio behaviour):
- `ace-radio/content/caption_tags.md` — 5-slot assembly, BPM bands/shifts, vocal slots, anti-examples.
- `ace-radio/content/themes.json` — 11 genre caption_en strings, goal energy_en, topics/titles.
- `ace-radio/presets.py` — genre/goal pools, lang weights, DEFAULT_SETTINGS (ab3/15/1.0/redo16/score_batch4/120).
- `ace-radio/sequencing/PLAYBOOK.md` — energy arcs, lang mixes, cooldowns, BPM fraction rule, pinned-genre semantics.
- `ace-radio/docs/ARCHITECTURE.md` §7 — settings table (sampler alternatives, durations 90/120/150/180).
- `ace-radio/perf/ANALYSIS.md` — steps drive wall time; solver name cost-neutral at equal steps.

Flash / ACE-Step (generation mechanics):
- ACE-Music-V1-Flash `docs/PROMPTING.md` (github.com/ACE-Music/ACE-Music-V1-Flash) — plan/score/DiT pipeline, ≤4096 chars, examples 30–600 chars (median ~350), section-tag arrangement, per-stage sampling direction, settings overrides (bpm/keyscale/timesignature/abc/score/seed), barroom-country worked example, seed reproducibility conditions. `[DOC]`
- ACE-Music-V1-Flash repo README — looped LM + 2B DiT, 30.72 s windows, up to 10 min, ~30 languages. `[DOC]`
- ACE-Step repo README (github.com/ACE-Music/ACE-Step) — lineage only: tag prompting, 19 languages/top-10 incl. EN/RU/ES/FR/PT, steps+guidance UI. Flash defaults differ; cited only for language/lineage claims. `[DOC, indirect]`

Genre tempo/texture references (direct fetches; web search was degraded
during research — Brave 429, Bing returned unrelated results — so pages
were fetched directly): Wikipedia — Drum and bass (165–185 BPM),
Techno (120–150, 4/4), Dubstep (140-grid half-time ~71 feel), House
(115–130 four-on-the-floor), Trance (120–150, build/breakdown/drop,
mostly instrumental soprano vocal), Synthwave (80–118, upbeat 128–140,
primarily instrumental), Lo-fi music (tape hiss/imperfections), Funk
(groove-first interlocking rhythm), Ambient music (tone over rhythm),
Latin music (ES/PT umbrella), Chanson (lyric-driven French song),
Bard/Author's song (guitar+vocals singer-songwriter tradition),
Children's music, Classical music, Piano, Hip-hop, Jazz, Heavy metal,
Punk rock, Rhythm and blues, Disco, Alternative rock, Reggae, Blues,
Country music (instrument lists and subgenre structures). `[WEB]`

## Confidence summary

- Local caption/BPM/vocal/pool rules: **High** (in production use).
- Flash prompting mechanics (plan, 4096 limit, section tags, sampling
  direction, setting overrides): **High** `[DOC]`.
- New-genre BPM bands/textures: **Med** `[WEB]` + production convention;
  needs §5 QA in Flash before preset adoption.
- All per-genre sampler/steps/cfg biases: **Low** `[HYP]` by design —
  documented only as test candidates against the ab3/15/cfg-1.0 baseline.
