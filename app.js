'use strict';
/*
 * «Нейро радио» — фронт бесконечного эфира AceMusic.
 *
 * Ходит ТОЛЬКО в same-origin /api/... (сервер проксирует генерацию).
 * Прямых запросов к NeuralDeep отсюда нет и быть не должно.
 */

/* ============================ Константы ============================ */

var POLL_MS = 2000;
var STORE_KEY = 'neuroRadio.favorites.v1';
var EQ_STORE_KEY = 'neuroRadio.eq.v1';
var EQ_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
var EQ_FREQ_LABELS = ['32', '64', '125', '250', '500', '1k', '2k', '4k', '8k', '16k'];
var EQ_PRESETS = {
  flat:  [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  bass:  [7, 6, 4, 2, 0, 0, 0, 0, 0, 0],
  rock:  [4, 3, 1, 0, -1, 0, 2, 3, 4, 4],
  pop:   [-1, 0, 2, 3, 1, 0, -1, -1, 1, 3],
  jazz:  [3, 2, 1, 1, 0, 0, 0, 1, 2, 3],
  vocal: [-2, -1, 0, 2, 4, 5, 4, 2, 0, -1],
  club:  [6, 5, 3, 1, -2, -3, -1, 2, 4, 5],
  soft:  [3, 2, 1, 0, -1, -1, -1, -1, -2, -3]
};

var LANG_LABELS = {
  ru: 'по-русски',
  en: 'по-английски',
  instrumental: 'без слов'
};

var GENRE_ICON_FALLBACK = '🎵';

/* ============================ DOM ============================ */

function $(id) { return document.getElementById(id); }

var els = {
  liveBadge: $('liveBadge'),
  banner: $('serverBanner'),
  goalPills: $('goalPills'),
  langPills: $('langPills'),
  playBtn: $('playBtn'),
  playIcon: $('playIcon'),
  trackGenreLine: $('trackGenreLine'),
  trackTitle: $('trackTitle'),
  trackSub: $('trackSub'),
  statusChip: $('statusChip'),
  turboBadge: $('turboBadge'),
  wave: $('waveCanvas'),
  curTime: $('curTime'),
  totTime: $('totTime'),
  vol: $('volSlider'),
  eqToggle: $('eqToggleBtn'),
  lyricsBtn: $('lyricsBtn'),
  skipBtn: $('skipBtn'),
  nextLabel: $('nextLabel'),
  saveBtn: $('saveBtn'),
  genNotice: $('genNotice'),
  lyricsPanel: $('lyricsPanel'),
  trackCaption: $('trackCaption'),
  trackLyrics: $('trackLyrics'),
  eqPanel: $('eqPanel'),
  eqPresets: $('eqPresets'),
  eqSliders: $('eqSliders'),
  coverArt: $('coverArt'),
  coverIcon: $('coverIcon'),
  settingsPanel: $('settingsPanel'),
  setSeed: $('setSeed'),
  setBuffer: $('setBuffer'),
  bufMinus: $('bufMinus'),
  bufPlus: $('bufPlus'),
  setSampler: $('setSampler'),
  setSteps: $('setSteps'),
  setRedo: $('setRedo'),
  setScoreBatch: $('setScoreBatch'),
  setDuration: $('setDuration'),
  setTurbo: $('setTurbo'),
  setDivEnabled: $('setDivEnabled'),
  setDivCooldown: $('setDivCooldown'),
  divCooldownVal: $('divCooldownVal'),
  setDivStrict: $('setDivStrict'),
  divDisabledNote: $('divDisabledNote'),
  setTracksDrive: $('setTracksDrive'),
  setTracksFolder: $('setTracksFolder'),
  storageCurrent: $('storageCurrent'),
  storagePreview: $('storagePreview'),
  generateBtn: $('generateBtn'),
  cacheSummary: $('cacheSummary'),
  tracksBadge: $('tracksBadge'),
  cachePools: $('cachePools'),
  cacheReady: $('cacheReady'),
  cacheReadyEmpty: $('cacheReadyEmpty'),
  cacheGenerating: $('cacheGenerating'),
  cacheGenTitle: $('cacheGenTitle'),
  cacheGenMeta: $('cacheGenMeta'),
  cacheGenBar: $('cacheGenBar'),
  cacheGenProgress: $('cacheGenProgress'),
  recentChips: $('recentChips'),
  recentNote: $('recentNote'),
  genreSearch: $('genreSearch'),
  genreCount: $('genreCount'),
  genreEmpty: $('genreEmpty'),
  historyList: $('historyList'),
  historyEmpty: $('historyEmpty'),
  genreList: $('genreList'),
  player: $('player'),
  nextPlayer: $('nextPlayer')
};

/* ============================ Состояние ============================ */

var state = {
  presets: window.RADIO_PRESETS || { goals: [], langs: [], genres: [] },
  mode: null,              // {goal, lang, genre_id, buffer, settings}
  nowPlaying: null,        // track | null (с сервера)
  ready: [],
  generating: null,
  history: [],
  cache: null,           // state.cache с сервера (может отсутствовать у старого сервера)
  pools: [],             // state.pools с сервера (может отсутствовать)
  backend: null,         // имя текущего бэкенда (fallback-бейдж пула)
  genreFilter: '',
  turboDirty: false,     // пользователь только что переключил TURBO, ждём подтверждения сервера
  diversityDirty: false, // аналогично для настроек разнообразия
  storage: null,          // state.storage с сервера (может отсутствовать у старого сервера)
  presetsStorage: (window.RADIO_PRESETS && window.RADIO_PRESETS.storage) || null,
  storageDirty: false,    // пользователь только что выбрал диск/папку, ждём подтверждения сервера
  storageTimer: null,
  lastServerStorageKey: undefined,
  _drivesSig: '',
  lastServerTurbo: undefined,
  lastServerDiversityKey: undefined,
  favorites: loadFavorites(),
  serverOk: true,
  pollTimer: null,
  preloadedId: null,       // что уже лежит в preload-аудио
  playIntent: false,       // пользователь нажал play и ждёт трек
  replayTrack: null,       // повторный проигрыватель истории (не эфирный трек)
  replaying: false,
  playedSent: {},          // защита от дублей POST /played по одному id
  eqOn: true,
  eqPreset: 'flat',
  eqGains: EQ_PRESETS.flat.slice(),
  settingsDirty: false
};

/* ============================ Утилиты ============================ */

function pad2(n) { return (n < 10 ? '0' : '') + n; }

function fmtTime(sec) {
  if (!isFinite(sec) || sec < 0) return '0:00';
  sec = Math.floor(sec);
  var m = Math.floor(sec / 60);
  var s = sec % 60;
  if (m >= 60) {
    var h = Math.floor(m / 60);
    return h + ':' + pad2(m % 60) + ':' + pad2(s);
  }
  return m + ':' + pad2(s);
}

function fmtClock(iso) {
  if (!iso) return '';
  var d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  return pad2(d.getHours()) + ':' + pad2(d.getMinutes());
}

function hashStr(str) {
  var h = 2166136261;
  for (var i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0);
}

function coverGradient(seedStr) {
  var h = hashStr(seedStr || 'ace');
  var hue1 = h % 360;
  var hue2 = (hue1 + 50 + (h >> 8) % 90) % 360;
  var hue3 = (hue2 + 60 + (h >> 16) % 120) % 360;
  return 'linear-gradient(150deg,' +
    'hsl(' + hue1 + ',82%,38%) 0%,' +
    'hsl(' + hue2 + ',78%,24%) 48%,' +
    'hsl(' + hue3 + ',70%,14%) 100%)';
}

function genreById(id) {
  var list = (state.presets && state.presets.genres) || [];
  for (var i = 0; i < list.length; i++) {
    if (list[i].id === id) return list[i];
  }
  return null;
}

function genreIcon(id) {
  var g = genreById(id);
  return (g && g.icon) ? g.icon : GENRE_ICON_FALLBACK;
}

function langLabel(lang) {
  return LANG_LABELS[lang] || (lang || '—');
}

function trackLine(t) {
  // «песня · по-английски · 174 BPM · 2:58»
  var parts = [];
  parts.push(t.lang === 'instrumental' ? 'инструментал' : 'песня');
  if (t.lang) parts.push(langLabel(t.lang));
  if (t.bpm) parts.push(t.bpm + ' BPM');
  var dur = t.duration_sec || 0;
  if (dur) parts.push(fmtTime(dur));
  return parts.join(' · ');
}

function loadFavorites() {
  try {
    var raw = localStorage.getItem(STORE_KEY);
    if (!raw) return {};
    var obj = JSON.parse(raw);
    return (obj && typeof obj === 'object') ? obj : {};
  } catch (e) {
    return {};
  }
}

function saveFavorites() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(state.favorites));
  } catch (e) { /* localStorage может быть недоступен — не падаем */ }
}

function isFav(track) {
  return !!track && !!state.favorites[track.id];
}

function emitFavorites() {
  if (state.nowPlaying) els.saveBtn.classList.toggle('is-saved', isFav(state.nowPlaying));
  els.saveBtn.textContent = (state.nowPlaying && isFav(state.nowPlaying))
    ? '🔖 Сохранено'
    : '🔖 Сохранить';
}

/* ============================ API ============================ */

function apiGet(path) {
  return fetch(path, { headers: { 'Accept': 'application/json' } })
    .then(function (resp) {
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      return resp.json();
    });
}

function apiPost(path, body) {
  return fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
    body: JSON.stringify(body || {})
  }).then(function (resp) {
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    // Сервер возвращает state; тело может быть пустым на played — страхуемся.
    var text = resp.text();
    return text.then(function (txt) {
      if (!txt) return null;
      try { return JSON.parse(txt); } catch (e) { return null; }
    });
  });
}

function setServerOk(ok) {
  if (ok === state.serverOk) return;
  state.serverOk = ok;
  els.banner.classList.toggle('hidden', ok);
  if (!ok) {
    els.trackTitle.textContent = 'Сервер радио не отвечает';
    els.trackSub.textContent = 'пытаемся переподключиться…';
  }
}

function refreshPresetsFromServer() {
  return apiGet('/api/presets')
    .then(function (data) {
      if (data && data.storage && typeof data.storage === 'object') {
        state.presetsStorage = data.storage;
        renderStorageDrives(serverStorageInfo().drive);
      }
      if (data && Array.isArray(data.goals) && data.goals.length &&
          Array.isArray(data.genres) && data.genres.length) {
        state.presets = {
          goals: data.goals,
          langs: (Array.isArray(data.langs) && data.langs.length) ? data.langs : state.presets.langs,
          genres: data.genres,
          storage: (data.storage && typeof data.storage === 'object') ? data.storage : state.presets.storage
        };
        if (state.presets.storage) state.presetsStorage = state.presets.storage;
        renderGoalPills();
        renderLangPills();
        renderGenreCards();
      }
    })
    .catch(function () { /* фолбэк из presets.js уже на месте */ });
}

function applyServerState(s) {
  if (!s || typeof s !== 'object') return;
  state.mode = s.mode || state.mode;
  state.nowPlaying = s.now_playing || null;
  state.ready = Array.isArray(s.ready) ? s.ready : [];
  state.generating = s.generating || null;
  state.history = Array.isArray(s.history) ? s.history : [];
  // Новые поля контракта C: могут отсутствовать у старого сервера — читаем защитно.
  state.cache = (s.cache && typeof s.cache === 'object') ? s.cache : null;
  state.pools = Array.isArray(s.pools) ? s.pools : [];
  state.backend = s.backend || s.current_backend || s.backend_name ||
    (s.mode && s.mode.backend) || state.backend;
  // База треков: storage может отсутствовать у старого сервера — тогда
  // serverStorageInfo() откатится на mode.settings / presets / дефолт.
  var srvStorage = s.storage || (s.mode && s.mode.storage) || null;
  if (srvStorage && typeof srvStorage === 'object') state.storage = srvStorage;

  syncModeUi();
  renderPlayerHead();
  renderNextLabel();
  renderGenNotice();
  renderGenreCardsActive();
  renderHistory();
  renderCachePanel();
  maybePreloadNext();
}

/* ============================ Опрос состояния ============================ */

function pollState() {
  return apiGet('/api/radio/state')
    .then(function (s) {
      setServerOk(true);
      applyServerState(s);
      // Игрок: если эфир сменил трек, а пользователь просил играть — запускаем.
      ensurePlaybackTrack();
    })
    .catch(function () {
      setServerOk(false);
    });
}

function startPolling() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  pollState();
  state.pollTimer = setInterval(pollState, POLL_MS);
}

/* ============================ Режим (mode) ============================ */

// Сервер (особенно старый) может прислать AB3/Midpoint/Euler16 — в select
// значения только lowercase, иначе value="" и дальше уйдёт пустой sampler.
function normalizeSamplerValue(v) {
  var s = String(v || '').toLowerCase();
  return (s === 'midpoint' || s === 'euler16') ? s : 'ab3';
}

function currentModeFromUi() {
  var seed = parseInt(els.setSeed.value, 10);
  if (isNaN(seed)) seed = -1;
  var buffer = parseInt(els.setBuffer.value, 10);
  if (isNaN(buffer)) buffer = 2;
  buffer = Math.max(1, Math.min(5, buffer));
  var steps = parseInt(els.setSteps.value, 10);
  if (isNaN(steps) || steps < 1) steps = 15;
  var storageUi = readStorageFromUi();

  return {
    goal: state.mode ? state.mode.goal : 'mix',
    lang: state.mode ? state.mode.lang : 'all',
    genre_id: state.mode ? state.mode.genre_id : null,
    buffer: buffer,
    // TURBO может отсутствовать у старого сервера — поле просто игнорируется им.
    turbo: els.setTurbo ? !!els.setTurbo.checked : false,
    // База треков: шлём оба поля и на верхнем уровне, и в settings —
    // старый сервер их проигнорирует, новый подхватит откуда удобно.
    tracks_drive: storageUi.drive,
    tracks_dir: storageUi.tracks_dir,
    settings: {
      seed: seed,
      sampler: normalizeSamplerValue(els.setSampler.value),
      steps: steps,
      redo: parseInt(els.setRedo.value, 10) || 16,
      score_batch: parseInt(els.setScoreBatch.value, 10) || 4,
      duration: parseInt(els.setDuration.value, 10) || 120,
      diversity: readDiversityFromUi(),
      tracks_drive: storageUi.drive,
      tracks_dir: storageUi.tracks_dir
    }
  };
}

function postMode(partial) {
  var mode = currentModeFromUi();
  if (partial) {
    Object.keys(partial).forEach(function (k) { mode[k] = partial[k]; });
  }
  state.settingsDirty = false;
  return apiPost('/api/radio/mode', mode)
    .then(function (s) {
      setServerOk(true);
      if (s) applyServerState(s);
      else pollState();
      return s;
    })
    .catch(function () {
      setServerOk(false);
    });
}

/* ============================ TURBO и разнообразие ============================ */

function clampDiversityCooldown(value) {
  var n = parseInt(value, 10);
  if (isNaN(n)) n = 2;
  return Math.max(0, Math.min(4, n));
}

function normalizeDiversity(d) {
  if (!d || typeof d !== 'object') return { enabled: true, cooldown: 2, strict: true };
  return {
    enabled: d.enabled !== false,
    cooldown: clampDiversityCooldown(d.cooldown),
    strict: d.strict !== false
  };
}

function diversityKey(d) {
  var n = normalizeDiversity(d);
  return (n.enabled ? '1' : '0') + ':' + n.cooldown + ':' + (n.strict ? '1' : '0');
}

function readDiversityFromUi() {
  if (!els.setDivEnabled && !els.setDivCooldown && !els.setDivStrict) {
    return { enabled: true, cooldown: 2, strict: true };
  }
  return {
    enabled: els.setDivEnabled ? !!els.setDivEnabled.checked : true,
    cooldown: clampDiversityCooldown(els.setDivCooldown ? els.setDivCooldown.value : 2),
    strict: els.setDivStrict ? !!els.setDivStrict.checked : true
  };
}

function updateDiversityUiState() {
  var d = readDiversityFromUi();
  if (els.divCooldownVal) els.divCooldownVal.textContent = String(d.cooldown);
  if (els.divDisabledNote) els.divDisabledNote.classList.toggle('hidden', d.enabled);
  if (els.recentNote) els.recentNote.textContent = d.enabled ? '' : 'выключено, чистый случайный выбор';
  if (els.setDivCooldown) {
    els.setDivCooldown.disabled = !d.enabled;
    if (els.setDivCooldown.parentElement) {
      els.setDivCooldown.parentElement.classList.toggle('is-disabled', !d.enabled);
    }
  }
  if (els.setDivStrict) els.setDivStrict.disabled = !d.enabled;
}

function applyDiversityToUi(d) {
  var n = normalizeDiversity(d);
  if (els.setDivEnabled) els.setDivEnabled.checked = n.enabled;
  if (els.setDivCooldown) els.setDivCooldown.value = n.cooldown;
  if (els.setDivStrict) els.setDivStrict.checked = n.strict;
  updateDiversityUiState();
}

/* ============================ База треков (диск/папка) ============================ */

function normalizeDriveLetter(d) {
  if (!d) return '';
  var s = String(d).trim().toUpperCase();
  var m = s.match(/^([A-Z]:)/);
  if (m) return m[1];
  m = s.match(/^([A-Z])$/);
  return m ? m[1] + ':' : '';
}

function formatGiB(v) {
  var n = parseFloat(v);
  if (isNaN(n)) return '';
  if (n >= 100) return Math.round(n).toLocaleString('ru-RU');
  return (Math.round(n * 10) / 10).toLocaleString('ru-RU', { maximumFractionDigits: 1 });
}

function tracksInfoFromPath(p, fallbackDrive) {
  var drive = normalizeDriveLetter(fallbackDrive) || 'C:';
  var folder = 'ACE-Radio-Tracks';
  if (p) {
    var s = String(p).trim();
    var rel = s;
    var m = s.match(/^([a-zA-Z]:)\\?(.*)$/);
    if (m) {
      drive = normalizeDriveLetter(m[1]) || drive;
      rel = m[2] || '';
    }
    rel = rel.replace(/^\\+/, '').replace(/\\+$/, '');
    if (rel) {
      var parts = rel.split(/[\\/]+/).filter(function (x) { return !!x; });
      if (parts.length) folder = parts[parts.length - 1];
    }
  }
  return { drive: drive, folder: folder };
}

function sanitizeTracksFolder(raw) {
  var s = (raw === null || raw === undefined) ? '' : String(raw);
  s = s.trim();
  // Если вставили полный путь вида E:\Папка — оставляем только имя папки.
  var m = s.match(/^[a-zA-Z]:\\?(.*)$/);
  if (m) s = m[1];
  var parts = s.split(/[\\/]+/).filter(function (x) { return !!x; });
  s = parts.length ? parts[parts.length - 1] : '';
  s = s.replace(/[\\\/:\*\?"<>|]/g, '');
  while (s.indexOf('..') !== -1) s = s.replace('..', '');
  s = s.replace(/^[\s.]+/, '').replace(/[\s.]+$/, '');
  s = s.slice(0, 80).replace(/[\s.]+$/, '');
  if (!s) return 'ACE-Radio-Tracks';
  if (/^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(s)) s += '_';
  return s;
}

// Источник правды о текущей базе треков — защитно, сверху вниз:
// state.storage -> mode.settings.tracks_* -> presets.storage -> дефолт C:\ACE-Radio-Tracks.
function serverStorageInfo() {
  var st = (state.storage && typeof state.storage === 'object') ? state.storage : null;
  var settings = (state.mode && state.mode.settings) || {};
  var presetsSt = state.presetsStorage || (state.presets && state.presets.storage) || null;
  var tracksDir = '';
  var drive = '';
  var free = null;
  var hasServer = false;
  if (st && (st.tracks_dir || st.drive)) {
    tracksDir = st.tracks_dir || '';
    drive = normalizeDriveLetter(st.drive || tracksInfoFromPath(tracksDir).drive);
    hasServer = true;
  } else if (settings.tracks_dir || settings.tracks_drive) {
    tracksDir = settings.tracks_dir || '';
    drive = normalizeDriveLetter(settings.tracks_drive || tracksInfoFromPath(tracksDir).drive);
    hasServer = true;
  } else if (presetsSt && presetsSt.default_tracks_dir) {
    tracksDir = presetsSt.default_tracks_dir;
  } else {
    tracksDir = 'C:\\ACE-Radio-Tracks';
  }
  if (!tracksDir && drive) tracksDir = drive + '\\ACE-Radio-Tracks';
  var parsed = tracksInfoFromPath(tracksDir, drive);
  if (!drive) drive = parsed.drive;
  var altFree = (st && st.free_gib !== undefined && st.free_gib !== null)
    ? st.free_gib
    : ((settings.free_gib !== undefined && settings.free_gib !== null)
      ? settings.free_gib
      : (state.mode ? state.mode.free_gib : null));
  var af = parseFloat(altFree);
  free = isNaN(af) ? null : af;
  return { tracks_dir: tracksDir, drive: drive, folder: parsed.folder, free_gib: free, has_server: hasServer };
}

function storageDrivesList() {
  var sources = [state.storage, state.presetsStorage,
    state.presets && state.presets.storage,
    window.RADIO_PRESETS && window.RADIO_PRESETS.storage];
  var raw = null;
  for (var i = 0; i < sources.length; i++) {
    var src = sources[i];
    if (src && Array.isArray(src.drives) && src.drives.length) { raw = src.drives; break; }
  }
  if (!raw) {
    raw = ['C:', 'E:', 'F:', 'I:', 'T:', 'Z:'].map(function (d) {
      return { drive: d, root: d + '\\', is_default: d === 'C:' };
    });
  }
  var seen = {};
  var out = [];
  raw.forEach(function (d) {
    if (!d) return;
    var drive = normalizeDriveLetter(d.drive || d.root || d);
    if (!drive || seen[drive]) return;
    seen[drive] = true;
    var free = parseFloat(d.free_gib);
    out.push({
      drive: drive,
      root: d.root || (drive + '\\'),
      free_gib: isNaN(free) ? null : free,
      used_gib: parseFloat(d.used_gib),
      is_default: !!d.is_default
    });
  });
  return out.length ? out : [{ drive: 'C:', root: 'C:\\', free_gib: null, is_default: true }];
}

function renderStorageDrives(preferredDrive) {
  if (!els.setTracksDrive) return;
  var info = serverStorageInfo();
  var currentUi = normalizeDriveLetter(els.setTracksDrive.value);
  var desired = normalizeDriveLetter(preferredDrive)
    || (state.storageDirty && currentUi)
    || currentUi
    || info.drive
    || 'C:';
  var drives = storageDrivesList();
  var sig = drives.map(function (d) {
    return d.drive + ':' + (d.free_gib === null ? '' : d.free_gib) + ':' + (d.is_default ? '1' : '0');
  }).join('|');
  var hasDesired = drives.some(function (d) { return d.drive === desired; });
  if (sig === state._drivesSig && els.setTracksDrive.options.length && hasDesired) {
    if (!state.storageDirty) els.setTracksDrive.value = desired;
    return;
  }
  state._drivesSig = sig;
  els.setTracksDrive.innerHTML = '';
  drives.forEach(function (d) {
    var opt = document.createElement('option');
    opt.value = d.drive;
    var label = d.drive;
    var f = formatGiB(d.free_gib);
    if (f) label += ' — свободно ' + f + ' GiB';
    if (d.is_default) label += ' (по умолчанию)';
    opt.textContent = label;
    opt.title = d.root + 'ACE-Radio-Tracks';
    els.setTracksDrive.appendChild(opt);
  });
  if (!hasDesired) {
    var extra = document.createElement('option');
    extra.value = desired;
    extra.textContent = desired;
    els.setTracksDrive.appendChild(extra);
  }
  els.setTracksDrive.value = desired;
}

function readStorageFromUi() {
  var drive = els.setTracksDrive ? normalizeDriveLetter(els.setTracksDrive.value) : '';
  if (!drive) drive = serverStorageInfo().drive || 'C:';
  var rawFolder = els.setTracksFolder ? els.setTracksFolder.value : 'ACE-Radio-Tracks';
  var folder = sanitizeTracksFolder(rawFolder);
  return { drive: drive, folder: folder, tracks_dir: drive + '\\' + folder };
}

function updateStoragePreview() {
  var ui = readStorageFromUi();
  if (els.storagePreview) els.storagePreview.textContent = ui.tracks_dir;
  return ui;
}

function updateStorageCurrentLine(info) {
  info = info || serverStorageInfo();
  var txt = 'Сейчас хранится: ' + (info.tracks_dir || (info.drive + '\\ACE-Radio-Tracks'));
  var f = formatGiB(info.free_gib);
  if (f) txt += ' · свободно ' + f + ' GiB';
  if (els.storageCurrent) els.storageCurrent.textContent = txt;
}

function applyStorageToUi() {
  var info = serverStorageInfo();
  renderStorageDrives(info.drive);
  if (!state.storageDirty) {
    if (els.setTracksDrive) els.setTracksDrive.value = info.drive;
    if (els.setTracksFolder) els.setTracksFolder.value = info.folder || 'ACE-Radio-Tracks';
  }
  updateStorageCurrentLine(info);
  updateStoragePreview();
}

function syncStorageFromServer() {
  var info = serverStorageInfo();
  renderStorageDrives(info.drive);
  updateStorageCurrentLine(info);
  if (state.storageDirty) {
    var ui = readStorageFromUi();
    if (info.tracks_dir && String(info.tracks_dir).toLowerCase() === ui.tracks_dir.toLowerCase()) {
      state.storageDirty = false;
      state.lastServerStorageKey = ui.tracks_dir.toLowerCase();
    }
    updateStoragePreview();
    return;
  }
  applyStorageToUi();
}

function scheduleStoragePost() {
  if (state.storageTimer) clearTimeout(state.storageTimer);
  state.storageTimer = setTimeout(function () {
    state.storageTimer = null;
    var ui = readStorageFromUi();
    if (els.setTracksFolder) els.setTracksFolder.value = ui.folder;
    updateStoragePreview();
    postMode(null).then(function () {
      // Dirty снимет syncStorageFromServer(), когда сервер подтвердит путь
      // в следующем state; здесь — внеочередной poll для подтверждения.
      pollState();
    });
  }, 600);
}

function onStorageUiChange() {
  state.storageDirty = true;
  updateStoragePreview();
  scheduleStoragePost();
}

function renderTracksBadge() {
  if (!els.tracksBadge) return;
  var info = serverStorageInfo();
  if (!info.has_server) {
    els.tracksBadge.textContent = '';
    els.tracksBadge.classList.add('hidden');
    return;
  }
  var counts = cacheCounts();
  els.tracksBadge.textContent = info.drive + ' · ' + counts.ready + ' готово';
  els.tracksBadge.title = info.tracks_dir;
  els.tracksBadge.classList.remove('hidden');
}

function updateTurboBadge() {
  if (els.turboBadge) {
    els.turboBadge.classList.toggle('hidden', !(els.setTurbo && els.setTurbo.checked));
  }
}

function updateGenreCount() {
  if (!els.genreCount) return;
  var genres = (state.presets && state.presets.genres) || [];
  els.genreCount.textContent = 'Жанры: ' + genres.length;
}

function applyGenreFilter() {
  if (!els.genreList) return;
  var q = (state.genreFilter || '').trim().toLowerCase();
  var visibleGenres = 0;
  Array.prototype.forEach.call(els.genreList.children, function (card) {
    var search = (card.dataset.search || card.textContent || '').toLowerCase();
    var show = !q || search.indexOf(q) !== -1;
    card.classList.toggle('hidden', !show);
    if (show && card.dataset.genreId) visibleGenres++;
  });
  if (els.genreEmpty) els.genreEmpty.classList.toggle('hidden', visibleGenres !== 0);
  updateGenreCount();
}

/* ============================ Пилюли целей и языков ============================ */

function renderGoalPills() {
  els.goalPills.innerHTML = '';
  (state.presets.goals || []).forEach(function (g) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'pill';
    btn.dataset.id = g.id;
    btn.textContent = (g.icon ? g.icon + ' ' : '') + g.label;
    if (g.desc) btn.title = g.desc;
    btn.addEventListener('click', function () {
      postMode({ goal: g.id });
    });
    els.goalPills.appendChild(btn);
  });
  syncModeUi();
}

function renderLangPills() {
  els.langPills.innerHTML = '';
  (state.presets.langs || []).forEach(function (l) {
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'pill';
    btn.dataset.id = l.id;
    btn.textContent = l.label;
    btn.addEventListener('click', function () {
      postMode({ lang: l.id });
    });
    els.langPills.appendChild(btn);
  });
  syncModeUi();
}

function syncModeUi() {
  if (!state.mode) return;
  Array.prototype.forEach.call(els.goalPills.children, function (b) {
    b.classList.toggle('is-active', b.dataset.id === state.mode.goal);
  });
  Array.prototype.forEach.call(els.langPills.children, function (b) {
    b.classList.toggle('is-active', b.dataset.id === state.mode.lang);
  });
  // Настройки из сервера — только если пользователь сейчас их не крутит.
  if (!state.settingsDirty && state.mode.settings) {
    var s = state.mode.settings;
    if (typeof s.seed === 'number') els.setSeed.value = s.seed;
    if (s.sampler) els.setSampler.value = normalizeSamplerValue(s.sampler);
    if (typeof s.steps === 'number') els.setSteps.value = s.steps;
    if (typeof s.redo === 'number') els.setRedo.value = s.redo;
    if (typeof s.score_batch === 'number') els.setScoreBatch.value = s.score_batch;
    if (typeof s.duration === 'number') els.setDuration.value = s.duration;
  }
  if (typeof state.mode.buffer === 'number' && !state.settingsDirty) {
    els.setBuffer.value = state.mode.buffer;
  }
  // TURBO: подтягиваем с сервера, но не затираем свежее переключение пользователя.
  if (typeof state.mode.turbo === 'boolean' && els.setTurbo) {
    var serverTurbo = state.mode.turbo;
    if (!state.turboDirty && state.lastServerTurbo !== serverTurbo) {
      els.setTurbo.checked = serverTurbo;
    }
    if (serverTurbo === !!els.setTurbo.checked) state.turboDirty = false;
    state.lastServerTurbo = serverTurbo;
  }
  updateTurboBadge();
  // Разнообразие: применяем только если сервер реально прислал settings.diversity.
  var serverSettings = state.mode.settings || {};
  if (serverSettings.diversity && typeof serverSettings.diversity === 'object') {
    var serverDiversity = normalizeDiversity(serverSettings.diversity);
    var serverDiversityKey = diversityKey(serverDiversity);
    if (!state.diversityDirty && state.lastServerDiversityKey !== serverDiversityKey) {
      applyDiversityToUi(serverDiversity);
    }
    if (serverDiversityKey === diversityKey(readDiversityFromUi())) state.diversityDirty = false;
    state.lastServerDiversityKey = serverDiversityKey;
  }
  updateDiversityUiState();
  syncStorageFromServer();
}

/* ============================ Карточки жанров ============================ */

function renderGenreCards() {
  els.genreList.innerHTML = '';

  var allCard = document.createElement('button');
  allCard.type = 'button';
  allCard.className = 'genre-card';
  allCard.dataset.genreId = '';
  allCard.dataset.search = 'все жанры все следовать цели эфира';
  allCard.innerHTML =
    '<div class="genre-name">🌐 Все жанры</div>' +
    '<div class="genre-sub">следовать цели эфира</div>';
  allCard.addEventListener('click', function () {
    postMode({ genre_id: null });
  });
  els.genreList.appendChild(allCard);

  (state.presets.genres || []).forEach(function (g) {
    var card = document.createElement('button');
    card.type = 'button';
    card.className = 'genre-card';
    card.dataset.genreId = g.id;
    card.dataset.search = ((g.label || '') + ' ' + (g.id || '')).toLowerCase();
    card.innerHTML =
      '<div class="genre-name">' + escapeHtml(g.icon || '') + ' ' + escapeHtml(g.label) + '<span class="genre-now hidden"></span></div>' +
      '<div class="genre-sub" data-sub>—</div>';
    card.addEventListener('click', function () {
      postMode({ genre_id: g.id });
    });
    els.genreList.appendChild(card);
  });

  updateGenreCount();
  applyGenreFilter();
  renderGenreCardsActive();
}

function renderGenreCardsActive() {
  if (!els.genreList.children.length) return;
  var pinned = state.mode ? state.mode.genre_id : null;
  var nowGenre = state.nowPlaying ? state.nowPlaying.genre_id : null;

  Array.prototype.forEach.call(els.genreList.children, function (card) {
    var id = card.dataset.genreId || null;
    card.classList.toggle('is-active', id === pinned);
    card.classList.toggle('is-now', !!nowGenre && id === nowGenre);

    var dot = card.querySelector('.genre-now');
    if (dot) dot.classList.toggle('hidden', !(nowGenre && id === nowGenre));

    var sub = card.querySelector('[data-sub]');
    if (sub) {
      var title = lastTrackTitleForGenre(id);
      sub.textContent = title || '—';
    }
  });
}

function lastTrackTitleForGenre(genreId) {
  if (!genreId) return null;
  if (state.nowPlaying && state.nowPlaying.genre_id === genreId) return state.nowPlaying.title;
  var i;
  for (i = 0; i < state.ready.length; i++) {
    if (state.ready[i].genre_id === genreId) return state.ready[i].title;
  }
  for (i = 0; i < state.history.length; i++) {
    if (state.history[i].genre_id === genreId) return state.history[i].title;
  }
  return null;
}

/* ============================ Плеер: шапка ============================ */

var lastShownTrackId = null;

function activeTrackForDisplay() {
  if (state.replaying && state.replayTrack) return state.replayTrack;
  return state.nowPlaying;
}

function renderPlayerHead() {
  var t = activeTrackForDisplay();

  if (!t) {
    els.trackGenreLine.textContent = '—';
    els.trackTitle.textContent = state.generating ? 'Готовим первый трек…' : 'Загружаем эфир…';
    els.trackSub.textContent = 'подключаемся к серверу радио';
    els.statusChip.classList.add('hidden');
    els.coverArt.style.background = coverGradient('ace-radio-empty');
    els.coverIcon.textContent = '📡';
    els.trackCaption.textContent = '';
    els.trackLyrics.textContent = '';
    emitFavorites();
    return;
  }

  var fresh = t.id !== lastShownTrackId;
  lastShownTrackId = t.id;

  var g = genreById(t.genre_id);
  var glabel = t.genre_label || (g ? g.label : t.genre_id || '—');
  els.trackGenreLine.textContent = (genreIcon(t.genre_id) + ' ' + glabel + (t.lang ? ' · ' + langLabel(t.lang) : ''));
  els.trackTitle.textContent = t.title || 'Без названия';
  els.trackSub.textContent = trackLine(t);

  if (fresh) {
    els.coverArt.style.background = coverGradient(t.id + t.title);
    els.coverIcon.textContent = genreIcon(t.genre_id);
    els.trackCaption.textContent = t.caption || '';
    els.trackLyrics.textContent = t.lyrics || (t.lang === 'instrumental' ? '♪ инструментал ♪' : '');
    drawFakeWave(t);
  }

  if (state.replaying) {
    els.statusChip.textContent = 'повтор из истории';
    els.statusChip.classList.remove('hidden');
  } else if (t.status === 'generating') {
    els.statusChip.textContent = 'генерация…';
    els.statusChip.classList.remove('hidden');
  } else {
    els.statusChip.classList.add('hidden');
  }

  emitFavorites();
}

function renderNextLabel() {
  if (state.replaying) {
    els.nextLabel.textContent = 'Повтор — эфир продолжается сам по себе';
    return;
  }
  var next = state.ready[0] || state.generating;
  if (next) {
    els.nextLabel.textContent = 'Дальше: ' + (next.title || 'трек');
  } else {
    els.nextLabel.textContent = 'Дальше: —';
  }
}

function renderGenNotice() {
  var show = !state.nowPlaying && !!state.generating;
  if (show) {
    var g = state.generating.genre_label || (genreById(state.generating.genre_id) || {}).label || state.generating.genre_id || '—';
    els.genNotice.textContent = '⏳ Генерируем трек… (' + g + ')';
    els.genNotice.classList.remove('hidden');
  } else {
    els.genNotice.classList.add('hidden');
    els.genNotice.textContent = '';
  }
}

/* ============================ Панель кэша эфира ============================ */

function cacheCounts() {
  var c = state.cache || {};
  return {
    ready: typeof c.ready_count === 'number' ? c.ready_count : state.ready.length,
    generating: typeof c.generating_count === 'number' ? c.generating_count : (state.generating ? 1 : 0),
    buffer: typeof c.buffer_target === 'number' ? c.buffer_target :
      (state.mode && typeof state.mode.buffer === 'number' ? state.mode.buffer : 2)
  };
}

function trackById(id) {
  if (!id) return null;
  if (state.nowPlaying && state.nowPlaying.id === id) return state.nowPlaying;
  var i;
  for (i = 0; i < state.ready.length; i++) {
    if (state.ready[i] && state.ready[i].id === id) return state.ready[i];
  }
  if (state.generating && state.generating.id === id) return state.generating;
  for (i = 0; i < state.history.length; i++) {
    if (state.history[i] && state.history[i].id === id) return state.history[i];
  }
  return null;
}

function renderPoolBadges() {
  if (!els.cachePools) return;
  els.cachePools.innerHTML = '';
  var pools = Array.isArray(state.pools) ? state.pools : [];
  if (pools.length) {
    pools.forEach(function (p) {
      if (!p) return;
      var busy = typeof p.busy === 'boolean' ? p.busy : !!p.current_track_id;
      var track = busy ? trackById(p.current_track_id) : null;
      if (busy && !track && state.generating &&
          (p.current_track_id === state.generating.id || p.current_track_id === state.generating.pool_id)) {
        track = state.generating;
      }
      var nameParts = [];
      if (p.label) nameParts.push(p.label);
      if (p.port) nameParts.push(p.port);
      var name = nameParts.length ? nameParts.join(' · ') : (p.id || 'GPU');
      var badge = document.createElement('span');
      badge.className = 'pool-badge ' + (busy ? 'is-busy' : 'is-free');
      badge.textContent = name + (busy
        ? ' — генерирует: ' + ((track && track.title) || 'трек')
        : ' — свободна');
      if (p.id) badge.title = String(p.id);
      els.cachePools.appendChild(badge);
    });
    return;
  }
  var gen = state.generating;
  var fallbackName = state.backend ||
    (gen && (gen.pool_label || gen.backend || gen.pool_id)) ||
    (state.nowPlaying && (state.nowPlaying.pool_label || state.nowPlaying.backend || state.nowPlaying.pool_id)) ||
    'GPU';
  var fallback = document.createElement('span');
  fallback.className = 'pool-badge ' + (gen ? 'is-busy' : 'is-free');
  fallback.textContent = fallbackName + (gen
    ? ' — генерирует: ' + ((gen && gen.title) || 'трек')
    : ' — свободна');
  els.cachePools.appendChild(fallback);
}

function renderCacheReadyList() {
  if (!els.cacheReady) return;
  els.cacheReady.innerHTML = '';
  var list = [];
  (state.ready || []).forEach(function (t) {
    if (t && (!state.nowPlaying || t.id !== state.nowPlaying.id)) list.push(t);
  });
  list.forEach(function (t, i) {
    var li = document.createElement('li');
    li.className = 'cache-row' + (i === 0 ? ' is-next' : '');
    var num = document.createElement('span');
    num.className = 'cache-num';
    num.textContent = String(i + 1);
    var texts = document.createElement('div');
    texts.className = 'cache-texts';
    var title = document.createElement('div');
    title.className = 'cache-title';
    title.textContent = t.title || 'Без названия';
    var meta = document.createElement('div');
    meta.className = 'cache-meta';
    var g = genreById(t.genre_id);
    var glabel = t.genre_label || (g ? g.label : t.genre_id || '—');
    var parts = [glabel];
    if (t.duration_sec) parts.push(fmtTime(t.duration_sec));
    if (t.pool_label) parts.push(t.pool_label);
    meta.textContent = parts.join(' · ');
    texts.appendChild(title);
    texts.appendChild(meta);
    var status = document.createElement('span');
    status.className = 'cache-status';
    status.textContent = i === 0 ? 'Следующий · готово' : 'готово';
    li.appendChild(num);
    li.appendChild(texts);
    li.appendChild(status);
    els.cacheReady.appendChild(li);
  });
  if (els.cacheReadyEmpty) els.cacheReadyEmpty.classList.toggle('hidden', list.length > 0);
}

function renderCacheGenerating() {
  if (!els.cacheGenerating) return;
  var g = state.generating;
  if (!g) {
    els.cacheGenerating.classList.add('hidden');
    return;
  }
  els.cacheGenerating.classList.remove('hidden');
  if (els.cacheGenTitle) els.cacheGenTitle.textContent = g.title || 'Генерация…';
  var genre = genreById(g.genre_id);
  var glabel = g.genre_label || (genre ? genre.label : g.genre_id || '—');
  var parts = [glabel];
  if (g.lang) parts.push(langLabel(g.lang));
  if (g.pool_label) parts.push(g.pool_label);
  else if (g.pool_id) parts.push(g.pool_id);
  if (els.cacheGenMeta) els.cacheGenMeta.textContent = parts.join(' · ');
  var p = (g.progress && typeof g.progress === 'object') ? g.progress : null;
  var current = p && typeof p.current === 'number' ? p.current : null;
  var total = p && typeof p.total === 'number' ? p.total : null;
  var pct = (current !== null && total !== null && total > 0)
    ? Math.max(0, Math.min(100, Math.round(current / total * 100)))
    : null;
  var progressParts = [];
  if (p) {
    var label = p.label || p.stage;
    if (label !== undefined && label !== null && label !== '') progressParts.push(String(label));
    if (current !== null && total !== null) progressParts.push(current + ' / ' + total);
    else if (current !== null) progressParts.push(String(current));
    if (pct !== null) progressParts.push(pct + '%');
  }
  if (els.cacheGenBar) {
    els.cacheGenBar.classList.toggle('is-indeterminate', pct === null);
    els.cacheGenBar.style.width = pct === null ? '' : pct + '%';
  }
  if (els.cacheGenProgress) {
    els.cacheGenProgress.textContent = progressParts.length ? progressParts.join(' · ') : 'Генерация…';
  }
}

function renderRecentChips() {
  if (!els.recentChips) return;
  els.recentChips.innerHTML = '';
  var played = [];
  (state.history || []).forEach(function (t) {
    if (t && t.status !== 'failed') played.push(t);
  });
  if (state.nowPlaying && !played.some(function (t) { return t.id === state.nowPlaying.id; })) {
    played.push(state.nowPlaying);
  }
  var recent = played.slice(-6);
  if (!recent.length) {
    var empty = document.createElement('span');
    empty.className = 'recent-empty';
    empty.textContent = 'Пока ничего не играло';
    els.recentChips.appendChild(empty);
    return;
  }
  recent.forEach(function (t) {
    var chip = document.createElement('span');
    chip.className = 'recent-chip';
    var g = genreById(t.genre_id);
    var glabel = t.genre_label || (g ? g.label : t.genre_id || '—');
    chip.textContent = glabel + ' · ' + (t.lang ? langLabel(t.lang) : '—');
    if (t.title) chip.title = t.title;
    els.recentChips.appendChild(chip);
  });
}

function renderCachePanel() {
  var counts = cacheCounts();
  if (els.cacheSummary) {
    els.cacheSummary.textContent =
      'Готово: ' + counts.ready + ' · Генерируется: ' + counts.generating +
      ' · Надо вперёд: ' + counts.buffer;
  }
  renderPoolBadges();
  renderTracksBadge();
  renderCacheReadyList();
  renderCacheGenerating();
  renderRecentChips();
}

/* ============================ Плеер: аудио ============================ */

function setPlayIconFromAudio() {
  var playing = !els.player.paused && !els.player.ended;
  els.playIcon.textContent = playing ? '⏸' : '▶';
  els.liveBadge.classList.toggle('on', playing);
}

function loadTrackIntoPlayer(track, autoplay) {
  if (!track || !track.audio_url) return false;
  if (els.player.dataset.trackId === String(track.id) && els.player.getAttribute('src')) {
    if (autoplay && els.player.paused) safePlay();
    return true;
  }
  els.player.dataset.trackId = String(track.id);
  els.player.src = track.audio_url;
  els.player.load();
  if (autoplay) safePlay();
  return true;
}

function safePlay() {
  ensureAudioGraph();
  var p = els.player.play();
  if (p && typeof p.catch === 'function') {
    p.catch(function () { setPlayIconFromAudio(); });
  }
}

function ensurePlaybackTrack() {
  // Пользователь нажал play раньше, чем сервер принёс первый трек.
  if (state.replaying) return;
  var t = state.nowPlaying;
  if (t && t.audio_url) {
    if (els.player.dataset.trackId !== String(t.id)) {
      loadTrackIntoPlayer(t, state.playIntent);
    } else if (state.playIntent && els.player.paused && !userPausedFlag()) {
      safePlay();
    }
  }
}

var pausedByUser = false;
function userPausedFlag() { return pausedByUser; }

function startReplay(track) {
  if (!track || !track.audio_url) return;
  state.replaying = true;
  state.replayTrack = track;
  state.playIntent = true;
  pausedByUser = false;
  renderPlayerHead();
  if (track.id !== els.player.dataset.trackId) {
    els.player.dataset.trackId = '__replay__';
  }
  // Важно: не затираем played для эфирного трека — просто играем файл снова.
  els.player.src = track.audio_url;
  els.player.load();
  safePlay();
}

function stopReplayToLive() {
  state.replaying = false;
  state.replayTrack = null;
  lastShownTrackId = null;
  var t = state.nowPlaying;
  if (t && t.audio_url) {
    els.player.dataset.trackId = '';
    loadTrackIntoPlayer(t, state.playIntent);
  }
  renderPlayerHead();
  renderNextLabel();
}

function markPlayedAndAdvance(finishedTrack) {
  var id = finishedTrack ? finishedTrack.id : null;
  var wasReplay = state.replaying;

  if (!wasReplay && id != null && !state.playedSent[String(id)]) {
    state.playedSent[String(id)] = true;
    apiPost('/api/radio/played', { id: id })
      .then(function (s) {
        if (s) { applyServerState(s); ensurePlaybackTrack(); }
        else pollState();
      })
      .catch(function () { setServerOk(false); pollState(); });
  }

  if (wasReplay) {
    stopReplayToLive();
    return;
  }

  // Оптимистично: сразу следующий готовый трек (если есть).
  if (didAdvanceLocally(finishedTrack)) return;

  state.playIntent = !els.player.paused || state.playIntent;
  pollState();
}

function didAdvanceLocally(finishedTrack) {
  if (state.replaying) return false;
  var started = playNextReady(finishedTrack && finishedTrack.id);
  return started;
}

function playNextReady(finishedId) {
  for (var i = 0; i < state.ready.length; i++) {
    var t = state.ready[i];
    if (finishedId != null && String(t.id) === String(finishedId)) continue;
    if (!t.audio_url) continue;
    // Пропускаем уже сыгранный сервером now_playing — на нём мы висели.
    if (state.nowPlaying && String(t.id) === String(state.nowPlaying.id) && String(finishedId) === String(t.id)) continue;
    lastShownTrackId = null;
    loadTrackIntoPlayer(t, true);
    renderPlayerHead();
    return true;
  }
  return false;
}

function maybePreloadNext() {
  var next = state.ready[0] || null;
  if (state.nowPlaying && state.ready.length && String(state.ready[0].id) === String(state.nowPlaying.id)) {
    next = state.ready[1] || null;
  }
  if (!next || !next.audio_url) return;
  if (state.preloadedId === String(next.id)) return;
  state.preloadedId = String(next.id);
  els.nextPlayer.src = next.audio_url;
  try { els.nextPlayer.load(); } catch (e) { /* noop */ }
}

function skipCurrent() {
  var t = state.replaying ? state.replayTrack : state.nowPlaying;
  if (state.replaying) {
    els.player.pause();
    stopReplayToLive();
    if (state.playIntent) safePlay();
    return;
  }
  if (!t) {
    // Эфирного трека ещё нет — просто подождём поллинг.
    pollState();
    return;
  }
  state.playIntent = true;
  pausedByUser = false;
  markPlayedAndAdvance(t);
}

/* ============================ Волна / canvas ============================ */

var waveCtx = els.wave.getContext('2d');
var fakeBars = [];
var canvasW = 0;
var canvasH = 0;

function sizeCanvas() {
  var rect = els.wave.getBoundingClientRect();
  var dpr = window.devicePixelRatio || 1;
  canvasW = Math.max(300, Math.floor(rect.width));
  canvasH = 92;
  els.wave.width = canvasW * dpr;
  els.wave.height = canvasH * dpr;
  waveCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
}

function drawFakeWave(track) {
  var seed = hashStr((track && (track.id + track.title)) || 'wave');
  fakeBars = [];
  var n = 72;
  var v = seed;
  for (var i = 0; i < n; i++) {
    v = (Math.imul(v, 1103515245) + 12345) >>> 0;
    var env = 0.55 + 0.45 * Math.sin((i / n) * Math.PI);
    fakeBars.push(0.18 + ((v % 1000) / 1000) * 0.72 * env);
  }
  drawWaveFrame();
}

function drawWaveFrame() {
  if (!canvasW) sizeCanvas();
  var w = canvasW;
  var h = canvasH;
  waveCtx.clearRect(0, 0, w, h);

  var dur = els.player.duration || 0;
  var cur = els.player.currentTime || 0;
  var progress = dur > 0 ? Math.min(1, cur / dur) : 0;

  var bars = getAnalyserBars();
  var useLive = bars && bars.length && !els.player.paused;

  var n = fakeBars.length || 72;
  var gap = 2;
  var barW = Math.max(2, (w - gap * (n - 1)) / n);
  var midY = h / 2;

  for (var i = 0; i < n; i++) {
    var frac = n > 1 ? i / (n - 1) : 0;
    var amp;
    if (useLive) {
      var idx = Math.min(bars.length - 1, Math.floor(frac * bars.length));
      amp = 0.08 + (bars[idx] / 255) * 0.92;
    } else {
      amp = fakeBars[i] || 0.3;
    }
    var bh = Math.max(3, amp * (h - 18));
    var x = i * (barW + gap);

    var played = frac <= progress;
    waveCtx.fillStyle = played ? '#22ff88' : 'rgba(34,255,136,0.28)';
    if (played) {
      waveCtx.shadowColor = 'rgba(34,255,136,0.55)';
      waveCtx.shadowBlur = 6;
    } else {
      waveCtx.shadowBlur = 0;
    }
    roundBar(x, midY - bh / 2, barW, bh);
    waveCtx.fill();
  }
  waveCtx.shadowBlur = 0;

  // Тонкая линия прогресса поверх (как на референсе).
  waveCtx.fillStyle = 'rgba(255,255,255,0.10)';
  waveCtx.fillRect(0, h - 7, w, 3);
  waveCtx.fillStyle = '#22ff88';
  waveCtx.fillRect(0, h - 7, w * progress, 3);
}

function roundBar(x, y, w, h) {
  var r = Math.min(w / 2, h / 2, 3);
  waveCtx.beginPath();
  if (waveCtx.roundRect) {
    waveCtx.roundRect(x, y, w, h, r);
  } else {
    waveCtx.rect(x, y, w, h);
  }
}

function getAnalyserBars() {
  if (!audioGraph.analyser) return null;
  try {
    var data = audioGraph.analyser.__data;
    if (!data) return null;
    audioGraph.analyser.getByteFrequencyData(data);
    return data;
  } catch (e) {
    return null;
  }
}

function waveLoop() {
  drawWaveFrame();
  updateTimes();
  requestAnimationFrame(waveLoop);
}

function updateTimes() {
  var dur = els.player.duration;
  var cur = els.player.currentTime;
  if (isFinite(dur) && dur > 0) {
    els.totTime.textContent = fmtTime(dur);
  } else {
    var t = activeTrackForDisplay();
    els.totTime.textContent = t && t.duration_sec ? fmtTime(t.duration_sec) : '0:00';
  }
  els.curTime.textContent = fmtTime(cur || 0);
}

els.wave.addEventListener('click', function (ev) {
  var dur = els.player.duration;
  if (!isFinite(dur) || dur <= 0) return;
  var rect = els.wave.getBoundingClientRect();
  var frac = (ev.clientX - rect.left) / rect.width;
  frac = Math.max(0, Math.min(1, frac));
  els.player.currentTime = frac * dur;
  drawWaveFrame();
});

/* ============================ WebAudio: EQ + analyser ============================ */

var audioGraph = {
  ctx: null,
  filters: [],
  analyser: null,
  master: null,
  ready: false,
  failed: false
};

function ensureAudioGraph() {
  if (audioGraph.ready || audioGraph.failed) return;
  var AC = window.AudioContext || window.webkitAudioContext;
  if (!AC) {
    audioGraph.failed = true;
    return;
  }
  try {
    var ctx = new AC();
    var source = ctx.createMediaElementSource(els.player);

    var filters = EQ_FREQS.map(function (freq) {
      var f = ctx.createBiquadFilter();
      f.type = freq <= 200 ? 'lowshelf' : (freq >= 8000 ? 'highshelf' : 'peaking');
      f.frequency.value = freq;
      f.Q.value = 1.1;
      f.gain.value = 0;
      return f;
    });

    var analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.78;
    analyser.__data = new Uint8Array(analyser.frequencyBinCount);
    if (typeof Uint8Array.from === 'function') {
      analyser.__data = new Uint8Array(analyser.frequencyBinCount);
    }

    var master = ctx.createGain();
    master.gain.value = Math.max(0, Math.min(1, parseFloat(els.player.volume) || 0.8));

    // Цепочка: source -> f1..f10 -> analyser -> master -> destination
    // Мастер-гейн нужен, потому что громкость <audio> на WebAudio-пути
    // в Chrome не влияет на звук, идущий через граф.
    var node = source;
    filters.forEach(function (f) {
      node.connect(f);
      node = f;
    });
    node.connect(analyser);
    analyser.connect(master);
    master.connect(ctx.destination);

    audioGraph.ctx = ctx;
    audioGraph.filters = filters;
    audioGraph.analyser = analyser;
    audioGraph.master = master;
    audioGraph.ready = true;

    applyEqGains();
    if (ctx.state === 'suspended') ctx.resume().catch(function () {});
  } catch (e) {
    // Например, граф уже создан на этом элементе — оставляем прямой звук.
    audioGraph.failed = true;
    audioGraph.ready = false;
  }
}

function applyEqGains() {
  if (!audioGraph.ready) return;
  var gains = state.eqOn ? state.eqGains : EQ_FREQS.map(function () { return 0; });
  audioGraph.filters.forEach(function (f, i) {
    var target = gains[i] || 0;
    try {
      f.gain.setTargetAtTime(target, audioGraph.ctx.currentTime, 0.03);
    } catch (e) {
      f.gain.value = target;
    }
  });
}

/* ============================ Эквалайзер UI ============================ */

function loadEqState() {
  try {
    var raw = localStorage.getItem(EQ_STORE_KEY);
    if (!raw) return;
    var obj = JSON.parse(raw);
    if (obj && Array.isArray(obj.gains) && obj.gains.length === EQ_FREQS.length) {
      state.eqGains = obj.gains.map(function (v) {
        v = Number(v);
        if (isNaN(v)) return 0;
        return Math.max(-12, Math.min(12, v));
      });
    }
    if (obj && typeof obj.preset === 'string') state.eqPreset = obj.preset;
    if (obj && typeof obj.on === 'boolean') state.eqOn = obj.on;
  } catch (e) { /* noop */ }
}

function saveEqState() {
  try {
    localStorage.setItem(EQ_STORE_KEY, JSON.stringify({
      gains: state.eqGains,
      preset: state.eqPreset,
      on: state.eqOn
    }));
  } catch (e) { /* noop */ }
}

function renderEqPresets() {
  els.eqPresets.innerHTML = '';
  var defs = [
    ['flat', 'Ровно'],
    ['bass', 'Бас'],
    ['rock', 'Рок'],
    ['pop', 'Поп'],
    ['jazz', 'Джаз'],
    ['vocal', 'Голос'],
    ['club', 'Клуб'],
    ['soft', 'Мягко']
  ];
  defs.forEach(function (def) {
    var id = def[0];
    var label = def[1];
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'eq-preset-btn' + (state.eqPreset === id ? ' is-active' : '');
    btn.textContent = label;
    btn.addEventListener('click', function () {
      state.eqPreset = id;
      state.eqGains = EQ_PRESETS[id].slice();
      state.eqOn = true;
      syncEqUi();
      applyEqGains();
      saveEqState();
    });
    els.eqPresets.appendChild(btn);
  });
}

function renderEqSliders() {
  els.eqSliders.innerHTML = '';
  EQ_FREQS.forEach(function (freq, i) {
    var band = document.createElement('div');
    band.className = 'eq-band';
    band.innerHTML =
      '<div class="eq-val">0</div>' +
      '<input type="range" min="-12" max="12" step="1" value="0" aria-label="Полоса ' + EQ_FREQ_LABELS[i] + '">' +
      '<div class="eq-freq">' + EQ_FREQ_LABELS[i] + '</div>';

    var slider = band.querySelector('input');
    var valEl = band.querySelector('.eq-val');
    slider.dataset.index = i;
    slider.addEventListener('input', function () {
      var v = parseInt(slider.value, 10) || 0;
      state.eqGains[i] = v;
      state.eqPreset = 'custom';
      state.eqOn = true;
      valEl.textContent = (v > 0 ? '+' : '') + v;
      syncEqPresetButtons();
      applyEqGains();
      saveEqState();
    });

    els.eqSliders.appendChild(band);
  });
}

function syncEqUi() {
  syncEqPresetButtons();
  Array.prototype.forEach.call(els.eqSliders.querySelectorAll('.eq-band'), function (band, i) {
    var slider = band.querySelector('input');
    var valEl = band.querySelector('.eq-val');
    var v = state.eqGains[i] || 0;
    slider.value = v;
    valEl.textContent = (v > 0 ? '+' : '') + v;
  });
  els.eqPanel.classList.toggle('hidden', !state.eqOn);
  els.eqToggle.classList.toggle('is-active', state.eqOn);
}

function syncEqPresetButtons() {
  Array.prototype.forEach.call(els.eqPresets.children, function (b, idx) {
    var ids = ['flat', 'bass', 'rock', 'pop', 'jazz', 'vocal', 'club', 'soft'];
    b.classList.toggle('is-active', state.eqPreset === ids[idx]);
  });
}

/* ============================ История ============================ */

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

var lastHistoryKey = '';

function renderHistory() {
  // Дедуп истории по id+status, чтобы поллинг не перерисовывал зря.
  var key = state.history.map(function (t) { return t.id + ':' + (t.status || ''); }).join(',');
  if (key === lastHistoryKey) {
    // Но закладки могли поменяться — их применим лёгкой синхронизацией ниже.
    syncHistoryBookmarks();
    return;
  }
  lastHistoryKey = key;

  els.historyList.innerHTML = '';
  els.historyEmpty.classList.toggle('hidden', state.history.length > 0);

  state.history.forEach(function (t) {
    var row = document.createElement('div');
    row.className = 'history-row';
    row.dataset.trackId = String(t.id);

    var nowId = state.nowPlaying ? String(state.nowPlaying.id) : null;
    var isNow = state.replaying
      ? (state.replayTrack && String(state.replayTrack.id) === String(t.id))
      : (nowId === String(t.id));
    var isQueued = !isNow && (
      (t.status === 'ready' || t.status === 'queued') ||
      state.ready.some(function (r) { return String(r.id) === String(t.id); })
    );

    var statusHtml = isNow
      ? '<span class="st-now">сейчас</span>'
      : (isQueued ? '<span class="st-queued">в очереди</span>' : '');

    var sub = [fmtClock(t.created_at), langLabel(t.lang), t.duration_sec ? fmtTime(t.duration_sec) : '']
      .filter(Boolean)
      .join(' · ');

    row.innerHTML =
      '<div class="history-thumb" style="background:' + coverGradient(String(t.id) + (t.title || '')) + '">' +
        '<span>' + escapeHtml(genreIcon(t.genre_id)) + '</span>' +
      '</div>' +
      '<div class="history-texts">' +
        '<div class="history-title">' + escapeHtml(t.title || 'Без названия') + statusHtml + '</div>' +
        '<div class="history-sub">' + escapeHtml(sub || (t.genre_label || '')) + '</div>' +
      '</div>' +
      '<button type="button" class="bookmark-btn" aria-label="Сохранить в избранное">🔖</button>';

    row.addEventListener('click', function () {
      startReplay(t);
    });

    var bm = row.querySelector('.bookmark-btn');
    bm.classList.toggle('is-fav', isFav(t));
    bm.addEventListener('click', function (ev) {
      ev.stopPropagation();
      toggleFavorite(t);
      bm.classList.toggle('is-fav', isFav(t));
    });

    els.historyList.appendChild(row);
  });
}

function syncHistoryBookmarks() {
  Array.prototype.forEach.call(els.historyList.children, function (row) {
    var id = row.dataset.trackId;
    var bm = row.querySelector('.bookmark-btn');
    if (bm) bm.classList.toggle('is-fav', !!state.favorites[id]);
  });
}

function toggleFavorite(track) {
  if (!track || track.id == null) return;
  if (state.favorites[track.id]) {
    delete state.favorites[track.id];
  } else {
    state.favorites[track.id] = {
      title: track.title || '',
      genre_id: track.genre_id || null,
      at: new Date().toISOString()
    };
  }
  saveFavorites();
  emitFavorites();
  syncHistoryBookmarks();
}

/* ============================ Среда: кнопки ============================ */

els.playBtn.addEventListener('click', function () {
  ensureAudioGraph();
  if (audioGraph.ctx && audioGraph.ctx.state === 'suspended') {
    audioGraph.ctx.resume().catch(function () {});
  }

  if (!els.player.paused && !els.player.ended) {
    els.player.pause();
    pausedByUser = true;
    state.playIntent = false;
    setPlayIconFromAudio();
    return;
  }

  pausedByUser = false;
  state.playIntent = true;

  var t = state.replaying ? state.replayTrack : state.nowPlaying;
  if (t && t.audio_url) {
    if (els.player.dataset.trackId !== String(t.id) && !(state.replaying)) {
      loadTrackIntoPlayer(t, true);
    } else if (els.player.getAttribute('src')) {
      safePlay();
    } else {
      loadTrackIntoPlayer(t, true);
    }
  } else if (state.ready.length && state.ready[0].audio_url) {
    lastShownTrackId = null;
    loadTrackIntoPlayer(state.ready[0], true);
  } else {
    // Трек ещё генерируется — поллинг подхватит и запустит.
    pollState();
  }
  setPlayIconFromAudio();
});

els.skipBtn.addEventListener('click', function () {
  skipCurrent();
});

els.saveBtn.addEventListener('click', function () {
  var t = activeTrackForDisplay();
  if (t) toggleFavorite(t);
});

els.lyricsBtn.addEventListener('click', function () {
  var open = els.lyricsPanel.classList.toggle('hidden') === false;
  els.lyricsBtn.classList.toggle('is-active', open);
});

els.eqToggle.addEventListener('click', function () {
  state.eqOn = !state.eqOn;
  syncEqUi();
  applyEqGains();
  saveEqState();
});

function applyVolume() {
  var v = parseFloat(els.vol.value);
  if (isNaN(v)) v = 0.8;
  v = Math.max(0, Math.min(1, v));
  els.player.volume = v;
  if (audioGraph.master && audioGraph.ctx) {
    try {
      audioGraph.master.gain.setTargetAtTime(v, audioGraph.ctx.currentTime, 0.02);
    } catch (e) {
      audioGraph.master.gain.value = v;
    }
  }
}

els.vol.addEventListener('input', applyVolume);

[els.setSeed, els.setSampler, els.setSteps, els.setRedo, els.setScoreBatch, els.setDuration]
  .forEach(function (el) {
    el.addEventListener('input', function () { state.settingsDirty = true; });
    el.addEventListener('change', function () {
      state.settingsDirty = false;
      postMode(null);
    });
  });

els.setBuffer.addEventListener('input', function () {
  state.settingsDirty = true;
});

els.setBuffer.addEventListener('change', function () {
  var v = parseInt(els.setBuffer.value, 10);
  if (isNaN(v)) v = 2;
  v = Math.max(1, Math.min(5, v));
  els.setBuffer.value = v;
  state.settingsDirty = false;
  postMode({ buffer: v });
});

els.bufMinus.addEventListener('click', function () {
  var v = parseInt(els.setBuffer.value, 10) || 1;
  v = Math.max(1, v - 1);
  els.setBuffer.value = v;
  postMode({ buffer: v });
});

els.bufPlus.addEventListener('click', function () {
  var v = parseInt(els.setBuffer.value, 10) || 1;
  v = Math.min(5, v + 1);
  els.setBuffer.value = v;
  postMode({ buffer: v });
});

els.generateBtn.addEventListener('click', function () {
  els.generateBtn.disabled = true;
  els.generateBtn.textContent = 'Отправлено на сервер…';
  postMode(null).then(function () {
    els.generateBtn.disabled = false;
    els.generateBtn.textContent = 'Сгенерировать';
    pollState();
  });
});

if (els.setTurbo) {
  els.setTurbo.addEventListener('change', function () {
    state.turboDirty = true;
    updateTurboBadge();
    postMode({ turbo: !!els.setTurbo.checked }).then(function () {
      state.turboDirty = false;
    });
  });
}

function onDiversityChange() {
  state.diversityDirty = true;
  updateDiversityUiState();
  postMode(null).then(function () {
    state.diversityDirty = false;
  });
}

if (els.setTracksDrive) {
  els.setTracksDrive.addEventListener('change', function () { onStorageUiChange(); });
}
if (els.setTracksFolder) {
  els.setTracksFolder.addEventListener('input', function () {
    state.storageDirty = true;
    updateStoragePreview();
    scheduleStoragePost();
  });
  els.setTracksFolder.addEventListener('change', function () {
    els.setTracksFolder.value = sanitizeTracksFolder(els.setTracksFolder.value);
    onStorageUiChange();
  });
  els.setTracksFolder.addEventListener('blur', function () {
    els.setTracksFolder.value = sanitizeTracksFolder(els.setTracksFolder.value);
    updateStoragePreview();
  });
}

if (els.setDivEnabled) els.setDivEnabled.addEventListener('change', onDiversityChange);
if (els.setDivStrict) els.setDivStrict.addEventListener('change', onDiversityChange);
if (els.setDivCooldown) {
  els.setDivCooldown.addEventListener('input', function () {
    state.diversityDirty = true;
    updateDiversityUiState();
  });
  els.setDivCooldown.addEventListener('change', onDiversityChange);
}

if (els.genreSearch) {
  els.genreSearch.addEventListener('input', function () {
    state.genreFilter = els.genreSearch.value;
    applyGenreFilter();
  });
}

/* ============================ События аудио ============================ */

els.player.addEventListener('play', function () {
  setPlayIconFromAudio();
  if (audioGraph.ctx && audioGraph.ctx.state === 'suspended') {
    audioGraph.ctx.resume().catch(function () {});
  }
});
els.player.addEventListener('pause', setPlayIconFromAudio);
els.player.addEventListener('ended', function () {
  setPlayIconFromAudio();
  var t = state.replaying ? state.replayTrack : state.nowPlaying;
  // Если ended прилетел от старой загрузки, trackId уже другой — игнор.
  markPlayedAndAdvance(t);
});
els.player.addEventListener('loadedmetadata', function () {
  updateTimes();
  setPlayIconFromAudio();
});
els.player.addEventListener('timeupdate', updateTimes);
els.player.addEventListener('error', function () {
  // Файл мог уже исчезнуть с сервера — просто ждём следующий поллинг.
  setPlayIconFromAudio();
});

/* ============================ Инициализация ============================ */

function init() {
  loadEqState();
  renderGoalPills();
  renderLangPills();
  renderGenreCards();
  renderEqPresets();
  renderEqSliders();
  syncEqUi();
  applyStorageToUi();

  els.player.volume = parseFloat(els.vol.value) || 0.8;
  els.coverArt.style.background = coverGradient('ace-radio-empty');
  els.coverIcon.textContent = '📡';

  sizeCanvas();
  window.addEventListener('resize', function () {
    sizeCanvas();
    drawFakeWave(activeTrackForDisplay());
  });

  drawFakeWave(null);
  requestAnimationFrame(waveLoop);

  refreshPresetsFromServer();
  startPolling();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
