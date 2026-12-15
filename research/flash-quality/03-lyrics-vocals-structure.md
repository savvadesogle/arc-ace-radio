# 03 — Lyrics, vocals and song structure for ACE Music V1 Flash

**Scope:** how lyrics, vocal direction and song structure should be written so sung
output sounds natural and musical in Russian, English and instrumental tracks.
**Mode:** research only. No app code or presets were changed to produce this file.

> **How to read the labels**
> - **[OFFICIAL-Flash]** — stated in the Flash prompting/API docs, model card, or
>   the shipped Flash code (`contract.py`, `stages.py`, `options.py`).
> - **[OFFICIAL-ACE-Step]** — stated by the predecessor ACE-Step project (paper,
>   repo, maintainer issue replies). Useful context; *not* a guarantee for Flash.
> - **[LOCAL]** — observed in this radio's code/data (`ace-radio/`).
> - **[INFERRED]** — reasoned from the above plus general singing/phonology
>   practice. Treat as a starting budget to validate by listening, not as a
>   documented model rule.

---

## 1. How lyrics actually flow in Flash (and in this radio)

### 1.1 Flash: caption + lyrics → plan → (score) → music tokens → audio

- **[OFFICIAL-Flash]** The language model receives exactly two blocks:
  `# Caption\n{description}\n\n# Lyric\n{lyrics, each line stripped}`.
  It then writes a **plan** — tempo (bpm), key, metre, duration, language and its
  own restatement of the caption — then an optional ABC score, then music tokens.
  “Everything after the plan follows the plan.” Source:
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/PROMPTING.md
- **[OFFICIAL-Flash]** Code: `prepare_user_prompt()` in
  `acemusic/lm/contract.py` builds that prompt, strips each lyric line, replaces
  empty/tag-only lyrics with `[Instrumental]`, and truncates the whole prompt at
  **4,096 characters**. `validate_options()` in `acemusic/options.py` rejects
  `len(caption)+len(lyrics) > 4096` up front.
- **[OFFICIAL-Flash]** In `acemusic/lm/stages.py` (`run_stages`), request-given
  `bpm / keyscale / timesignature / language / duration` are **forced into the
  plan** in plan-field order (`PLAN_FIELDS = bpm, caption, duration, keyscale,
  language, timesignature`) via `given_plan_prefix()` — the model must retain
  them or the plan stage retries. With no given duration, the plan’s own duration
  is used, floored at **30 s** (`MIN_AUTOMATIC_DURATION_SECONDS`) and capped at
  **600 s** (`MAX_DURATION_SECONDS`). Music tokens are budgeted at **25/s**.
- **[OFFICIAL-Flash]** The model **detects the vocal language from the lyrics**
  and writes it into the plan; about 30 languages are supported. The API also
  accepts an explicit `language` code (e.g. `"en"`, `"ko"`, 2–3 letters in
  `options.py`), “written into the plan” — see §9 and
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
  (“Make a song” table: `language` … “The vocal language as one code such as `en`
  or `ko`, written into the plan”).

### 1.2 This radio: NeuralDeep idea → server payload

- **[LOCAL]** `ace-radio/neuraldeep.py` asks an LLM for `{title, caption, lyrics}`
  JSON (caption = single-line English tags; lyrics = `[Intro]/[Verse]/[Chorus]/
  [Bridge]/[Outro]` in the target language only). Its current system prompt fixes
  **one compact shape regardless of duration**: “1 short intro quatrain, verse
  8 lines, chorus 4–6 lines, bridge 4 lines, outro 2 lines (about a 2–3 minute
  song)”, `MAX_TOKENS = 1100`, temperature 0.85. Offline fallback templates in the
  same file build ~16 sung lines from shuffled pools.
- **[LOCAL]** `ace-radio/server.py` (`fallback_idea`) deliberately sends
  **empty lyrics for vocal tracks** when NeuralDeep is unavailable (“a half-baked
  template produces crooked text. … AceMusic still writes its own lyrics from the
  caption/genre/lang”), relying on a caption language hint
  (`Russian language` / `English language`).
- **[LOCAL]** The generation payload in `server.py` currently sends
  `caption, lyrics, abc:false, music:true, duration (default 120 s from
  `presets.py` DEFAULT_SETTINGS), seed, sampler, steps, redo…` — it does **not**
  currently send `language`, `bpm`, `keyscale` or `timesignature`. So today the
  plan language is chosen by the model from the lyrics text (or caption hint when
  lyrics are empty). See §9.3 for the implication; fixing that is an app change
  and out of scope here.
- **[LOCAL]** Caption recipe is documented in `ace-radio/content/caption_tags.md`:
  one English comma-tag line, `<genre>, <BPM>, <instruments>, <energy>, <vocal>`,
  exactly one vocal slot or `instrumental, no vocals`, no genre-negation lists.
  Genre BPM ranges and per-goal shifts live in `ace-radio/content/themes.json`
  (e.g. pop 98–115, rock 115–140, lofi 70–82, house 120–128, dnb 168–180,
  ambient 55–70). Narrative topics per goal/genre also live in `themes.json`;
  a large legacy line bank lives in `ace-radio/corpus/lyrics_bank.json` — its
  lines are long (often 12–18 words) and heavily templated; §5 explains why that
  style is risky for singing even though it reads fine on paper.

### 1.3 What the 200 built-in Flash examples look like (measured)

Measured locally over `acemusic/data/examples.json` (200 prompts: 50 en, 7 ru,
40 instrumental, rest other languages) — **[LOCAL measurement of OFFICIAL data]**:

| Measure | EN (n=50) | RU (n=7) | Instrumental (n=40) |
|---|---|---|---|
| Sung lines (median) | 48.5 | 50 | 0 |
| Sung words (median) | 324 | 198 | 0 |
| Sung chars excl. tags (median) | 1,612 | 1,063 | 0 |
| Sections incl. tag-only (median) | 11 (range 9–35) | 12 (9–16) | 8 (6–10) |
| Words per sung line: median / p90 / max | 7 / 10 / 21 | 5 / 8 / 13 | — |

Most-used tags: `[Chorus]` (405×), `[Outro]`, `[Intro]`, `[Verse 1]`, `[Verse 2]`,
`[Pre-Chorus]` (the counter split the hyphen, shown as “Pre”), `[Bridge]`,
`[Guitar Solo]`, `[Instrumental Break]`, `[Post-Chorus]`, `[Breakdown]`,
`[Final Chorus]`, `[Interlude]`. Vocal words inside lyric *tags* are common in the
examples (male 438, female 198, harmon* 150, choir 74, belt 40, duet 40, rap 33,
whispered 26, spoken 18, breathy 13, tenor 9, raspy 8, hoarse 3, vibrato 2);
in *captions* male/female/harmonies/choir dominate, while breathy/whisper/belt/
vibrato are rare (≤5 each). **[INFERRED]** Common-in-training phrasing is the
safer phrasing: prefer the frequent forms (“male lead”, “stacked harmonies”,
“female expressive vocal”) over exotic ones (“operatic soprano with vibrato”
never appears).

---

## 2. How much lyric fits a duration?

- **[OFFICIAL-Flash]** “The amount of lyrics and the number of sections drive the
  length of the song when no duration is given … at least 30 seconds. With
  `--duration`, write roughly as many lyrics as fit: a 3-minute pop song usually
  has two verses, a pre-chorus, two or three choruses and a bridge. Lyrics that
  do not fit the duration may be rushed or not all sung; lyrics that are too
  short leave long instrumental passages.” (PROMPTING.md, “Length”.)
- **[OFFICIAL-ACE-Step]** Maintainers report the same failure from the user side:
  frequent missed/skipped lines with uneven input; well-structured input with
  `[verse]/[chorus]` tags in 4-line groups usually performs better, and lyrics
  have a “singability” attribute independent of the prompt format.
  https://github.com/ACE-Music/ACE-Step/issues/6
- **[INFERRED]** The budgets below assume: the song is *sung* for roughly
  55–70% of its duration (the rest is intro/solo/breaks/outro), pop-like density
  at mid tempo, and the model actually sings everything written (repeat choruses
  verbatim — §3). Count **written** lines including every repeated chorus; that
  is what the model consumes. RU needs fewer words per line than EN for the same
  syllable count (examples: median 5 vs 7 words/line), because Russian words run
  longer — budget RU by **syllables**, not words.

### Budget table (written lyric, repeats counted)

| Target | Sections (written, in order) | Sung lines written | Unique sung lines | EN syllables total¹ | RU syllables total¹ | Lyrics chars² |
|---|---|---|---|---|---|---|
| **60 s** | Intro(tag-only or 2-line hook) · Verse 8 · Chorus 4–6 · Outro 2 | 14–18 | 10–14 | 130–175 | 120–160 | ~550–800 |
| **90 s** | Intro 2 · Verse 8 · Pre-Chorus 4 · Chorus 4–6 (×1, or ×2 short) · Outro 2 | 20–26 | 14–20 | 200–270 | 185–250 | ~800–1,150 |
| **120 s** (radio default) | Intro 2–4 · Verse1 8 · Pre 4 · Chorus 4–6 · Verse2 8 (short 4–8) · Chorus 4–6 again · Outro 2–4 | 32–42 | 22–30 | 320–430 | 290–390 | ~1,150–1,600 |
| **180 s** | Intro 4 · V1 8 · Pre 4 · Chorus 4–6 · V2 8 · Chorus 4–6 · Bridge 4 · Final Chorus 4–6 · Outro 2–4 (+1 instrumental break) | 44–58 | 28–38 | 450–600 | 410–540 | ~1,600–2,200 |
| **240 s** | As 180 s + Verse 3 or second Bridge/Post-Chorus, choruses ×3 | 58–74 | 34–46 | 600–800 | 550–720 | ~2,100–2,900 |

¹ Syllable totals are **[INFERRED]** from the sung-share assumption above at
~2.0–2.8 syllables/s while singing (ballad slower, rap in bursts faster).
Validate by ear; tempo shifts the budget (§2.1).
² Excluding section tags; caption + lyrics incl. tags must stay ≤4,096 chars
**[OFFICIAL-Flash]**. Keep the caption-tag line short (~120–180 chars locally)
so lyrics keep the room.

**Failure signatures.** Rushed/mumbled chorus, lines sung over each other, or the
last verse never sung ⇒ too much lyric for the duration. Long empty solos where
a verse should be, or a chorus that arrives at 70% of the track ⇒ too little.
Fix by adding/removing *whole sections*, not by stretching lines.

### 2.1 Line length vs BPM / genre

- **[OFFICIAL-Flash]** “Keep lines singable: lines of similar length within a
  section, and no very long lines. A line that is too long is rushed.”
- **[INFERRED]** Syllables-per-line targets (chorus lines; verses may run
  ~20% denser in rap only):

  | Tempo / feel | EN syll./line | RU syll./line | Notes |
  |---|---|---|---|
  | Slow ballad 55–75 BPM (sleep, chill ballad, chanson verse) | 6–8 | 6–8 | Long vowels, space between phrases; prefer open line-endings (§4). |
  | Mid pop/folk 76–100 BPM | 8–10 | 7–9 | The examples’ median zone; 4+4 syllable breathing inside the line is fine. |
  | Upbeat pop/rock 101–125 BPM | 7–10 | 7–9 | Shorten the *last* line of the chorus (hook lands early). |
  | Dance 118–130 BPM (house, party pop) | 5–8, mantra-like | 5–8 | Fewer unique lines; repetition carries it (§3). |
  | Rap verse 85–100 BPM (but 2 bars/line feel) | 12–16 in bursts, then a short hook line | 11–15 | Dense lines OK *only* with rap/spoken delivery tagged (§6); never in sung pop. |
  | DnB / fast 160–180 BPM | 4–6 sung hook syllables, or instrumental verse | 4–6 | At this tempo a melodic verse crowds; use hook/shout texture or no vocal verse. |

  Rule of thumb **[INFERRED]**: lines within one section should differ by at most
  ±2 syllables; the chorus should be the *shortest-lined* sung section.

---

## 3. Structure and repetition

- **[OFFICIAL-Flash]** “Number repeated verses (`[Verse 1]`, `[Verse 2]`) and
  repeat the chorus words where the chorus returns. The model sings what is
  written; it does not repeat a chorus you wrote once.” Sections without lines
  are instrumental passages, and their tags still shape the form (instrumentals
  can be pure tag lists).
- **[INFERRED]** Written form that survives generation best, by goal:

  - **60–90 s:** `[Intro(tag-only)] [Verse] [Pre-Chorus] [Chorus] [Outro]`.
    One chorus only; don’t waste a third of a short song on a bridge.
  - **120 s:** `[Intro] [Verse 1] [Pre-Chorus] [Chorus] [Verse 2] [Chorus] [Outro]`.
    Repeat the chorus **verbatim** (same words, same line breaks).
  - **180–240 s:** add `[Bridge]` before the final chorus and mark it
    `[Final Chorus]` if the last chorus should peak; add one tag-only
    `[Instrumental Break]`/`[Guitar Solo]` after the second chorus instead of a
    third verse when the story is already told.
- **Limited unique lines vs semantic repetition.** **[INFERRED]** For radio-length
  songs aim for chorus unique lines = 4–6, sung 2–3 times; verses carry the new
  information, the chorus must not. A chorus with 8+ unique lines gets summarised
  or dropped by the model (**[OFFICIAL-ACE-Step]** issue #6: missed lines with
  long/irregular input; 4-line groups fare better). If a chorus *must* vary,
  change only the last line (last-line variation) and keep lines 1–3 identical.
- **Pre-chorus** is the cheapest energy ramp: 2–4 short lines, rising rhythm,
  no hook words yet (save the title phrase for the chorus — §3.1).
  **[OFFICIAL-Flash]** examples use `[Pre-Chorus - …]` heavily (154×).
- Don’t write `[Chorus]` twice with different words and expect the model to treat
  them as “the same chorus, varied”. It will sing both — which reads as a second,
  weaker chorus. Variation belongs in verses.

### 3.1 Hooks and the title phrase

- **[INFERRED]** Put the title phrase (or its core 2–5 words) as chorus line 1,
  repeat it as the last chorus line, and let it appear 3–5 times per chorus in
  short songs, 6–10 times across a 180–240 s song (counting repeats). Example
  shape: line 1 = title claim, lines 2–3 = one concrete reason/image, last line =
  title claim again, shortened.
- Singability beats cleverness: hook lines should end on an open, stressed vowel
  sound the voice can sustain (§4), avoid ending the hook on a consonant cluster
  or an unstressed schwa syllable.
- **[LOCAL]** NeuralDeep currently generates the title *and* lyrics in one call
  with no explicit “title phrase must anchor the chorus” instruction — the
  constraints in §10 add it.

---

## 4. Rhyme, meter and prosody: RU vs EN

### 4.1 English

- **[INFERRED + phonology]** English stress is lexical and contrastive, and
  unstressed vowels reduce toward schwa
  (https://en.wikipedia.org/wiki/English_phonology). For singing: **stressed
  syllables should land on strong beats**, unstressed syllables must be
  squeezable between beats. Read the line aloud at the target BPM: if a natural
  reading puts stress on “the/and/to” mid-line, rewrite word order rather than
  hoping the model fixes it.
- Practical meter rules **[INFERRED]**: keep the same stress pattern per line
  position across the section (e.g. every chorus line starts stressed–unstressed
  or unstressed–stressed, consistently); avoid stress clashes (two stressed
  syllables back-to-back at slow tempo) and long unstressed lapses (4+ weak
  syllables in a row) in sung — not rapped — lines.
- Rhyme **[INFERRED]**: end lines on the stressed vowel + following sounds;
  slant rhyme on the stressed vowel is fine, rhyme on an unstressed ending
  (-ing, -er, -y) sounds weak when sung. Prefer slant/false rhyme over forcing a
  rare word that breaks stress.
- Orthography traps **[INFERRED]**: heteronyms (*read, live, wind, tear*),
  silent-letter words and numbers/dates. Write numbers as words (“twenty-five”)
  only if you want them sung; otherwise avoid them. Avoid apostrophe-heavy
  contractions in dense lines (*don’t, can’t, we’d’ve*) — they are sung, but each
  contraction is one syllable the budget must count.

### 4.2 Russian

- **[Phonology]** Russian has free, mobile lexical stress and strong vowel
  reduction in unstressed syllables: unstressed /o/→[ɐ]-like, /e/→[ɪ]-like
  after soft consonants, etc.
  https://en.wikipedia.org/wiki/Russian_phonology ;
  https://en.wikipedia.org/wiki/Vowel_reduction_in_Russian
  Consequence for lyrics **[INFERRED]**: the *spelled* vowel is not the *sung*
  vowel. Rhyme and “singable vowel” checks must use the stressed syllable;
  unstressed endings (-ого, -его, -тся) collapse toward schwa and make mushy
  line-endings. End sung lines on stressed open syllables where possible
  (…-а́, …-о́, …-у́, …-я́, …-й with a preceding stressed vowel).
- **Syllable counting (RU):** one vowel letter ≈ one syllable (а е ё и о у ы э ю
  я), with `й` after a vowel non-syllabic and `е/ё/ю/я` after vowels/consonants
  counting as one syllable with a glide. This matches the examples (RU median
  5 words/line ≈ EN 7 words/line at similar syllable counts).
- Stress **[INFERRED]**: Russian stress is movable, so *check every content word’s
  stress* and align stressed syllables to beats exactly as in §4.1; a line that
  reads naturally spoken but stresses the wrong syllable for the beat will sound
  “foreign” when generated. Minimal pairs that flip meaning by stress
  (за́мок/замо́к, му́ка/мука́) must be avoided in hooks.
- Consonant density **[INFERRED]**: Russian tolerates heavy clusters
  (взгляд, встре́тить, сча́стье) in speech, but sung generation smears them.
  In sung lines avoid: 3+ consonants in a row at phrase starts, clusters of
  hushing/soft consonants (щ, шч, жж) mid-hook, and repeated same-place
  consonants across word boundaries (…ст ст…). Prefer vowel-rich words in
  choruses (мама, небо, лето, дорога́ — open syllables).
- **Ё:** writing `ё` makes the stressed vowel explicit and costs nothing
  syllabically; inconsistent ё/e spelling of the same word inside one song is
  the risk, not ё itself. Pick one spelling per word per song. **[INFERRED]**
- Meter **[INFERRED]**: syllabo-tonic regularity (e.g. 8–9 syllables, stress on
  syllables 2-4-6-8-ish) sings most predictably; free-verse prose lines force
  the model to invent rhythm and are the top cause of “spoken over music” feel
  outside rap tags.

### 4.3 Punctuation, capitalisation, and other marks

- **[OFFICIAL-Flash]** Only these are documented: backing vocals/ad-libs in
  parentheses `(Aaaah-ah-ah)`, vocalisations written out (`Whoo-ee!`, `Na na na`),
  one phrase per line, no stage directions that are not tags, no numbering or
  emoji. Lines are stripped of surrounding whitespace before prompting.
- **[INFERRED / not documented]** There is **no official evidence** that ALL-CAPS,
  exclamation marks, or ellipses change sung loudness/intensity in Flash, and no
  evidence they are ignored for sure either — they are simply undocumented input
  surface. Conservative practice: normal sentence capitalisation, minimal
  end punctuation (the examples’ sung lines largely omit it), `!` only on true
  shouts/ad-libs, no `…` inside lines (write the vowelisation instead:
  `Aaaaah`), no `CAPS` hooks, no repeated letters beyond a singable held vowel
  (2–4 letters). If a test shows caps = shouting, that is a local finding to
  record, not a current fact.
- **Brackets are reserved:** only section tags `[…]` and parenthesised backing
  lines `(…)` are documented. Don’t put stage directions in parentheses expecting
  them *not* to be sung — documented behaviour is the opposite.

### 4.4 Tongue-twisters and dense lines — the singability test

- **[OFFICIAL-ACE-Step]** Maintainers explicitly name “singability”: lyrics a
  musician could improvise a melody to on first sight perform better; low-
  singability lyrics perform worse. https://github.com/ACE-Music/ACE-Step/issues/6
- **[INFERRED] QC procedure (use before generation):**
  1. **Read-aloud at tempo:** set a metronome/clap loop at the target BPM, speak
     each chorus line in rhythm. Any stumble = rewrite that line.
  2. **Syllable count per line** (§4.1/4.2 method); within-section spread ≤ ±2;
     chorus lines the shortest.
  3. **Stress audit:** mark stressed syllables; they should fall on beats 1/3
     (or syncopated off-beats only in rap).
  4. **Cluster audit:** flag lines with 3+ consonants adjacent in RU, or
     consonant-heavy clusters + weak syllables in EN; simplify the worst word.
  5. **Breath audit:** a sung line should be sayable in one breath at tempo;
     if you must breathe mid-line in the read-aloud, shorten the line.

---

## 5. Narrative: specific scene vs generic poetic soup

- **[LOCAL]** `themes.json` topics are the right granularity — one concrete
  scene per song (“Last lap around the track under the first rays of sun”,
  “Diary/letter in ten years”, “Thermos on the passenger seat”). The failure
  mode to avoid is the opposite: abstract noun soup (“dreams and stars and
  endless skies of our souls”) with no place, time, object or action. Such text
  gives the model nothing singable to anchor a melody to and tends to produce
  generic chanting. **[INFERRED]**
- **Beat rule [INFERRED]:** every verse line should contain at least one of
  {place, time, object, action, person} — ideally two. Chorus lines may go more
  abstract, but keep *one* concrete image from the verse so the song coheres.
- **Imagery tied to goal/genre:** workout = body/effort/count; drive = road/
  distance/dawn; focus = desk/task/paper; sleep = rain/moon/blanket; party =
  floor/friends/lights; romance = a named small gesture. Borrow the *scene
  nouns* from the goal/genre tables, not generic love/longing words. **[LOCAL
  topics, INFERRED rule]**
- **Clichés to cap [INFERRED]:** EN — “chasing stars/dreams”, “heart on fire”,
  “fly away”, “endless sky”, “we were born to…”; RU — «сердце в ритме», «звёзды
  над нами», «мы ловим свет», «до самого рассвета» as filler endings. Allow at
  most one cliché per song and never as two chorus line-endings. The legacy
  `lyrics_bank.json` leans on exactly these filler endings on nearly every line —
  another reason its lines are a style warning, not a template.
- **Meta-AI phrases — ban from lyrics [INFERRED, hard rule for generation]:**
  anything that talks about the song/generator/listener-as-user, e.g.
  “in this song”, “let this melody take you”, “press play”, “AI”, “generated”,
  “prompt”; RU equivalents «в этой песне», «эта мелодия», «нажми play». Also ban
  prompt-echo nouns (*synthwave, lo-fi, beat drop*) inside sung lines — genre
  words belong in the caption/tags, not in the singer’s mouth.
- **Person & tense consistency [INFERRED]:** pick 1st/2nd person and past/present
  per song and keep it; RU verb endings leak tense/person errors fast in
  continuation. One narrator, one addressee.

---

## 6. Vocal direction: caption slot + section tags

Vocal character is controlled in **two places** **[OFFICIAL-Flash]**:
(1) the caption (“Gender, register and manner: ‘soft female vocal’, ‘male tenor,
belted chorus’, ‘breathy whispered vocal’, ‘gospel choir backing’”), and
(2) per-section arrangement notes after the dash in tags
(`[Verse 1 - Whispered Female Vocal, Piano Only]`,
`[Chorus - Full Band, Stacked Harmonies]`). Use both, consistently.

### 6.1 Descriptor palette (use the common forms first)

| Dimension | Safer phrasings (seen in examples/docs) | Effect / risk |
|---|---|---|
| Gender (pick **one** per track unless duet) | `female … vocal(s)`, `male … vocal(s)`, `male lead`, `female lead` | **[LOCAL]** Radio rule: exactly one vocal slot; mixing genders accidentally produces duet artefacts. |
| Age / register | `young female vocal`, `mature male voice`, `male tenor`, `female alto`, `soprano` (rare) | **[INFERRED]** “tenor/alto” are concrete; “soprano” appears ~never in examples — expect less control. Avoid child voices unless explicitly wanted. |
| Timbre | `clear`, `warm`, `bright`, `smoky`, `hoarse`, `raspy`, `breathy`, `expressive` | `hoarse/raspy` documented in RU example caption (“A hoarse male voice”). `breathy` is documented but rare — pair with slow tempo. |
| Delivery | `belted chorus` / `belting`, `whispered vocal`, `spoken vocal`, `rap`, `sung`, `chanted hook`, `crooned` | Rap/spoken **must** be tagged as such in caption *and* verse tag, or dense lines will be sung badly (§2.1). `vibrato` is documented but very rare (2×) — don’t rely on it; “expressive” works harder. |
| Microphone / proximity | `close-miked`, `intimate`, `dry vocal`, `front and centre` | **[INFERRED]** Not prominent in the examples; plausible caption words, unverified strength. Prefer one proximity word max. |
| Backing / harmony | `background voices`, `backing vocals`, `stacked harmonies`, `tight stacked harmonies on the hook`, `gospel choir backing`, `duet` | **[OFFICIAL-Flash]** examples/docs use these forms. Specify *where*: caption for overall, chorus tag for placement. |
| Call & response | Write it structurally: lead line, then parenthesised short reply `(…)` on its own line, or alternate `[Verse - Male Lead]` / `[Chorus - Female Answer]` | **[INFERRED]** Parentheses are the documented backing/ad-lib device (§4.3). Long responses smear; keep replies ≤4 syllables. |

### 6.2 Consistency rules **[INFERRED unless noted]**

1. Caption-gender = every tag-gender. One contradiction (“female” in caption,
   “Male Lead” in the verse tag) and the plan resolves it arbitrarily
   **[OFFICIAL-Flash]** warns generally against contradictions in the description.
2. Delivery must match line density: breathy/whispered ⇒ slow tempo + short
   lines; belted ⇒ chorus only (a fully belted verse tires and blurs diction);
   rap delivery ⇒ rap-tagged verses, sung hooks.
3. Don’t stack more than ~3 vocal descriptors in the caption slot
   (“young breathy female alto, close-miked, vibrato, belting” pulls in
   opposite directions). Gender + 1 timbre + 1 delivery is enough.
4. **[LOCAL]** Current radio slots: `female Russian vocals, clear and expressive`
   / `male Russian vocals, warm and expressive` (+ `powerful` for rock/workout,
   `breathy/soft` for chill/sleep/jazz). These are good defaults; vary by
   *section tag* (e.g. `[Chorus - … Belted …]`) rather than rewriting the caption
   slot per song.

---

## 7. When lyrics should be empty or near-empty

- **[OFFICIAL-Flash]** Empty lyrics, or lyrics containing only tags, become
  `[Instrumental]` — no sung words. Instrumentals still get structure from a
  tag-only list (intro/groove/hook/breakdown/outro with arrangement notes).
- **[INFERRED]** Use empty lyrics for: **instrumental** proper; **ambient /
  focus / sleep** beds (any sung words compete with the task and the model may
  invent cheesy vocals if you leave a caption vocal slot in); score-driven
  pieces where the melody is the point.
- **Minimal ad-libs** (`(mm)`, `aah`, `ooh` lines) make the track *vocal* by
  definition (any non-tag line counts) — use them only when a wordless human
  texture is actually wanted, keep them few (≤3 lines), parenthesised, and never
  in sleep/focus beds at audible density. **[INFERRED]** Wordless vocalise
  quality is the least predictable sung output; empty is the safer default.
- **[LOCAL]** Sleep/focus goals currently map to ambient/lofi genres; the
  caption slot for those should be `instrumental, no vocals` regardless of the
  radio’s vocal-gender setting. Never combine `instrumental, no vocals` with any
  vocal descriptor **[LOCAL caption_tags anti-patterns]**.

---

## 8. Intro, bridge, outro and the dynamic arc

- **[OFFICIAL-Flash]** Tags shape arrangement: `[Intro - …]`,
  `[Guitar Solo - …]` (tag-only = instrumental passage there), `[Outro - Piano
  Fades Out]` are all documented patterns.
- **Intro [INFERRED]:** tag-only (instrumental riff) or 1–2 short lines max;
  never open with the full chorus text unless the hook *is* the intro mantra
  (dance). A sung intro eats the opening verse’s job.
- **Bridge [INFERRED]:** the only section allowed to change rhythm/feeling —
  half-time feel, quieter tag (`[Bridge - Piano Only, Soft Vocal]`), new image
  or a question the final chorus answers. 4 lines, shortest lines of the song.
  Without a bridge, 180 s+ songs flatten; with texting-density bridge lines and
  a 60 s budget, they bloat (§2).
- **Outro [INFERRED]:** 2 lines maximum, ideally the hook line sung softer or a
  resolving image; tag the fade (`[Outro - Piano Fades Out]`,
  `[Outro - Beat Drops Out, Synth Tail]` — documented forms). **[OFFICIAL-Flash]**
  notes the model “can end a song a little before the requested duration”, so
  don’t put essential text in the last two lines — put closure earlier and let
  the outro be a tail.
- **Dynamic arc in tags+caption [INFERRED]:** state the build once in the caption
  (“energy builds … by the final chorus” — documented example phrasing) and once
  per section via arrangement notes (verse sparse → pre builds → chorus full →
  bridge drops → final chorus peaks). Avoid abrupt endings by writing an
  explicit `[Outro]`; a song whose last written section is a full chorus tends
  to stop cold or loop the hook. **[INFERRED]**

---

## 9. Language locking: `language`, caption language, code-switching

### 9.1 The three signals, in strength order

1. **Explicit `language` field** — **[OFFICIAL-Flash]** `language` (2–3 letter
   code) is forced into the plan (stages.py §1.1). Strongest control; the safe
   combination the docs name is *English description + lyrics in the song’s
   language*.
2. **Lyrics themselves** — **[OFFICIAL-Flash]** language is detected from the
   lyrics. Pure-language lyrics are the main lock when no field is sent.
3. **Caption language words** — weakest. **[LOCAL]** Radio captions already carry
   `female Russian vocals` / `English vocals` / `Russian language` hints; useful
   as a backstop when lyrics are empty (model-written lyrics path), not a lock.

### 9.2 Code-switching risks **[INFERRED]**

- A single foreign hook word (“tonight”, «любовь» inside an EN song) can tilt
  detection, flip a later verse’s language, or be sung with the wrong phonology
  (EN *th*, RU *ы/щ* are the usual casualties). If a loanword hook is artistic
  intent, repeat it identically every chorus and keep everything else pure.
- Mixed-script lines (Latin words inside Cyrillic lines) are the highest-risk
  form; transliteration inside a line (“let’s go” spelled «летс гоу») sings as
  Russian — sometimes the desired effect, never accidental.
- Proper names are the usual accidental switch: keep names in the target
  script/phonology or drop them from hooks.
- **[OFFICIAL-ACE-Step]** The predecessor trained with multilingual tokenisation
  and G2P for non-Roman scripts; Roman scripts (RU/EN here) get “minimal
  preprocessing” — i.e. spelling itself carries pronunciation, which is why
  §4’s stress/ё/heteronym hygiene matters.
  https://arxiv.org/abs/2506.00045 (§3.1.3)

### 9.3 Local gap to note (no code changed here)

**[LOCAL]** `server.py` does not send `language` today, and `neuraldeep.py`
returns language only as radio metadata. Recommendation for the parent task
(not applied): send `"language": "ru"|"en"` in the session payload for vocal
tracks and omit it (with empty lyrics + `instrumental, no vocals`) for
instrumentals — the API field exists and is forced into the plan. Until then,
purity of the lyric text (§9.2) is the only lock, and the empty-lyrics vocal
fallback relies on the caption hint alone.

---

## 10. Templates (original lines; adapt scene nouns, keep budgets)

Notation: counts assume the §2 budgets. `H` = hook/title line. All lines below
are invented placeholders showing *shape*, not finished songs.

### 10.1 Pop (EN shown; RU: same syllable counts, 5–6 words/line)

```
[Intro - Bright Piano, Clean Drums]            (tag-only, or: H-line hummed ×1)
[Verse 1 - Clear Female Vocal, Piano + Bass]   8 lines × 8-10 syll, scene: place+time
[Pre-Chorus - Snare Build]                     4 lines × 7-8 syll, rising, no H yet
[Chorus - Full Band, Stacked Harmonies]        4-6 lines: H / image / image / H(short)
[Verse 2 - …]                                  8 lines, story advances
[Chorus - Full Band, Stacked Harmonies]        verbatim repeat
[Bridge - Piano Only, Soft Vocal]              4 lines × 6-7 syll (180 s+ only)
[Final Chorus - …]                             verbatim, or last line varies
[Outro - Piano Fades Out]                      H fragment ×1-2, or tag-only
```

### 10.2 Rock

Verses: 8 lines × 8–10 syll, harder consonants acceptable in *verses* only;
chorus: 4× 7–9 syll ending on stressed open vowels, gang/backing answers in
parentheses on lines 2 and 4 (`(never again)` ≤4 syll). One `[Guitar Solo - …]`
tag-only break after chorus 2 replaces a third verse at 180 s. Caption vocal:
`male/female … powerful/expressive`; belt only in chorus tags.

### 10.3 Rap / hip-hop

```
[Verse 1 - Spoken Rap, Male Lead]   8-12 print-lines = 4 bars × 2; 12-16 syll/bar-burst,
                                    end each bar on the beat, rhyme on stressed syllables
[Hook - Sung Female Vocal]          4 lines × 6-8 syll (sung contrast carries the track)
[Verse 2 - Spoken Rap, Male Lead]   story continues; keep bar-end stress pattern identical
[Hook - Sung Female Vocal]          verbatim
[Bridge - Beat Drops, Spoken]       2-4 lines, half density
[Outro - Beat Fades]                tag line / ad-lib (yeah) ×2 max
```

**[INFERRED]** Untagged rap-density verse text is the single most likely cause
of rushed/mumbled output; if the caption/tag doesn’t say rap/spoken, write sung
density (§2.1) even for hip-hop-adjacent genres, or drop to an instrumental
verse with a sung hook. ACE-Step’s RapMachine experiment exists precisely
because rap prosody is harder than melodic singing **[OFFICIAL-ACE-Step]**,
https://github.com/ACE-Music/ACE-Step/issues/6 .

### 10.4 Folk / chanson / bard

- Verse-led form: `[Verse 1..3]` 8 lines × 8–9 syll (RU: 7–9), ABAB or AABB
  end-rhyme on stressed syllables, refrain tag `[Refrain]` instead of `[Chorus]`
  when the hook is a repeated couple of lines, not a peak chorus.
- Narrative licence is widest here: concrete nouns, names *in-language*,
  past-tense storytelling consistent throughout (§5). Keep the refrain’s last
  line identical every time — it is the hook.
- Vocal: `warm male/female vocal`, guitar-forward tags; belt/rap descriptors
  off. Slow tempo (70–95 BPM) buys syllable room — spend it on story, not on
  longer lines.

### 10.5 Electronic singing (house/synthwave/dnb vocal)

- Mantra hooks: 4–8 unique sung lines *total* for the hook material, repeated
  with variation only in backing parentheses; verses tag-only or 4 short lines
  at half density. At 120–130 BPM keep hook lines 5–8 syllables; at DnB tempos
  sung hook fragments (2–4 syllables) or instrumental verses (§2.1).
- Vocalisation lines are legitimate here and documented: `Na na na`, `(oh yeah)`,
  `Whoo-ee!` — budget them as lines.
- RU electronic singing: prefer vowel-open hook words (неон is a cluster risk
  mid-word; «свет», «ночь»→«ночи» endings sing cleaner). Test with §4.4 aloud.

### 10.6 Instrumental / ambient / focus / sleep (tag-list form)

```
[Intro - Solo Piano, Flowing Arpeggios]
[Verse / Groove A - …]
[Breakdown - …]
[Climax - Full Band, Build]
[Outro - Final Arpeggio, Fade]
```
Lyrics field: **empty** (preferred) or the tag list with no sung lines.
Caption ends `instrumental, no vocals`, no other vocal words. **[OFFICIAL-Flash
+ LOCAL]** For focus/sleep, also avoid “climax” language promises in the caption
— steady-state tags (`steady`, `even`, `spacious`) match the goal.

---

## 11. Quality-control heuristics (run before generation)

1. **Budgets:** caption+lyrics ≤ 4,096 chars **[OFFICIAL]**; sung lines/syllables
   inside the §2 row for the target duration; within-section syllable spread ≤ ±2.
2. **Singability read-aloud** at target BPM (§4.4): no stumbles, breath fits,
   stresses on beats.
3. **Hook audit:** title phrase in chorus line 1 and last line; hook lines are
   the shortest; no cluster/weak ending on hook line-ends.
4. **Repetition audit:** choruses repeated verbatim in the text; unique-line
   ratio sane (180 s: ≤38 unique of ~50 written); no second “different chorus”.
5. **Keyword density [INFERRED]:** title/hook words 3–5× per chorus, content
   scene nouns (place/object/action) ≥1 per verse line on average; meta/genre
   words inside sung lines = 0; clichés ≤1 per song (§5).
6. **Language audit:** every sung line in the target language/script; foreign
   words only if intentional, identical every chorus; tag genders consistent;
   `language` field matches lyrics (§9).
7. **Vocal audit:** one gender slot (unless duet), ≤3 descriptors, delivery
   matches density and tempo (§6); instrumentals: empty lyrics + clean caption.
8. **Arc audit:** explicit `[Outro]`; bridge only if duration ≥150 s; final
   chorus placement and tag-only breaks where intended.
9. **Seed discipline [OFFICIAL-Flash]:** try several seeds before rewriting a
   nearly-right prompt; retake (`--at`) a good opening rather than regenerating
   the whole song for a bad second verse.

---

## 12. Concrete NeuralDeep lyric constraints (recommendation)

For the parent task to implement in `neuraldeep.py`’s system/user prompt (values
below are the deliverable of this research; **[INFERRED]** budgets from §2, shaped
to the existing JSON contract `{title, caption, lyrics}`):

**Always:**
- Lyrics strictly in the target language (RU: Cyrillic only; EN: Latin only);
  `title` = the hook phrase, in the lyrics language; caption = English tags only,
  one vocal slot, no negations, ≤ ~200 chars.
- Chorus lines = shortest lines in the song; RU chorus ≤9 syllables/line,
  EN ≤10; verse lines within ±2 syllables of each other inside a section.
- No meta-AI/genre words inside sung lines; ≥1 concrete scene noun per verse
  line; at most one cliché; consistent person/tense; normal capitalisation,
  minimal punctuation; backing only as short parenthesised replies.
- Instrumental/focus/sleep: `lyrics = ""`, caption `…, instrumental, no vocals`,
  title in English (existing behaviour — keep).

**By duration** (pass `duration` into the idea prompt; today it is fixed at
120 s in `presets.py` and the NeuralDeep shape is duration-blind):

| duration | Structure to request | Written lines | Hook repeats |
|---|---|---|---|
| 60 s | Intro(tag) Verse8 Pre4 Chorus4–6 Outro2 | 14–18 | H ×2 in the single chorus |
| 90 s | Intro2 Verse8 Pre4 Chorus4–6 Outro2 | 20–26 | H ×2–3 |
| 120 s | Intro Verse8 Pre4 Chorus Verse(4–8, short) Chorus Outro | 32–42 | H ×4–6 total |
| 180 s | Intro Verse8 Pre4 Chorus Verse8 Chorus Bridge4 FinalChorus Outro (+1 tag-only break) | 44–58 | H ×6–9 total |
| 240 s | 180 s form + Verse3 or 2nd bridge/post-chorus, chorus ×3 | 58–74 | H ×8–12 total |

**By language:**
- **RU:** count syllables by vowels; 5–6 words/line verses, 4–5 in chorus;
  stressed open-vowel line endings; no 3-consonant clusters in hooks; one
  consistent ё-spelling; avoid stress-minimal-pair words in hooks.
- **EN:** 7–8 words/line verses, 5–7 in chorus; stressed syllables on beats;
  no heteronyms/numbers in hooks; contractions counted as their syllables.

**Token-budget note [LOCAL]:** `MAX_TOKENS=1100` fits the 60–150 s rows
comfortably; the 240 s row (~2,100–2,900 lyric chars + tags) needs the text
budget raised or the idea split — flag for the implementing task, not solved here.

---

## Sources

**Official Flash**
- Prompting (caption/lyrics format, tags, length warnings, vocal descriptors):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/PROMPTING.md
- API (`language` field, duration ranges, plan preview/edit):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/API.md
- Results / PER (phoneme error rate — why diction hygiene matters):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/RESULTS.md
- Pipeline (plan → score → music tokens; 25 tok/s):
  https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md
- Model card: https://huggingface.co/ACE-Music/ACE-Music-V1-Flash
- Code (local checkout, read-only): `acemusic/lm/contract.py`,
  `acemusic/lm/stages.py`, `acemusic/options.py`, `acemusic/data/examples.json`,
  `docs/PROMPTING.md` under
  `C:\Users\uuk\.local\share\acemusic\work\ACE-Music-V1-Flash-0.2.2\`

**Official ACE-Step (predecessor — context, not Flash guarantees)**
- Repo (tags+lyrics inputs, 19 languages incl. RU in top-10):
  https://github.com/ACE-Music/ACE-Step
- Technical report (data, lyric handling, REPA/alignment trade-offs):
  https://arxiv.org/abs/2506.00045 · https://arxiv.org/html/2506.00045v1
- Issue #6, missed/skipped lines + maintainer “singability” guidance:
  https://github.com/ACE-Music/ACE-Step/issues/6
- Issue #216 (structure tags in training), #11 (working tags example):
  https://github.com/ACE-Music/ACE-Step/issues/216 ·
  https://github.com/ACE-Music/ACE-Step/issues/11

**Phonology references**
- Russian phonology / vowel reduction:
  https://en.wikipedia.org/wiki/Russian_phonology ·
  https://en.wikipedia.org/wiki/Vowel_reduction_in_Russian
- English phonology (stress, reduction, orthography depth):
  https://en.wikipedia.org/wiki/English_phonology

**Local radio (read-only inspection)**
- `ace-radio/neuraldeep.py`, `ace-radio/server.py`, `ace-radio/presets.py`
  (default duration 120), `ace-radio/content/caption_tags.md`,
  `ace-radio/content/themes.json`, `ace-radio/corpus/lyrics_bank.json`

*Search note: general websearch was degraded during this session (Bing returned
locale-noise for “ACE”, Brave rate-limited); official sources above were fetched
directly and cross-checked against the local Flash checkout. No claim in §§2–12
marked [INFERRED] should be quoted as vendor-documented.*
