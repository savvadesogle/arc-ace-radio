# «Нейро радио» (ace-radio) — архитектура

Приложение «Радио» — бесконечный аудиопоток: нейросеть на локальной
видеокарте непрерывно генерирует песни (текст/идея — через внешнее API,
музыка — через per-GPU headless-воркеры `generator_worker.py` из пакета
AceMusic, без `acemusic.exe serve`), а браузер играет только уже готовые
WAV-файлы. Пользователь выбирает **цель эфира**, **язык** и при желании
**жанр**; сервер сам решает, что генерировать дальше.

Документ описывает зафиксированную архитектуру. Фронт
(`index.html` / `app.js` / `styles.css` / `presets.js`) ходит **только**
в same-origin `/api/...` сервера радио — прямых запросов из браузера
к NeuralDeep, к AceMusic или к GPU-воркерам нет и быть не должно.

## 1. Диаграмма системы

```mermaid
flowchart LR
    subgraph Browser["Браузер 127.0.0.1:23800"]
        UI["index.html + app.js + styles.css<br/>пресеты: presets.js (fallback)"]
        Player["&lt;audio&gt; плеер + preload следующего трека<br/>EQ на WebAudio, поллинг state каждые 2 с"]
    end

    subgraph RadioServer["radio server.py (127.0.0.1:23800)<br/>stdlib ThreadingHTTPServer + продюсер"]
        HTTP["HTTP-обработчик<br/>статика, /api/presets, /api/radio/state,<br/>POST /api/radio/mode, POST /api/radio/played,<br/>/audio/&lt;id&gt;.&lt;ext&gt; (Range), legacy прокси /api/ace/*"]
        Producer["Продюсер + Dispatcher ahead-of-playback<br/>claim без дублей по пулам<br/>buffer = сумма по пулам, добирает по played"]
        GEN["GeneratorManager (headless_generator.py)<br/>JSON-Lines stdin/stdout, по воркеру на GPU<br/>state_db.json (persistence)"]
        Tracks[("settings.tracks_dir/&lt;id&gt;.opus<br/>дефолт &lt;ace-radio&gt;/tracks")]
    end

    subgraph NeuralDeep["NeuralDeep API (только для этого приложения)"]
        ND["POST https://api.neuraldeep.ru/v1/chat/completions<br/>модель qwen4-35b-a3b-noreason<br/>title + caption + lyrics (JSON)"]
    end

    subgraph Workers["Headless per-GPU воркеры generator_worker.py (AceMusic venv python)"]
        W0["pool-23765: A770 …0500 (без монитора)<br/>Vulkan1 = xpu:0<br/>GGML_VK_VISIBLE_DEVICES=1 + --audio-device xpu:0"]
        W1["pool-23766 (только TURBO): A770 …8500 (монитор)<br/>Vulkan0 = xpu:1<br/>GGML_VK_VISIBLE_DEVICES=0 + --audio-device xpu:1"]
        Pipe["Pipeline + worker_commands из пакета acemusic<br/>резидентные модели, сессии в gen-out/&lt;pool&gt;/sessions/"]
    end

    subgraph GPU["GPU: две Intel Arc A770 (инвариант карт, см. §2)"]
        Card0500["…0500 = Vulkan1 = xpu:0 (без монитора)"]
        Card8500["…8500 = Vulkan0 = xpu:1 (монитор)"]
    end

    UI --> HTTP
    Player -->|GET /audio/id.<ext>, Range| HTTP
    HTTP --> Producer
    Producer -->|идея: generate_idea()| ND
    Producer -->|JSON-Lines generate| GEN
    GEN --> W0
    GEN -.->|только turbo=true| W1
    W0 --> Pipe
    W1 --> Pipe
    W0 --> Card0500
    W1 -.-> Card8500
    Producer -->|готовый WAV| Tracks
    Tracks --> HTTP
    HTTP -.->|legacy прокси /api/ace/*<br/>работает только если внешний AceMusic запущен| AceLegacy["внешний AceMusic HTTP (опционально)"]
```

Ключевой инвариант: **браузер никогда не ждёт генерацию**. Он играет
только готовые WAV из ready-очереди; генерация опережает воспроизведение.

## 2. Компоненты и порты

| Компонент | Адрес | Назначение |
|---|---|---|
| Браузер (фронт) | `http://127.0.0.1:23800/` | Единственная точка входа пользователя. Открывать страницу нужно именно с порта 23800 (см. [TROUBLESHOOTING.md](TROUBLESHOOTING.md)). |
| radio `server.py` | `127.0.0.1:23800` | Раздаёт фронт, отдаёт состояние эфира и WAV, держит продюсера генерации и менеджер headless-воркеров (`GeneratorManager` из `headless_generator.py`), ведёт `state_db.json`. Реализация — только stdlib: `http.server.ThreadingHTTPServer`. |
| GPU-воркер `pool-23765` (headless) | процесс `generator_worker.py` под AceMusic venv python; порт не слушается | Основной генератор музыки: `Pipeline` + `worker_commands` из пакета `acemusic`, резидентные модели, JSON-Lines по stdin/stdout. Пара устройств: `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0` (карта …0500, без монитора). |
| GPU-воркер `pool-23766` (headless, TURBO) | процесс `generator_worker.py`; порт не слушается | Второй воркер только при `turbo=true`: сервер сам запускает его и сам останавливает при `turbo=false`. Пара устройств: `GGML_VK_VISIBLE_DEVICES=0` + `--audio-device xpu:1` (мониторная карта …8500). В single-режиме (`turbo=false`) второй воркер не запущен, вторая VRAM свободна. |
| Внешний AceMusic HTTP (legacy, опционально) | `127.0.0.1:23765` / `23766` | Для генерации **не требуется**: порты 23765/23766 остались только как `id`/лейблы пулов (`pool-23765`, `pool-23766`). Прокси `/api/ace/*` работает лишь если внешний AceMusic на 23765 реально запущен. |
| NeuralDeep API | `https://api.neuraldeep.ru/v1` | Внешний облачный API идей/текстов песен. Используется **только** приложением ace-radio. |
| GPU (две A770) | см. инвариант ниже | Одна физическая карта = одна пара (Vulkan-индекс для LM, XPU-индекс для аудио). Путать индексы нельзя — см. TROUBLESHOOTING «Не та карта». |

**Инвариант карт (финальный контракт, по UUID):**

- `…8500` = **Vulkan0 = xpu:1** — карта с монитором.
- `…0500` = **Vulkan1 = xpu:0** — карта без монитора.

Пары пулов следуют из него жёстко:

- **pool-23765: `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0`** → карта …0500.
- **pool-23766 (TURBO): `GGML_VK_VISIBLE_DEVICES=0` + `--audio-device xpu:1`** → карта …8500.

Сервер и GPU-воркеры слушают только loopback (`127.0.0.1`, у воркеров
вообще нет сетевого порта — только stdin/stdout) и наружу не торчат.

## 3. Продюсер и предгенерация (ahead-of-playback)

### Почему нельзя генерировать «по клику»

Генерация одного трека — это цепочка «идея → LM → DiT → WAV». Её
длительность сопоставима с длиной самой песни и сильно плавает от
трека к треку (real-time factor на этом железе близок к 1, а не к
0.1). Если стартовать генерацию в момент нажатия кнопки пользователем,
эфир встанет на десятки секунд.

Поэтому сервер работает как радиостанция с запасом: продюсер
**заранее** генерирует треки на GPU быстрее реального времени и
держит ready-очередь глубиной `buffer` (по умолчанию 3; в UI —
«Треков вперёд», 1–5). Пока слушатель слушает текущий трек, следующие
1–3 уже лежат готовыми WAV-файлами. Браузер в момент `ended`/skip
просто переключается на следующий готовый файл (фронт дополнительно
preload-ит его во второй `<audio>`), а серверу в этот момент уходит
`POST /api/radio/played`, и продюсер добирает недостающие треки.

Следствия:

- **Dispatcher/claim, без дублей.** Продюсер работает через
  диспетчер пулов: задача на генерацию *claim*-ится ровно одним
  воркером ровно у одного пула (`pool-23765` или `pool-23766`),
  повторных claim одного трека двумя пулами не бывает. В single-режиме
  claim возможен только у `pool-23765`; в TURBO — у любого свободного
  пула. Глубина очереди считается по сумме пулов: условие добора —
  `max(0, len(ready) - 1) + generating + starting >= buffer`.
  `ready[0]` — это `now_playing` (уже играет), он НЕ входит в запас
  «вперёд»; счётчик `generating`/claim-ов суммируется по пулам, а не
  держится на каждый пул отдельно. Значение «buffer» — глубина
  ready-очереди впереди играющего трека, а не множитель параллельности.
  В TURBO действует приоритет GPU: основной `pool-23765` всегда берёт
  нужную задачу первым. Второй `pool-23766` может claim-ить только при
  голоде очереди: `ahead_ready == 0` (впереди играющего нет готовых
  треков), основной пул уже занят (`pool_busy` != null), и суммарный
  `in_flight < buffer`. Поэтому один недостающий следующий трек
  (`ready=[играет, следующий]`, buffer=2) всегда уходит на основной GPU.
- Запас сглаживает джиттер: если один трек генерировался дольше
  обычного, очередь из 3+ готовых перекрывает паузу.
- Если очередь пуста и идёт генерация, фронт показывает
  «⏳ Генерируем трек…» и ждёт следующий поллинг состояния.

## 4. Потоки данных по кадрам

### 4.1 Старт и первый трек

1. Браузер открывает `http://127.0.0.1:23800/` → сервер отдаёт
   `index.html`, `app.js`, `styles.css`, `presets.js`.
2. Фронт рендерит пилюли/жанры из `presets.js` (fallback) и сразу
   запрашивает `GET /api/presets` (авторитетный список с сервера) и
   `GET /api/radio/state`.
3. Продюсер сервера при старте видит пустую очередь и запускает цикл
   генерации (см. 4.4). Состояние при этом: `now_playing = null`,
   `generating = <трек в работе>`.
4. Фронт каждые 2 с опрашивает `/api/radio/state`; после поллинга,
   где появился готовый трек, подставляет его в плеер. Звук начнётся
   только после клика Play (политика автовоспроизведения браузеров,
   см. TROUBLESHOOTING).

### 4.2 Смена режима (цель / язык / жанр / настройки)

1. Пользователь кликает пилюлю цели, пилюлю языка или карточку жанра
   (либо меняет расширенные настройки и отпускает поле).
2. Фронт собирает полный объект режима из текущего UI-состояния
   (`goal`, `lang`, `genre_id`, `buffer`, `settings{...}`) и шлёт
   `POST /api/radio/mode`.
3. Сервер сохраняет режим. Уже готовые треки очереди **не выбрасываются**
   — эфир доигрывает запас; новые генерации продюсера сразу идут
   по новому режиму: цель задаёт пул жанров/энергию, `lang`
   (`all/ru/en/instrumental`) — распределение языков, закреплённый
   `genre_id` (карточка жанра) — жёсткий жанр вместо пула цели.
4. Сервер отвечает свежим `state`; фронт перерисовывает активные
   пилюли, подпись «Дальше: …», историю и продолжает опрос.

### 4.3 Окончание трека / skip (`played`)

1. Событие `ended` плеера (или кнопка «Следующий» → skip) на фронте.
2. Фронт оптимистично переключается на следующий готовый трек из
   `ready` (если есть в последнем state) и параллельно шлёт
   `POST /api/radio/played` с `{id}` закончившегося эфирного трека.
   Повтор трека из истории played **не** шлёт — это локальный replay,
   эфир не сдвигается.
3. Сервер помечает трек сыгранным: уводит его из `now_playing` в
   `history`, продвигает следующий готовый трек в `now_playing`,
   атомарно пишет `state_db.json`.
4. Продюсер видит, что сумма по пулам `max(0, len(ready) - 1) + (active
   generating/claim по пулам pool-23765/pool-23766)` (треки впереди
   играющего `ready[0]`) упала ниже `buffer`, и Dispatcher claim-ит
   недостающую задачу ровно у одного свободного
   пула (без дублей: один трек — один claim — один пул). В single
   активен только `pool-23765`; при `turbo=true` claim может уйти
   в `pool-23766`.
5. Ответ `played` — свежий `state` (фронт tolerant и к пустому телу:
   тогда просто делает поллинг).

### 4.4 Цикл генерации одного трека (продюсер)

1. Продюсер выбирает параметры трека по режиму: жанр из пула цели
   (или закреплённый `genre_id`), язык по `lang`, пол вокала и т.п.
2. **Идея:** `neuraldeep.generate_idea(...)` →
   `{title, caption, lyrics, language, source}`. При недоступности
   API возвращается локальный fallback с `source="fallback"`
   (см. раздел 6). Caption — английские теги в стиле ACE Flash
   (жанр, инструменты, настроение/энергия, темп, вокал).
3. **Музыка:** Dispatcher claim-ит свободный пул (`pool-23765` всегда;
   `pool-23766` только при `turbo=true`) и отправляет JSON-Lines
   `{"op":"generate","job":"<track_id>","options":{...}}` в
   headless-воркер этого пула (`generator_worker.py`, AceMusic venv
   python, резидентные модели). Payload: `caption`, `lyrics`,
   `abc=false`, `music=true`, `streaming=true` (окна 768 кадров, redo=16),
   `duration` (фактическая на трек), `seed`, `sampler` **lowercase**
   (`ab3`/`midpoint`/`euler16`/`euler`/`euler50`), `steps` (канонические:
   ab3=15, midpoint/euler16/euler=16, euler50=50), `redo`, `score_batch`,
   `cfg_scale=1.0`, `concurrency=1`, плюс `language` (`ru`/`en`, только
   для вокала) и `bpm` (если выбран `pick_bpm`). `plan_caption` в
   контракте **не используется** и не отправляется. Claim уникален:
   второй пул тот же трек не подхватывает.
4. **Ожидание:** воркер отвечает событиями `generation_progress`
   (`stage/current/total`), `metadata`, `done` или `error` по stdout;
   сервер нормализует прогресс в `track.progress`. Таймаут трека —
   25 мин; transient-ошибка воркера → один retry, в TURBO — перенос
   задачи на второй пул.
5. **Публикация (Opus):** воркер пишет `music.wav` в `gen-out/<pool>/sessions/<session>/`;
   сервер транскодирует его в Ogg Opus 256 kbps и атомарно публикует в `<settings.tracks_dir>/<id>.opus` (без ffmpeg — переносит WAV как есть)
   (дефолт `<ace-radio>/tracks`; см. storage в §9/§10) и просит воркер
   удалить сессию (`{"op":"discard","path":...}`).
6. Трек из `generating` переходит в `ready`, добавляется в историю
   как queued, `state_db.json` переписывается. Продюсер решает,
   добирать ли ещё (сумма по пулам < buffer), и цикл повторяется.

## 5. Форматы данных

### 5.1 `GET /api/radio/state` и ответы на POST

```json
{
  "mode": {
    "goal": "mix",
    "lang": "all",
    "genre_id": null,
    "buffer": 2,
    "turbo": false,
    "settings": {
      "seed": -1,
      "sampler": "ab3",
      "steps": 15,
      "cfg_scale": 1.0,
      "redo": 16,
      "score_batch": 4,
      "duration": 180,
      "crossfade_sec": 6,
      "diversity": { "enabled": true, "cooldown": 2, "strict": true },
      "instruments": []
    }
  },
  "cache": {
    "ready_count": 2,
    "generating_count": 1,
    "buffer_target": 2,
    "starting_count": 0,
    "pools_secondary_status": "stopped"
  },
  "pools": [
    { "id": "pool-23765", "label": "Vulkan1 · A770-2", "port": 23765,
      "busy": true, "current_track_id": "…", "status": "ready", "managed": false },
    { "id": "pool-23766", "label": "Vulkan0 · A770-1", "port": 23766,
      "busy": false, "current_track_id": null, "status": "stopped", "managed": false }
  ],
  "storage": { "tracks_dir": "C:/…/ace-radio/tracks", "drive": "C:", "free_gib": 23.4 },
  "now_playing": { "...track..." },
  "ready": [ { "...track..." } ],
  "generating": { "...track..." },
  "generating_tracks": [ { "...track..." } ],
  "history": [ { "...track..." } ]
}
```

- `mode.genre_id = null` — жанр следует цели эфира; конкретный id —
  жанр закреплён пользователем. `settings.duration` — **минимум**
  длительности (clamp 180..300; фактическая на трек — `random` от
  минимума до 300, хранится в `requested_duration_sec`/`duration_sec`).
- `mode.sampler` — только lowercase allowlist (`ab3`/`midpoint`/`euler16`/
  `euler`/`euler50`); `steps` канонизируются по сэмплеру (ab3=15,
  midpoint/euler16/euler=16, euler50=50).
- `mode.settings.instruments` — акценты инструментов: список id из
  `presets.INSTRUMENTS` (до `INSTRUMENT_LIMIT = 4`; неизвестные/дубли/
  мусор отбрасываются `normalize_instruments`). По умолчанию `[]`.
- `state.storage` — каталог WAV, реально используемый сейчас
  (`{tracks_dir, drive, free_gib}`); фронт показывает именно его.
- `cache` — сводка для UI: `ready_count`, `generating_count` (все активные
  генерации), `buffer_target` (цель `mode.buffer`), `starting_count`
  (claim-ы пулов, трек ещё не опубликован), `pools_secondary_status`
  (`stopped`/`starting`/`ready`/`down` — статус TURBO-воркера `pool-23766`).
- `pools[]` — по одному на активный пул (в single только `pool-23765`, при
  `turbo=true` оба): `id`, `label`, `port`, `busy`, `current_track_id`,
  `status` (воркер: `ready`/`starting`/`down`/`stopped`), `managed`
  (true для TURBO-воркера, поднятого сервером).
- `now_playing` — эфирный трек (может быть `null`, пока генерируется первый).
- `ready` — готовые треки очереди в порядке воспроизведения.
- `generating` — трек в работе основного пула (или `null`);
  `generating_tracks` — все треки в работе по пулам (TURBO: до двух).
- `history` — сыгранные и **failed**-треки для блока «Сегодня в эфире»:
  UI сортирует свежие сверху по `played_at → started_at → created_at`
  и показывает `HH:MM` + длительность. Записи `failed` сохраняются,
  осиротевшие треки с диска тоже попадают в `history`: при наличии сайдкара
  `<tracks_dir>/<id>.json` запись восстанавливается целиком, без него —
  заглушка с `source="orphan-wav"`.
- `state_db.json` (в `.gitignore`) хранит `{mode, turbo, tracks_dir,
  ready, history}` и атомарно переписывается; при рестарте сервер
  восстанавливает режим/очередь/историю, а `turbo` **не**
  восстанавливается молча (действует `RADIO_TURBO_DEFAULT`).

### 5.2 Объект трека (track)

Поля, которые читает фронт (`app.js`):

| Поле | Тип | Смысл |
|---|---|---|
| `id` | str/int | Идентификатор трека; имя файла `<settings.tracks_dir>/<id>.opus` (или `.wav`), URL `/audio/<id>.<ext>` |
| `title` | string | Название песни |
| `genre_id` | string | Id жанра из пресетов (см. раздел 7) |
| `genre_label` | string | Человекочитаемое название жанра |
| `lang` | `ru` / `en` / `instrumental` | Язык трека (конкретный, не `all`) |
| `bpm` | number | Темп, если известен |
| `duration_sec` | number | Фактическая длительность готового трека |
| `caption` | string | Английские теги стиля (показываются в панели «Слова») |
| `lyrics` | string | Структурированный текст (`[Verse]`, `[Chorus]`…), `""` для инструментала |
| `audio_url` | string \| null | URL файла, `/audio/<id>.<ext>`; `null` у записи из `state_db`, если аудиофайл на диске не найден |
| `audio_missing` | bool (опц.) | `true` — аудиофайла нет на диске (ready после восстановления или played-запись истории после prune): запись видна, но не играет |
| `status` | string | `ready` / `generating` / `played` / `failed` |
| `requested_duration_sec` | number | Запрошенная длительность трека (минимум..300) |
| `started_at` / `played_at` / `created_at` | ISO-строка | Времена трека; история сортируется по `played_at → started_at → created_at` |
| `source` | string | `neuraldeep` / `fallback` / `orphan-wav` |
| `pool_id` / `pool_port` | string / number | Пул (`pool-23765` / `pool-23766`), на котором трек генерировался |
| `seed` | number | Фактически использованный seed (эхо воркера из `metadata`, иначе значение из payload) |
| `finished_at` | ISO-строка | Время публикации готового аудио |
| `generation` | object | Полный рецепт генерации: `options` (точный payload воркера: caption, lyrics, seed, sampler, steps, redo, score_batch, cfg_scale, duration, language, bpm, streaming/fixed_window/...), `idea` (source, model, language, duration_sec, bpm_hint, recent_titles), `pick` (genre_id, lang, vocal_gender, bpm, target_energy, pick_seq), `mode` (goal, lang, genre_id, buffer, settings на момент генерации), `worker` (pool_id, pool_port, generator), `result` (ace_id, session_id, samples, duration_sec, music_tokens, wav_gain, wav_bytes, metadata, attempts), `audio` (file, ext, format, opus_bitrate_kbps, bytes), `started_at`, `finished_at` |

### 5.3 Остальные endpoints

| Endpoint | Метод | Смысл |
|---|---|---|
| `/` (+ статика) | GET | `index.html`, `app.js`, `styles.css`, `presets.js` |
| `/api/presets` | GET | Авторитетные списки `{goals, langs, genres, instruments, instrument_groups, instrument_limit, storage{default_tracks_dir, drives[]}}`; `instruments[]` = `{id, label, tag, group}`, `instrument_groups[]` = `{id, label}`, `instrument_limit = 4`; `storage.drives[]` = `{drive, root, free_gib, used_gib, is_default}`; фронт при недоступности остаётся на `presets.js` |
| `/api/radio/state` | GET | Состояние эфира (5.1); фронт опрашивает каждые 2 с |
| `/api/radio/mode` | POST | Смена режима (4.2); тело — полный объект режима, ответ — state |
| `/api/radio/played` | POST | `{id}` закончившегося эфирного трека (4.3); ответ — state |
| `/api/radio/generate` | POST | Ручное «Сгенерировать»: `{count?}` (по умолчанию 1) — один трек сверх `buffer`, работает и при полной очереди; ответ — state (`cache.extra_generations` — сколько ручных слотов ещё ждёт) |
| `/api/radio/generation/pause` | POST | Пауза генерации: `{paused: true\|false}` (по умолчанию true) — активный воркер замораживается (suspend дерева процессов), новые треки не стартуют даже при пустой очереди; флаг переживает рестарт (`cache.generation_paused`), ответ — state |
| `/api/radio/generation/stop` | POST | Ручной «Стоп»: прервать активную генерацию сейчас (kill воркера, трек-заглушка убирается из state без записи в историю); ответ — state |
| `/audio/<id>.<ext>` | GET + `Range` | Готовый трек (Ogg Opus 256 kbps; `.wav` для старых) с частичной отдачей (206), нужен браузеру для перемотки/EQ |
| `/api/ace/*` | GET/POST (allowlist) | **Legacy** прокси на HTTP AceMusic `pool-23765`; работает только если внешний AceMusic запущен, для генерации не используется |

## 6. Идеи и тексты: NeuralDeep и локальный fallback

Модуль `neuraldeep.py` (только stdlib, `urllib`) генерирует идею песни:

- Запрос: OpenAI-совместимый
  `POST https://api.neuraldeep.ru/v1/chat/completions`, модель по
  умолчанию `qwen4-35b-a3b-noreason` (бесплатный тариф, без reasoning-токенов),
  `temperature=0.85`, `max_tokens` подбирается по фактической длительности
  трека (`_max_tokens_for_duration`; база `MAX_TOKENS=1100`), таймаут
  45 с, до 3 попыток с backoff (1 с, 3 с; учитывается `Retry-After`).
- Ответ модели обязаны быть одним JSON-объектом
  `{title, caption, lyrics}`; lyrics структурируются тегами
  `[Intro]/[Verse]/[Chorus]/[Bridge]/[Outro]` строго на целевом языке.
  Для `instrumental` lyrics принудительно пустые.
- **Fallback:** при любой недоступности API (нет ключа, квота 429,
  сеть, битый JSON, таймаут) `generate_idea()` возвращает локальную
  идею из шаблонов (`source="fallback"`): название из списка,
  caption собирается из жанра/настроения цели/вокала, строки —
  из жанровых пулов RU/EN. Эфир не останавливается ни при каком
  сбое NeuralDeep; `source` в результате позволяет диагностировать,
  откуда пришла идея.
- **Акценты инструментов (`instruments`):** `generate_idea(...,
  instruments=[ids])` добавляет в user-промпт требование включить
  выбранные инструменты (по-русски с английским тегом: `Фортепиано
  (piano), Саксофон (saxophone)`) и дословно указать каждый английский
  тег в caption. После разбора ответа (и в fallback) недостающие теги
  дописываются в конец caption как `, featuring <tag>, ...`
  (идемпотентно, проверка — case-insensitive substring). В idea
  возвращается `instruments: [id, ...]`; при пустом списке поведение и
  форма ответа не меняются. `server.fallback_idea` делает то же самое.

## 7. Цели, жанры, языки, настройки генерации

### Цели эфира (`goal`)

`mix` (Всё), `workout` (Тренировка), `focus` (Фокус и работа),
`chill` (Вечер и релакс), `drive` (Дорога), `party` (Вечеринка),
`sleep` (Сон). Цель задаёт пул жанров, энергию и темп настроения;
подсказки настроения/темпа по целям также живут в
`neuraldeep.py` (`_GOAL_HINTS`).

### Жанры (`genre_id`) — 28

`pop`, `rock`, `hiphop`, `synthwave`, `lofi`, `house`, `dnb`, `jazz`,
`indiefolk`, `ambient`, `orchestral`, `metal`, `punk`, `indiealt`, `rnb`,
`funkdisco`, `reggae`, `blues`, `country`, `chanson`, `authorsong`,
`children`, `techno`, `trance`, `dubstep`, `classical`, `latin`, `piano`
(авторитетный список — `presets.py` / `GET /api/presets` / `presets.js`).

### Языки (`lang`)

Пилюли UI: `all` / `ru` / `en` / `instrumental`. Конкретный трек всегда
несёт фактический язык `ru` / `en` / `instrumental` (`all` на стороне
сервера разрешается в случайный вокальный язык).

### Расширенные настройки

| Настройка | Значение по умолчанию | Смысл |
|---|---|---|
| Сид (`seed`) | `-1` (случайный) | Seed генерации воркера |
| Треков вперёд (`buffer`) | 2 на сервере (UI: 1–5) | Глубина ready-очереди ВПЕРЕДИ играющего (`ready[0]` = `now_playing` не считается), сумма по пулам: `max(0, len(ready) - 1) + active generating/claim (pool-23765+pool-23766) >= buffer`. Claim без дублей — один трек у одного пула (см. §4.1/§4.3) |
| Солвер DiT (`sampler`) | `ab3` — **lowercase** allowlist | Только `ab3`, `midpoint`, `euler16`, `euler`, `euler50` (иначе `ab3`). Регистр важен |
| Guidance (`cfg_scale`) | `1.0` | Классификатор-фри гайданс; воркер получает `cfg_scale=1.0` (и `concurrency=1`) |
| Шаги DiT (`steps`) | канонические по сэмплеру | `ab3=15`, `midpoint/euler16/euler=16`, `euler50=50` |
| Язык вокала (`language`) | `ru` / `en` | Поле вокала трека: язык текста и пения. `instrumental` — без вокала; в payload воркера `language` уходит только для `ru`/`en` |
| Темп (`bpm`) | из caption/цели | Поле трека; в payload воркера `bpm` уходит, если выбран `pick_bpm` |
| Пересчитать хвост (`redo`) | 16 | Параметр redo в воркере |
| Обновление нотной записи (`score_batch`) | 4 | Параметр score batch в воркере |
| Длительность (`duration`) | 180 — **минимум** | Clamp 180..300. На каждый трек один раз выбирается `random.randint(минимум, 300)`; фактическое значение идёт в NeuralDeep и в payload воркера. UI-опции минимума: 180/240/300 |
| Кроссфейд (`crossfade_sec`) | 6 | Длина склейки треков, 0..12 с |
| Акценты инструментов (`instruments`) | `[]` | До 4 id из палитры `presets.INSTRUMENTS` (32 инструмента, 6 групп); гарантированно попадают в английский caption и промпт планировщика идей |

`settings.instruments` — единственный способ «заказать» конкретные
инструменты: список нормализуется (`normalize_instruments`: только
известные id, без дублей, максимум `INSTRUMENT_LIMIT = 4`) в
`_valid_settings` при `POST /api/radio/mode` и при восстановлении
режима. Выбранные инструменты уходят в `build_idea` →
`neuraldeep.generate_idea(..., instruments=...)` / `fallback_idea(...)`;
акценты гарантируются в английском `caption` (теги из `instruments[].tag`)
и в промпте, а id попадают в `idea["instruments"]` и
`track.generation.idea.instruments`.

Payload в headless-воркер формируется из этих настроек: `caption`,
`lyrics`, `abc=false`, `music=true`, `streaming=true`,
`duration`, `seed`, `sampler`, `steps`, `redo`,
`score_batch`, `cfg_scale=1.0`, `concurrency=1`, плюс `language`
(`ru`/`en` для вокала) и `bpm` (при `pick_bpm`). `plan_caption` не
отправляется.

## 8. Файлы и их назначение

Каталог приложения: `C:\Users\uuk\.config\acemusic\ace-radio\`

| Файл | Назначение |
|---|---|
| `server.py` | Сервер радио: HTTP (`ThreadingHTTPServer`, порт 23800), продюсер/диспетчер генерации, запуск и менеджмент headless-воркеров (`GeneratorManager`), NeuralDeep, статика/WAV, legacy-прокси `/api/ace/*`, персистентность `state_db.json` |
| `headless_generator.py` | Менеджер per-GPU воркеров: `PoolWorker`/`GeneratorManager` (stdlib): спавн `generator_worker.py`, JSON-Lines stdin/stdout, прогресс/`done`/`error`, health, restart, сбор логов, проверка привязки карт по логам |
| `generator_worker.py` | Headless-воркер одного GPU (исполняется AceMusic venv python): `Pipeline`/`worker_commands` из пакета `acemusic`, резидентные модели, `op: generate/discard/health/shutdown`, пишет `music.wav` в `gen-out/<pool>/sessions/` |
| `presets.py` | Авторитетные пресеты (28 жанров, 7 целей, языки, палитра `INSTRUMENTS`/`INSTRUMENT_GROUPS`/`INSTRUMENT_LIMIT`, `DEFAULT_MODE`/`DEFAULT_SETTINGS`), отдаются `GET /api/presets`; `caption_tags`/`label_en` для caption |
| `index.html` | Разметка фронта «Нейро радио»: плеер, пилюли цели/языка, карточки жанров, расширенные настройки, история, EQ |
| `app.js` | Логика фронта: поллинг state (2 с), POST mode/played, плеер + preload следующего трека + кроссфейд, WebAudio EQ/анализатор, волна, история (свежие сверху по `played_at→started_at→created_at`, `HH:MM` + длительность) и закладки (localStorage) |
| `styles.css` | Стили фронта |
| `presets.js` | Офлайн-копия пресетов (`window.RADIO_PRESETS`): goals/langs/genres/instrument_groups/instruments/instrument_limit. Fallback, если `/api/presets` недоступен. ID зафиксированы контрактом с сервером |
| `neuraldeep.py` | Генерация идей/текстов через NeuralDeep API + локальный fallback. Ключ читается только здесь (env / `.env`) |
| `test_neuraldeep.py` | Смок-тесты neuraldeep: `python test_neuraldeep.py` (offline fallback), `--live` — реальные вызовы API |
| `state_db.json` | Персистентность (`mode`, `turbo`, `tracks_dir`, `ready`, `history`), атомарная запись; в `.gitignore` |
| `.env` | Секреты приложения (ключ NeuralDeep). Во фронт, логи и статику не попадает |
| `settings.tracks_dir` (дефолт `<ace-radio>/tracks`, env `TRACKS_DIR`) | Готовые треки: `<tracks_dir>/<id>.opus` (Ogg Opus 256 kbps, `TRACK_OPUS_BITRATE`) или `.wav` (legacy/без ffmpeg), отдаются как `/audio/<id>.<ext>` |
| `gen-out/<pool>/` | Рабочие каталоги воркеров (`sessions/<id>/music.wav`, `logs/lm.log`, `logs/audio.log`); в `.gitignore` |
| `ops/start-radio.ps1` | Лаунчер: сервер радио + env `ACE_PYTHON`/`ACE_MODELS`/`RADIO_GENERATOR=headless`/`RADIO_TURBO_DEFAULT`; `acemusic.exe` не запускает |
| `ops/stop-radio.ps1` | Остановка сервера радио (проверка владельца порта) + добивание оставшихся `generator_worker.py`; `-StopAceMusic` — опционально для legacy AceMusic |
| `docs/` | Эта документация (`ARCHITECTURE.md`, `TROUBLESHOOTING.md`, `ARC_PATCHES.md`) |

## 9. Переменные окружения и конфигурация

| Переменная | Где задаётся | Смысл |
|---|---|---|
| `NEURALDEEP_API_KEY` | `ace-radio/.env` (или env процесса сервера) | Ключ NeuralDeep API. Только серверный секрет, см. раздел 11 |
| `NEURALDEEP_MODEL` | env (необязательно) | Модель override; по умолчанию `qwen4-35b-a3b-noreason` |
| `NEURALDEEP_TIMEOUT` | env (необязательно) | Таймаут запроса идеи, сек; по умолчанию 45 |
| `ACE_PYTHON` | env лаунчера / `server.py` (дефолт — python.exe из runtime AceMusic на этой машине) | Интерпретатор для `generator_worker.py` (AceMusic venv python) |
| `ACE_MODELS` | env лаунчера / `server.py` (дефолт — `…\.local\share\acemusic\models`) | Каталог моделей, передаётся воркеру `--models` |
| `RADIO_GENERATOR` | env лаунчера (`headless`) | Маркер режима генерации; `acemusic.exe` не используется |
| `RADIO_TURBO_DEFAULT` | env лаунчера (`1` только с `-Turbo`) | Дефолт TURBO при старте сервера; TURBO из `state_db.json` молча **не** восстанавливается |
| `GGML_VK_VISIBLE_DEVICES=1` | env воркера `pool-23765` (ставит `headless_generator.py`) | LM-воркер видит только карту …0500 (Vulkan1) — Q4_K_M GGUF на второй A770 |
| `--audio-device xpu:0` | аргумент запуска воркера `pool-23765` | Та же физическая карта …0500 через SYCL/oneAPI-нейминг (xpu:0) |
| `GGML_VK_VISIBLE_DEVICES=0` | env воркера `pool-23766` (только TURBO) | LM-воркер видит только мониторную карту …8500 (Vulkan0) |
| `--audio-device xpu:1` | аргумент запуска воркера `pool-23766` (только TURBO) | Та же физическая карта …8500 через SYCL/oneAPI-нейминг (xpu:1) |
| `TRACKS_DIR` | env процесса радио (необязательно) | Каталог готовых WAV. Переопределяет дефолт `<ace-radio>/tracks`; явный `settings.tracks_dir` в режиме — выше env |
| `turbo` (поле режима, не env) | `POST /api/radio/mode` / `ops/start-radio.ps1 -Turbo` (`RADIO_TURBO_DEFAULT=1`) | `false` = single: только воркер `pool-23765`, второй воркер не запущен, вторая VRAM ~0. `true` = TURBO: сервер сам поднимает воркер `pool-23766` и останавливает его при `turbo=false`; `acemusic.exe` не участвует |

Соответствие карт (важно не перепутать): **…0500 = Vulkan1 = xpu:0**
(без монитора) — `pool-23765` (`GGML=1` + `xpu:0`);
**…8500 = Vulkan0 = xpu:1** (с монитором) — `pool-23766` только в
TURBO (`GGML=0` + `xpu:1`). Перепутанные Vulkan/XPU индексы = «не та
карта». Как проверить по логам (`gen-out/<pool>/logs/lm.log` —
`Found 1 Vulkan devices`, `audio.log` — `PyTorch audio worker on xpu:0/1`)
— в [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

### Запуск, TURBO и остановка (`ops/start-radio.ps1` / `ops/stop-radio.ps1`)

- `server.py` сам запускает per-GPU headless-воркеры `generator_worker.py`
  (по одному на GPU), передавая `ACE_PYTHON`, `ACE_MODELS`,
  `GGML_VK_VISIBLE_DEVICES` и `--audio-device`. `acemusic.exe` не
  запускается. Модели грузятся лениво при первом job (прогрев ~1–2 мин
  на воркер), `Pipeline` создаётся сразу при старте воркера.
- Лаунчер `ops/start-radio.ps1`: параметры `-RadioPort`, `-Turbo`
  (ставит `RADIO_TURBO_DEFAULT=1`), `-NoBrowser`. Legacy-флаги
  `-NoAceMusic` / `-AcePort` / `-AcePort2` принимаются и игнорируются.
- Без `-Turbo` — **single**: поднимается только воркер `pool-23765`
  (`GGML=1` + `xpu:0`, карта …0500). Второй воркер не запущен.
- С `-Turbo` (или `turbo=true` в режиме) — сервер сам поднимает второй
  воркер `pool-23766` (`GGML=0` + `xpu:1`, карта …8500) и останавливает
  его при `turbo=false`.
- `ops/stop-radio.ps1` останавливает сервер радио (владелец `-RadioPort`
  проверяется: python + `ace-radio\server.py`) и **добивает оставшиеся
  процессы `generator_worker.py`**. `-StopAceMusic` опционален и нужен
  только для legacy-внешнего `acemusic.exe` на 23765/23766.

## 10. Ротация и чистка каталога трэков (`tracks_dir`)

- Каждый готовый трек — один файл `<settings.tracks_dir>/<id>.opus` (`.wav` при `TRACK_AUDIO_FORMAT=wav`)
  (дефолт `<ace-radio>/tracks`, env `TRACKS_DIR`); имя файла и
  `audio_url` (`/audio/<id>.<ext>`) производны от `id` трека; расширение — фактическое на диске.
- Смена `tracks_drive`/`tracks_dir` = миграция: сервер переносит
  существующие WAV в новый каталог (копия + проверка размера + удаление
  оригинала); `state.storage` показывает актуальный каталог,
  `GET /api/presets` → `storage.drives[]` (`{drive, root, free_gib,
  used_gib, is_default}`) даёт список дисков для выбора.
- Файл нужен, пока трек либо в эфире/очереди, либо доступен из
  истории для повтора. Сыгранные треки не удаляются мгновенно:
  история («Сегодня в эфире») опирается на те же файлы.
- Ротация — задача продюсера/сервера: при `played > ~30` или
  `файлов > ~30` (`MAX_PLAYED_KEPT`/`MAX_FILES_KEPT`) старые played WAV
  удаляются с диска, а их записи в `history` сохраняются с
  `audio_url=null` + `audio_missing=true` (в ответе cap `HISTORY_KEEP=60`
  записей). Сайдкары метаданных `<id>.json` при этом НЕ удаляются.
  Файл текущего/готового трека не удаляется.
- **Персистентность и восстановление:** `state_db.json` (атомарная
  запись `tmp + os.replace`, в `.gitignore`) хранит `{mode, turbo,
  tracks_dir, ready, history}`. При старте сервер восстанавливает
  режим/настройки, `ready` и `history`; ready-запись без WAV на диске
  остаётся, но помечается `audio_url=null` + `audio_missing=true`.
  Осиротевшие файлы (`<12hex>.opus`/`<12hex>.wav` в `tracks_dir`, не известные
  `state_db`) восстанавливаются в `history` (`source="orphan-wav"`), а
  сайдкары `<12hex>.json` возвращают полную запись (заголовок, caption,
  `generation`, статус), даже если аудио уже удалено prune-политикой.
  `audio_missing=true` ставится всем played-записям без файла на диске.
  `turbo` из БД молча **не** восстанавливается: действует
  `RADIO_TURBO_DEFAULT` (лаунчер `-Turbo`), при расхождении — лог.
- Ручная чистка допустима только для треков вне удерживаемого окна;
  удаление файла текущего трека ломает воспроизведение.

## 11. Безопасность ключа NeuralDeep

- Ключ (`NEURALDEEP_API_KEY`) живёт **только** в `ace-radio/.env`
  (приоритет — env переменной процесса; `neuraldeep.load_key()`
  сначала смотрит env, потом `.env` рядом с модулем).
- Во фронт ключ не попадает никогда: браузер ходит только в
  same-origin `/api/...`; `app.js` не содержит и не запрашивает
  никаких ключей. Статика сервера — только публичные файлы фронта,
  `.env` не раздаётся.
- Ошибки модуля не содержат ключ: `NeuralDeepError` несёт только
  HTTP-код/детали ответа; для диагностики ключ маскируется
  (`_mask()`: первые 3 и последние 4 символа).
- NeuralDeep используется **только** этим приложением — ключ не
  шарится с другими сервисами.
- Сервер радио (`127.0.0.1:23800`) и headless-воркеры слушают только
  локально (у воркеров вообще нет сетевого порта, только stdin/stdout):
  извне ключ и эфир недоступны. `.env` нельзя коммитить в репозиторий
  и публиковать.

## 12. Как добавить жанр или цель

### Новый жанр

1. **Сервер (авторитетный список):** добавить жанр в `presets.py`
   (`GENRES[]` → `GET /api/presets` → `genres[]`):
   `{id, label, label_en, caption_tags}`. Id — стабильный контракт,
   не переименовывать задним числом. `label_en`/`caption_tags` идут в
   идею/подсказки NeuralDeep.
2. **Фронт fallback:** продублировать запись в `presets.js`
   (`RADIO_PRESETS.genres`) с тем же id — иначе при недоступном
   сервере жанр не появится в UI (иконка во фронте — по таблице id →
   иконка в `app.js`, а не поле пресета).
3. **Идея/fallback (`neuraldeep.py`):** при необходимости добавить
   строки в пулы `_LINES_EN`/`_LINES_RU` и ключ в `_GENRE_KEYS`
   (подстроки для матчинга по id/labels). Без этого новый жанр просто
   получит `general`-строки fallback — работать будет, но беднее.
4. **Пулы/веса/энергия/темп (`server.py`):** внести жанр в
   `GENRE_POOLS` (веса по целям), `GENRE_ENERGY`, `GENRE_BPM`; при
   необходимости — в `pool`-списки целей в `presets.py`. Без этого
   жанр попадёт только в `mix`-пул (если явно задан в `GENRE_POOLS`)
   и не будет выбираться целями.

### Новая цель

1. **Сервер:** добавить цель в `presets.py` (`GOALS[]`:
   `{id, label, label_en, pool, langs, lang_weights?, energy_en,
   vocal_mode}`) и её веса жанров/веса языков/энерго-дугу в
   `server.py` (`GENRE_POOLS`, `LANG_MIX`, `ENERGY_ARCS`, при
   необходимости `LANG_WEIGHTS`-логику).
2. **Фронт fallback:** добавить запись в `presets.js` (`RADIO_PRESETS.goals`).
3. **NeuralDeep-подсказка:** добавить запись в `_GOAL_HINTS` в
   `neuraldeep.py` — `(mood, tempo)` на английском; без неё сработает
   дефолтная подсказка («pleasant, engaging…»).

Проверка после добавления: перезапустить сервер радио, открыть
`http://127.0.0.1:23800/`, убедиться, что новая пилюля/карточка
появилась и `POST /api/radio/mode` с новым id не отклоняется, а
следующие треки в state несут ожидаемый `genre_id`/`lang`.
