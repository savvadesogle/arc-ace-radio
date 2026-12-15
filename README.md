# «Нейро радио» — сервер (ace-radio)

Локальный backend радио: фоновый продюсер **заранее** генерирует треки
AceMusic на GPU и держит очередь готовых WAV ahead-of-playback, чтобы браузер
играл без ожидания.

- Порт: `23800` (env `RADIO_PORT`), bind `127.0.0.1`, только stdlib.
- AceMusic пулы:
  - **primary `23765` — external, всегда** (`GGML_VK_VISIBLE_DEVICES=1` +
    `--audio-device xpu:0`). Радио его не стартует и **никогда не убивает**.
  - **secondary `23766` — managed, только TURBO** (`GGML_VK_VISIBLE_DEVICES=0` +
    `--audio-device xpu:1`). Радио спавнит его только при `turbo=true` и
    останавливает при `turbo=false`. В single-режиме порт 23766 свободен,
    вторая VRAM пуста (~0).
- Инвариант карт по UUID: `…8500` = Vulkan0 = xpu:1 (монитор),
  `…0500` = Vulkan1 = xpu:0 (без монитора). Пары: 23765 = GGML=1+xpu:0 (…0500),
  23766 = GGML=0+xpu:1 (…8500).
- NeuralDeep вызывается **только** отсюда (`server.py` → `neuraldeep.py`,
  ключ в `.env` → `NEURALDEEP_API_KEY`). Если `neuraldeep.py` недоступен,
  работает внутренний fallback (caption из пресетов, пустые lyrics).

## Запуск

Штатно — `ops/start-radio.ps1`:

```powershell
cd C:\Users\uuk\.config\acemusic\ace-radio
.\ops\start-radio.ps1        # single: только external primary 23765
.\ops\start-radio.ps1 -Turbo # TURBO: + managed secondary 23766 (спавнит радио)
# вручную (single):
python server.py
```

Фактический порт печатается в консоль строкой `RADIO_PORT=<n>`
(если 23800 занят — берётся следующий свободный).

## Остановка

`Ctrl+C` в консоли сервера, либо остановка через `ops/start-radio.ps1`.
Остановка радио гасит только managed secondary 23766, если радио его
поднимало; **external primary 23765 никогда не убивать** — это чужой процесс.

```powershell
(Get-NetTCPConnection -LocalPort 23800 -State Listen).OwningProcess | % { Stop-Process -Id $_ }
```

## Endpoints

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/presets` | `{goals, genres, langs, storage{drives[]}}` из `presets.py`; `storage.drives[]` = `{drive, label, free_gb}` — диски для выбора `tracks_drive` |
| GET | `/api/radio/state` | `{mode, now_playing, ready[], generating, history[], storage}`; `state.storage` = `{tracks_dir, tracks_drive}` — фактически используемый каталог WAV |
| POST | `/api/radio/mode` | `{goal, lang, genre_id\|null, buffer, turbo, settings{seed,sampler,steps,cfg_scale,redo,score_batch,duration,tracks_dir,tracks_drive}}` → обновить prefs, разбудить продюсера/Dispatcher, вернуть state. `turbo=false` останавливает managed 23766; `turbo=true` спавнит его |
| POST | `/api/radio/played` | `{id}` → трек из `ready` в `history` (идемпотентно), вернуть state |
| GET | `/audio/<track_id>.wav` | WAV из `settings.tracks_dir` (дефолт `<ace-radio>/tracks`, env `TRACKS_DIR`) с Range (206) |
| GET/POST | `/api/ace/*` | прокси на AceMusic пула (primary 23765; secondary 23766 только при TURBO) (запасной путь) |
| GET | `/` , `/app.js`, `/styles.css`, `/presets.js` | статика фронта (path-traversal запрещён) |

Трек: `{id,title,genre_id,genre_label,goal,lang,vocal_gender,bpm,
duration_sec,caption,lyrics,audio_url,status,created_at,ace_id}` (+ `error`/`source`).

## Продюсер / Dispatcher

- Цель — сумма по пулам: `len(ready) + (active generating/claim по
  23765+23766) >= mode.buffer` (default 3), даже когда браузер молчит.
- Dispatcher/claim **без дублей**: один трек — один claim — один пул.
  В single claim только у external primary 23765; при `turbo=true` —
  у любого свободного пула (23765 или managed 23766).
- Выбор: жанр = pinned `genre_id` или случайный из пула цели; язык = `mode.lang`
  или случайный разрешённый целью (focus/sleep — чаще instrumental);
  `vocal_gender` случайный.
- Идея: `neuraldeep.generate_idea(...)`, иначе fallback.
- Сессия AceMusic выбранного пула → поллинг `/events` каждые 0.7 c до settled →
  WAV в `<settings.tracks_dir>/<track_id>.wav` (`track_id` — свой uuid12, не Ace id).
- Таймаут трека 25 мин; ошибки AceMusic/сети → `failed` + пауза 5 c, цикл жив.
- Чистка: played/wav > ~30 → удаляются самые старые played WAV
  (записи history остаются с `audio_url=null`). Каталог трэков не в git.

## Storage

- `settings.tracks_dir` — каталог WAV; `settings.tracks_drive` — только буква диска.
- Дефолт: `<ace-radio>/tracks`; env `TRACKS_DIR` переопределяет дефолт
  (явный `settings.tracks_dir` — выше env).
- `GET /api/presets` → `presets.storage.drives[]` для выбора диска;
  `state.storage` показывает, что используется сейчас.
- Смена диска/каталога = миграция: существующие WAV переносятся в новый
  `tracks_dir`, история не теряет `audio_url`.

## Качество генерации

- `sampler` — **lowercase**, дефолт `ab3/15`; `cfg_scale = 1.0` по умолчанию.
- `language` (`ru`/`en`) — поле вокала (язык текста и пения); `bpm` — поле трека (темп).
- `plan_caption` в контракт **не входит** и не используется.

## Прочее

- Состояние в памяти; рестарт = пустая очередь, продюсер нагенерит заново.
- Управляемый secondary при перезапуске радио не воскресает сам: нужен
  `turbo=true` / `-Turbo`.
- Логи в stdout с timestamp; ключ NeuralDeep и lyrics целиком не печатаются.
- Диагностика карт/пулов: [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md),
  архитектура: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
