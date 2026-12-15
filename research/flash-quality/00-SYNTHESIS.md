# 00 — SYNTHESIS: план правок качества Flash-радио (P, read-only)

Синтез исследований 01–05 (`01-official-parameters.md` … `05-anti-slop-qa.md`)
сверен с текущими `ace-radio/neuraldeep.py`, `ace-radio/server.py`,
`ace-radio/presets.py`, `ace-radio/content/themes.json`,
`ace-radio/content/caption_tags.md`, UI (`index.html`/`app.js`) и с фактической
валидацией установленного пакета
(`…\venv\Lib\site-packages\acemusic\options.py`, `solver.py`).
Код в этом синтезе не менялся. Метки: **MUST** — подтверждено кодом/доками;
**SHOULD** — сильный inference; **LATER/A-B** — только после локального A/B.

## Сводка приоритетов

| # | Правка | Метка | Где |
|---|---|---|---|
| 1 | Sampler: lowercase везде + пары sampler/steps | **MUST (баг)** | `index.html:132-135`, `app.js:355,511`, `server.py` update_mode/payload, `presets.py:167-168` |
| 2 | `cfg_scale=1.0` жёстко на сервере | **MUST** | `presets.py:171`, `server.py` payload (~890), `options.py:161-163` |
| 3 | `language: ru/en` в payload для вокальных; omit для instrumental | **MUST** | `server.py` payload, `options.py:109-114` |
| 4 | `bpm` из `next_pick` в payload; число в caption = полю | **MUST** | `server.py:822,836-837`, `options.py:101-103` |
| 5 | `plan_caption` не слать по умолчанию | **MUST-решение (нет)** | `options.py:124-140` |
| 6 | NeuralDeep: гибридный caption-шаблон 220–380 симв. | **SHOULD** | `neuraldeep.py:112-140` |
| 7 | NeuralDeep: фикс vocal-guard от дублей слотов | **MUST** | `neuraldeep.py:101-110,445+` |
| 8 | NeuralDeep: lyrics-бюджеты по duration/language, RU по слогам, хук дословно | **SHOULD** | `neuraldeep.py:48,112-124,126-140,156` |
| 9 | NeuralDeep: duration-aware `max_tokens` (сейчас 1100) | **SHOULD** | `neuraldeep.py:48,156` |
| 10 | Жанровые ядра 17 новых жанров в `themes.json` + синк `presets.py` | **SHOULD** | `content/themes.json` (сейчас только 11 жанров), `presets.py` GENRES |
| 11 | Diversity/sequencing (C) — не переписывать | сверено | `server.py:348+` (`next_pick`), `presets.py:172-173` |
| 12 | `abc:true`, music-temp, sampler-смена, loop_depth 3, decoder fp32 | **LATER/A-B** | см. §5 |

---

## 1. Что слать в AceMusic `POST /api/sessions`

Текущий payload: `server.py` `generate_one_track`, блок `payload = {…}` (~878–893):
`caption, lyrics, abc:false, music:true, streaming:false, duration, seed,
sampler, steps, redo, score_batch, cfg_scale, concurrency:1, batch:1`.
Предлагаемый дельта-набор — ниже по пунктам.

### 1.1 Sampler: UI-значения ломают валидацию — MUST

Фактическая цепочка (проверено по коду):

- `index.html:132-135`: `<option value="AB3">`, `value="Midpoint"`,
  `value="Euler16">` (selected — `AB3`).
- `app.js:355`: в mode уходит `sampler: els.setSampler.value` — дословно
  `AB3/Midpoint/Euler16`.
- `app.js:511`: синхронизация с сервера `els.setSampler.value = s.sampler`;
  серверное значение `ab3` (`presets.py:167`) не совпадает ни с одним option →
  select остаётся без значения (`""`), и следующий `postMode` шлёт `sampler:""`.
- `server.py` `update_mode` (~637–642): ключ `sampler` принимается как есть
  (пропускается только `None`) — нормализации нет ни там, ни в payload
  (`settings.get("sampler", "ab3")`, ~886).
- Установленный `options.py:147-149`: `out["sampler"]` принимается **только**
  точным вхождением в `("euler","euler50","euler16","ab3","midpoint")`, иначе
  `ValueError("unknown sampler")`. `.lower()` нет (контраст: `language` на
  `options.py:110` нормализуется). Итог: тронь sampler в UI (или просто
  измени любую настройку после синка) — `POST /api/sessions` падает с HTTP 400.
  Работает только нетронутый дефолт `presets.py:167` `"ab3"`.

Правка (MUST, обе стороны):

1. `index.html`: значения опций → lowercase `ab3` / `midpoint` / `euler16`
   (подписи AB3/Midpoint/Euler16 оставить).
2. `server.py` (defense-in-depth): нормализовать при приёме и при отправке —
   `str(v).strip().lower()`, allowlist из 5 значений, фолбэк `ab3`.
3. Пары sampler/steps слать явно (`solver.py` `evaluations()`/`default_steps()`):
   `ab3/15` (16 NFE — evaluated recipe), `midpoint/16` (32 NFE),
   `euler16/16` (16 NFE). Сейчас `steps` всегда 15 (`presets.py:168`) — при
   смене sampler в UI выставлять дефолтные steps пары; midpoint при тех же
   steps = вдвое больше forwards, сравнивать только по NFE.

### 1.2 `language` — MUST добавить

- Вокал: `"language": "ru"` / `"en"` (`options.py:109-114`: приводится к lower,
  regex `[a-z]{2,3}`, пишется в план; DiT получает код языка из плана).
  В `server.py` уже есть `source_lang` (ru/en/instrumental) — ключ брать из него.
- Инструментал: поле **не слать** (omit), lyrics пустые/только теги →
  `[Instrumental]`/`zxx` внутри.
- Caption остаётся английским; фраза `female Russian vocals…` в caption —
  только вокальная персона (персона ≠ пин языка). Сейчас payload поле не шлёт,
  язык выводится из текста lyrics — поле убирает угадайку (02 §9, 03 §9.3).

### 1.3 `bpm` из `next_pick` — MUST добавить

- `next_pick` уже считает bpm (`server.py:348+`, шаг 5: фракция диапазона жанра
  по целевой энергии, sleep-кэп и non-rising), `generate_one_track` берёт
  `pick_bpm` (`server.py:822`) и **только дописывает** его в caption, если там
  нет числа (`server.py:836-837`). Поле `bpm` в payload не уходит.
- Добавить в payload при `pick_bpm is not None`: `"bpm": int(pick_bpm)`
  (валидатор `options.py:101-103`: 0.08–300, пишется в план принудительно).
  При diversity-off (`pick_bpm=None`) поле опускать, BPM не выдумывать.
- Число в caption должно **равняться** полю: если в caption уже есть число
  (fallback-темы и NeuralDeep-текст ставят базовый BPM жанра, а `next_pick` —
  сдвинутый целью), заменять первое `\d+\s*BPM` на `pick_bpm`, а не только
  дописывать при отсутствии. Settings beat words (01 §2, 02 §3.4).

### 1.4 `plan_caption` — НЕТ по умолчанию (MUST-решение)

- Поле существует (`options.py:124-140`: ≤2048 симв., обязателен реальный
  текст, `plan_caption_prompt:true` также прогоняет строгую проверку бюджета
  4096). Оно обходит переписывание caption планом и замораживает DiT-условие.
- По умолчанию **не слать**: NeuralDeep-caption не настолько надёжен, чтобы
  отключать нормализацию планера; потеряется страховка от слопа в caption.
  Использовать только как A/B-инструмент спасения, когда план доказуемо
  уронил жанр/голос/арку (02 §2, §13 post-plan check).

### 1.5 `cfg_scale=1.0` везде — MUST подтвердить и запинить

- Сейчас: `presets.py:171` `1.0`, payload берёт из settings (`server.py` ~890),
  UI контрола нет, но mode-API поле принимает.
- Подтверждено: дефолт `1.0` «evaluated: no guidance» (`options.py:161-163`);
  PyTorch-бэкенд при `!=1.0` бросает ошибку, C++ игнорирует (01 §4).
  Решение: сервер шлёт `cfg_scale: 1.0` константно (игнорировать входящее >1),
  пресетов с cfg>1 не заводить. A/B-ячейка cfg — только подтверждение null.

### 1.6 `steps` / `redo` / `score_batch` / прочее

- `steps`: только парами из §1.1; выше 15–16 без A/B не поднимать (01 §3.2).
- `redo`: оставить 16 (`options.py:145-146` — только 12/16/32). Но payload шлёт
  `streaming:false` (~883) → whole-song рендер с `redo=0` внутри; redo сейчас
  инертен, A/B по радио бессмыслен (05 §1.3). Не трогать.
- `score_batch`: оставить 4 (`options.py:199-200` — только 4/8; потребителя в
  рантайме не найдено — валидируется и игнорируется, 01 §5). Настройка «и забыть».
- `concurrency:1`, `batch:1` — оставить (воспроизводимость seed, 01 §9).
- `streaming:false` / whole-song — оставить как есть в этом заходе.

### 1.7 `abc:false` — SHOULD проверить отдельным A/B (не в пакете с промптом)

Payload сейчас шлёт `abc:false` (~881). Апстрим-бенчмарк: score-on улучшает PER
(0.0949 → 0.0812, 01 §11). Но флип меняет весь тракт (score-токены, время) —
выносить в изолированную A/B-ячейку (§5), не смешивать с переписыванием
промпта. Аналогично `sampling.*` сейчас не шлётся (дефолты evaluated) — не
трогать до A/B (§5).

### 1.8 Provenance — SHOULD

Запись трека не хранит resolved seed и снимок настроек (05 §1.1). Для A/B —
вести внешний лог `seed+sampler+steps+cfg+duration+caption/lyrics hash+ace_id`;
поля в трек — отдельной маленькой правкой позже.

---

## 2. NeuralDeep промпт (`neuraldeep.py`)

Текущее состояние: `_SYSTEM` (~112–124) — фикс. форма «1 short intro quatrain,
verse 8 lines, chorus 4–6, bridge 4, outro 2 (about a 2–3 minute song)»
независимо от duration; `_user_prompt` (~126–140) duration/bpm не получает;
`MAX_TOKENS=1100` (~48, использование ~156); `_vocal_desc` (101–110);
`_ensure_vocal_tag` (~445+) дописывает канонический слот при отсутствии точного
подстрокового совпадения. `server.py build_idea` duration в идею не пробрасывает
(duration читается позже, при payload ~874–877).

### 2.1 Caption-шаблон (SHOULD; гибрид 220–380 симв.)

Вставить в `_SYSTEM` инструкцию (английский one-line гибрид: теги + роль/арка
клаузы, не проза-абзац и не tag-soup; 02 §3–5, §12.1):

```
{1 subgenre + era-by-sound}, {groove engine}, {lead instrument + role},
{second instrument + role}, {scoped colour instrument}, {vocal slot},
{mood + audible mechanism}, {arrangement arc}, {one production cue}[, {BPM} BPM]
```

Жёсткие правила промпта:

1. Caption только английский, одна строка, без markdown/плейсхолдеров.
   Вокал ≈220–380 симв., инструментал ≈150–280 (сейчас локальная норма
   120–180 — это нижний край; официальные примеры медиана ~350, 02 §5).
2. Слоты по порядку: subgenre+era-by-sound (без имён артистов; эпоха — звуком:
   `1980s production: gated drums, polished sheen`) → groove (как играют
   барабаны/бас: shuffle/swing/half-time/four-on-the-floor/syncopation) →
   3–5 carrier-инструментов с ролями (carries/answers/swells/drops out;
   цветной инструмент — с секционным скоупом «only in the final chorus») →
   vocal slot → mood-with-mechanism → одна arc-клауза (start→turn→end) →
   один production cue.
3. Mood только с механизмом: `tender ballad: minor-key piano, breathy alto,
   half-time drums` вместо `emotional, beautiful`. ≥2 неприкреплённых
   praise/scale-прилагательных (`epic/cinematic/powerful/soaring/…`) не держать;
   голых `amazing/beautiful` — ноль. Soup-усилители (`pads/strings/reverb`)
   — только с ролью и секцией, максимум один на caption (02 §6.6–6.8, §8).
4. **Без negative-lists.** Единственное разрешённое отрицание —
   `instrumental, no vocals`. Заменить канон в `_vocal_desc` (~103):
   сейчас `"instrumental, no vocals, no singing"` → сократить до
   `"instrumental, no vocals"` (пустые/tag-only lyrics делают работу, 02 §7).
5. Ровно один vocal slot: `language + gender/register + manner + behaviour`,
   напр. `female Russian alto, breathy intimate verses, belted open chorus` /
   `male English tenor, raspy verses, soaring final chorus`. Инструментал —
   `instrumental, no vocals` и никаких вокальных слов.
6. BPM-подсказка в caption (≤1 число) обязана совпадать с полем `bpm` (§1.3) —
   пробросить `bpm_hint` в `_user_prompt` (значение из `next_pick.bpm`;
   фолбэк — базовый BPM жанра из ядра §3).
7. Консистенция caption ↔ lyric-теги: обещанный в caption инструмент/голос не
   противоречит dash-тегам секций (02 §6.2).

Фикс guard обязателен вместе с шаблоном (MUST): `_ensure_vocal_tag` ищет
канонику дословно (`"female Russian vocals, breathy"`); богатый слот вида
`female Russian alto, breathy verses…` канонику не содержит → guard допишет
второй слот. Заменить проверку на детект любого vocal-слота regex-ом
(`female|male … vocals|alto|tenor|baritone|soprano`) — если слот есть, не
дописывать; для instrumental — нормализация к канонике (существующий regex
вариантов оставить, цель — ровно `instrumental, no vocals`).

### 2.2 Lyrics: бюджеты по duration/language (SHOULD; из 03 §2/§12)

Пробросить `duration` (секунды, из settings — читать в `generate_one_track`
**до** `build_idea`, прокинуть в `generate_idea → _call_chat → _user_prompt`)
и подставлять в промпт строку структуры по таблице. Дефолт радио 120 с
(`presets.py` duration 120).

| duration | Структура (писать дословно, повторы считать) | Строк написано | RU слогов всего* | EN слогов всего* |
|---|---|---|---|---|
| 60 с | Intro(tag) Verse8 Pre4 Chorus4–6 Outro2 | 14–18 | 120–160 | 130–175 |
| 90 с | Intro2 Verse8 Pre4 Chorus4–6 Outro2 | 20–26 | 185–250 | 200–270 |
| 120 с | Intro Verse8 Pre4 Chorus Verse(4–8) Chorus Outro | 32–42 | 290–390 | 320–430 |
| 180 с | Intro Verse8 Pre4 Chorus Verse8 Chorus Bridge4 FinalChorus Outro (+1 tag-only break) | 44–58 | 410–540 | 450–600 |
| 240 с | форма 180 + Verse3/2-й мост, chorus ×3 | 58–74 | 550–720 | 600–800 |

*Слоговые итоги — inferred-бюджеты 03 §2 (доля пения 55–70%); 150 с —
интерполяция между 120 и 180 (Verse2 короткий, Bridge опционален).
Лимит жёсткий один: caption+lyrics ≤4096 симв. (`options.py` валидация) —
при 240 с это ~2100–2900 симв. lyrics + теги, влезает только с коротким caption.

Строки внутри секций:

- EN: verse 7–10 слогов/строка (mid pop/rock), chorus 5–10 (короткая последняя
  строка); RU: verse 7–9, chorus ≤9 (5–6 слов verse / 4–5 chorus). Разброс
  внутри секции ≤±2 слога; chorus — самый короткий раздел песни.
- По темпу (03 §2.1): ballad 55–75 BPM — 6–8 слогов; dance 118–130 — 5–8
  мантра; DnB 160–180 — только хук 4–6 слогов или инструментальный verse;
  rap-плотность 12–16 слогов — **только** с тегом rap/spoken в caption+tag.
- **Хук повторять дословно:** chorus пишется целиком при каждом возврате,
  одинаковые слова и разбивка строк; «второй разный chorus» запрещён
  (вариация — только последняя строка chorus). Title-фраза = chorus line 1 и
  последняя строка (укороченно); повторы хука: 60 с ×2 … 180–240 с ×6–12 суммарно.
- RU гигиена (03 §4.2): считать слоги по гласным; ударные открытые гласные в
  концах строк; без 3+ согласных кластеров в хуках; одна орфография ё на слово
  внутри песни; без стрессовых минимальных пар в хуках; ударения на сильных
  долях. EN гигиена (03 §4.1): ударные слоги на долях; без гетеронимов/чисел
  в хуках; контpaкции считаются слогами.
- Секции: теги с dash-заметками 1–3 факта (`[Chorus - Full Band, Stacked
  Harmonies]`), без стакинга многих тегов. Intro — tag-only или 1–2 строки;
  Bridge только при ≥150 с; явный `[Outro]` обязателен (03 §3, §8).
- Одна конкретная сцена на verse-строку (place/time/object/action ≥1);
  клише ≤1 на песню; без мета-AI/жанровых слов внутри sung-строк; лицо/время
  согласованы; обычная капитализация, минимум пунктуации (CAPS/«!» как
  громкость не документированы). Backing — только короткие parenthesised
  реплики ≤4 слогов (03 §4.3–5, §11 QC).
- Instrumental/focus/sleep: `lyrics=""` (предпочтительно) или tag-only список;
  caption заканчивается `instrumental, no vocals`, вокальных слов нет (03 §7).

### 2.3 Duration-aware токен-бюджет NeuralDeep (SHOULD)

Сейчас `MAX_TOKENS=1100` (`neuraldeep.py:48`, `:156`). 1100 хватает на 60–150 с,
но не на 180–240 с (03 §12). Заменить константу функцией от duration:

```
<=60s: 1100 | 90s: 1300 | 120s: 1600 | 150s: 1900 | 180s: 2200 | >180s: 3000
```

(240-секундная строка: ~2900 симв. lyrics + caption/tags/JSON-эскейпинг кириллицы.)
`temperature=0.85` вызова NeuralDeep не трогать — это температура генерации
идеи, а не `sampling.music` AceMusic (§5).

Фолбэк-генератор (`generate_fallback`, ~16 строк фикс.) при duration >120 с
недостроит форму: SHOULD повторять chorus-блок дословно ×2–3 по duration.
Серверный `fallback_idea` (пустые lyrics вокала) не менять.

---

## 3. Жанровые caption-ядра для новых 17 жанров (из 04 §1A)

Готовые строки ядра жанрового слота (genre+BPM+инструменты+texture).
Куда класть: `content/themes.json → genres.<id>.caption_en` (сейчас в файле
только 11 исходных жанров; новых 17 нет) и синхронно в
`presets.py → GENRES[].caption_tags` (там новые жанры уже есть, но строки иные
и без BPM — напр. `metal: "metal, distorted electric guitars, double bass
drums, aggressive energy"`, `latin` — umbrella со вставкой reggaeton).
Существующие 11 ядер не менять. Финальный caption = ядро + `energy_en[goal]`
+ vocal slot (+ groove/arc-клаузы NeuralDeep по §2.1).

Соответствие id: 04 предлагает `bardsong` — локально уже `authorsong` (оставить);
04 рекомендует сплит funk/disco — локально один id `funkdisco` (два ядра ниже;
сплит id — отдельное решение с правкой пулов C, §4 не трогаем); `latin` —
umbrella с обязательными подтипами (4 ядра).

| id (локальный) | caption-ядро (paste-ready) |
|---|---|
| `metal` | `heavy metal, 120 BPM, distorted electric guitars, driving bass and double-kick drums, powerful and anthemic` |
| `punk` | `punk rock, 165 BPM, fast distorted guitars, driving bass and fast drums, raw and rebellious` |
| `indiealt` | `indie alternative rock, 118 BPM, jangly electric guitars, melodic bass and live drums, bittersweet and catchy` |
| `rnb` | `contemporary R&B, 80 BPM, warm electric piano, smooth bassline and soft drums, silky and romantic` |
| `funkdisco` (funk) | `funk, 102 BPM, slap bass guitar, tight drums and clavinet, grooving and playful` |
| `funkdisco` (disco) | `disco, 118 BPM, four-on-the-floor kick, octave bass and string stabs, glittering and danceable` |
| `reggae` | `roots reggae, 68 BPM, offbeat guitar skank, deep bass and one-drop drums, laid-back and warm` |
| `blues` | `electric blues shuffle, 95 BPM, twangy electric guitar, walking bass and shuffling drums, gritty and soulful` |
| `country` | `honky-tonk country, 112 BPM, fiddle and pedal steel guitar, walking bass and shuffling drums, warm and toe-tapping` |
| `chanson` | `French chanson, 88 BPM, accordion and piano, upright bass and brushed drums, intimate and theatrical` |
| `authorsong` | `author song, bard song, 85 BPM, fingerpicked acoustic guitar, intimate confessional vocals, poetic and warm` |
| `children` | `children's song, 112 BPM, bright piano and ukulele, hand-clap rhythm and simple melody, cheerful and playful` |
| `techno` | `techno, 132 BPM, four-on-the-floor kick, rolling bassline and crisp hi-hats, hypnotic and driving` |
| `trance` | `uplifting trance, 138 BPM, supersaw arpeggios, four-on-the-floor kick and rolling bassline, euphoric and soaring` |
| `dubstep` | `dubstep, 140 BPM, half-time drums, wobble sub-bass and clipped samples, dark and massive` |
| `classical` | `classical adagio, 66 BPM, solo strings and piano, elegant and lyrical` |
| `latin` (bossa) | `bossa nova, 124 BPM, nylon guitar and soft percussion, smooth and breezy` |
| `latin` (salsa) | `salsa, 155 BPM, piano montuno, brass stabs and congas, hot and danceable` |
| `latin` (reggaeton) | `reggaeton, 90 BPM, dembow rhythm, deep bass and bright synths, rhythmic and catchy` |
| `latin` (latin pop) | `latin pop, 102 BPM, nylon guitar, punchy drums and brass, warm and uplifting` |
| `piano` | `solo piano, 72 BPM, expressive grand piano, rubato phrasing and lyrical melody, intimate and reflective` |

Замечания синка: (a) BPM-диапазоны ядер не должны выходить за `GENRE_BPM`
в `server.py` (sequencing C) — расхождения вида metal 110–145 в C vs trad
100–130 в ядре допустимы, радио-диапазон шире; (b) для `latin` подтип выбирать
при пике жанра (или завести под-id позже) — umbrella-only caption запрещён
(04 §2); (c) `classical`: заменить локальное «full orchestra» на adagio-ядро;
(s) новые жанры — Med-confidence до QA (§5), в пулы C они уже включены —
перебалансировкой пулов этот синтез не занимается.

---

## 4. Diversity/sequencing (C) — сверено, не переписывать

Проверено по `server.py`: `GENRE_POOLS`/`GENRE_ENERGY`/`GENRE_BPM`/`LANG_MIX`/
`ENERGY_ARCS`/`BAND_FRAC` (~290–345), `next_pick` (348+: арка всегда двигается,
pinned-жанр обходит пулы/кулдауны, focus-исключение повтора, запрет 3-го языка
подряд, гендерная мягкая альтернация .85/.15, sleep BPM non-rising),
`record_pick_legacy`, сбросы при смене goal/seed в `update_mode`, дефолт
`diversity {enabled:true, cooldown:2, strict:true}` (`presets.py:172-173`),
интеграция в `generate_one_track` (пик пишется в историю до генерации,
`pick_bpm`/`target_energy` попадают в трек). Всё соответствует PLAYBOOK —
**переписывать не предлагается**.

Единственные точки касания этого плана с sequencing: проброс `pick.bpm` в
payload-поле (§1.3) и замена числа BPM в caption (§1.3), плюс `bpm_hint` в
NeuralDeep-промпт (§2.1 п.6). Pick-алгоритм, пулы, арки и кулдауны не трогать.

---

## 5. Что НЕ менять без A/B и минимальный A/B-план

### 5.1 Не менять без локального A/B (LATER)

| Ручка | Почему не трогать сейчас |
|---|---|
| `loop_depth` 3 (env/launch, дефолт 2) | Бенчмарк-выигрыш L1→L3 +0.045 при SD ресемпла ≈0.03 — «differences of that size are level» (01 §10); рестарт сервиса, конфаундит всё |
| Decoder fp32 (`ACEMUSIC_DECODER_HALF=0`, launch env) | Не сравнивался на слух (−54.6 дБ ниже fp32 на 360 с); скорость/память live |
| LM bits / encoder bits (launch) | Замеры косинусов есть, listening-сравнений нет (01 §10) |
| Cooler music temp (`sampling.music.temperature` 0.85–0.95) | Inference из направления «ниже = безопаснее»; penalty/window не выключать (RepeatGuard разоружается при `window=0`), 01 §8 |
| `steps` выше 15–16, смена sampler как «качество» | Нет официального listening A/B; сравнивать по NFE, 01 §3.2 |
| `cfg_scale > 1` | Evaluated = 1.0; PT отказывает, C++ игнорирует, 01 §4 |
| `redo` 32 / streaming↔whole-song | Redo инертен при `streaming:false`; whole-song без швов, но без раннего аудио, 01 §5,§7 |
| `abc:true` флип | PER-выигрыш есть (01 §11), но изолированно — ячейка A/B, не пакетом с промптом (§1.7) |
| `plan_caption` | См. §1.4 — только rescue/A-B |

### 5.2 Минимальный A/B на 2–3 треках локально (до замораживания пресетов)

Протокол — 05 §5 (screening): фиксированный seed, один фактор за раз,
слепые имена `QT-###`, предзаявленное первичное измерение, лог
`seed+settings+ace_id` + бэкенд/bits/loop/concurrency=1 (seed воспроизводится
только при тех же условиях, 01 §9). Рендеры — напрямую через AceMusic API
(`sampling.*`/поля §1 там доступны; радио их не шлёт), скрининг на 90 с
(≈127 с/рендер по локальной модели стоимости, 05 §5.1).

Трек-паки (каждый: OLD = текущий рецепт, NEW = пакет §1.2+§1.3+§2):

1. **RU vocal pop ballad** (primary: Vocals & intelligibility) — старая
   компактная форма vs гибридный caption 220–380 + бюджет 120 с по §2.2,
   `language:"ru"`, `bpm`-поле = числу в caption.
2. **EN drive rock** (primary: caption adherence / groove) — тот же контраст,
   `language:"en"`.
3. **Instrumental lo-fi/focus** (primary: Mix clarity) — канон
   `instrumental, no vocals`, пустые lyrics, без `language`.

Объём: 3 трека × 2 варианта × 2 seed = 12 рендеров ≈ 25–30 мин GPU + прослушивание.
Оценка: fast-screen (05 §3: 0–20 с, середина, финал) → рубрика 1–5 на финалистах.
Порог принятия (05 §5 п.5): медианный прирост primary ≥+1 и ни одно safety-
измерение (Vocals/Mix/Ending) не падает ≥1. Если seed-лотерея доминирует —
вывод «чинить промпт/идею», а не ручки.

Второй этап (только если пакет выигрывает): изолированные ячейки
`abc on/off` (§1.7), `music temp 0.85 vs 1.0`, пара sampler (`ab3/15` vs
`midpoint/16` при фикс. NFE-сравнении), `cfg 2.0` (ожидаемый null), steps
12/15/18 — по матрице 05 §5.1, 3 seed на ячейку. Redo через радио не тестировать.

---

## Порядок внедрения (рекомендуемый)

1. **MUST-багфикс:** lowercase sampler (UI values + серверная нормализация) +
   пары sampler/steps + пин `cfg_scale=1.0`. (`index.html`, `app.js` без правок
   логики, `server.py`, при желании `presets.py` — значения уже lowercase.)
2. **MUST payload:** `language` (вокал) + `bpm` из пика (+ замена числа в caption);
   `plan_caption` не слать.
3. **SHOULD промпт:** шаблон §2.1 + фикс guard + канон `instrumental, no vocals`;
   бюджеты §2.2 + duration-aware `max_tokens` §2.3 + проброс duration/bpm_hint.
4. **SHOULD данные:** ядра §3 в `themes.json` + синк `presets.py caption_tags`.
5. **A/B:** скрининг §5.2; по результату — изолированные ячейки `abc`/temp/sampler.
6. Sequencing C не трогать (§4).
