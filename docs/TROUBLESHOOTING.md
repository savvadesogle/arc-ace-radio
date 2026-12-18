# «Нейро радио» (ace-radio) — диагностика и устранение неполадок

Порядок проверки «снаружи внутрь» — каждый следующий шаг имеет смысл,
только если предыдущий зелёный:

1. Сервер радио жив и отдаёт состояние:
   `Invoke-RestMethod http://127.0.0.1:23800/api/radio/state`
2. GPU-воркер `generator_worker.py` жив и привязан к правильной карте
   (см. «Музыка не генерируется / воркер не стартует» и «Не та карта»).
   HTTP AceMusic на 23765 для генерации **не нужен**.
3. Генерация идёт на **правильной** видеокарте (см. «Не та карта»).
4. Трек не завис в `generating` (см. «Трек застрял в generating»).
5. Браузер открыт с правильного origin и был клик Play
   (см. «CORS» и «Автовоспроизведение»).

Общие команды (PowerShell):

```powershell
# Порт слушается?
Test-NetConnection 127.0.0.1 -Port 23800

# Состояние эфира одним взглядом (cache/pools/storage/history):
Invoke-RestMethod http://127.0.0.1:23800/api/radio/state |
  ConvertTo-Json -Depth 4

# Процессы-воркеры на каждый GPU:
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
  Where-Object { $_.CommandLine -match 'generator_worker\.py' } |
  Select-Object ProcessId, CommandLine

# Логи воркеров:
Get-ChildItem .\ops\logs\generator-pool-*.log
Get-Content .\gen-out\pool-23765\logs\lm.log -Tail 40
Get-Content .\gen-out\pool-23765\logs\audio.log -Tail 40
```

---

## 1. CORS-ошибки в консоли / пустой интерфейс / «static-frame» fallback

**Симптом:** в DevTools красные `CORS policy` / `Failed to fetch`,
пилюли и жанры есть (из `presets.js`), но состояние не обновляется,
баннер «Сервер радио не отвечает».

**Причина:** у приложения **нет CORS** — и не нужно. Фронт ходит
только в same-origin `/api/...`, поэтому страница обязана открываться
с того же origin, с которого раздаётся API: `http://127.0.0.1:23800/`.
Открытая с AceMusic (`127.0.0.1:23765`) или из файла (`file://...`)
страница — чужой origin: браузер режет все запросы.

**Проверка:**

```powershell
# Правильный адрес должен отдавать и страницу, и API:
Invoke-WebRequest http://127.0.0.1:23800/ -UseBasicParsing
Invoke-RestMethod http://127.0.0.1:23800/api/presets
```

**Что делать:** открыть именно `http://127.0.0.1:23800/`. Не открывать
`index.html` двойным кликом и не ходить в интерфейс AceMusic на 23765
в надежде запустить радио оттуда. В консоли браузера адресная строка
должна начинаться с `http://127.0.0.1:23800`.

---

## 2. Музыка не генерируется / GPU-воркер не стартует

**Симптом:** треки перестали генерироваться, `generating` висит или
пуст, `cache.pools_secondary_status`/`pools[].status` не `ready`, в
логах сервера радио — `[gen] … worker start failed` / `timeout` /
`exited during start`. Если внешний AceMusic на 23765 не запущен — это
**нормально**: радио его больше не использует (legacy-прокси
`/api/ace/*` просто вернёт 502/ошибку, генерации это не мешает).

**Причина:** сервер радио сам запускает per-GPU headless-воркеры
`generator_worker.py` под AceMusic venv python (`ACE_PYTHON`,
`ACE_MODELS`, по одному на GPU; JSON-Lines stdin/stdout). Воркер не
стартует или падает, если: неверный путь к `ACE_PYTHON`/`ACE_MODELS`,
не готов runtime/модели, не импортируется пакет `acemusic`, не
хватает прав/диска, или локальные Arc-патчи потерялись после
обновления AceMusic. Модели грузятся **лениво при первом job**
(прогрев ~1–2 мин на воркер; `Pipeline` создаётся сразу при старте
воркера), поэтому первый трек после старта ждём дольше.

**Проверка (логи):**

- stderr воркеров (библиотеки/трейсбеки импорта): `ops/logs/generator-pool-*.log`
  (конкретно `ops/logs/generator-<pool_id>.log`, например
  `generator-pool-23765.log`).
- Логи LM-воркера: `gen-out/<pool>/logs/lm.log` (например
  `gen-out/pool-23765/logs/lm.log`); должно быть
  **`Found 1 Vulkan devices`** — если `Found 2 Vulkan devices`, LM
  размазан на две карты, env `GGML_VK_VISIBLE_DEVICES` не дошёл до
  процесса воркера.
- Логи аудио-воркера: `gen-out/<pool>/logs/audio.log`; должна быть строка
  **`PyTorch audio worker on xpu:0`** (для `pool-23765`) или
  **`PyTorch audio worker on xpu:1`** (для `pool-23766`).
- Сам сервер: `ops/logs/radio-<port>-*.out.log` / `.err.log`
  (вывод лаунчера) и сообщения `[gen] <pool> ready pid=… audio_device=…
  GGML=…`, `[gen] WARNING … LM may be split across GPUs`,
  `[gen] WARNING … audio device mismatch`.

Быстрый просмотр:

```powershell
Get-ChildItem .\ops\logs\generator-pool-*.log | Sort-Object LastWriteTime -Descending | Select-Object -First 5
Select-String -Path .\gen-out\pool-23765\logs\lm.log    -Pattern 'Found \d+ Vulkan devices'
Select-String -Path .\gen-out\pool-23765\logs\audio.log -Pattern 'PyTorch audio worker on xpu'
Select-String -Path .\gen-out\pool-23766\logs\audio.log -Pattern 'PyTorch audio worker on xpu'
# Процессы-воркеры должны быть на каждый активный GPU:
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
  Where-Object { $_.CommandLine -match 'generator_worker\.py' } |
  Select-Object ProcessId, CommandLine
```

**Что проверить:**

- Пары устройств в командной строке воркера и в логах:
  - `pool-23765` (A770 …0500, без монитора) = Vulkan1 = xpu:0:
    `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0`;
  - `pool-23766` (A770 …8500, с монитором, только `-Turbo`/`turbo=true`)
    = Vulkan0 = xpu:1: `GGML_VK_VISIBLE_DEVICES=0` +
    `--audio-device xpu:1`.
  Пары не должны быть перепутаны (`GGML=0`+`xpu:0` или
  `GGML=1`+`xpu:1` = «не та карта», см. раздел 3).
- `ACE_PYTHON` и `ACE_MODELS` (env лаунчера или дефолты `server.py`):
  файл python и каталог моделей существуют.
- Локальные Arc-патчи в runtime AceMusic: см. [ARC_PATCHES.md](ARC_PATCHES.md)
  и `ops/check-arc-patches.ps1` — после обновления AceMusic runtime
  патчи теряются, и воркер LM/аудио может не подняться на XPU.

**Как перезапустить:**

```powershell
cd C:\Users\uuk\.config\acemusic\ace-radio
.\ops\stop-radio.ps1        # остановит сервер и добьёт осиротевшие generator_worker.py
.\ops\start-radio.ps1       # single: один воркер pool-23765
.\ops\start-radio.ps1 -Turbo  # + второй воркер pool-23766 (RADIO_TURBO_DEFAULT=1)
```

`stop-radio.ps1` проверяет владельца порта радио (python +
`ace-radio\server.py`) и убивает оставшиеся `generator_worker.py`;
`-StopAceMusic` нужен только для legacy-внешнего `acemusic.exe`.
Сервер штатно сам гасит воркеры при выходе; после аварийной остановки
добьёт `stop-radio.ps1`.

---

## 3. Не та карта / обе карты заняты (перепутаны Vulkan/XPU индексы)

**Инвариант карт (финальный контракт, по UUID):**

- `…8500` = **Vulkan0 = xpu:1** — карта с монитором.
- `…0500` = **Vulkan1 = xpu:0** — карта без монитора.

**Пары пулов/воркеров жёсткие:** **pool-23765** (воркер без монитора,
всегда) = `GGML_VK_VISIBLE_DEVICES=1` + `--audio-device xpu:0` → карта
…0500; **pool-23766** (воркер с монитором, только TURBO) =
`GGML_VK_VISIBLE_DEVICES=0` + `--audio-device xpu:1` → карта …8500.
LM (llama.cpp, Q4_K_M GGUF) и аудио внутри воркера сидят на **одной**
физической карте своей пары. Порты 23765/23766 — только id/лейблы
пулов; HTTP AceMusic на них не требуется.

**Симптом «не та карта»:** генерация аномально медленная, VRAM
чужой карты забита, лагает рабочий стол, либо `Found 2 Vulkan devices`
в `lm.log`. **Причина — перепутаны Vulkan/XPU индексы или env не
дошёл** (`GGML=0`+`xpu:0` или `GGML=1`+`xpu:1` — LM и аудио уехали
на разные карты, либо воркер целиком на чужой).

**Симптом «обе карты заняты, Usage 0%»:** обе VRAM держат память,
но GPU Usage ~0% и генерации нет. **Причина: резидентные модели двух
воркеров** (pool-23765 + pool-23766) лежат в VRAM без работы. В
single-режиме это **ненормально**: воркер `pool-23766` не должен быть
запущен, вторая VRAM (…8500) пуста (~0) — значит, включён TURBO,
остался сирота `generator_worker.py` или в системе висит legacy
AceMusic. В TURBO обе карты заняты законно только при активном claim
у `pool-23766`.

**Проверка по логам воркеров:**

Для `pool-23765` (`GGML=1` + `xpu:0`, карта …0500):

```powershell
Select-String -Path .\gen-out\pool-23765\logs\lm.log    -Pattern 'Found 1 Vulkan'
Select-String -Path .\gen-out\pool-23765\logs\audio.log -Pattern 'PyTorch audio worker on xpu:0'
```

- `Found 1 Vulkan devices` есть → env `GGML_VK_VISIBLE_DEVICES=1` применился.
  `Found 2 Vulkan devices` → переменная не дошла до процесса LM
  (индексы перепутаны или env не применился): LM размазан на две карты.
- В `audio.log` `pool-23765` должно быть именно `PyTorch audio worker on xpu:0`,
  не `xpu:1`.

Для `pool-23766` (только TURBO, `GGML=0` + `xpu:1`, карта …8500) —
зеркально: `lm.log` → `Found 1 Vulkan devices`, `audio.log` →
`PyTorch audio worker on xpu:1`. Пары `GGML=0`+`xpu:0` и
`GGML=1`+`xpu:1` — всегда ошибка («не та карта»). Сервер сам
предупреждает в логе: `[gen] WARNING <pool> LM may be split across GPUs`
и `[gen] WARNING <pool> audio device mismatch (expected xpu:N)`.

**Проверка по факту (какая карта держит память):**

```powershell
Get-Counter '\GPU Adapter Memory(*)\Dedicated Usage' -SampleInterval 1 -MaxSamples 3
```

Виден резкий рост dedicated usage именно у адаптера карты …0500
во время генерации `pool-23765`; у мониторной карты …8500
(xpu:1 / Vulkan0) нагрузка радио быть не должна — это карта
`pool-23766`, и только при `turbo=true`.

**Что делать:** `stop-radio.ps1` (добивает все `generator_worker.py`),
затем `start-radio.ps1` (или `-Turbo`). Пары `GGML_VK_VISIBLE_DEVICES`
и `--audio-device` задаёт `headless_generator.py` по пулу — при
проверке убедиться, что в логах воркеров после рестарта ровно
`Found 1 Vulkan devices` и правильный `xpu:N`. Если воркер стартует,
но LM всё равно видит 2 карты — проверить, не запущен ли legacy
`acemusic.exe`/старые воркеры и не переопределён ли env в консоли.

---

## 4. NeuralDeep: квота кончилась / сеть недоступна / нет ключа

**Симптом:** идеи песен стали шаблонными (fallback), эфир при этом
идёт. В логах — `NeuralDeep HTTP 429`, таймауты или сетевые ошибки.

**Причина:** это **не поломка эфира**. `neuraldeep.generate_idea()`
при любой недоступности API возвращает локальную идею из шаблонов
(`source="fallback"`), и генерация музыки продолжается.

**Проверка:**

```powershell
cd C:\Users\uuk\.config\acemusic\ace-radio
python test_neuraldeep.py          # офлайн-проверка fallback (без сети)
python test_neuraldeep.py --live   # реальный вызов API (тратит квоту)
```

`--live` печатает источник каждой идеи (`source=neuraldeep|fallback`)
и маскированный ключ (только последние 4 символа). Если ключ вообще
не найден — проверьте, что `ace-radio\.env` содержит строку
`NEURALDEEP_API_KEY=...` (значение не должно попадать во фронт,
логи и репозитории). Маскированная проверка без печати секрета:

```powershell
python -c "from neuraldeep import load_key; k=load_key(); print('present, len=', len(k)) if k else print('MISSING')"
```

**Что делать:** если это 429 — подождать сброса квоты или проверить
тариф; если сеть — восстановить доступ к `api.neuraldeep.ru`;
если ключа нет — вписать его в `.env`. До устранения эфир работает
на fallback-идеях, просто тексты менее разнообразны.

---

## 5. Трек застрял в статусе generating

**Симптом:** `generating`/`generating_tracks` в state не меняются
минутами, «Дальше: —», очередь пуста, текущий трек доиграл — эфир
молчит.

**Причина:** генерация в headless-воркере (`generator_worker.py`)
зависла или завершилась ошибкой, либо воркер умер/перезапускается, а
готовый `music.wav` не дошёл до `tracks_dir`. Сервер ждёт события
`done`/`error` воркера (таймаут трека — 25 мин).

**Проверка:**

```powershell
# Что сейчас генерируется и сколько длится простой:
Invoke-RestMethod http://127.0.0.1:23800/api/radio/state |
  Select-Object -ExpandProperty generating

# Живы ли воркеры и к каким GPU привязаны:
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
  Where-Object { $_.CommandLine -match 'generator_worker\.py' } |
  Select-Object ProcessId, CommandLine

# Хвосты логов воркеров пула:
Get-ChildItem .\gen-out\pool-* -Directory | ForEach-Object {
  Get-Content (Join-Path $_.FullName 'logs\audio.log') -Tail 30 -ErrorAction SilentlyContinue
  Get-Content (Join-Path $_.FullName 'logs\lm.log')    -Tail 30 -ErrorAction SilentlyContinue
}
Select-String -Path .\ops\logs\generator-pool-*.log -Pattern 'Traceback|error|OOM|out of memory' | Select-Object -Last 20
```

В `lm.log`/`audio.log` ищем traceback, OOM по VRAM, «device busy/lost»,
`Found 2 Vulkan devices` (см. раздел 3).

**Что делать:**

- Воркер в ошибке (OOM, устройство потеряно) → `stop-radio.ps1` /
  `start-radio.ps1` (при необходимости `-Turbo`) — перезапуск сервера
  поднимет воркеры заново; проверить привязку к карте (разделы 2–3).
- Воркер умер/вышел (`worker exited during generation`) → сервер сам
  делает один retry, в TURBO — переносит задачу на второй пул; если не
  помогло, перезапустить сервер скриптами.
- Воркер жив, событий нет, GPU простаивает → зависшая генерация:
  перезапустить сервер (`stop-radio.ps1` → `start-radio.ps1`).
- Долгая генерация при пустой GPU часто значит, что LM и аудио
  дерутся за одну карту с другими задачами или стоят не на той
  карте — вернуться к разделу 3.
- Таймаут 25 мин (`TRACK_TIMEOUT_SEC`) сам перезапустит воркер и
  отправит трек в `failed` (+ запись в `history`).

---

## 6. Порт 23800 уже занят / сервер радио не стартует

**Симптом:** `server.py` падает с `WinError 10048` («address already
in use») или страница на 23800 отдаётся чем-то чужим.

**Проверка:**

```powershell
Get-NetTCPConnection -LocalPort 23800 -State Listen |
  Select-Object OwningProcess
# по PID из колонки выше:
Get-Process -Id <PID>
```

**Что делать:** если владелец — старый/дублирующий `server.py`
радио, остановить именно его (`ops/stop-radio.ps1` проверяет
владельца порта: python + `ace-radio\server.py`) и запустить сервер
заново. Если порт держит посторонняя программа — освободить порт или
перенести не нужно: 23800 зафиксирован адресом, который открывает
пользователь, — лучше убрать конкурента с порта.

---

## 7. WAV отвечает 404 или не перематывается

**Симптом:** клик по волне/перемотка не работает, в консоли ошибки
загрузки аудио, Network показывает 404 на аудиозапросе.

**Контракт:** аудио всегда отдаётся как **`/audio/<id>.<ext>`** (`/audio/<id>.opus` для новых треков, `/audio/<id>.wav` для старых; легаси-`.wav`-URL находит и `.opus`) с
поддержкой `Range` (частичная отдача, HTTP 206) — она нужна браузеру
для перемотки и для WebAudio EQ. URL берётся из `audio_url` трека в
state; руками формировать пути не надо.

**Проверка:**

```powershell
# Ожидается 206 (диапазон), а не 404 и не 200 целиком:
curl.exe -i -H "Range: bytes=0-1023" http://127.0.0.1:23800/audio/<id>.opus

# Файл на диске (каталог — из state.storage.tracks_dir; дефолт
# <ace-radio>/tracks, env TRACKS_DIR, settings.tracks_dir выше):
Invoke-RestMethod http://127.0.0.1:23800/api/radio/state |
  Select-Object -ExpandProperty storage
Get-Item "<tracks_dir>\<id>.opus"
```

**Частые причины:**

- Трек ещё `generating` — файла заведомо нет; это не 404-диагноз,
  а «подождать готовности» (фронт и не должен играть такой трек;
  `audio_url` у него `null`).
- Файл уже удалён ротацией каталога трэков (`settings.tracks_dir`;
  трек старый, вышел из удерживаемого окна) — для истории это
  ожидаемо: запись остаётся с `audio_url=null`; фронт просто не
  играет её и ждёт следующий трек эфира.
- Запись восстановлена из `state_db.json` (ready или история), но WAV
  на диске отсутствует: ready помечается `audio_missing=true` и
  `audio_url=null`; для played-треков истории `audio_url` мог остаться
  от прошлого сохранения — проверить наличие файла в
  `state.storage.tracks_dir`.
- Каталог сменили (`tracks_drive`/`tracks_dir`, env `TRACKS_DIR`),
  а WAV при смене диска не мигрировали / смотрят не туда — сверить
  `state.storage.tracks_dir` и наличие файла именно там
  (`GET /api/presets` → `storage.drives[]` — список дисков).
  Осиротевшие файлы в `tracks_dir` (`<12hex>.opus`/`<12hex>.wav`, не известные
  `state_db`) при старте/переключении каталога восстанавливаются в
  `history` (`source="orphan-wav"`).
- `<id>` подменён/искажён при ручном запросе (лишний `.wav.wav`,
  путь от AceMusic вместо `/audio/<id>.<ext>` радио).

**Что делать:** брать URL из `audio_url` актуального state; если
404 на треке из `ready`/`now_playing` — проверить наличие файла в
`state.storage.tracks_dir` (не в «дефолтном `tracks/`» вслепую) и
что сервер радио запущен с актуальным `settings.tracks_dir`/
env `TRACKS_DIR`. После смены диска WAV должны были мигрировать
в новый каталог автоматически.

---

## 8. После рестарта пропали треки/история или «сам включился TURBO»

**Симптом:** перезапустили сервер, а `ready`/история пусты, либо
наоборот — при старте поднялся второй воркер `pool-23766`, хотя
TURBO не включали.

**Причина и контракт:**

- `state_db.json` (в `.gitignore`, атомарная запись) хранит
  `{mode, turbo, tracks_dir, ready, history}`. При старте сервер
  восстанавливает режим/настройки, `ready` и `history` (played +
  failed); ready без WAV на диске остаётся с `audio_missing=true` и
  `audio_url=null`; осиротевшие WAV в `tracks_dir` восстанавливаются
  в `history`. Если файл удалён/битый — сервер стартует с пустым
  состоянием (не падает).
- TURBO (`turbo`) из `state_db.json` **не восстанавливается молча**:
  действует env `RADIO_TURBO_DEFAULT` (`-Turbo` у лаунчера → `1`).
  При расхождении сервер пишет в лог `[turbo] state_db turbo=… differs
  from env/default …`.

**Проверка:**

```powershell
Get-Content .\state_db.json -TotalCount 5
Select-String -Path .\ops\logs\radio-23800-*.out.log -Pattern '\[state\] restored|\[turbo\]|\[storage\]'
```

**Что делать:** если история пропала — проверить, что `state_db.json`
на месте и `state.storage.tracks_dir` тот же каталог, где лежат WAV
(при смене каталога/диска файлы должны мигрировать). Если TURBO
включился сам — проверить env `RADIO_TURBO_DEFAULT` в окружении
запуска (лаунчер без `-Turbo` его удаляет) и закрыть лишний воркер
`stop-radio.ps1` → `start-radio.ps1`.

---

## 9. Автовоспроизведение блокируется (нет звука после загрузки)

**Симптом:** страница загрузилась, трек в плеере есть, но звука нет;
в консоли `NotAllowedError: play() failed because the user didn't
interact` или AudioContext в состоянии `suspended`.

**Причина:** политика браузеров: звук до взаимодействия пользователя
(клика/тапа) запрещён. Это не баг приложения — фронт специально
запоминает намерение играть (`playIntent`) и запускает трек, как
только пользователь кликнул Play и пришёл готовый WAV из поллинга.

**Что делать:** нажать круглую кнопку Play. Если клик был, а звука
нет — убедиться, что нажат именно Play в плеере радио (а не вкладка
замьючена в браузере / системная громкость), и что AudioContext не
подвешен: повторный клик Play обычно резюмит контекст. Для вкладки
можно также разрешить звук в настройках сайта браузера
(chrome: `chrome://settings/content/sound`).
