# «Нейро радио» — сервер (ace-radio)

Локальный backend радио: фоновый продюсер **заранее** генерирует треки
AceMusic на GPU и держит очередь готовых WAVAhead-of-playback, чтобы браузер
играл без ожидания.

- Порт: `23800` (env `RADIO_PORT`), bind `127.0.0.1`, только stdlib.
- AceMusic backend: `http://127.0.0.1:23765` (уже запущен отдельно — этот
  сервер его не стартует и не останавливает).
- NeuralDeep вызывается **только** отсюда (`server.py` → `neuraldeep.py`,
  ключ в `.env` → `NEURALDEEP_API_KEY`). Если `neuraldeep.py` недоступен,
  работает внутренний fallback (caption из пресетов, пустые lyrics).

## Запуск

```powershell
cd C:\Users\uuk\.config\acemusic\ace-radio
python server.py
```

Фактический порт печатается в консоль строкой `RADIO_PORT=<n>`
(если 23800 занят — берётся следующий свободный).

## Остановка

`Ctrl+C` в консоли сервера, либо из другой консоли:

```powershell
Get-Process python | Where-Object { $_.Path -match 'python' }
# или по порту:
(Get-NetTCPConnection -LocalPort 23800 -State Listen).OwningProcess | % { Stop-Process -Id $_ }
```

## Endpoints

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/presets` | `{goals, genres, langs}` из `presets.py` |
| GET | `/api/radio/state` | `{mode, now_playing, ready[], generating, history[]}` |
| POST | `/api/radio/mode` | `{goal, lang, genre_id\|null, buffer, settings{seed,sampler,steps,redo,score_batch,cfg_scale,duration}}` → обновить prefs, разбудить продюсера, вернуть state |
| POST | `/api/radio/played` | `{id}` → трек из `ready` в `history` (идемпотентно), вернуть state |
| GET | `/audio/<track_id>.wav` | WAV из `tracks/` с Range (206) |
| GET/POST | `/api/ace/*` | прокси на AceMusic `127.0.0.1:23765/api/*` (запасной путь) |
| GET | `/` , `/app.js`, `/styles.css`, `/presets.js` | статика фронта (path-traversal запрещён) |

Трек: `{id,title,genre_id,genre_label,goal,lang,vocal_gender,bpm,
duration_sec,caption,lyrics,audio_url,status,created_at,ace_id}` (+ `error`/`source`).

## Продюсер

- Цель: `len(ready) + (1 if generating else 0) >= mode.buffer` (default 3),
  даже когда браузер молчит.
- Выбор: жанр = pinned `genre_id` или случайный из пула цели; язык = `mode.lang`
  или случайный разрешённый целью (focus/sleep — чаще instrumental);
  `vocal_gender` случайный.
- Идея: `neuraldeep.generate_idea(...)`, иначе fallback.
- Сессия AceMusic → поллинг `/events` каждые 0.7 c до settled → WAV в
  `tracks/<track_id>.wav` (`track_id` — свой uuid12, не Ace id).
- Таймаут трека 25 мин; ошибки AceMusic/сети → `failed` + пауза 5 c, цикл жив.
- Чистка: played/wav > ~30 → удаляются самые старые played WAV
  (записи history остаются с `audio_url=null`). `tracks/` не в git.
- Состояние в памяти; рестарт = пустая очередь, продюсер нагенерит заново.
- Логи в stdout с timestamp; ключ NeuralDeep и lyrics целиком не печатаются.
