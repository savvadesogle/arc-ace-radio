# Рецепт сборки caption для AceMusic Flash

Caption — это **одна строка английских тегов через запятую** («Радио» →
NeuralDeep пишет идею/текст, сервер собирает caption, AceMusic Flash
генерирует музыку локально). Английский caption очень важен: модель
понимает жанр, темп и вокал по этим тегам, а не по русским словам.

## Шаблон (5 слотов)

```
<genre_en>, <bpm> BPM, <instruments>, <energy_en>, <vocal_en>
```

| Слот | Содержание | Откуда брать |
|---|---|---|
| `genre_en` | жанр по-английски, 1–3 слова | `genres.<id>.caption_en` (начало) |
| `bpm` | число + `BPM` | базовый BPM жанра из таблицы ниже; цель сдвигает в пределах диапазона жанра |
| `instruments` | 2–4 инструмента/звука | `genres.<id>.caption_en` (середина) |
| `energy_en` | настроение/энергия цели | `energy_en.<goal_id>` из `themes.json` |
| `vocal_en` | вокал ИЛИ инструментал | таблица вокал-слотов ниже |

Детерминированная сборка (для сервера):

```
caption = f"{genres[g].caption_en}, {energy_en[goal]}, {vocal_en}"
```

где `caption_en` жанра уже содержит жанр, BPM и инструменты одной строкой.
Плейсхолдеры (`<...>`, `[BPM]`, `vocal_en` как есть) в готовый caption **не пишутся**.

## Вокал-слот (`vocal_en`)

| Случай | Значение |
|---|---|
| Женский, RU | `female Russian vocals, clear and expressive` |
| Мужской, RU | `male Russian vocals, warm and expressive` |
| Женский, EN | `female English vocals, clear and expressive` |
| Мужской, EN | `male English vocals, expressive` |
| Пол не задан, RU/EN | `Russian vocals` / `English vocals` |
| Инструментал | `instrumental, no vocals` |

Нюансы тона вокала: для workout/rock — `powerful`; для chill/sleep/jazz —
`breathy` или `soft`. Одно вокальное описание на трек: не смешивать
female + male, если не нужен дуэт.

## Примеры (цель + жанр + вокал)

1. **workout + pop + женский RU** (BPM поднят к верхней границе жанра):

   ```
   modern pop, 115 BPM, polished synths, punchy drums, bright piano and bass guitar, catchy and uplifting, powerful, motivating, high-energy drive, female Russian vocals, clear and expressive
   ```

2. **drive + rock + мужской EN**:

   ```
   energetic rock, 128 BPM, distorted electric guitars, driving bass and live drums, powerful and rebellious, confident, forward-moving, road-trip energy, male English vocals, expressive
   ```

3. **focus + lo-fi + женский EN**:

   ```
   lo-fi hip-hop, 70 BPM, dusty piano chords, soft vinyl crackle, mellow drums and warm bass, cozy and nostalgic, calm, focused, steady concentration, female English vocals, clear and expressive
   ```

4. **party + synthwave + инструментал**:

   ```
   synthwave, 110 BPM, analog synth arpeggios, pulsing bassline, gated drums, nostalgic neon mood, joyful, danceable, celebratory energy, instrumental, no vocals
   ```

5. **sleep + ambient + инструментал**:

   ```
   ambient, 55 BPM, soft synth pads, gentle piano notes, airy textures, spacious and serene, soft, soothing, gentle and sleepy, instrumental, no vocals
   ```

6. **chill + jazz + мужской RU**:

   ```
   jazz, 88 BPM, walking bass, brushed drums, saxophone and piano, swinging and smoky, relaxed, dreamy, laid-back warmth, male Russian vocals, warm and expressive
   ```

## BPM по жанрам

Базовый BPM совпадает с `genres.<id>.caption_en` в `themes.json`.

| Жанр (`id`) | Базовый BPM | Диапазон | Примечание |
|---|---:|---:|---|
| pop | 105 | 98–115 | workout/party — верх диапазона |
| rock | 128 | 115–140 | drive — середина |
| hiphop | 92 | 85–100 | focus — низ диапазона |
| synthwave | 102 | 95–115 | party — верх |
| lofi | 75 | 70–82 | focus/chill — база |
| house | 124 | 120–128 | party/workout — верх |
| dnb | 174 | 168–180 | только workout/party/focus-исключение |
| jazz | 92 | 80–100 | chill — середина/низ |
| indiefolk | 98 | 90–110 | mix/chill — база |
| ambient | 60 | 55–70 | sleep — низ (мин. 55) |
| orchestral | 88 | 75–100 | mix/focus — низ-середина |
| metal | 140 | 125–150 | drive/workout — верх |
| punk | 155 | 145–170 | drive/party — база-верх |
| indiealt | 118 | 105–125 | mix/drive — база |
| rnb | 82 | 75–90 | chill/sleep — низ-середина |
| funkdisco | 112 | 105–120 | party/drive — верх |
| reggae | 72 | 68–80 | chill/mix — база |
| blues | 85 | 75–95 | drive/chill — середина |
| country | 104 | 95–115 | mix/drive — база |
| chanson | 90 | 82–100 | chill/mix — база |
| authorsong | 88 | 80–98 | focus/chill — низ-середина |
| children | 112 | 100–120 | party/mix — верх |
| techno | 130 | 125–135 | party/workout — база-середина |
| trance | 138 | 132–145 | party/drive — середина |
| dubstep | 140 | 138–145 | party/workout — база |
| classical | 76 | 65–90 | focus/sleep — низ |
| latin | 104 | 98–115 | party/drive — верх |
| piano | 76 | 68–85 | focus/sleep/chill — низ |

### Сдвиг BPM по цели `energy_en`

| Цель | Сдвиг в пределах диапазона жанра |
|---|---|
| `workout` | верх диапазона (+10…+20 от базы, не выше максимума жанра) |
| `party` | верхняя середина (+5…+12) |
| `drive` | середина (0…+5) |
| `mix` | базовый BPM жанра как есть |
| `focus` | нижняя середина (−5…−10) |
| `chill` | база или −5 |
| `sleep` | нижняя граница (−10…−20, не ниже минимума жанра) |

Не выходить за диапазон жанра: `174 BPM, sleepy lullaby` и
`60 BPM, high-energy party` — противоречивые теги, генерация плывёт.

## Анти-примеры

| ❌ Плохо | Почему | ✅ Как надо |
|---|---|---|
| `pop, not rock, not jazz, not metal, no rap, no screaming, female vocals` | **Список отрицаний жанров в вокальном треке** модель читает как теги жанров и смешивает стили вместо запрета | Один якорный жанр: `modern pop, …, female English vocals, clear and expressive` |
| `поп, быстрый темп, женский русский вокал` | Caption не английский — AceMusic Flash не понимает язык/вокал | Полностью по-английски: `modern pop, 115 BPM, …, female Russian vocals` |
| `<genre_en>, <bpm> BPM, <instruments>, <energy_en>, <vocal_en>` | Плейсхолдеры ушли в генерацию | Подставить конкретные значения из `themes.json` |
| `female vocals, male vocals, duet choir rappers` | Три вокала в одном треке без запроса | Один вокал-слот на трек |
| `instrumental with female vocals singing` | Противоречие: инструментал с вокалом | `instrumental, no vocals` — и больше ничего про вокал |
| `instrumental, no vocals, no drums, no bass, no synths, no singing, no choir` | Каскад отрицаний перегружает тег | Только `instrumental, no vocals` (единственное допустимое отрицание) |
| Полный абзац прозой: `This is an upbeat song about…` | Caption — теги, не предложение | Короткие теги через запятую, одна строка |
| `pop rock jazz house edm metal synthwave, female vocals` | Свалка жанров без якоря | Один жанр первым тегом; остальные звуки — слотами инструментов |

Главное правило отрицаний: **негативное перечисление жанров запрещено**,
особенно в вокальных треках. Позитивный якорь «жанр + инструменты +
энергия + вокал» работает лучше любых `not/no/never`.

## Чек-лист перед отправкой в AceMusic

- [ ] Одна строка, только английский, теги через запятую.
- [ ] Первый тег — жанр, `<bpm> BPM` присутствует числом.
- [ ] 2–4 инструмента из `caption_en` жанра.
- [ ] `energy_en` цели ровно из `themes.json` (не выдумывать заново).
- [ ] Ровно один вокал-слот ИЛИ `instrumental, no vocals`.
- [ ] Нет плейсхолдеров, нет списка отрицаний жанров, нет прозы.
- [ ] Длина ориентировочно 120–180 символов — не абзац и не два тега.
