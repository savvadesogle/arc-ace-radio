# «Нейро радио» — сервер (ace-radio)

Локальный backend радио: фоновый продюсер **заранее** генерирует треки
на GPU и держит очередь готовых WAV ahead-of-playback, чтобы браузер
играл без ожидания.

- Порт: `23800` (env `RADIO_PORT`), bind `127.0.0.1`, только stdlib.
- **Радио больше не использует `acemusic.exe serve` / основное приложение.**
  `server.py` сам запускает per-GPU headless-воркеры `generator_worker.py`
  под AceMusic venv python (env `ACE_PYTHON` / `ACE_MODELS`, дефолты — как
  в `server.py`), по одному процессе на GPU. Воркер резидентный: модели
  (`Pipeline` / `worker_commands` из установленного пакета `acemusic`)
  живут в процессе между треками, общение с сервером — JSON-Lines по
  stdin/stdout (модели грузятся лениво при первом `generate`, `Pipeline`
  создаётся сразу при старте воркера).
- Пулы/GPU (инвариант карт по UUID; порты остались как `id`/лейблы пулов —
  HTTP-сервер AceMusic на них **не требуется**):
  - **`pool-23765`** = A770 `…0500` (без монитора) = Vulkan1 = xpu:0:
    `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0`.
  - **`pool-23766`** = A770 `…8500` (с монитором) = Vulkan0 = xpu:1
    (включается только `turbo=true`): `GGML_VK_VISIBLE_DEVICES=0` +
    `--audio-device xpu:1`.
  - В single-режиме работает только воркер `pool-23765`, вторая карта
    свободна; при `turbo=true` сервер поднимает второй воркер (TURBO) и
    гасит его при `turbo=false`.
  - `/api/ace/*` остался legacy-прокси на HTTP AceMusic (`pool-23765`) и
    работает только если внешний AceMusic на этом порту действительно
    запущен; для генерации музыки он не используется.
- NeuralDeep вызывается **только** отсюда (`server.py` → `neuraldeep.py`,
  ключ в `.env` → `NEURALDEEP_API_KEY`). Если `neuraldeep.py` недоступен,
  работает внутренний fallback (caption из пресетов, пустые lyrics).

## Запуск

Штатно — `ops/start-radio.ps1`:

```powershell
cd C:\Users\uuk\.config\acemusic\ace-radio
.\ops\start-radio.ps1          # single: один GPU-воркер (pool-23765)
.\ops\start-radio.ps1 -Turbo   # TURBO (+ RADIO_TURBO_DEFAULT=1): второй воркер pool-23766
.\ops\start-radio.ps1 -RadioPort 23800 -Turbo -NoBrowser
# вручную (single):
python server.py
```

Параметры лаунчера:

- `-RadioPort` — порт сервера радио (env `RADIO_PORT`, дефолт 23800).
- `-Turbo` — включает второй GPU-воркер (`RADIO_TURBO_DEFAULT=1`).
- `-NoBrowser` — не открывать браузер.
- `-NoAceMusic` / `-AcePort` / `-AcePort2` — **legacy, игнорируются**:
  `acemusic.exe` лаунчер больше не запускает.

`acemusic.exe` лаунчером не стартует: `server.py` сам поднимает
`generator_worker.py` на каждый GPU, передавая ему `ACE_PYTHON`,
`ACE_MODELS`, `GGML_VK_VISIBLE_DEVICES` и `--audio-device` (дефолты
`ACE_PYTHON`/`ACE_MODELS` — пути AceMusic runtime на этой машине, задаются
и в `server.py`, и лаунчером). Прогрев моделей — ~1–2 мин на GPU-воркер:
`Pipeline` создаётся сразу при старте воркера, а LM/DiT/декодер грузятся
лениво при первом job.

Фактический порт печатается в консоль строкой `RADIO_PORT=<n>`
(если 23800 занят — берётся следующий свободный).

## Остановка

```powershell
.\ops\stop-radio.ps1                  # остановить сервер на 23800
.\ops\stop-radio.ps1 -RadioPort 23800
.\ops\stop-radio.ps1 -StopAceMusic    # legacy: также погасить внешний acemusic.exe
```

`stop-radio.ps1` находит владельца порта (проверяя, что это действительно
python + `ace-radio\server.py`) и останавливает его, а затем **добивает
оставшиеся процессы `generator_worker.py`** (сервер штатно гасит их сам на
выходе, скрипт убирает сирот). `-StopAceMusic` опционален и нужен только
для legacy-внешнего AceMusic на 23765/23766. `Ctrl+C` в консоли сервера
также останавливает воркеры.

## Endpoints

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/presets` | `{goals, genres, langs, storage{default_tracks_dir, drives[]}}` из `presets.py`; элементы `storage.drives[]` = `{drive, root, free_gib, used_gib, is_default}` |
| GET | `/api/radio/state` | `{mode, cache, pools[], storage, now_playing, ready[], generating, generating_tracks[], history[]}`; `state.storage` = `{tracks_dir, drive, free_gib}`; `cache` = `{ready_count, generating_count, buffer_target, starting_count, pools_secondary_status}`; `pools[]` = `{id, label, port, busy, current_track_id, status, managed}` |
| POST | `/api/radio/mode` | `{goal, lang, genre_id\|null, buffer, turbo, settings{seed,sampler,steps,cfg_scale,redo,score_batch,duration,crossfade_sec,diversity,tracks_dir,tracks_drive}}` → обновить prefs, разбудить продюсера, вернуть state. `turbo=false` останавливает воркер `pool-23766`; `turbo=true` поднимает его |
| POST | `/api/radio/played` | `{id}` → трек уходит в `history` (идемпотентно), вернуть state |
| GET | `/audio/<track_id>.wav` | WAV из `settings.tracks_dir` (дефолт `<ace-radio>/tracks`, env `TRACKS_DIR`) с Range (206) |
| GET/POST | `/api/ace/*` | **legacy**-прокси на HTTP AceMusic (`pool-23765`); работает только если внешний AceMusic на этом порту запущен, для генерации не используется |
| GET | `/` , `/app.js`, `/styles.css`, `/presets.js` | статика фронта (path-traversal запрещён) |

Трек: `{id,title,genre_id,genre_label,goal,lang,vocal_gender,bpm,
duration_sec,requested_duration_sec,caption,lyrics,audio_url,status,created_at,
started_at,played_at,ace_id,pool_id,pool_port,pick_seq}` (+ `error`/`source`/`progress`;
для восстановленного из `state_db` ready без файла — `audio_url=null`, `audio_missing=true`).

## Продюсер / диспетчер (headless GPU-воркеры)

- Цель — по пулам: `len(ready) + generating + starting >= mode.buffer`
  (default 2, UI 1–5), даже когда браузер молчит.
- Задача закрепляется за одним пулом (`pool_busy`/`starting_count`) без
  дублей; в single активен только `pool-23765`, при `turbo=true` —
  оба пула (`pool-23765` и `pool-23766` каждый на своей GPU-карте).
- Выбор: жанр = pinned `genre_id` или взвешенный из пула цели (28 жанров,
  diversity-кулдаун); язык = `mode.lang` или по весам цели (focus/sleep —
  чаще instrumental); `vocal_gender` случайный.
- Идея: `neuraldeep.generate_idea(...)`, иначе fallback.
- Музыка: сервер шлёт JSON-Lines `{"op":"generate","job":"<track_id>",
  "options":{...}}` воркеру выбранного пула; воркер отвечает событиями
  `generation_progress`/`metadata`/`done`/`error`, пишет `music.wav` в
  `gen-out/<pool>/sessions/<id>/`, сервер атомарно переносит его в
  `<tracks_dir>/<track_id>.wav` (`track_id` — свой uuid12, не Ace id) и
  просит воркер удалить сессию (`op:"discard"`).
- Payload в воркер: `caption`, `lyrics`, `abc=false`, `music=true`,
  `streaming=false`, `fixed_window=true`, `duration` (фактическая на трек),
  `seed`, `sampler`, `steps`, `redo`, `score_batch`, `cfg_scale=1.0`,
  `concurrency=1`, плюс `language` (`ru`/`en`, только для вокала) и `bpm`
  (если был выбран `pick_bpm`). `plan_caption` **не отправляется**.
- Таймаут трека 25 мин; transient-ошибка воркера → один retry, в TURBO —
  перенос задачи на второй пул; иначе трек `failed` (+ запись в `history`).
- Чистка: played/wav > ~30 → удаляются самые старые played WAV
  (записи history сохраняются с `audio_url=null`). Каталог трэков не в git.

## Storage

- `settings.tracks_dir` — каталог WAV; `settings.tracks_drive` — только буква диска.
- Дефолт: `<ace-radio>/tracks`; env `TRACKS_DIR` переопределяет дефолт
  (явный `settings.tracks_dir` — выше env). Валидный путь — только
  абсолютный локальный путь на фиксированном диске (UNC запрещён).
- `GET /api/presets` → `storage.drives[]` (`{drive, root, free_gib,
  used_gib, is_default}`) для выбора диска; `state.storage` показывает
  `{tracks_dir, drive, free_gib}`.
- Смена диска/каталога = миграция: существующие WAV переносятся в новый
  `tracks_dir`; история не теряет `audio_url`, а «осиротевшие» WAV в новом
  каталоге восстанавливаются в историю.

## Качество генерации

- **28 жанров**: `pop`, `rock`, `hiphop`, `synthwave`, `lofi`, `house`,
  `dnb`, `jazz`, `indiefolk`, `ambient`, `orchestral`, `metal`, `punk`,
  `indiealt`, `rnb`, `funkdisco`, `reggae`, `blues`, `country`, `chanson`,
  `authorsong`, `children`, `techno`, `trance`, `dubstep`, `classical`,
  `latin`, `piano` (полный список — `GET /api/presets`).
- `settings.duration` — **минимум** длительности (clamp 180..540, дефолт 180):
  на каждый трек сервер один раз выбирает `random.randint(минимум, 540)`.
  UI-опции минимума: 180/240/300/360/420/480/540.
- `sampler` — **lowercase** allowlist: `ab3`, `midpoint`, `euler16`,
  `euler`, `euler50` (иначе `ab3`). Канонические `steps` по сэмплеру:
  `ab3=15`, `midpoint=16`, `euler16=16`, `euler=16`, `euler50=50`.
- `cfg_scale = 1.0` по умолчанию; `redo` ∈ {12,16,32}; `score_batch` ∈ {4,8}.
- `language` (`ru`/`en`) — поле вокала (язык текста и пения); `bpm` — поле трека (темп).
- `plan_caption` в контракт **не входит** и не отправляется.

## Прочее

- **Персистентность:** `state_db.json` (в `.gitignore`) атомарно хранит
  `{mode, turbo, tracks_dir, ready, history}`. После рестарта сервер
  восстанавливает режим, настройки, очередь `ready` и историю, снова
  подхватывает осиротевшие WAV из `tracks_dir` в историю; ready-запись без
  файла остаётся, но помечается `audio_url=null`/`audio_missing=true`.
- **TURBO не восстанавливается молча:** сохранённый `turbo=true` не спавнит
  второй воркер при старте — действует env `RADIO_TURBO_DEFAULT`
  (`-Turbo` в лаунчере → `1`); при расхождении сервер пишет об этом в лог.
- Воркер-логи: `ops/logs/generator-pool-*.log` (stderr библиотек),
  `gen-out/<pool>/logs/lm.log` и `audio.log`; логи сервера — stdout с timestamp
  (лаунчер пишет в `ops/logs/radio-<port>-*.log`). Ключ NeuralDeep и lyrics
  целиком не печатаются.
- Диагностика карт/пулов и логов: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md),
  архитектура: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
  локальные Arc-патчи: [docs/ARC_PATCHES.md](docs/ARC_PATCHES.md) и
  `ops/check-arc-patches.ps1`.
