# Локальные патчи AceMusic под Intel Arc (A770) — инвентаризация

Патчи сделаны **не в исходниках AceMusic**, а прямо в установленном пакете runtime:

```
C:\Users\uuk\AppData\Local\acemusic\runtime\a9634a96ac687336a642f5d33aedf04282a51513e6a69f04025cf95a94bad9b2\
  venv\Lib\site-packages\acemusic\        <- сюда внесены правки (их и проверяем)
  project\acemusic\                       <- распакованный исходник, из которого ставился пакет (эталон без правок)
  ready                                   <- хэш активного runtime
```

Проверка делалась сравнением `venv\Lib\site-packages\acemusic` с `project\acemusic`
(хэши файлов + `git diff --no-index`). Отличаются ровно **3 файла**; у них же самая
поздняя метка времени (15.12.2026 22:54 против 22:22 у остальных файлов пакета).

**При обновлении AceMusic / пересоздании runtime все патчи ниже теряются**: runtime
распаковывается в новый каталог с новым хэшем, `site-packages\acemusic` заменяется
чистым пакетом. После каждого обновления нужно прогнать `ops\check-arc-patches.ps1`
(см. ниже) и, если он упал, перенести правки заново.

## Что именно пропатчено (локальные правки)

| Файл в `site-packages\acemusic` | Строки | Что за патч | Зачем (A770 / iGPU) | Маркеры для проверки |
|---|---|---|---|---|
| `backend\__init__.py` | 266–276 | Добавлены `XPU_AVAILABLE`, `FIND_XPU`, `xpu_available(python)` — проба «видит ли этот интерпретатор Intel XPU» (однократная, с кэшем) | Определить, что перед нами Arc, до выбора LM-бэкенда | `FIND_XPU`, `def xpu_available(python):`, `torch.xpu.is_available()`, `local A770 fix` |
| `backend\__init__.py` | 293–297 | В `language_model_default()` при видимом XPU возвращается `"transformers"` раньше `vllm_installed` | vLLM-бэкенд на XPU требует `vllm_xpu_kernels`, который есть только под Linux; на Windows/Arc берём переносимый Transformers-рантайм | `Local fix for Intel Arc on Windows`, `if xpu_available(python):`, `return "transformers"` (до `if vllm_installed(python):`) |
| `backend\__init__.py` | 411–412 | В `worker_commands()` при отсутствии `--lm-device` и видимом XPU воркеру LM добавляется `--device xpu` | Иначе Transformers-воркер уходит на CPU и генерация становится нереально медленной | `elif xpu_available(args.ar_python):`, `"--device", "xpu"` |
| `backend\pytorch\lm_transformers.py` | 331–341 | Автовыбор устройства в `AceMusicFlashTransformersLM.__init__`: `device` → cuda → **xpu** → mps → cpu | Тот же выбор XPU, уже внутри воркера LM | `hasattr(torch, "xpu") and torch.xpu.is_available()`, `torch.device("xpu")` в ветке выбора устройства |
| `backend\pytorch\worker.py` | 29–30 | В `select_device()` добавлена ветка XPU между CUDA и MPS | Звуковой воркер (DiT + аудио-декодер) сам выбирает Arc, когда устройство не задано | `if hasattr(torch, "xpu") and torch.xpu.is_available():`, `return torch.device("xpu")` (между `cuda` и `mps`) |

## Что уже есть в самом пакете AceMusic (не наши правки, но ломается/теряется вместе с ними)

Эти куски про Arc/iGPU уже присутствуют в `project\acemusic` (то есть приходят с
версией пакета). Проверять их после обновления тоже стоит: это опора для наших правок.

| Файл в `site-packages\acemusic` | Строки | Что делает | Маркеры |
|---|---|---|---|
| `backend\pytorch\worker.py` | 93–125 | `index_on_cpu()`: переопределяет `aten::index` / `aten::_index_put_impl_` для XPU через CPU-индексы | `def index_on_cpu():`, `library.impl("index.Tensor", index, "XPU")` |
| `backend\pytorch\worker.py` | 205–207 | Включает обход бага драйвера Arc по умолчанию; `ACEMUSIC_XPU_INDEX_ON_CPU=0` выключает | `ACEMUSIC_XPU_INDEX_ON_CPU`, `index_on_cpu()` |
| `backend\pytorch\worker.py` | 199, 208–217, 227–232 | iGPU/XPU: `shared_memory()` (память GPU — это RAM), `torch.xpu.synchronize`, low-VRAM бюджет | `device.type == "xpu"`, `ACEMUSIC_LOW_VRAM`, `ACEMUSIC_AUDIO_VRAM_GIB`, `torch.xpu.synchronize` |
| `backend\pytorch\dit.py` | 68–78 | `shared_memory()`: `torch.xpu.get_device_properties(...).is_integrated_gpu` | `is_integrated_gpu` |
| `backend\pytorch\dit.py` | 121–124, 212–213, 265–269 | Режим интегрированной карты: парковка энкодеров, `empty_cache`, синхронизация XPU | `ACEMUSIC_PARK_ENCODERS`, `torch.xpu.synchronize` |
| `backend\pytorch\audio_decoder.py` | 76–87 | Декодер в float16 на XPU (быстрее на A770), `ACEMUSIC_DECODER_HALF=0` — вернуть float32 | `ACEMUSIC_DECODER_HALF`, `self.half`, `self.model.half()` |
| `host\accelerator.py` | 44–52 | `gpu_api("xpu")` возвращает `torch.xpu` | `return torch.xpu if kind == "xpu" else torch.cuda` |

## Как проверить после обновления AceMusic

1. Узнать актуальный runtime: `Get-Content "$env:LOCALAPPDATA\acemusic\runtime\ready"`
   (или стандартный путь из `$env:ACE_PYTHON`).
2. Запустить:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\ops\check-arc-patches.ps1
   ```

   Скрипт ищет маркеры в `site-packages\acemusic` (путь берётся из `$env:ACE_PYTHON`,
   иначе стандартный путь), печатает `PASS`/`FAIL` по каждому патчу и возвращает
   exit code `0`, если всё на месте, и `1`, если чего-то нет.
3. `FAIL` означает, что обновление затёрло патч: перенести соответствующую правку из
   таблицы выше (достаточно тех же строк; ориентир — `project\acemusic`, если он есть,
   или `venv\Lib\site-packages\acemusic` новой версии).
4. Быстрая ручная сверка, если под рукой есть исходник `project\acemusic`:

   ```powershell
   $root = "$env:LOCALAPPDATA\acemusic\runtime\<хэш>"
   git --no-pager diff --no-index "$root\project\acemusic\backend\__init__.py" `
       "$root\venv\Lib\site-packages\acemusic\backend\__init__.py"
   ```

   Аналогично для `backend\pytorch\worker.py` и `backend\pytorch\lm_transformers.py`.

### Что проверить в рантайме (после переноса патчей)

- В логе звукового воркера: `PyTorch audio worker on xpu` и строка
  `tensor[index] lookups run on the CPU to work around an Intel iGPU driver bug`.
- В логе LM-воркера: `building the Flash loop from ... onto xpu as BF16`.
- Если Arc не виден, но должен быть: `venv\Scripts\python.exe -c "import torch; print(torch.xpu.is_available())"`.
