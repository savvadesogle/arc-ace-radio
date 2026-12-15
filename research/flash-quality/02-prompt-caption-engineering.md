# ACE Music V1 Flash — Prompt / Caption Engineering for Specific, Musical, Human-Sounding Output

Research only. No app code or presets were modified for this document.

Scope: what to put in the Flash **caption** (the description), how it is consumed by the
language-model plan and the DiT, and how to stop generic “AI slop” wording
(“emotional, beautiful, amazing, catchy”) from producing generic music.

Evidence labels used throughout:

- **[OFFICIAL]** — ACE Music V1 Flash official docs/repo.
- **[CODE]** — installed runtime code inspected locally (paths below).
- **[EXAMPLES]** — statistics/patterns from the 200 built-in examples, used for style
  patterns only; no example lyrics are reproduced here.
- **[ADJACENT]** — ACE-Step 1.5 / ACE-Step 1.0 official guidance. Same model family and
  caption philosophy, but a different inference stack; treat as transferable practice,
  not as Flash guarantees.
- **[INFERENCE]** — reasoned recommendation derived from the above; needs listening tests.
- **[UNVERIFIED]** — plausible community folklore without a retrievable source.

Local paths inspected:

- `C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Lib\site-packages\acemusic\data\examples.json`
- `...\acemusic\lm\stages.py`, `lm\contract.py`, `lm\conditions.py`, `options.py`
- `...\acemusic\backend\README.md`, `backend\mlx\dit.py`, `backend\cpp\worker.py`
- `C:\Users\uuk\.config\acemusic\ace-radio\server.py`, `neuraldeep.py`, `presets.py`,
  `content\themes.json`, `content\caption_tags.md`

---

## 1. TL;DR — the ten rules that matter most

1. **Write what a listener would hear, in English.** Genre + voice + lead instruments +
   groove + mood-with-a-referent + production + arrangement arc. The model was trained on
   captions written that way. [OFFICIAL]
2. **Both prose paragraphs and comma-tag lists work in Flash.** Official docs show one of
   each as “good”. Prose is better at roles/arcs (“fiddle answers the vocal”, “builds to the
   final chorus”); tags are better for compact genre/era/instrument anchoring. A hybrid —
   short tagged opening, then one or two role/arc clauses — is the safest house style.
   [OFFICIAL] [INFERENCE]
3. **Specific subgenre beats broad genre.** “Honky tonk”, “bossa nova”, “synthwave” say more
   than “rock” or “electronic”. Name the carrying instruments by role, not by inventory.
   [OFFICIAL]
4. **Treat caption words as hints; treat settings as overrides.** Tempo, key, metre,
   duration and vocal language have dedicated fields (`bpm`, `keyscale`, `timesignature`,
   `language`, `duration`) that are written into the plan directly. Words like “96 BPM” in
   the caption are only a suggestion to the planner. [OFFICIAL] [CODE]
5. **Put dynamics and section changes in lyric section tags, not only in the caption.**
   `[Chorus - Full Band, Stacked Harmonies]`, `[Bridge - Stripped Back, Piano Only]` is the
   most direct arrangement control Flash has. The caption sets the global portrait; the
   tags are the shot script. [OFFICIAL] [ADJACENT]
6. **Every mood word needs a musical referent.** Replace “emotional / beautiful / amazing”
   with the mechanism: breathy close-miked vocal, minor-key piano, half-time chorus, sparse
   drums, tape saturation. Bare praise words have no referent for the DiT to render.
   [OFFICIAL] [INFERENCE]
7. **Do not write negative genre lists.** `pop, not rock, not jazz, no rap` reads as tags
   for those genres. Anchor positively: one subgenre + its instruments + its groove.
   The only sanctioned negation is the instrumental pair `instrumental, no vocals`
   (with empty/tag-only lyrics) — and even there, keep it to that pair. [CODE] [EXAMPLES] [INFERENCE]
   This matches the existing local house rule in `ace-radio\content\caption_tags.md`.
8. **One vocal slot per track** unless a duet is intended: language + gender/register +
   manner (`female Russian vocals, clear alto, breathy verses`). Do not stack
   female + male + choir + rappers by accident. [OFFICIAL] [EXAMPLES]
9. **English caption + target-language lyrics + explicit `language` code is the safest
   multilingual combination.** The DiT’s language line comes from the plan/lyrics, never
   from caption prose. For Russian songs send `language: "ru"` and keep the caption English.
   [OFFICIAL] [CODE]
10. **Try seeds before rewriting, and read the plan before blaming the caption.**
    Flash first writes a plan (`bpm`, rewritten `caption`, `duration`, `keyscale`,
    `language`, `timesignature`); everything after follows the plan. If the plan rewrote
    your intent wrongly, fix the caption or override the plan fields. [OFFICIAL] [CODE]

---

## 2. How conditioning actually flows (why caption wording matters twice)

```
user caption + lyrics
  -> LM prompt: "# Caption\n{caption}\n\n# Lyric\n{lyrics}\n"          [CODE contract.py]
  -> PLAN stage writes YAML fields in trained order:
       bpm, caption, duration, keyscale, language, timesignature      [CODE stages.py PLAN_FIELDS]
  -> optional ABC score stage
  -> MUSIC stage: music tokens (25/sec)
  -> DiT condition built from the PLAN caption (or plan_caption if given,
     else the model's rewritten caption, else the user caption):
       "# Caption\n{plan caption}\n\n# Metas\n- bpm: …\n- timesignature: …\n
        - keyscale: …\n- duration: … seconds"
       "# Languages\n{ru|en|zxx|…}\n\n# Lyric\n{lyrics}"               [CODE conditions.py]
  -> audio decoder -> WAV/FLAC (export loudness-matched to −16 LUFS)   [CODE backend README]
```

Consequences for prompt design:

- **Your caption is rewritten once before it conditions audio.** The LM plan restates the
  caption in training style. Concrete audible nouns survive rewriting; vague praise words
  either vanish or get replaced by the planner’s own generic filler. Write so that even a
  lossy restatement keeps genre, voice, lead instruments and arc. [OFFICIAL] [CODE]
- **`plan_caption` bypasses the rewrite.** If a request supplies `plan_caption`
  (≤ 2048 chars), that exact text replaces the plan caption the DiT and music tokens
  follow (`caption_source: "given"`). With `plan_caption_prompt: true`, the score/music
  stages also read `plan_caption` instead of your original caption. Without it, later
  stages still see your original user caption in the prompt but follow the plan text.
  [OFFICIAL API] [CODE options.py]
- **Hard limits:** caption + lyrics together ≤ 4096 characters (the LM prompt is cut
  there); `plan_caption` ≤ 2048 characters; DiT caption encoder truncates at 512 tokens
  and lyric encoder at 2048 tokens in the inspected backends. Long captions therefore
  waste lyric space and can be truncated before they condition the DiT. [CODE]
- **Instrumental detection is lyric-based:** empty lyrics, or lyrics containing only
  section tags, become `[Instrumental]`. Saying “instrumental” in the caption while
  supplying sung lines is a contradiction the planner must resolve. [OFFICIAL] [CODE]
- **Current ace-radio path:** `server.py` posts only `caption`, `lyrics`, `duration`,
  seed/sampler settings — no `plan_caption`, `language`, `bpm`, `keyscale` or
  `timesignature` overrides. NeuralDeep captions therefore always pass through the LM
  plan rewrite, and tempo/key/language are inferred. The vocal-suffix guard in
  `neuraldeep.py` (`_ensure_vocal_tag`) appends one canonical vocal phrase if the model
  omitted it. Any future prompt-design upgrade has two levers: (a) better user caption
  text, and (b) optionally sending `language`/`bpm`/`plan_caption` fields. This research
  covers (a) fully and (b) as settings guidance; it does not change `server.py`. [CODE]

---

## 3. Caption syntax and slot order

Official guidance lists content “roughly in order of effect”: genre/style, voice,
instruments, mood/energy, production, tempo. [OFFICIAL] The built-in examples confirm
that order is typical but not mandatory — many successful captions are narrative
paragraphs that interleave slots by musical role (verse sound → chorus sound → arc).
[EXAMPLES]

Recommended slot order for engineered captions (each slot is one audible decision):

| # | Slot | What to write | Example shape (invented) |
|---|------|---------------|--------------------------|
| 1 | Subgenre + era fingerprint | Specific subgenre; era described by sound, not by artist name | `1980s yacht pop`, `1960s soul ballad`, `modern indie folk` |
| 2 | Groove / rhythm engine | How drums+bass move: shuffle, four-on-the-floor, swing, half-time, syncopation | `shuffling drums, walking bass on the 2 and 4` |
| 3 | Lead instruments by role | Who carries melody/harmony/rhythm; 2–5 instruments max as carriers | `fingerpicked acoustic guitar carries verses, piano answers in choruses` |
| 4 | Texture / harmony instrument | The one colour instrument (strings, brass, organ, synth pad) and its job | `Hammond organ swells under the bridge only` |
| 5 | Vocal persona | Language + gender/register + manner + range behaviour | `female Russian alto, breathy verses, belted chorus` |
| 6 | Mood with referent | Mood word + the audible reason for it | `tender, close-miked vocal over sparse piano` |
| 7 | Arrangement arc | How density/energy changes across sections | `intimate verse → full-band final chorus` |
| 8 | Production / mix fingerprint | Recording character, width, density — one or two cues only | `warm analogue saturation, wide chorus, dry verses` |
| 9 | Tempo hint (optional) | Only if consistent; otherwise use the `bpm` field | `96 BPM` |

Era/reference style without artist imitation: official docs say to “describe the sound
rather than naming a reference artist”, because training captions describe what is heard.
[OFFICIAL] Translate “in the style of X” into X’s audible fingerprint: era + genre +
instrumentation + production (`1980s synth-pop: gated-reverb drums, arpeggiated synths,
polished studio sheen`). ACE-Step 1.5 guidance is more permissive about artist references
for its own model [ADJACENT] — do not import that permissiveness into Flash captions.
A few built-in examples do contain “X-style” phrasing, which shows the planner can cope,
but the documented best practice is sound-first. [EXAMPLES] [INFERENCE]

Tempo/key/meter words: Flash official docs explicitly demote tempo words to hints and
point to fields for exact values. [OFFICIAL] ACE-Step 1.5 goes further and advises not
putting tempo/key in the caption at all for its model [ADJACENT]. For Flash, keep at most
one tempo hint, make it agree with the `bpm` field when both exist, and never write
key/meter prose you cannot also set as fields (`keyscale: "F# minor"`,
`timesignature: 3`). In the 200 examples only 33 captions mention BPM and only 4 spell
`Key:` — most musical control is carried by genre/instrument/voice/arc wording, with
numbers left to the plan. [EXAMPLES]

---

## 4. Tag list vs natural language

- **Both forms are officially supported and shown as good examples.** A paragraph example
  (barroom country with role clauses and an energy arc) and a tag-list example
  (retrowave with comma tags) are presented side by side. [OFFICIAL]
- **Tags** are compact, scannable and good for era/genre/instrument anchoring. Risk:
  tag soup — unordered nouns with no roles, no groove, no arc. The listener cannot tell
  who plays what, so the planner averages everything into genre mush.
- **Paragraphs** encode roles, causation and time (“verses stay intimate, chorus opens
  wide”, “fiddle answers the vocal lines”). That temporal/role information is exactly
  what a planner LM needs. Risk: rambling prose, contradictions, and burning the
  4096-character budget shared with lyrics.
- **Local house style vs official style:** `ace-radio\content\caption_tags.md` mandates a
  single English comma-tag line of roughly 120–180 characters and bans prose paragraphs.
  That is a local determinism choice, not a model requirement. The official example
  median is about 350 characters / 50 words (range ~30–600 chars, 5–93 words). [EXAMPLES]
  Recommendation: keep the one-line discipline for the radio pipeline, but spend the
  extra budget on role/arc clauses inside that line (see template §11), targeting roughly
  220–380 characters for vocal songs. [INFERENCE]
- **Mixed strategy that works for a planner+DiT stack:** open with 3–5 anchored tags
  (subgenre, groove, lead instruments), then one clause for voice, then one clause for
  arc/production. ACE-Step 1.5’s tutorial makes the same point from the other side:
  single-dimension descriptions give the model too much room; combining
  style+emotion+instruments+timbre anchors direction better. [ADJACENT]

---

## 5. Specificity dose: how much detail helps before it degrades

What the built-in examples actually look like (200 captions, measured locally):
median ≈ 346 chars / 50 words; min 29 chars / 5 words; max ≈ 597 chars / 93 words.
88 of 200 captions contain ≥ 8 commas (tag-heavy), the rest are prose or hybrids.
64 captions contain explicit build/dynamic language (build, swell, stripped, half-time,
fade). Only 12 mention a decade era. [EXAMPLES]

Interpretation, with the official “a sentence or two of concrete detail is usually
enough” as the anchor [OFFICIAL]:

- **Too little (2–6 bare tags):** the planner must invent genre, groove, voice placement
  and arc. Output regresses to the average of the broad genre — the classic slop sound.
  Shortest examples exist and can work for simple instrumentals, but they surrender
  arrangement control. [INFERENCE]
- **Sweet spot (≈ 35–70 words, 200–420 chars):** subgenre + groove + 3–4 carrier
  instruments with roles + one voice slot + mood-with-referent + one arc sentence.
  This matches the example median and leaves lyric room. [OFFICIAL] [EXAMPLES]
- **Too much (> ~90 words, or > 600 chars):** three failure risks. (1) Budget: caption
  steals characters from lyrics under the shared 4096 cap, and DiT caption encoding
  truncates at 512 tokens. (2) Contradiction: more clauses = more chances for the plan
  to “settle them one way, and not always the way you meant” (official warning).
  (3) Dilution: ten instruments listed flatly all become equally loud; role allocation
  (“only in the bridge”, “verses: piano alone”) is lost. [OFFICIAL] [CODE] [INFERENCE]
- **Granularity = control dial.** ACE-Step 1.5 states this explicitly: omit detail for
  surprise, add detail for control. [ADJACENT] For unattended radio generation, favour
  control: the system picks genre/goal itself, so the caption must carry the whole plan.
- **Conflicting styles:** do not ask for simultaneous incompatible cores
  (“classical strings + hardcore metal”) and expect fusion quality. Either pick one core,
  or convert the conflict into temporal evolution (“soft strings intro → noisy metal
  middle → hip-hop outro”). Repetition of the wanted element helps in mixes.
  [OFFICIAL contradictions warning] [ADJACENT conflict strategies]
- **Seeds before rewrites:** “try a few seeds before rewriting a prompt that is nearly
  right.” Seed variance is large; a single bad render is weak evidence against a caption.
  Reproduction also depends on weights/backend/precision/concurrency. [OFFICIAL]

---

## 6. Slot-by-slot engineering guide

### 6.1 Genre and era

Write the narrowest true subgenre: `honky tonk` not `country`, `bossa nova` not `jazz`,
`darkwave power ballad` not `electronic`. Blends are allowed when one is clearly the core
(“ambient with chiptune undertones”). [OFFICIAL] Era words work when attached to sound
(`1980s production: gated drums, polished sheen`), not as bare decades.
[EXAMPLES: decade mentions are rare (12/200), suggesting era is usually folded into
genre/production wording rather than stated alone.]

### 6.2 Instrumentation — carriers, roles, coherence

- Name the instruments that **carry** the song, plainly, including non-Western ones
  (“oud, guzheng, pan flute” are given as fine). [OFFICIAL]
- Assign verbs: carries, answers, swells, comps, doubles, drops out. Role verbs are the
  difference between an arrangement and an inventory. [EXAMPLES pattern]
- **Coherence rule:** instruments should belong to one era/scene or have a stated bridge
  role. Random cross-era stacks (“Hammond B3 + 808s + orchestra + banjo + dubstep drop”)
  force the planner to average incompatible production worlds. If a clash is the point,
  sequence it temporally (intro colour vs chorus core). [ADJACENT] [INFERENCE]
- **Count carriers:** 3–5 named instruments is the practical ceiling for a caption;
  additional colour should be one instrument with a scoped job (“strings swell only in
  the final chorus”). Dense lists correlate with dense, muddy mixes. [INFERENCE]
- Keep caption instruments and lyric-tag instruments consistent. A caption promising
  violin with a `[Guitar Solo - distorted]` tag confuses any of these models.
  [ADJACENT consistency checklist, endorsed for Flash by the same logic] [OFFICIAL tags]

### 6.3 Rhythm and groove descriptors

Groove words are high-value because they specify *how* the rhythm section plays, not
just tempo:

- Shuffle/swing: `shuffling drums`, `swung hats`, `brushes`, `walking bass`
- Drive: `four-on-the-floor kick`, `driving eighth-note bass`, `palm-muted chug`
- Space: `half-time chorus`, `sparse rim clicks`, `kick drops out in verses`
- Syncopation: `syncopated piano stabs`, `offbeat guitar skank`, `broken-beat hats`

Examples lean on exactly these verbs (walking bass, brushed/stripped verses, half-time
bridges). [EXAMPLES] A bare `groovy beat` or `catchy rhythm` has no motor definition and
regresses to generic pop pulse. Prefer groove + tempo field over tempo alone. [INFERENCE]

### 6.4 Tempo, key, meter

- Caption hint: at most one number (`96 BPM`), consistent with genre norms and with the
  `bpm` field if set. Contradictory pairs (“slow, high-energy dance track”, “174 BPM
  lullaby”) are explicitly warned against. [OFFICIAL]
- Fields: `bpm` (0.08–300 accepted by the Flash validator; musical common sense is
  roughly 50–180), `keyscale` spelled like `"B♭ major"` / `"F# minor"`, `timesignature`
  as beats per bar (`3`, `4`, `6`). Values are written into the plan before the model
  continues, so later stages follow them. [OFFICIAL] [CODE options.py]
- ACE-Step 1.5 adds a useful calibration: treat BPM/key/meter as anchors with sampling
  spread, common keys/tempos are stable, extreme values have thin training data.
  [ADJACENT] Plan on reading the reported plan (`metadata` event / `acemusic show`)
  to verify what tempo/key the planner actually chose. [OFFICIAL]

### 6.5 Vocal persona, gender, range, language

Write four things in one slot: **language + gender/register + manner + behaviour**:

`female Russian alto, breathy intimate verses, belted open chorus`
`male English tenor, raspy chest voice, restrained verses, soaring final chorus`
`soft female vocal, close-miked whisper` / `gospel choir backing` [OFFICIAL examples]

- Gender/register words are the most common vocal controls in the examples
  (female in 45 captions, standalone male in 78, explicit duet in 9). [EXAMPLES]
- Manner words (breathy, raspy, belted, whispered, falsetto, spoken) change delivery
  more than adjectives like “beautiful voice”. Range behaviour (“verses low and close,
  chorus jumps to belted head voice”) is stronger still — phrase it as audible contrast,
  not as note names. [INFERENCE]
- Duet/counterpart writing must say who sings when (“male verse, female chorus hook,
  unison final chorus”) or the planner will blur the allocation. [EXAMPLES pattern]
- One vocal slot per track by default. The local `neuraldeep.py` guard already enforces
  a canonical suffix; the prompt-side fix is to generate that slot correctly the first
  time (see checklist §13). [CODE]

### 6.6 Mood — always with a referent

Mood belongs in the caption, ordered after voice/instruments in official guidance.
[OFFICIAL] The engineering rule: **mood word + mechanism**:

| Weak (slop) | Specific (mechanism) |
|---|---|
| `emotional, beautiful ballad` | `melancholic ballad: minor-key piano, breathy alto, half-time drums` |
| `amazing energetic song` | `driving rock: distorted rhythm guitars, live-room drums, shouted gang chorus` |
| `catchy happy pop` | `bright pop: bouncing bass, hand-claps, stacked hook harmonies at 105 BPM` |
| `epic cinematic` | `wide orchestral ballad: strings swell, solo cello answers vocal in bridge` |

Frequency check in the examples: `emotional` appears in 39/200 captions, `powerful` and
`soaring` in 40 each, `cinematic` 24, `lush` 28, `catchy` 19 — but `beautiful` only 4
and `amazing` 1. The successful corpus uses scale/dynamics words attached to musical
events (“soaring chorus”, “powerful final chorus”), not bare praise. [EXAMPLES]
ACE-Step 1.5’s dimension table likewise pairs emotion words with style/instrument/
timbre slots rather than using them alone. [ADJACENT] [INFERENCE]

### 6.7 Production, mix, loudness descriptors

- One or two production cues maximum: recording character (`lo-fi`, `live recording`,
  `studio-polished`, `bedroom pop`), space (`dry intimate mix`, `wide spacious chorus`),
  or signature process (`vinyl crackle`, `gated reverb drums`, `tape saturation`).
  [OFFICIAL] [ADJACENT texture words: warm, crisp, airy, punchy, raw]
- Texture adjectives are useful precisely because they bias timbre/mix tendencies;
  keep them tied to a source (“warm analogue synths”, “crisp brushed drums”), not floating.
  [ADJACENT]
- **Loudness caveat:** Flash exports are loudness-matched to −16 LUFS with soft clipping;
  live streaming is unnormalized. Caption words like “loud/compressed” therefore shape
  internal density and feel, not final delivered loudness. Ask for *density and drive*
  (“dense wall of rhythm guitars”, “open dynamic range, quiet verses”) rather than
  promising LUFS outcomes. [CODE backend README] [INFERENCE]
- **Sparse vs dense is a mix decision:** state it with section scoping (“sparse piano
  verses, dense full-band choruses”) instead of a global `dense mix` tag. Global density
  words without scoping are a top soup trigger. [INFERENCE]

### 6.8 Arrangement dynamics and section cues

The caption should contain **one arc sentence**: start state → turning point → end state
(“toe-tap verses build to full line-dance final chorus”). [EXAMPLES] [OFFICIAL]

Fine-grained section control belongs in lyric tags with a short dash note:

```
[Verse 1 - Fingerpicked Guitar, Close Female Vocal]
[Pre-Chorus - Piano Stabs, Snare Build]
[Chorus - Full Band, Stacked Harmonies, Belted Lead]
[Bridge - Stripped Back, Bass and Vocal Only, Half-Time]
[Guitar Solo - Twangy Telecaster Lick]
[Outro - Piano Fades, Voice Alone]
```

Official rules: dash notes are how training lyrics were tagged and “the most direct way
to shape each part”; tag-only sections are instrumental passages; repeated choruses must
be written out each time (the model does not repeat a chorus written once); instrumental
tracks can be pure tag structures. [OFFICIAL] ACE-Step 1.5 adds the restraint warning:
do not stack many tags (`[Chorus - anthemic - stacked - high-energy - powerful - epic]`
is explicitly “not recommended” — tag content may be sung as lyrics, and instruction
overload degrades effect). Keep dash notes to 1–3 audible facts. [ADJACENT]

Also note the delivery distinction: if ace-radio sends empty lyrics (its fallback does),
Flash writes its own lyrics from the caption — so in that mode the caption’s arc sentence
carries even more weight, and section shaping is surrendered to the planner. [CODE server.py]

---

## 7. Negative constraints: do “no …” clauses help or hurt?

There is **no negative-prompt field** in Flash. Everything is positive conditioning text
fed to a planner LM and then to a DiT. [CODE options.py] Official Flash prompting docs
never recommend `no …` clauses; they warn against contradictions instead. [OFFICIAL]

Evidence assembled:

- In the 200 built-in captions, only 7 contain `no/not/never` at all, and `no vocals`
  appears once — despite 40 instrumental examples, which mostly rely on empty/tag-only
  lyrics plus the word `instrumental`. Absence-by-construction beats prohibition.
  [EXAMPLES]
- Local house rule (pre-existing, consistent with the above): negative genre lists are
  banned because the model reads the listed genres as tags and blends them; the sole
  permitted negation is `instrumental, no vocals`. [CODE ace-radio caption_tags.md]
- Mechanism [INFERENCE]: a DiT/latent model has no “un-condition” pathway for caption
  text (CFG guidance defaults to 1.0 / “no guidance” in the evaluated recipe [CODE]),
  and a planner LM may copy negated genre nouns into the plan caption, after which the
  DiT conditions on them positively. Negation is therefore at best weak and at worst
  sign-flipping.

Practical replacements (positive alternatives):

| Intent | ❌ Negative form | ✅ Positive form |
|---|---|---|
| No rap in a pop song | `pop, no rap, no hip-hop` | `modern pop, sung hook melody, live drums, piano and bass guitar` |
| No screaming | `ballad, no screaming` | `tender ballad, soft breathy vocal throughout, muted brushed drums` |
| No EDM drop | `rock, no electronic drop` | `guitar-led rock, live rhythm section only, organ swells in bridge` |
| No choir | `folk, no choir` | `solo singer-songwriter, single voice with fingerpicked guitar` |
| Instrumental | `instrumental, no vocals, no singing, no choir, no lyrics` | `instrumental` in caption + empty/tag-only lyrics (add `no vocals` only if the pipeline requires an explicit marker) |
| No autotune/robot voice | `natural voice, no autotune` | `raw live vocal, audible breath, room reverberation` |

Exception handling: if a single `no vocals` marker is needed by a surrounding system
(the ace-radio `neuraldeep.py` guard appends `instrumental, no vocals, no singing` for
instrumental tracks [CODE]), keep exactly that canonical pair and add nothing else
negative. Test before generalising: compare same-seed renders with/without any proposed
negation and inspect the plan caption. [INFERENCE]

---

## 8. Avoiding slop words and “cinematic soup”

Slop has a recognisable shape: praise adjectives + scale adjectives + space/reverb words,
with no instrument, groove, voice or arc underneath. The DiT renders the average of
everything it associates with those words — pads, strings, big reverb, slow build —
hence the familiar “cinematic soup” sound.

Detection (measured frequencies in the good corpus, §6.6): the risk words are not banned
words; they are **unattached** words. `powerful` works when attached to a chorus/band;
`soaring` works when attached to a vocal or string line; `cinematic` (24/200) usually
rides on an otherwise concrete caption. The failure mode is a caption that is *mostly*
unattached praise. [EXAMPLES] [INFERENCE]

Soup amplifiers to ration (one per caption, scoped to a section):

- `cinematic`, `epic`, `atmospheric`, `lush`, `huge`, `massive`
- `pads` (43/200 captions — common, and the fastest route to wallpaper), `strings`
  (40/200), `reverb` (16/200): each needs a role and a section (“pads bloom only in the
  final chorus”, “dry close vocal, no hall reverb in verses”).

Antidotes:

1. Replace each praise word with its mechanism (§6.6 table).
2. Cap praise/scale adjectives at ~2 per caption unless attached to a named event.
3. Force one “human” detail the average lacks: room sound, breath, bass slide,
   call-and-response, stop-time hit, tempo-feel word (shuffle/swing). Human-perceived
   specificity comes from performance/production fingerprints, not from adjectives.
   [INFERENCE]
4. Keep lyrics concrete too: ACE-Step 1.5’s anti-slop lyric list (adjective stacking,
   mixed metaphors, blurred section boundaries, breathless lines) transfers directly;
   Flash’s own docs likewise demand singable, similar-length lines and written-out
   repeats. [OFFICIAL] [ADJACENT]

---

## 9. Multilingual captions: Russian lyrics vs English lyrics

Safest combination (official): **English description + lyrics in the song’s language.**
Training captions are mostly English. [OFFICIAL]

How language actually reaches the audio stack [CODE conditions.py]:

- The LM detects language from the lyrics and writes it into the plan (`language` field).
- The DiT lyric prompt is `# Languages\n{<one code>}`. If the plan provides a valid
  first code, it is used; `zxx` means instrumental (no words outside section tags);
  otherwise the lyrics’ language is identified automatically among 50 training
  languages (including `ru` and `en`). Romanized lyrics (e.g. romaji) cannot be
  reliably distinguished — a documented limitation.
- A request-level `language` field (`"ru"`, `"en"`, …) writes the code into the plan
  directly and removes guesswork. It is validated as a 2–3 letter code. [CODE options.py]
- The caption’s language does **not** set the DiT language line. Writing
  “female Russian vocals” in an English caption is a vocal-persona cue (accent/timbre
  expectations for the planner), while `language: "ru"` + Russian lyric text is what
  pins sung language. Use both, for different jobs. [INFERENCE from CODE]

Local evidence: all 7 Russian-language built-in examples (`language: "ru"`) have
fully English captions (100% ASCII), and none of them contains the word “Russian” —
language is carried by the lyrics (+ plan), while the caption carries genre/voice/
instruments in English. [EXAMPLES] This validates the English-caption rule and shows
the explicit “Russian vocals” tag is belt-and-braces persona wording, not the mechanism.

For NeuralDeep prompt design:

- Instruct: caption always in English; vocal slot says
  `female Russian vocals` / `male Russian vocals` (or English equivalents) for persona;
  lyrics strictly in the target language; never mix languages inside the caption except
  proper instrument/genre names.
- If the serving layer is ever extended to send request fields, send `language: "ru"`
  for Russian tracks and `"en"` for English tracks, and leave instrumental language
  unset with empty/tag-only lyrics. (Current `server.py` sends neither field — see §2.)
  [CODE] [INFERENCE]

---

## 10. Title / topic specificity and theme seeding

Important mechanical fact: **Flash has no title input.** A session takes caption, lyrics
and settings; the library title defaults from the caption. In ace-radio, the
NeuralDeep-generated `title` is display metadata only — it is not posted to AceMusic
(the payload contains caption/lyrics/duration/settings [CODE server.py]).

Therefore topic/title specificity affects Flash only through two upstream channels:

1. **NeuralDeep idea generation:** a concrete theme seed (`"Night highway, headlights
   carving lane markings from darkness"` — local `themes.json` style) produces concrete
   lyrics, whose imagery and section tags then shape arrangement via the lyric channel.
   Vague seeds (“a song about love”) produce vague lyrics and generic tag notes.
   [CODE themes.json pattern] [INFERENCE]
2. **Deliberate caption folding:** if a scene detail is meant to sound, it must be
   translated into audible terms inside the caption (“night-drive synthwave: pulsing
   bass, gated drums”) — the title text itself is never heard by the model. [INFERENCE]

Local assets already encode this correctly: `themes.json` pairs concrete RU/EN topic
lines per goal/genre with short title seeds, and `presets.py`/`neuraldeep.py` use them
as generation seeds rather than as Flash input. Keep that separation; invest specificity
in (a) the topic seed for lyric quality and (b) audible translation in the caption.
When a title seed falls back to generic fragments (“evening air”, “warm wave”), expect
generic lyrics — prefer the concrete topic lines when available. [CODE] [INFERENCE]

---

## 11. Before / after rewrites (all invented)

Left: typical generic/slop caption (the failure being fixed). Right: engineered caption
using the slot order in §3. Settings notes show where fields beat words. Lyric-tag
examples are included where section cues belong.

### 1. Generic pop ballad → specific Russian-language ballad

- BEFORE: `emotional beautiful pop ballad, catchy, amazing female vocal, piano, strings`
- AFTER: `modern pop ballad, 72 BPM hint, intimate verses with close breathy female
  Russian alto over fingerpicked acoustic guitar, chorus opens with piano chords,
  brushed drums and stacked harmonies, melancholic minor-key lift, final chorus adds
  cello counter-melody, warm dry studio mix`
- Why: subgenre + tempo hint + voice (language/register/manner) + instrument roles by
  section + mood-with-mechanism + scoped texture (cello only at the end) + production.

### 2. Tag-soup rock festival → one core with roles

- BEFORE: `rock pop jazz metal edm synthwave epic powerful amazing, male and female
  vocals, guitars drums bass synth orchestra, catchy`
- AFTER: `energetic guitar rock, driving eighth-note bass and live-room drums,
  palm-muted rhythm guitars in verses, open power-chord chorus, male English baritone,
  gritty verses and belted gang-vocal chorus, confident forward-moving mood,
  bridge strips to bass, drums and vocal before final chorus`
- Why: one anchored genre; groove defined; instruments assigned per section; single
  vocal persona with behaviour; arc sentence. No genre salad, no stacked praise.

### 3. Cinematic soup → concrete orchestral colour

- BEFORE: `epic cinematic emotional soundtrack, lush strings, pads, huge reverb,
  beautiful, powerful, soaring`
- AFTER: `orchestral pop ballad, solo piano and cello open alone, strings enter only
  in the second verse, timpani swells under the final chorus, female English mezzo,
  clear unhurried delivery, intimate verses widening to a full-orchestra finale,
  dry vocal upfront, hall resonance reserved for the last chorus`
- Why: soup words replaced by entries/timing; reverb scoped instead of global;
  density becomes an arc.

### 4. Negative-heavy instrumental → positive construction

- BEFORE: `instrumental, no vocals, no singing, no choir, no drums, no bass,
  no synths, no rap, ambient piano loop`
- AFTER: `instrumental ambient piano, sparse felt-piano notes with soft tape echoes,
  bowed vibraphone swells in the middle section, no sung melody lines in the lyric
  structure` — and, operationally: caption `instrumental ambient piano, felt piano,
  bowed vibraphone, slow evolving dynamics` with **empty or tag-only lyrics**
  (`[Intro - Piano Solo] [Swell - Vibraphone] [Outro - Piano Fades]`).
- Why: absence is built by lyric emptiness [CODE], not by prohibition lists; the one
  remaining texture cue is scoped and audible.

### 5. Negative genre list on a vocal track → positive anchor

- BEFORE: `pop song, not rock, not metal, no rap, no screaming, nice female voice,
  electronic beats, emotional`
- AFTER: `bright modern pop, bouncy synth bass and crisp hand-claps, clean electric
  guitar chops, female English vocal, smiling clear delivery, sunny major-key hook,
  tight harmony stacks on the chorus, polished pop mix with dry verses and wide chorus`
- Why: the banned genres are never named; “no screaming” becomes a stated soft delivery;
  “emotional” becomes function words (smiling, bright, wide).

### 6. Artist imitation → era sound fingerprint

- BEFORE: `song in the style of a famous 1980s pop-rock band, amazing guitar solo,
  epic stadium sound`
- AFTER: `1980s arena pop-rock, rhythmic synth-piano drive, clean chorus guitars,
  tight gated-reverb drums, confident male tenor, big stacked harmonies, polished
  analogue studio production, melodic guitar solo over the bridge`
- Why: every artist trait is translated into audible fingerprint (era + genre +
  instruments + production). This is the official “describe the sound” rule. [OFFICIAL]

### 7. Washed lo-fi focus track → controlled density

- BEFORE: `lofi chill beats, relaxing, dreamy, soft, beautiful chords, smooth`
- AFTER: `lo-fi hip-hop instrumental, dusty Rhodes chords, soft vinyl crackle under
  the groove, muted kick and brushed snare, warm round bass, steady unhurried pulse,
  sparse arrangement with space between hits, mix stays low-density throughout`
- Why: “relaxing” becomes tempo-feel + drum treatment + bass shape + density contract.
  For focus/sleep goals this density sentence is the most important clause in the caption.

### 8. Everything-loud metal → role allocation

- BEFORE: `metal, heavy, brutal, epic, fast drums, screaming vocals, huge guitars,
  orchestra, choir, synths, amazing solo`
- AFTER: `progressive metal, palm-muted verse riffs over tight double-kick pulse,
  clean arpeggiated guitar breaks between verses, twin-guitar harmony solo in the
  bridge, clear male tenor verses opening to a belted chorus, orchestral strings
  scoped to chorus swells only, dry aggressive mix with dynamic quiet breaks`
- Why: density is allocated by section (strings “only” in choruses); vocal delivery
  contrasts verse/chorus; “epic/brutal” replaced by playing techniques.

### 9. Multilingual done right (Russian lyrics, English caption, explicit field)

- BEFORE (caption): `русская эмоциональная песня про любовь, красивый женский вокал,
  фортепиано` (Russian caption, bare praise — planner/DiT get neither language pin nor
  audible detail)
- AFTER (caption, settings): caption `intimate Russian pop ballad, close female alto,
  breathy verses over fingerpicked guitar, piano and brushed drums enter at the chorus,
  tender minor-key mood, final chorus adds soft harmony stacks` +
  `language: "ru"` + fully Russian lyrics with dash notes
  (`[Chorus - Piano and Drums Enter, Harmony Stacks]`, …).
- Why: English caption for planning/rendering [OFFICIAL]; `language: "ru"` pins the
  DiT language line [CODE]; persona phrase keeps timbre intent; section tags carry the
  arrangement change. (The local pipeline currently cannot send `language:` — see §2 —
  in which case Russian lyrics alone still pin the language via plan/identification.)

### 10. Theme seed that sounds → audible scene translation

- BEFORE (seed + caption): title/seed `Night Drive Through the City`, caption
  `night drive song, synthwave vibes, cool, catchy, driving`
- AFTER: seed the lyrics with the concrete scene (wet asphalt, lane markings, dashboard
  glow — one image system), caption:
  `synthwave night-drive, pulsing analog bassline, gated drums, arpeggiated synths,
  male English tenor, restrained verses opening to a wide neon chorus,
  nostalgic 1980s sheen, steady forward motion in every section`
- Why: the title itself is inaudible to Flash (§10); the scene tunes the lyric
  metaphors, while the caption translates “night drive” into bass/drum/synth behaviour
  and an arc.

### 11. (Bonus) Groove vagueness → motor definition

- BEFORE: `chunky groovy beat, funky bassline, danceable`
- AFTER: `funk-pop, syncopated slap-bass sixteenth-note groove, tight wah guitar
  chops on the offbeat, crisp rim-click drums, bright horn stabs answering the vocal,
  playful major-key mood, horn breaks scoped to chorus tails`
- Why: “groovy/funky/danceable” becomes subdivision, articulation and role placement.

---

## 12. Reusable caption template for NeuralDeep prompt design

Use in the idea-generation prompt (values filled per track; brackets are instructions
to the generating LLM, never sent to Flash):

### 12.1 Compact one-line form (fits the current ace-radio tag-line discipline)

```
{1 subgenre + era fingerprint}, {groove engine}, {lead instrument + role},
{second instrument + role}, {scoped colour instrument}, {vocal slot},
{mood + audible mechanism}, {arrangement arc}, {one production cue}[, {BPM} BPM hint]
```

Target ≈ 220–380 characters for vocal tracks, ≈ 150–280 for instrumentals/ambient.
Keep the vocal slot canonical and singular, e.g.:

- `female Russian alto, breathy verses, belted chorus`
- `male English tenor, raspy verses, soaring final chorus`
- `instrumental` (+ empty/tag-only lyrics; add `no vocals` only if required)

Filled example (invented):

```
indie folk road ballad, fingerpicked acoustic guitar carries verses, soft piano
answers at line ends, brushed drums enter only in choruses, warm female English alto,
unhurried delivery, hopeful mood from major-key lift in the final chorus, campfire-close
dry mix widening slightly at the end
```

### 12.2 Paragraph form (standalone Flash use, when prose is allowed)

```
{Subgenre} track: {rhythm section behaviour}. {Lead instrument} {role};
{colour instrument} {scoped role}. {Vocal persona + behaviour}. {Mood mechanism}.
{Arc sentence}. {Production fingerprint}.
```

### 12.3 Settings that beat words (send as fields when the client supports them)

| Decision | Field | Notes |
|---|---|---|
| Exact tempo | `bpm` | Overrides plan tempo; keep any caption BPM hint consistent |
| Key colour | `keyscale` | `"F# minor"`, `"B♭ major"` spelling |
| Meter | `timesignature` | Beats per bar (`3` for waltz feel, `6` for swing feel) |
| Length | `duration` | Seconds; otherwise lyrics length drives plan duration (min 30 s) [OFFICIAL] |
| Sung language | `language` | `"ru"` / `"en"` code; pins plan + DiT language line |
| Verbatim DiT caption | `plan_caption` (+ `plan_caption_prompt`) | Bypasses planner rewrite; ≤ 2048 chars [OFFICIAL API] |

### 12.4 Hard rules to encode in the generating prompt

1. Caption in English only, one line, no markdown, no placeholders, no explanations.
2. Slot order §3; every mood/praise word must attach to an audible mechanism.
3. At most ~2 unattached scale/praise adjectives (`epic/cinematic/powerful/soaring/…`);
   zero bare `amazing/beautiful` without a referent.
4. No negation lists. Only permitted negation: `instrumental, no vocals`.
5. Exactly one vocal slot (or `instrumental`); language named in the slot for vocal tracks.
6. 3–5 carrier instruments with roles; colour instruments scoped by section.
7. One groove definition (subdivision/articulation), one arc sentence, one production cue.
8. No artist names; eras only as sound fingerprints. No contradictions (tempo vs energy,
   instrumental vs sung lines, caption vs lyric tags).
9. Lyrics: section tags with short dash notes (1–3 audible facts), repeated choruses
   written out, singable similar-length lines, strictly target language.

---

## 13. Quality checklist (pre-send, post-plan, post-listen)

Pre-send (caption text):

- [ ] English, one intended subgenre + era-by-sound; no artist names.
- [ ] Groove defined (shuffle/swing/half-time/four-on-the-floor/syncopation…).
- [ ] 3–5 carrier instruments, each with a role verb; colour scoped by section.
- [ ] Single vocal slot: language + register + manner + verse/chorus behaviour
      (or `instrumental` with empty/tag-only lyrics).
- [ ] Mood words carry mechanisms; ≤ ~2 unattached praise/scale adjectives.
- [ ] One arc sentence (start → turn → end); density stated per section, not globally.
- [ ] One production cue; no promised loudness/LUFS outcomes.
- [ ] Zero negative genre lists; only sanctioned negation is `instrumental, no vocals`.
- [ ] Tempo hint (if any) agrees with genre and with `bpm` field; no slow+high-energy clash.
- [ ] Length in target band (§12.1); caption+lyrics well under 4096 chars.

Consistency (lyrics ↔ caption ↔ fields):

- [ ] Lyric dash-tags agree with caption instruments/voice/energy (no violin-caption vs
      guitar-solo-tag conflicts).
- [ ] Sections that change density/voice say so in tags; choruses written out each time.
- [ ] `language` matches lyric language (`"ru"`/`"en"`); instrumental leaves it unset
      with tag-only lyrics.
- [ ] If exact tempo/key/meter matter, they are fields — not adjectives.

Post-plan (before judging audio):

- [ ] Read the plan (`metadata`: bpm, caption, duration, keyscale, language,
      timesignature). If the rewritten caption dropped the voice/groove/arc, fix the
      user caption or supply `plan_caption`.
- [ ] Try 2–4 seeds before rewriting a nearly-right prompt. [OFFICIAL]

Post-listen (triage):

- [ ] Wrong genre balance → strengthen core subgenre words; remove competing nouns.
- [ ] Soup/wallpaper → cut pads/reverb/global-density words; scope colour to sections.
- [ ] Wrong voice → fix the single vocal slot (register/manner), check duet allocation.
- [ ] Flat arrangement → add arc sentence + dash-note density changes per section.
- [ ] Rushed/unsung lyrics → shorten lines, match lyric amount to duration. [OFFICIAL]

---

## 14. What not to over-claim

- No controlled A/B listening study was run for this document; quantitative claims are
  limited to corpus statistics and code behaviour. Specificity/dose recommendations are
  [INFERENCE] anchored in official guidance and corpus medians — validate with same-seed
  seed-batches per genre before freezing house rules.
- Community web search was degraded during research (one engine blocked, another
  returned irrelevant regional results); official Flash docs, installed code and the
  built-in example corpus were therefore used as primary evidence, with ACE-Step 1.5
  official tutorial material as explicitly-labelled adjacent evidence. One widely-linked
  community prompting guide (Ambience AI) could not be fetched (HTTP 403) and no claims
  are based on it. [UNVERIFIED — not relied upon]
- Flash GitHub issues searched for caption/negative-prompt practice showed no dedicated
  negative-prompt discussion; issue-level reports confirm instead that plan/score
  adherence is probabilistic (e.g. cover-from-score fidelity varies by run). Spend effort
  on plan inspection and seed triage rather than on prohibition lists.
  (https://github.com/ACE-Music/ACE-Music-V1-Flash/issues/40)

---

## 15. Sources

Official ACE Music V1 Flash:

- Prompting guide (description forms, slot order, anti-artist-reference, contradictions,
  section tags, settings-as-overrides, checklist):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/PROMPTING.md
- HTTP API (`caption`, `lyrics`, `bpm`, `keyscale`, `timesignature`, `language`,
  `duration`, `plan_caption`, `plan_caption_prompt`, plan preview workflow):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
- Architecture/how-it-works (plan → optional ABC → music tokens → DiT):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md
- Covers (describe new style/voice/instruments only):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/COVER.md
- Repository overview, examples, plan editing (`acemusic plan`, `--plan-caption`):
  https://github.com/ACE-Music/ACE-Music-V1-Flash
  and bundled skill: https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/skills/acemusic/SKILL.md
- Model card: https://huggingface.co/ACE-Music/ACE-Music-V1-Flash

Adjacent ACE family (labelled [ADJACENT] wherever used):

- ACE-Step 1.5 tutorial (caption dimensions, specificity/granularity, conflict handling,
  lyric temporal script, tag-stacking and consistency warnings, metadata-as-anchor):
  https://github.com/ACE-Step/ACE-Step-1.5/blob/main/docs/en/Tutorial.md
- ACE-Step 1.0 README (comma-tag UI tradition):
  https://github.com/ace-step/ACE-Step
- Community resource index (discovery only; linked guide unfetchable at research time):
  https://github.com/ace-step/awesome-ace-step

Local code/data (conditioning behaviour and corpus statistics):

- Runtime under `C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\venv\Lib\site-packages\acemusic\`
  — `lm\contract.py` (4096 budget, prompt shape), `lm\stages.py` (plan fields/order,
  plan_caption handling), `lm\conditions.py` (DiT caption/metas + language line),
  `options.py` (field validation, 2048 plan_caption cap), `backend\README.md`
  (−16 LUFS export), `data\examples.json` (200-caption statistics).
- Radio layer under `C:\Users\uuk\.config\acemusic\ace-radio\` — `server.py` (payload
  fields actually sent), `neuraldeep.py` (idea prompt + vocal-tag guard),
  `presets.py`, `content\themes.json` (goal/genre seeds), `content\caption_tags.md`
  (pre-existing one-line/anti-negation house rules).
