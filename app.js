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
var PLAYBACK_POS_KEY = 'neuroRadio.playbackPos.v1';
var RESUME_MAX_AGE_MS = 60 * 60 * 1000;   // чекпоинт старше 1 ч не восстанавливаем
var RESUME_MIN_TAIL_SEC = 30;   // чекпоинт ближе 30 с к концу трека считаем недействительным
var RESUME_SETTING_KEY = 'neuroRadio.resumePlayback.v1';
var pendingResume = null;   // {id, time} — позиция для восстановления после reload
var pendingAutoplay = false;
var lastPosSaveAt = 0;
var restoreChecked = false;
var serverWasDown = false;
var wantResumeAfterReconnect = null;
var autoplayUnlockArmed = false;
var pendingUnlockHandlers = null;
var MANUAL_SKIP_FADE_SEC = 3;   // ручной «Следующий»: новый трек входит тише 3 с
var manualSkipFadePending = false;
var manualSkipFadeDeadline = 0;
var manualFadeElemTimer = null;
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
  instrumentsBlock: $('instrumentsBlock'),
  instrumentsPanel: $('instrumentsPanel'),
  instrumentsCount: $('instrumentsCount'),
  instrumentsLimitLabel: $('instrumentsLimitLabel'),
  instrumentsClear: $('instrumentsClear'),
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
  resetAudioBtn: $('resetAudioBtn'),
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
  setCrossfade: $('setCrossfade'),
  crossfadeVal: $('crossfadeVal'),
  setResumePlayback: $('setResumePlayback'),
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
  genPauseBtn: $('genPauseBtn'),
  genStopBtn: $('genStopBtn'),
  genStateBadge: $('genStateBadge'),
  cacheReady: $('cacheReady'),
  cacheReadyEmpty: $('cacheReadyEmpty'),
  cacheGenerating: $('cacheGenerating'),
  pinnedGenreNote: $('pinnedGenreNote'),
  cachePlanned: $('cachePlanned'),
  cachePlannedTitle: $('cachePlannedTitle'),
  cachePlannedNote: $('cachePlannedNote'),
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
  // Акценты инструментов: выбор живёт в state.instrumentsSel (TRUE для UI),
  // сервер — источник истины (синхронизация в syncInstrumentsFromServer).
  instrumentsSel: [],
  instrumentsDirty: false,
  instrumentsSynced: false,   // сервер уже присылал mode.settings.instruments
  genStopping: false,         // идёт запрос «Остановить генерацию»
  lastServerInstrumentsKey: undefined,
  mode: null,              // {goal, lang, genre_id, buffer, settings}
  nowPlaying: null,        // track | null (с сервера)
  ready: [],
  generating: null,
  generatingTracks: [],    // все активные генерации (TURBO: по одной на пул)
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
  crossfadeDirty: false,     // пользователь крутит слайдер склейки, ждём подтверждения сервера
  crossfadeUserSet: false,   // пользователь хоть раз тронул слайдер (для старого сервера без поля)
  lastServerCrossfade: undefined,
  favorites: loadFavorites(),
  serverOk: true,
  pollTimer: null,
  preloadedId: null,       // что уже лежит в preload-аудио
  playIntent: false,       // пользователь нажал play и ждёт трек
  replayTrack: null,       // повторный проигрыватель истории (не эфирный трек)
  replaying: false,
  playedSent: {},          // защита от дублей POST /played по одному id
  advancing: false,        // guard от двойного skip/advance
  reqSeq: 0,               // счётчик запросов состояния (защита от гонки ответов)
  lastAppliedSeq: 0,       // seq последнего применённого состояния
  eqOn: true,
  eqPreset: 'flat',
  eqGains: EQ_PRESETS.flat.slice(),
  resumePlayback: true,    // запоминать позицию и продолжать игру после перезагрузки
  settingsDirty: false
};

// Кроссфейд: объект существует до любых обращений в
// loadTrackIntoPlayer/skip/seek (иначе ReferenceError валит poll).
// Движок (maybeStartCrossfade/finishCrossfade/freeze/resume) — в секции плеера.
var crossfade = {
  active: false, paused: false,
  fromTrack: null, toTrack: null,
  durSec: 0, progress: 0, startCtx: 0, startedAt: 0, token: 0, timer: null,
  doneFromId: null, useGraph: false,
  lastSwapId: null, lastSwapFromId: null
};
var suppressPauseUntil = 0;
function suppressPauseBriefly() { suppressPauseUntil = Date.now() + 700; }

function volFromSlider() {
  // 0 — валидное значение: только NaN откатываем к 0.8.
  var v = parseFloat(els.vol ? els.vol.value : '');
  if (isNaN(v)) v = 0.8;
  return Math.max(0, Math.min(1, v));
}

function resetDeckGains() {
  if (!audioGraph.ready || !audioGraph.ctx) return;
  var now = audioGraph.ctx.currentTime;
  try {
    if (audioGraph.curGain) {
      // cancelScheduledValues(0) снимает и уже запланированные будущие
      // setValueAtTime кроссфейда: иначе в Firefox после swap curGain
      // оставался ~0.08, nextGain ~0.997 и новый основной трек звучал тихо.
      try { audioGraph.curGain.gain.cancelScheduledValues(0); } catch (e) { /* noop */ }
      try { audioGraph.curGain.gain.setValueAtTime(1, now); } catch (e) { /* noop */ }
      audioGraph.curGain.gain.value = 1;
    }
    if (audioGraph.nextGain) {
      try { audioGraph.nextGain.gain.cancelScheduledValues(0); } catch (e) { /* noop */ }
      try { audioGraph.nextGain.gain.setValueAtTime(0, now); } catch (e) { /* noop */ }
      // Принудительно: next-дека вне кроссфейда обязана быть беззвучной,
      // иначе её хвост слышен поверх следующего трека (эхо/гребёнка).
      audioGraph.nextGain.gain.value = 0;
    }
  } catch (e) { /* noop */ }
}

function pauseNextPlayer() {
  try { els.nextPlayer.pause(); } catch (e) { /* noop */ }
  // Инвариант проверяем по фактическому состоянию элемента: pause() мог
  // не сработать (или дека успела стартовать снова) — глушим до конца.
  if (els.nextPlayer && !els.nextPlayer.paused) {
    try { els.nextPlayer.pause(); } catch (e) { /* noop */ }
  }
}

function cancelCrossfade(resetNext) {
  var had = crossfade.active || crossfade.paused;
  crossfade.token++;
  if (crossfade.timer) { clearTimeout(crossfade.timer); crossfade.timer = null; }
  crossfade.active = false;
  crossfade.paused = false;
  crossfade.fromTrack = null;
  crossfade.toTrack = null;
  crossfade.durSec = 0;
  crossfade.progress = 0;
  crossfade.startedAt = 0;
  crossfade.useGraph = false;
  crossfade.doneFromId = null;
  crossfade.lastSwapId = null;
  crossfade.lastSwapFromId = null;
  resetDeckGains();
  // next-дека не должна продолжать играть после отмены склейки —
  // даже если граф WebAudio не поднялся (fallback) и had уже сброшен.
  if (had) suppressPauseBriefly();
  pauseNextPlayer();
  if (resetNext !== false) {
    try { els.nextPlayer.currentTime = 0; } catch (e) { /* noop */ }
  }
}

/* ============================ Утилиты ============================ */

function pad2(n) { return (n < 10 ? '0' : '') + n; }

function trackStartIso(t) {
  if (!t) return null;
  return t.played_at || t.started_at || t.created_at || null;
}

function trackStartTime(t) {
  var iso = trackStartIso(t);
  if (!iso) return null;
  var d = new Date(iso);
  return isNaN(d.getTime()) ? null : d;
}

function trackStartKey(t, idx) {
  var d = trackStartTime(t);
  return d ? d.getTime() * 1000000 - (idx || 0) : -(idx || 0);
}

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

// Названия акцентов инструментов трека (id палитры -> русские подписи).
// Сервер кладёт их в generation.idea.instruments (и у готовых, и у генерирующихся);
// t.idea оставлен как старый/альтернативный путь.
function trackInstrumentNames(t) {
  var names = [];
  if (!t) return names;
  var ids = null;
  if (t.idea && Array.isArray(t.idea.instruments)) ids = t.idea.instruments;
  else if (t.generation && t.generation.idea && Array.isArray(t.generation.idea.instruments)) {
    ids = t.generation.idea.instruments;
  }
  if (!ids) return names;
  ids.forEach(function (id) {
    var key = String(id == null ? '' : id);
    if (!key) return;
    var label = instrumentLabelById(key) || key;
    if (names.indexOf(label) < 0) names.push(label);
  });
  return names;
}

function trackLine(t) {
  // «песня · по-английски · 174 BPM · 2:58»
  var parts = [];
  parts.push(t.lang === 'instrumental' ? 'инструментал' : 'песня');
  if (t.lang) parts.push(langLabel(t.lang));
  if (t.bpm) parts.push(t.bpm + ' BPM');
  var dur = t.duration_sec || 0;
  if (dur) parts.push(fmtTime(dur));
  // Сохранённые акценты инструментов трека (id из палитры), если сервер их прислал.
  var instrNames = trackInstrumentNames(t);
  if (instrNames.length) parts.push('инструменты: ' + instrNames.join(', '));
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
  if (!els.saveBtn) return;
  // Берём именно активный трек: при повторе из истории это replayTrack,
  // а не live-трек state.nowPlaying.
  var t = activeTrackForDisplay();
  var saved = isFav(t);
  els.saveBtn.classList.toggle('is-saved', saved);
  els.saveBtn.setAttribute('aria-pressed', saved ? 'true' : 'false');
  els.saveBtn.textContent = saved ? '✓ Сохранено' : '🔖 Сохранить';
  els.saveBtn.title = saved ? 'Убрать трек из избранного' : 'Сохранить трек в избранное';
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
  if (!ok) markServerDown();
  if (ok === state.serverOk) return;
  state.serverOk = ok;
  els.banner.classList.toggle('hidden', ok);
  if (!ok) {
    els.trackTitle.textContent = 'Сервер радио не отвечает';
    els.trackSub.textContent = 'пытаемся переподключиться…';
  }
}

function markServerDown() {
  serverWasDown = true;
  if (!resumePlaybackEnabled()) { wantResumeAfterReconnect = null; return; }
  var id = els.player.dataset.trackId;
  if (state.playIntent && !pausedByUser && id && els.player.getAttribute('src') &&
      !els.player.ended) {
    wantResumeAfterReconnect = {
      id: String(id),
      time: Number(els.player.currentTime) || 0,
      playing: true,
      replaying: !!(state.replaying && state.replayTrack &&
        String(state.replayTrack.id) === String(id)),
      at: Date.now()
    };
  }
}

function afterStateApplied(wasDown) {
  if (!restoreChecked) {
    restoreChecked = true;
    serverWasDown = false;
    wantResumeAfterReconnect = null;
    restorePlaybackAfterLoad();
    return;
  }
  if (wasDown && wantResumeAfterReconnect) {
    var cp = wantResumeAfterReconnect;
    wantResumeAfterReconnect = null;
    recoverAfterReconnect(cp);
  }
}

function restorePlaybackAfterLoad() {
  if (!resumePlaybackEnabled()) return false;
  var cp = readPlaybackCheckpoint();
  if (!cp || !cp.playing) return false;
  if (!checkpointIsFresh(cp)) return false;
  if (cp.replaying) {
    var tr = findTrackById(cp.id);
    if (!tr || !tr.audio_url) return false;
    state.playIntent = true;
    pausedByUser = false;
    startReplay(tr, cp.time);
    return true;
  }
  if (state.nowPlaying && String(state.nowPlaying.id) === cp.id && state.nowPlaying.audio_url) {
    state.playIntent = true;
    pausedByUser = false;
    // ensurePlaybackTrack загрузит трек с autoplay=true и применит pendingResume.
    return true;
  }
  return false;
}

function recoverAfterReconnect(cp) {
  if (!resumePlaybackEnabled() || !cp || !cp.playing) return;
  if (!checkpointIsFresh(cp)) return;
  var src = els.player.getAttribute('src');
  if (cp.replaying) {
    var replayStillOk = state.replaying && state.replayTrack &&
      String(state.replayTrack.id) === String(cp.id) && src &&
      !els.player.error && !els.player.paused && !els.player.ended;
    if (replayStillOk) return;
    var tr = findTrackById(cp.id);
    if (tr && tr.audio_url) {
      state.playIntent = true;
      pausedByUser = false;
      startReplay(tr, cp.time);
    }
    return;
  }
  if (!(state.nowPlaying && String(state.nowPlaying.id) === String(cp.id) &&
      state.nowPlaying.audio_url)) return;
  var liveStillOk = !state.replaying && src &&
    String(els.player.dataset.trackId) === String(cp.id) &&
    !els.player.error && !els.player.paused && !els.player.ended;
  if (liveStillOk) return;
  state.playIntent = true;
  pausedByUser = false;
  writePlaybackCheckpoint(cp);
  els.player.dataset.trackId = '';
  loadTrackIntoPlayer(state.nowPlaying, true);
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
      if (data && (Array.isArray(data.instruments) || Array.isArray(data.instrument_groups) ||
          typeof data.instrument_limit === 'number')) {
        state.presets.instruments = (Array.isArray(data.instruments) && data.instruments.length)
          ? data.instruments : (state.presets.instruments || []);
        state.presets.instrument_groups = (Array.isArray(data.instrument_groups) && data.instrument_groups.length)
          ? data.instrument_groups : (state.presets.instrument_groups || []);
        state.presets.instrument_limit = (typeof data.instrument_limit === 'number' && data.instrument_limit > 0)
          ? data.instrument_limit : (state.presets.instrument_limit || 4);
        // Пресеты могли прийти позже state — приводим локальный выбор к известным id.
        if (!state.instrumentsDirty) {
          state.instrumentsSel = normalizeInstrumentIds(state.instrumentsSel);
        }
      }
      renderInstruments();
    })
    .catch(function () { /* фолбэк из presets.js уже на месте */ });
}

function applyServerState(s) {
  if (!s || typeof s !== 'object') return;
  state.mode = s.mode || state.mode;
  state.nowPlaying = s.now_playing || null;
  state.ready = Array.isArray(s.ready) ? s.ready : [];
  state.generatingTracks = Array.isArray(s.generating_tracks) ? s.generating_tracks
    : (s.generating ? [s.generating] : []);
  state.generating = s.generating || state.generatingTracks[0] || null;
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
  syncInstrumentsFromServer();
  renderInstruments();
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
  var seq = ++state.reqSeq;
  return apiGet('/api/radio/state')
    .then(function (s) {
      // Устаревший ответ поллинга не должен перетирать более свежее состояние.
      if (seq < state.lastAppliedSeq) return;
      state.lastAppliedSeq = seq;
      var wasDown = serverWasDown;
      serverWasDown = false;
      // Сервер ответил — локальные ошибки рендера/плеера не должны рисовать баннер «не отвечает».
      setServerOk(true);
      try {
        applyServerState(s);
        afterStateApplied(wasDown);
        // Игрок: если эфир сменил трек, а пользователь просил играть — запускаем.
        // ensurePlaybackTrack сам уважает replay (state.replaying -> return).
        ensurePlaybackTrack();
      } catch (e) {
        if (window.console && console.error) console.error('applyServerState/ensurePlaybackTrack', e);
      }
    })
    .catch(function () {
      if (seq < state.lastAppliedSeq) return;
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
  var s = String(v || '').trim().toLowerCase();
  // Синхронизировано с allowlist сервера: ab3 / midpoint / euler16 / euler / euler50.
  if (s === 'midpoint' || s === 'euler16' || s === 'euler' || s === 'euler50') return s;
  return 'ab3';
}

function clampCrossfade(value) {
  var n = parseInt(value, 10);
  if (isNaN(n)) n = 3;
  return Math.max(0, Math.min(12, n));
}

var DURATION_MIN_OPTIONS = [180, 240, 300];

function normalizeDuration(value) {
  // Минимум 180 сек (3 мин); junk/пусто/<180 -> 180; >300 -> 300.
  // Нестандартное значение округляем вверх до ближайшей опции, чтобы не понизить
  // серверный минимум молча (например 251 -> 300).
  var n = parseInt(value, 10);
  if (isNaN(n) || n < 180) return 180;
  if (n > 300) return 300;
  for (var i = 0; i < DURATION_MIN_OPTIONS.length; i++) {
    if (DURATION_MIN_OPTIONS[i] >= n) return DURATION_MIN_OPTIONS[i];
  }
  return 300;
}

function readDurationFromUi() {
  return els.setDuration ? normalizeDuration(els.setDuration.value) : 180;
}

function defaultCrossfadeForTrack(t) {
  var lang = t && t.lang ? t.lang : (state.mode ? state.mode.lang : null);
  return lang === 'instrumental' ? 6 : 3;
}

function readCrossfadeFromUi() {
  return els.setCrossfade ? clampCrossfade(els.setCrossfade.value) : 3;
}

function syncCrossfadeLabel() {
  if (els.crossfadeVal) els.crossfadeVal.textContent = String(readCrossfadeFromUi());
}

function getCrossfadeSec() {
  if (state.crossfadeDirty || state.crossfadeUserSet) return readCrossfadeFromUi();
  var s = state.mode && state.mode.settings;
  if (s && typeof s.crossfade_sec === 'number') return clampCrossfade(s.crossfade_sec);
  if (s && typeof s.crossfade === 'number') return clampCrossfade(s.crossfade);
  return defaultCrossfadeForTrack(state.nowPlaying);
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

  // Акценты инструментов: id из палитры (до instrument_limit), сервер — источник истины.
  // Пока сервер ни разу не присылал settings.instruments, а пользователь сам ничего
  // не выбирал (свежая вкладка до первого state), ключ НЕ отправляем — иначе первое
  // же обновление режима до загрузки состояния сотрёт выбор, сделанный раньше.
  var settingsOut = {
    seed: seed,
    sampler: normalizeSamplerValue(els.setSampler.value),
    steps: steps,
    redo: parseInt(els.setRedo.value, 10) || 16,
    score_batch: parseInt(els.setScoreBatch.value, 10) || 4,
    duration: readDurationFromUi(),
    crossfade_sec: readCrossfadeFromUi(),
    diversity: readDiversityFromUi(),
    tracks_drive: storageUi.drive,
    tracks_dir: storageUi.tracks_dir
  };
  if (state.instrumentsSynced || state.instrumentsDirty) {
    settingsOut.instruments = state.instrumentsSel.slice();
  }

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
    settings: settingsOut
  };
}

function postMode(partial) {
  var mode = currentModeFromUi();
  if (partial) {
    Object.keys(partial).forEach(function (k) { mode[k] = partial[k]; });
  }
  // dirty НЕ снимаем здесь: снимает только syncModeUi, когда сервер подтвердил значения.
  // seq берём в момент запроса: из двух перекрывающихся POST ответ более старого
  // не должен перетереть более свежий снимок.
  var modeSeq = ++state.reqSeq;
  return apiPost('/api/radio/mode', mode)
    .then(function (s) {
      try {
        if (s) {
          var wasDown = serverWasDown;
          serverWasDown = false;
          setServerOk(true);
          if (modeSeq >= state.lastAppliedSeq) {
            state.lastAppliedSeq = modeSeq;
            applyServerState(s);
            afterStateApplied(wasDown);
            ensurePlaybackTrack();
          }
        } else {
          setServerOk(true);
          pollState();
        }
      } catch (e) {
        if (window.console && console.error) console.error('postMode applyServerState', e);
      }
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
  // dirty снимаем только здесь: серверные значения совпали с UI.
  if (state.settingsDirty && state.mode.settings) {
    var sc0 = state.mode.settings;
    var ok0 = true;
    if (typeof sc0.seed === 'number' && Number(sc0.seed) !== Number(els.setSeed.value)) ok0 = false;
    if (sc0.sampler && normalizeSamplerValue(sc0.sampler) !== normalizeSamplerValue(els.setSampler.value)) ok0 = false;
    if (typeof sc0.steps === 'number' && Number(sc0.steps) !== Number(els.setSteps.value)) ok0 = false;
    if (typeof sc0.redo === 'number' && Number(sc0.redo) !== Number(els.setRedo.value)) ok0 = false;
    if (typeof sc0.score_batch === 'number' && Number(sc0.score_batch) !== Number(els.setScoreBatch.value)) ok0 = false;
    if (sc0.duration !== undefined && sc0.duration !== null && sc0.duration !== '' && normalizeDuration(sc0.duration) !== readDurationFromUi()) ok0 = false;
    if (typeof state.mode.buffer === 'number' && Number(state.mode.buffer) !== Number(els.setBuffer.value)) ok0 = false;
    if (ok0) state.settingsDirty = false;
  }
  if (!state.settingsDirty && state.mode.settings) {
    var s = state.mode.settings;
    if (typeof s.seed === 'number') els.setSeed.value = s.seed;
    if (s.sampler) els.setSampler.value = normalizeSamplerValue(s.sampler);
    if (typeof s.steps === 'number') els.setSteps.value = s.steps;
    if (typeof s.redo === 'number') els.setRedo.value = s.redo;
    if (typeof s.score_batch === 'number') els.setScoreBatch.value = s.score_batch;
    if (s.duration !== undefined && s.duration !== null && s.duration !== '') els.setDuration.value = normalizeDuration(s.duration);
    if (els.setCrossfade && s.crossfade_sec !== undefined && s.crossfade_sec !== null && s.crossfade_sec !== '') {
      var serverCf = clampCrossfade(s.crossfade_sec);
      state.lastServerCrossfade = serverCf;
      if (!state.crossfadeDirty) els.setCrossfade.value = serverCf;
      if (serverCf === readCrossfadeFromUi()) state.crossfadeDirty = false;
      syncCrossfadeLabel();
    }
  }
  // Старый сервер без crossfade_sec: локальный default по языку текущего трека.
  if (els.setCrossfade && !state.crossfadeDirty && !state.crossfadeUserSet) {
    var serverSettingsCf = state.mode.settings || {};
    if (serverSettingsCf.crossfade_sec === undefined || serverSettingsCf.crossfade_sec === null || serverSettingsCf.crossfade_sec === '') {
      els.setCrossfade.value = defaultCrossfadeForTrack(state.nowPlaying);
      syncCrossfadeLabel();
    }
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

/* ============================ Акценты инструментов ============================ */

var lastInstrumentsSig = null;
var instrumentsLimitTimer = null;

function instrumentDefs() {
  var p = state.presets || {};
  return Array.isArray(p.instruments) ? p.instruments : [];
}

function instrumentGroups() {
  var p = state.presets || {};
  if (Array.isArray(p.instrument_groups) && p.instrument_groups.length) return p.instrument_groups;
  // Группы не пришли, но инструменты есть — показываем одним списком.
  if (instrumentDefs().length) return [{ id: '__all', label: 'Инструменты' }];
  return [];
}

function instrumentLimit() {
  var n = parseInt(state.presets && state.presets.instrument_limit, 10);
  if (isNaN(n) || n < 1) n = 4;
  return n;
}

function hasInstrumentsData() {
  return instrumentDefs().length > 0;
}

function instrumentLabelById(id) {
  var defs = instrumentDefs();
  for (var i = 0; i < defs.length; i++) {
    if (defs[i] && defs[i].id === id) return defs[i].label || id;
  }
  return null;
}

// Оставляет только известные id (если палитра уже пришла), без дублей и не больше лимита.
function normalizeInstrumentIds(list) {
  var defs = instrumentDefs();
  var limit = instrumentLimit();
  var known = {};
  for (var i = 0; i < defs.length; i++) {
    if (defs[i] && defs[i].id) known[defs[i].id] = true;
  }
  var src = Array.isArray(list) ? list : [];
  var out = [];
  for (var j = 0; j < src.length; j++) {
    var id = String(src[j] == null ? '' : src[j]);
    if (!id) continue;
    if (defs.length && !known[id]) continue;
    if (out.indexOf(id) >= 0) continue;
    if (out.length >= limit) break;
    out.push(id);
  }
  return out;
}

// Сервер — источник истины; локальный выбор (dirty) не затираем до подтверждения.
function syncInstrumentsFromServer() {
  var settings = (state.mode && state.mode.settings) || {};
  var srv = normalizeInstrumentIds(settings.instruments);
  state.instrumentsSynced = true;
  var srvKey = srv.join(',');
  if (state.instrumentsDirty) {
    if (srvKey === state.instrumentsSel.join(',')) {
      state.instrumentsDirty = false;
      state.lastServerInstrumentsKey = srvKey;
    }
    return;
  }
  if (state.lastServerInstrumentsKey !== srvKey) {
    state.lastServerInstrumentsKey = srvKey;
    state.instrumentsSel = srv;
  }
}

function instrumentsSignature() {
  var defs = instrumentDefs();
  var groups = instrumentGroups();
  var parts = [String(instrumentLimit())];
  groups.forEach(function (g) { parts.push('g:' + g.id + ':' + (g.label || '')); });
  defs.forEach(function (d) {
    if (!d || !d.id) return;
    parts.push('i:' + d.id + ':' + (d.label || '') + ':' + (d.group || ''));
  });
  return parts.join('|');
}

function renderInstruments() {
  if (!els.instrumentsBlock || !els.instrumentsPanel) return;
  var limit = instrumentLimit();
  if (els.instrumentsLimitLabel) els.instrumentsLimitLabel.textContent = String(limit);
  if (!hasInstrumentsData()) {
    els.instrumentsBlock.classList.add('hidden');
    if (lastInstrumentsSig !== null) {
      els.instrumentsPanel.innerHTML = '';
      lastInstrumentsSig = null;
    }
    if (els.instrumentsCount) els.instrumentsCount.textContent = 'Выбрано 0 из ' + limit;
    if (els.instrumentsClear) els.instrumentsClear.disabled = true;
    return;
  }
  els.instrumentsBlock.classList.remove('hidden');
  var sig = instrumentsSignature();
  if (sig !== lastInstrumentsSig) {
    lastInstrumentsSig = sig;
    buildInstrumentsPanel();
  }
  paintInstruments();
}

function buildInstrumentsPanel() {
  els.instrumentsPanel.innerHTML = '';
  var defs = instrumentDefs();
  var groups = instrumentGroups();
  var byGroup = {};
  groups.forEach(function (g) { if (g && g.id) byGroup[g.id] = []; });
  var orphan = [];
  defs.forEach(function (d) {
    if (!d || !d.id) return;
    if (d.group && byGroup[d.group]) byGroup[d.group].push(d);
    else orphan.push(d);
  });
  var order = groups.slice();
  if (orphan.length) order.push({ id: '__other', label: 'Другие' });
  order.forEach(function (g) {
    var list = (g.id === '__other') ? orphan : byGroup[g.id];
    if (!list || !list.length) return;
    var groupEl = document.createElement('div');
    groupEl.className = 'instr-group';
    var title = document.createElement('div');
    title.className = 'instr-group-title';
    title.textContent = g.label || g.id;
    groupEl.appendChild(title);
    var row = document.createElement('div');
    row.className = 'instr-chips';
    list.forEach(function (d) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'chip instr-chip';
      btn.setAttribute('data-instr-id', d.id);
      btn.textContent = d.label || d.id;
      if (d.tag) btn.title = d.tag;
      btn.setAttribute('aria-pressed', 'false');
      btn.addEventListener('click', function () { onInstrumentChipClick(d.id); });
      row.appendChild(btn);
    });
    groupEl.appendChild(row);
    els.instrumentsPanel.appendChild(groupEl);
  });
}

function paintInstruments() {
  if (!els.instrumentsPanel) return;
  var sel = state.instrumentsSel || [];
  var limit = instrumentLimit();
  Array.prototype.forEach.call(els.instrumentsPanel.querySelectorAll('.instr-chip'), function (btn) {
    var id = btn.getAttribute('data-instr-id');
    var active = sel.indexOf(id) >= 0;
    btn.classList.toggle('is-active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  if (els.instrumentsCount) {
    els.instrumentsCount.textContent = 'Выбрано ' + sel.length + ' из ' + limit;
    els.instrumentsCount.classList.toggle('is-full', sel.length >= limit);
  }
  if (els.instrumentsClear) els.instrumentsClear.disabled = !sel.length;
}

function flashInstrumentsLimit() {
  if (!els.instrumentsCount) return;
  els.instrumentsCount.classList.add('instr-count--limit');
  if (instrumentsLimitTimer) clearTimeout(instrumentsLimitTimer);
  instrumentsLimitTimer = setTimeout(function () {
    instrumentsLimitTimer = null;
    if (els.instrumentsCount) els.instrumentsCount.classList.remove('instr-count--limit');
  }, 900);
}

function onInstrumentChipClick(id) {
  if (!id) return;
  var sel = (state.instrumentsSel || []).slice();
  var idx = sel.indexOf(id);
  if (idx >= 0) {
    sel.splice(idx, 1);
  } else {
    if (sel.length >= instrumentLimit()) {
      flashInstrumentsLimit();
      return;
    }
    sel.push(id);
  }
  applyInstrumentsSelection(sel);
}

function applyInstrumentsSelection(ids) {
  var next = normalizeInstrumentIds(ids);
  state.instrumentsSel = next;
  state.instrumentsDirty = true;
  if (!state.mode || typeof state.mode !== 'object') state.mode = {};
  if (!state.mode.settings || typeof state.mode.settings !== 'object') state.mode.settings = {};
  state.mode.settings.instruments = next.slice();
  paintInstruments();
  postMode(null);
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
    '<div class="genre-sub">жанр выбирает цель</div>';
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
    var genList = visibleGeneratingTracks();
    var hasPlayed = (state.history || []).some(function (h) { return h && h.status === 'played'; });
    els.trackGenreLine.textContent = '—';
    els.trackTitle.textContent = genList.length
      ? (hasPlayed ? 'Готовим следующий трек…' : 'Готовим первый трек…')
      : 'Загружаем эфир…';
    els.trackSub.textContent = genList.length
      ? 'готового трека впереди нет, идёт генерация'
      : 'подключаемся к серверу радио';
    els.statusChip.classList.add('hidden');
    els.coverArt.style.background = coverGradient('ace-radio-empty');
    els.coverIcon.textContent = '📡';
    els.trackCaption.textContent = '';
    els.trackLyrics.textContent = '';
    lastShownTrackId = null;
    clearIdlePlayerDeck();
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

function canSkipCurrent() {
  if (crossfade.active || crossfade.paused) return true;
  if (state.replaying) return !!(state.nowPlaying && state.nowPlaying.audio_url);
  var next = nextTrack();
  return !!(next && next.audio_url);
}

function renderSkipButton() {
  if (!els.skipBtn) return;
  var can = canSkipCurrent();
  els.skipBtn.disabled = !can;
  els.skipBtn.setAttribute('aria-disabled', can ? 'false' : 'true');
  els.skipBtn.title = can ? 'Перейти к следующему треку' : 'Следующий трек ещё не готов';
}

function nextStartEtaSec() {
  if (state.replaying) return null;
  if (crossfade.active || crossfade.paused) return 0;
  var id = els.player.dataset.trackId;
  if (!id) return null;
  var dur = els.player.duration;
  var cur = els.player.currentTime;
  if (!isFinite(dur) || dur <= 0) {
    var t = findTrackById(id) || state.nowPlaying;
    dur = t && Number(t.duration_sec);
    if (!isFinite(dur) || dur <= 0) return null;
  }
  if (!isFinite(cur) || cur < 0) cur = 0;
  var remaining = Math.max(0, dur - cur);
  // Следующий трек реально вступает в момент старта кроссфейда — за
  // crossfade_sec секунд до конца текущего (при 0 — ровно в конце).
  var cf = getCrossfadeSec() || 0;
  return Math.max(0, remaining - cf);
}

function buildNextLabelText() {
  if (state.replaying) return 'Повтор из истории. Эфир идёт дальше.';
  var next = nextTrack();
  if (next) {
    var txt = 'Дальше: ' + (next.title || 'трек');
    var eta = nextStartEtaSec();
    if (eta !== null) {
      txt += eta <= 0.5 ? ' · сейчас' : ' · через ' + fmtTime(Math.ceil(eta));
    }
    return txt;
  }
  var genNext = visibleGeneratingTracks()[0];
  return genNext
    ? 'Готовится: ' + (genNext.title || 'трек') + '…'
    : 'Дальше: —';
}

function paintNextLabel() {
  if (!els.nextLabel) return;
  var txt = buildNextLabelText();
  if (els.nextLabel.textContent !== txt) els.nextLabel.textContent = txt;
}

function renderNextLabel() {
  renderSkipButton();
  paintNextLabel();
}

function renderGenNotice() {
  var list = visibleGeneratingTracks();
  var show = !state.nowPlaying && list.length > 0;
  if (show) {
    var labels = [];
    list.forEach(function (g) {
      var label = g.genre_label || (genreById(g.genre_id) || {}).label || g.genre_id || '—';
      if (labels.indexOf(label) < 0) labels.push(label);
    });
    els.genNotice.textContent = '⏳ Генерируем ' + labels.join(' / ') +
      (list.length > 1 ? ' — ' + list.length + ' в работе' : '');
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

function visibleGeneratingTracks() {
  if (Array.isArray(state.generatingTracks) && state.generatingTracks.length) {
    return state.generatingTracks.filter(function (g) { return !!g; });
  }
  return state.generating ? [state.generating] : [];
}

function trackById(id) {
  if (!id) return null;
  if (state.nowPlaying && state.nowPlaying.id === id) return state.nowPlaying;
  var i;
  for (i = 0; i < state.ready.length; i++) {
    if (state.ready[i] && state.ready[i].id === id) return state.ready[i];
  }
  if (state.generating && state.generating.id === id) return state.generating;
  var gens = visibleGeneratingTracks();
  for (i = 0; i < gens.length; i++) {
    if (gens[i] && gens[i].id === id) return gens[i];
  }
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
  var gen = visibleGeneratingTracks()[0] || state.generating;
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
    // Акценты инструментов, с которыми трек сгенерирован (если сервер их прислал).
    var instrNames = trackInstrumentNames(t);
    if (instrNames.length) {
      var instrEl = document.createElement('div');
      instrEl.className = 'cache-meta cache-instr';
      instrEl.textContent = 'инструменты: ' + instrNames.join(', ');
      texts.appendChild(instrEl);
    }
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
  els.cacheGenerating.innerHTML = '';
  var list = visibleGeneratingTracks();
  if (!list.length) {
    els.cacheGenerating.classList.add('hidden');
    return;
  }
  els.cacheGenerating.classList.remove('hidden');
  list.forEach(function (g) {
    var card = document.createElement('div');
    card.className = 'cache-gen';
    if (g.id) card.dataset.trackId = String(g.id);
    var head = document.createElement('div');
    head.className = 'cache-gen-head';
    var dot = document.createElement('span');
    dot.className = 'pulse-dot';
    dot.setAttribute('aria-hidden', 'true');
    var title = document.createElement('span');
    title.className = 'cache-gen-title';
    title.textContent = g.title || 'Генерация…';
    head.appendChild(dot);
    head.appendChild(title);
    var genre = genreById(g.genre_id);
    var glabel = g.genre_label || (genre ? genre.label : g.genre_id || '—');
    var parts = [glabel];
    if (g.lang) parts.push(langLabel(g.lang));
    if (g.pool_id) parts.push(poolLabelForId(g.pool_id));
    else if (g.pool_label) parts.push(g.pool_label);
    var meta = document.createElement('div');
    meta.className = 'cache-gen-meta';
    meta.textContent = parts.join(' · ');
    // Акценты инструментов, с которыми идёт генерация (generation.idea.instruments).
    var genInstrEl = null;
    var genInstrNames = trackInstrumentNames(g);
    if (genInstrNames.length) {
      genInstrEl = document.createElement('div');
      genInstrEl.className = 'cache-gen-meta cache-instr';
      genInstrEl.textContent = 'инструменты: ' + genInstrNames.join(', ');
    }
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
    var bar = document.createElement('div');
    bar.className = 'progress-track';
    var fill = document.createElement('div');
    fill.className = 'progress-fill' + (pct === null ? ' is-indeterminate' : '');
    if (pct !== null) fill.style.width = pct + '%';
    bar.appendChild(fill);
    var prog = document.createElement('div');
    prog.className = 'cache-gen-progress';
    prog.textContent = progressParts.length ? progressParts.join(' · ') : 'Генерация…';
    card.appendChild(head);
    card.appendChild(meta);
    if (genInstrEl) card.appendChild(genInstrEl);
    card.appendChild(bar);
    card.appendChild(prog);
    els.cacheGenerating.appendChild(card);
  });
}

function poolLabelForId(poolId) {
  if (!poolId) return '';
  var pools = Array.isArray(state.pools) ? state.pools : [];
  for (var i = 0; i < pools.length; i++) {
    if (pools[i] && String(pools[i].id) === String(poolId)) return pools[i].label || String(poolId);
  }
  return String(poolId);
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

// Пауза генерации: сервер замораживает активный воркер и не запускает новые
// треки, даже если очередь опустела (флаг в state.cache.generation_paused).
function isGenerationPaused() {
  return !!(state.cache && state.cache.generation_paused);
}

function setGenBtnText(btn, icon, label) {
  if (!btn) return;
  var ic = btn.querySelector ? btn.querySelector('.gen-btn-icon') : null;
  var lb = btn.querySelector ? btn.querySelector('.gen-btn-label') : null;
  if (ic && lb) { ic.textContent = icon; lb.textContent = label; }
  else btn.textContent = icon + ' ' + label;
}

function renderGenerationControls() {
  var paused = isGenerationPaused();
  var counts = cacheCounts();
  var active = (counts.generating || 0) > 0;
  var stopping = !!state.genStopping;
  if (els.genPauseBtn) {
    els.genPauseBtn.classList.toggle('is-active', paused);
    els.genPauseBtn.setAttribute('aria-pressed', paused ? 'true' : 'false');
    setGenBtnText(els.genPauseBtn, paused ? '▶' : '⏸',
      paused ? 'Продолжить генерацию' : 'Пауза генерации');
    els.genPauseBtn.title = paused
      ? 'Снять паузу: замороженная генерация продолжится, новые треки снова будут создаваться'
      : 'Заморозить активную генерацию и не начинать новые, даже если очередь опустеет';
  }
  if (els.genStopBtn) {
    setGenBtnText(els.genStopBtn, stopping ? '…' : '⏹',
      stopping ? 'Останавливаю…' : 'Остановить генерацию');
    els.genStopBtn.disabled = !active || stopping;
    els.genStopBtn.title = active
      ? 'Прервать текущую генерацию: воркер останавливается, трек не сохраняется'
      : 'Сейчас ничего не генерируется';
  }
  if (els.genStateBadge) {
    var text = '';
    if (paused) {
      text = active ? '⏸ Пауза: активная генерация заморожена'
        : '⏸ Пауза — новые треки не генерируются';
    } else if (active) {
      text = '● Идёт генерация';
    }
    els.genStateBadge.textContent = text;
    els.genStateBadge.classList.toggle('hidden', !text);
    els.genStateBadge.classList.toggle('is-paused', paused);
    els.genStateBadge.classList.toggle('is-live', !paused && active);
  }
  var card = document.getElementById('cachePanel');
  if (card) card.classList.toggle('is-gen-paused', paused);
}

function postGenerationControl(path, body) {
  var seq = ++state.reqSeq;
  return apiPost(path, body || {}).then(function (s) {
    if (s && seq >= state.lastAppliedSeq) {
      state.lastAppliedSeq = seq;
      applyServerState(s);
      ensurePlaybackTrack();
    }
    pollState();
  }).catch(function () {
    setServerOk(false);
    pollState();
  });
}

function renderCachePanel() {
  var counts = cacheCounts();
  if (els.cacheSummary) {
    els.cacheSummary.textContent =
      'Готово: ' + counts.ready + ' · Генерируется: ' + counts.generating +
      ' · Надо вперёд: ' + counts.buffer;
  }
  renderGenerationControls();
  renderPoolBadges();
  renderTracksBadge();
  renderCacheReadyList();
  renderCacheGenerating();
  renderPinnedGenreState();
  renderRecentChips();
}

function upcomingReadyTracks() {
  if (!state.ready.length) return [];
  if (state.nowPlaying && state.ready[0] &&
      String(state.ready[0].id) === String(state.nowPlaying.id)) {
    return state.ready.slice(1);
  }
  return state.ready.slice();
}

function goalLabelById(id) {
  var goals = (state.presets && state.presets.goals) || [];
  for (var i = 0; i < goals.length; i++) {
    if (goals[i] && goals[i].id === id) return goals[i].label || id;
  }
  return id || '—';
}

function genreLabelById(id) {
  if (!id) return '—';
  var g = genreById(id);
  return (g && g.label) || id;
}

function currentRemainingSec() {
  if (state.replaying) return null;
  var t = state.nowPlaying;
  var dur = t && Number(t.duration_sec);
  if (!(dur > 0)) {
    var d = els.player.duration;
    if (!isFinite(d) || d <= 0) return null;
    return Math.max(0, d - (isFinite(els.player.currentTime) ? els.player.currentTime : 0));
  }
  var pos = 0;
  if (els.player.getAttribute('src') &&
      String(els.player.dataset.trackId) === String(t.id) &&
      isFinite(els.player.currentTime)) {
    pos = els.player.currentTime;
  }
  return Math.max(0, dur - pos);
}

function renderPinnedGenreState() {
  var pinned = state.mode && state.mode.genre_id;
  if (pinned && !genreById(pinned)) pinned = null;
  var pinnedLabel = pinned ? genreLabelById(pinned) : null;
  var upcoming = upcomingReadyTracks();
  var gens = visibleGeneratingTracks();
  var aheadTracks = upcoming.concat(gens);
  var existingPinned = pinned ? aheadTracks.filter(function (t) {
    return t && t.genre_id === pinned;
  }).length : 0;

  if (els.pinnedGenreNote) {
    if (pinned) {
      els.pinnedGenreNote.classList.remove('is-muted');
      var note = '🎯 Жанр закреплён: «' + pinnedLabel +
        '». Новые треки будут только этого жанра.';
      if (existingPinned > 0) {
        note += ' В очереди или генерации уже: ' + existingPinned + '.';
      }
      els.pinnedGenreNote.textContent = note;
    } else {
      els.pinnedGenreNote.classList.add('is-muted');
      els.pinnedGenreNote.textContent = '🌐 Все жанры: новые треки выбираются из пула цели «' +
        goalLabelById(state.mode && state.mode.goal) + '».';
    }
  }

  if (!els.cachePlanned) return;
  if (!pinned || existingPinned > 0) {
    els.cachePlanned.classList.add('hidden');
    return;
  }

  var c = state.cache || {};
  var target = typeof c.buffer_target === 'number' ? c.buffer_target
    : ((state.mode && Number(state.mode.buffer)) || 2);
  var starting = typeof c.starting_count === 'number' ? c.starting_count : 0;
  var ahead = upcoming.length;
  var inFlight = ahead + gens.length + starting;
  var freeSlots = Math.max(0, target - inFlight);
  var notes = [];

  if (freeSlots > 0) {
    notes.push('Слот свободен (' + inFlight + '/' + target +
      '). Генерация запускается сейчас; трек попадёт в очередь после готовности.');
  } else if (ahead > 0) {
    var rem = currentRemainingSec();
    var when = 'Очередь заполнена (' + inFlight + '/' + target +
      '). Слот освободится после текущего трека';
    if (state.replaying) {
      when += ' — после выхода из повтора в эфир';
    } else if (state.nowPlaying) {
      when += ' «' + (state.nowPlaying.title || 'трек') + '»';
      if (rem !== null) when += ' — осталось около ' + fmtTime(rem);
    }
    when += '; или сразу по кнопке «Следующий».';
    notes.push(when);
  } else if (gens.length > 0) {
    notes.push('Очередь заполнена (' + inFlight + '/' + target +
      '). Слот освободится после завершения текущей генерации.');
  } else {
    notes.push('Очередь заполнена (' + inFlight + '/' + target +
      '). Слот освободится после завершения текущих задач.');
  }

  var ordered = aheadTracks.slice().sort(function (a, b) {
    var pa = Number(a && a.pick_seq), pb = Number(b && b.pick_seq);
    if (!isFinite(pa)) pa = 1e9;
    if (!isFinite(pb)) pb = 1e9;
    return pa - pb;
  });
  var names = ordered.map(function (t) {
    var gl = genreLabelById(t && t.genre_id);
    return '«' + ((t && t.title) || 'трек') + '» (' + gl + ')';
  });
  if (names.length) {
    if (names.length > 3) {
      notes.push('Новый трек встанет после: ' + names.slice(0, 3).join(', ') +
        ' и ещё ' + (names.length - 3) + '.');
    } else {
      notes.push('Новый трек встанет после: ' + names.join(', ') + '.');
    }
  } else {
    notes.push('Очередь пуста — новый трек будет первым.');
  }

  if (els.cachePlannedTitle) {
    els.cachePlannedTitle.textContent = 'Новый трек: «' + pinnedLabel + '»';
  }
  if (els.cachePlannedNote) {
    els.cachePlannedNote.textContent = notes.join(' ');
  }
  els.cachePlanned.classList.remove('hidden');
}

/* ============================ Плеер: аудио ============================ */

function setPlayIconFromAudio() {
  var playing = !els.player.paused && !els.player.ended;
  els.playIcon.textContent = playing ? '⏸' : '▶';
  els.liveBadge.classList.toggle('on', playing);
}

function loadTrackIntoPlayer(track, autoplay) {
  if (!track || !track.audio_url) return false;
  if (crossfade.active || crossfade.paused) {
    var cfFrom = crossfade.fromTrack;
    var cfTo = crossfade.toTrack;
    var isFrom = cfFrom && String(track.id) === String(cfFrom.id);
    var isTo = cfTo && String(track.id) === String(cfTo.id);
    if (!isFrom && !isTo) cancelCrossfade(true);
  }
  // Обычная смена трека вне кроссфейда должна стартовать с curGain=1/nextGain=0:
  // страхует от остатков автоматизации прошлой склейки (Firefox).
  if (!crossfade.active && !crossfade.paused) resetDeckGains();
  if (autoplay) {
    // Автоматический переход/восстановление — это намерение играть:
    // чекпоинт после смены трека обязан сохраниться с playing:true,
    // иначе reload не продолжит трек сам.
    state.playIntent = true;
    pausedByUser = false;
  }
  if (els.player.dataset.trackId === String(track.id) && els.player.getAttribute('src')) {
    if (autoplay && els.player.paused) {
      if (pendingResume) {
        pendingAutoplay = true;
        applyPendingResume();
      } else {
        safePlay();
      }
    }
    return true;
  }
  pendingResume = loadSavedPlaybackPosition(track.id);
  pendingAutoplay = !!(autoplay && pendingResume);
  suppressPauseBriefly();
  els.player.dataset.trackId = String(track.id);
  els.player.src = track.audio_url;
  els.player.load();
  if (autoplay && !pendingResume) safePlay();
  else if (autoplay && pendingResume) {
    // Страховка: если loadedmetadata не придёт, не оставляем трек на паузе.
    setTimeout(function () {
      if (pendingResume && pendingAutoplay &&
          String(els.player.dataset.trackId) === String(track.id)) {
        pendingResume = null;
        pendingAutoplay = false;
        safePlay();
      }
    }, 1500);
  }
  return true;
}

function resumePlaybackEnabled() { return state.resumePlayback !== false; }

function loadResumePlaybackSetting() {
  var enabled = true;
  try {
    var raw = localStorage.getItem(RESUME_SETTING_KEY);
    if (raw === '0' || raw === 'false') enabled = false;
    else if (raw === '1' || raw === 'true') enabled = true;
  } catch (e) { /* noop */ }
  state.resumePlayback = enabled;
  if (els.setResumePlayback) els.setResumePlayback.checked = enabled;
  return enabled;
}

function saveResumePlaybackSetting() {
  try {
    localStorage.setItem(RESUME_SETTING_KEY, state.resumePlayback ? '1' : '0');
  } catch (e) { /* noop */ }
}

function readPlaybackCheckpoint() {
  try {
    var raw = localStorage.getItem(PLAYBACK_POS_KEY);
    if (!raw) return null;
    var obj = JSON.parse(raw);
    if (!obj || obj.id === undefined || obj.id === null) return null;
    var t = Number(obj.time);
    if (!isFinite(t) || t < 0) return null;
    return {
      id: String(obj.id),
      time: t,
      playing: obj.playing === true,
      replaying: obj.replaying === true,
      at: Number(obj.at) || 0
    };
  } catch (e) {
    return null;
  }
}

function checkpointIsFresh(cp) {
  if (!cp) return false;
  var at = Number(cp.at) || 0;
  // Чекпоинт без времени записи (legacy) считаем протухшим.
  if (!at) return false;
  return (Date.now() - at) <= RESUME_MAX_AGE_MS;
}

function writePlaybackCheckpoint(cp) {
  if (!cp || cp.id === undefined || cp.id === null) return;
  try {
    localStorage.setItem(PLAYBACK_POS_KEY, JSON.stringify({
      id: String(cp.id),
      time: Number(cp.time) || 0,
      playing: cp.playing === true,
      replaying: cp.replaying === true,
      at: Date.now()
    }));
  } catch (e) { /* noop */ }
}

function loadSavedPlaybackPosition(id) {
  if (!resumePlaybackEnabled()) return null;
  var cp = readPlaybackCheckpoint();
  if (!cp || cp.id !== String(id)) return null;
  // Протухший чекпоинт (простой > RESUME_MAX_AGE_MS) не актуален: иначе после
  // возврата трек стартовал бы из середины прошлой сессии.
  if (!checkpointIsFresh(cp)) return null;
  // Чекпоинт повтора из истории не применяем к обычной live-загрузке.
  if (cp.replaying && !(state.replaying && state.replayTrack &&
      String(state.replayTrack.id) === cp.id)) {
    return null;
  }
  if (cp.time <= 0.5) return null;
  return { id: cp.id, time: cp.time, playing: cp.playing, replaying: cp.replaying };
}

function clearSavedPlaybackPosition(id) {
  try {
    var raw = localStorage.getItem(PLAYBACK_POS_KEY);
    if (!raw) return;
    var obj = JSON.parse(raw);
    if (!id || !obj || String(obj.id) === String(id)) {
      localStorage.removeItem(PLAYBACK_POS_KEY);
    }
  } catch (e) { /* localStorage может быть недоступен — не падаем */ }
}

function savePlaybackPosition(force) {
  if (!resumePlaybackEnabled()) return;
  var id = els.player.dataset.trackId;
  if (!id || !els.player.getAttribute('src') || els.player.ended) return;
  if (pendingResume && String(pendingResume.id) === String(id)) return;
  var cur = els.player.currentTime;
  if (!isFinite(cur) || cur < 0) return;
  var now = Date.now();
  if (!force && now - lastPosSaveAt < 1000) return;
  lastPosSaveAt = now;
  var replaying = !!(state.replaying && state.replayTrack &&
    String(state.replayTrack.id) === String(id));
  // playIntent + !pausedByUser: если автозапуск заблокирован браузером,
  // намерение «продолжить» сохраняется для следующей попытки/перезагрузки.
  var playing = !!state.playIntent && !pausedByUser && !els.player.ended;
  writePlaybackCheckpoint({
    id: id,
    time: cur,
    playing: playing,
    replaying: replaying
  });
}

function applyPendingResume() {
  if (!pendingResume) return false;
  var id = els.player.dataset.trackId;
  if (!id || String(id) !== String(pendingResume.id)) return false;
  var dur = els.player.duration;
  if (!isFinite(dur) || dur <= 0) return false;
  var want = Number(pendingResume.time);
  if (!isFinite(want) || want <= 0) {
    pendingResume = null;
    if (pendingAutoplay) { pendingAutoplay = false; safePlay(); }
    return false;
  }
  // Чекпоинт у самого конца трека не восстанавливаем: иначе трек «доиграл»
  // бы через секунды после старта (раннее played_at/кроссфейд). Стартуем с 0.
  // Порог не меньше длительности кроссфейда: иначе на первом же timeupdate
  // запустился бы кроссфейд и трек пометился бы played через ~cf секунд.
  var cfGuard = Number(getCrossfadeSec()) || 0;
  var tailGuard = Math.max(RESUME_MIN_TAIL_SEC, cfGuard + 2);
  if (want >= dur - tailGuard) {
    pendingResume = null;
    clearSavedPlaybackPosition(id);
    if (pendingAutoplay) { pendingAutoplay = false; safePlay(); }
    return false;
  }
  var target = Math.max(0, Math.min(want, Math.max(0, dur - 0.25)));
  if (DEBUG_AUDIO && window.console && console.log) {
    console.log('[resume] want=' + want.toFixed(2) + ' target=' + target.toFixed(2) +
      ' dur=' + dur.toFixed(2));
  }
  try {
    els.player.currentTime = target;
  } catch (e) {
    return false;
  }
  pendingResume = null;
  updateTimes();
  drawWaveFrame();
  if (pendingAutoplay) {
    pendingAutoplay = false;
    safePlay();
  }
  savePlaybackPosition(true);
  return true;
}

function clearIdlePlayerDeck() {
  if (state.nowPlaying || state.replaying) return;
  if (crossfade.active || crossfade.paused) return;
  var hasSrc = !!els.player.getAttribute('src');
  if (hasSrc && !els.player.ended && !els.player.paused) return;
  pendingResume = null;
  pendingAutoplay = false;
  if (hasSrc) {
    suppressPauseBriefly();
    try {
      els.player.removeAttribute('src');
      els.player.load();
    } catch (e) { /* noop */ }
    els.player.dataset.trackId = '';
  }
  fakeBars = [];
  if (waveCtx && canvasW && canvasH) {
    try { waveCtx.clearRect(0, 0, canvasW, canvasH); } catch (e) { /* noop */ }
  }
  if (els.curTime) els.curTime.textContent = '0:00';
  if (els.totTime) els.totTime.textContent = '0:00';
  setPlayIconFromAudio();
}

function primeManualSkipFadeGain() {
  if (!manualSkipFadePending || Date.now() > manualSkipFadeDeadline) return;
  if (audioGraph.ready && audioGraph.ctx && audioGraph.curGain) {
    var now = audioGraph.ctx.currentTime;
    try {
      audioGraph.curGain.gain.cancelScheduledValues(0);
      audioGraph.curGain.gain.setValueAtTime(0, now);
      audioGraph.curGain.gain.value = 0;
      if (audioGraph.nextGain) {
        audioGraph.nextGain.gain.cancelScheduledValues(0);
        audioGraph.nextGain.gain.setValueAtTime(0, now);
        audioGraph.nextGain.gain.value = 0;
      }
    } catch (e) { /* noop */ }
  } else {
    try { els.player.volume = 0; } catch (e) { /* noop */ }
  }
}

function applyManualSkipFadeOnPlay() {
  if (!manualSkipFadePending) return;
  if (Date.now() > manualSkipFadeDeadline) { manualSkipFadePending = false; return; }
  manualSkipFadePending = false;
  if (audioGraph.ready && audioGraph.ctx && audioGraph.curGain) {
    var now = audioGraph.ctx.currentTime;
    try {
      var cg = audioGraph.curGain.gain;
      cg.cancelScheduledValues(0);
      cg.setValueAtTime(0, now);
      cg.linearRampToValueAtTime(1, now + MANUAL_SKIP_FADE_SEC);
      if (audioGraph.nextGain) {
        var ng = audioGraph.nextGain.gain;
        ng.cancelScheduledValues(0);
        ng.setValueAtTime(0, now);
        ng.value = 0;
      }
    } catch (e) { /* noop */ }
  } else {
    var target = volFromSlider();
    var t0 = performance.now();
    if (manualFadeElemTimer) { clearInterval(manualFadeElemTimer); manualFadeElemTimer = null; }
    try { els.player.volume = 0; } catch (e) { /* noop */ }
    manualFadeElemTimer = setInterval(function () {
      var p = Math.min(1, (performance.now() - t0) / (MANUAL_SKIP_FADE_SEC * 1000));
      try { els.player.volume = target * p; } catch (e) { /* noop */ }
      if (p >= 1) {
        clearInterval(manualFadeElemTimer);
        manualFadeElemTimer = null;
        try { els.player.volume = target; } catch (e) { /* noop */ }
      }
    }, 50);
  }
}

function safePlay() {
  ensureAudioGraph();
  primeManualSkipFadeGain();
  if (audioGraph.ctx && audioGraph.ctx.state === 'suspended') {
    try { audioGraph.ctx.resume().catch(function () {}); } catch (e) { /* noop */ }
  }
  var p;
  try {
    p = els.player.play();
  } catch (e) {
    armAutoplayUnlock();
    setPlayIconFromAudio();
    return;
  }
  if (p && typeof p.then === 'function') {
    p.then(function () {
      disarmAutoplayUnlock();
      setPlayIconFromAudio();
    }, function (err) {
      if (err && err.name === 'NotAllowedError') armAutoplayUnlock();
      setPlayIconFromAudio();
    });
  }
}

function armAutoplayUnlock() {
  if (autoplayUnlockArmed || !resumePlaybackEnabled() || pausedByUser) return;
  autoplayUnlockArmed = true;
  function disarm() {
    if (pendingUnlockHandlers) {
      document.removeEventListener('pointerdown', pendingUnlockHandlers.pointer, true);
      document.removeEventListener('keydown', pendingUnlockHandlers.key, true);
      pendingUnlockHandlers = null;
    }
    autoplayUnlockArmed = false;
  }
  function onPointer(ev) {
    var t = ev.target;
    if (t && t.closest && t.closest('button, a, input, select, textarea, label, summary')) {
      return; // у кнопок свои обработчики (в т.ч. Play)
    }
    if (!state.playIntent || pausedByUser) { disarm(); return; }
    disarm();
    safePlay();
  }
  function onKey(ev) {
    if (ev.key === 'Tab' || ev.key === 'Shift' || ev.key === 'Control' ||
        ev.key === 'Alt' || ev.key === 'Meta') return;
    if (!state.playIntent || pausedByUser) { disarm(); return; }
    disarm();
    safePlay();
  }
  pendingUnlockHandlers = { pointer: onPointer, key: onKey };
  document.addEventListener('pointerdown', onPointer, true);
  document.addEventListener('keydown', onKey, true);
}

function disarmAutoplayUnlock() {
  if (pendingUnlockHandlers) {
    document.removeEventListener('pointerdown', pendingUnlockHandlers.pointer, true);
    document.removeEventListener('keydown', pendingUnlockHandlers.key, true);
    pendingUnlockHandlers = null;
  }
  autoplayUnlockArmed = false;
}

function ensurePlaybackTrack() {
  // Пользователь нажал play раньше, чем сервер принёс первый трек.
  if (state.replaying) return;
  var t = state.nowPlaying;
  // Во время кроссфейда сервер мог уже переключить now_playing на целевой трек —
  // не грузим его в main раньше времени: swap сделает finishCrossfade.
  if (t && (crossfade.active || crossfade.paused) && crossfade.toTrack && String(t.id) === String(crossfade.toTrack.id)) return;
  if (t && crossfade.lastSwapId && String(els.player.dataset.trackId) === String(crossfade.lastSwapId) && crossfade.lastSwapFromId && String(t.id) === String(crossfade.lastSwapFromId)) return;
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

function startReplay(track, resumeTime) {
  if (!track || !track.audio_url) return;
  if (crossfade.active || crossfade.paused) cancelCrossfade(true);
  ensureAudioGraph();
  if (audioGraph.ctx && audioGraph.ctx.state === 'suspended') {
    audioGraph.ctx.resume().catch(function () {});
  }
  var wantPos = Number(resumeTime);
  if (!isFinite(wantPos) || wantPos < 0) wantPos = 0;
  state.replaying = true;
  state.replayTrack = track;
  state.playIntent = true;
  pausedByUser = false;
  pendingResume = null;
  pendingAutoplay = false;
  suppressPauseBriefly();
  // dataset = реальный id трека: иначе ended-guard и playBtn не узнают деку.
  if (els.player.dataset.trackId === String(track.id) && els.player.getAttribute('src')) {
    try { els.player.currentTime = wantPos; } catch (e) { /* noop */ }
  } else {
    els.player.dataset.trackId = String(track.id);
    // Важно: не затираем played для эфирного трека — просто играем файл снова.
    els.player.src = track.audio_url;
    els.player.load();
    if (wantPos > 0.5) {
      pendingResume = { id: String(track.id), time: wantPos };
      pendingAutoplay = true;
    }
  }
  renderPlayerHead();
  renderNextLabel();
  lastHistoryKey = '';
  renderHistory();
  // play() синхронно внутри клика (user gesture) — иначе браузер может заблокировать.
  if (pendingResume) {
    setTimeout(function () {
      if (pendingResume && pendingAutoplay &&
          String(els.player.dataset.trackId) === String(track.id)) {
        pendingResume = null;
        pendingAutoplay = false;
        safePlay();
      }
    }, 1500);
  } else {
    safePlay();
    savePlaybackPosition(true);
  }
}

function stopReplayToLive() {
  state.replaying = false;
  state.replayTrack = null;
  lastShownTrackId = null;
  crossfade.doneFromId = null;
  crossfade.lastSwapId = null;
  crossfade.lastSwapFromId = null;
  suppressPauseBriefly();
  var t = state.nowPlaying;
  if (t && t.audio_url) {
    els.player.dataset.trackId = '';
    loadTrackIntoPlayer(t, state.playIntent);
  }
  renderPlayerHead();
  renderNextLabel();
}

function findTrackById(id) {
  if (id == null) return null;
  var pools = [state.nowPlaying, state.generating, state.replayTrack];
  var i, j, t;
  for (i = 0; i < pools.length; i++) { t = pools[i]; if (t && String(t.id) === String(id)) return t; }
  var lists = [state.ready, state.history];
  for (i = 0; i < lists.length; i++) {
    for (j = 0; j < lists[i].length; j++) { t = lists[i][j]; if (t && String(t.id) === String(id)) return t; }
  }
  return null;
}

function markPlayedAndAdvance(finishedTrack) {
  if (state.advancing) return;
  state.advancing = true;
  setTimeout(function () { state.advancing = false; }, 4000);
  var id = finishedTrack ? finishedTrack.id : null;
  if (DEBUG_AUDIO && window.console && console.log) {
    var ctPlayed = els.player.currentTime;
    var durPlayed = els.player.duration;
    console.log('[played] id=' + id + ' ct=' + (isFinite(ctPlayed) ? ctPlayed.toFixed(2) : '?') +
      ' dur=' + (isFinite(durPlayed) ? durPlayed.toFixed(2) : '?'));
  }
  var wasReplay = state.replaying;
  if (id != null) clearSavedPlaybackPosition(id);
  wantResumeAfterReconnect = null;

  if (!wasReplay && id != null && !state.playedSent[String(id)]) {
    state.playedSent[String(id)] = true;
    var playedSeq = ++state.reqSeq;
    apiPost('/api/radio/played', { id: id })
      .then(function (s) {
        state.advancing = false;
        if (playedSeq < state.lastAppliedSeq) return;
        state.lastAppliedSeq = playedSeq;
        if (s) { applyServerState(s); ensurePlaybackTrack(); }
        else pollState();
      })
      .catch(function () { state.advancing = false; setServerOk(false); pollState(); });
  }

  if (wasReplay) {
    state.advancing = false;
    stopReplayToLive();
    return;
  }

  // Оптимистично: сразу следующий готовый трек (если есть).
  if (didAdvanceLocally(finishedTrack)) { state.advancing = false; return; }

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
    if (!t) continue;
    if (finishedId != null && String(t.id) === String(finishedId)) continue;
    if (!t.audio_url) continue;
    // Пропускаем уже сыгранный сервером now_playing — на нём мы висели.
    if (state.nowPlaying && String(t.id) === String(state.nowPlaying.id) && String(finishedId) === String(t.id)) continue;
    lastShownTrackId = null;
    loadTrackIntoPlayer(t, true);
    renderPlayerHead();
    renderNextLabel();
    return true;
  }
  return false;
}

function peekNextReadyTrack() {
  var next = state.ready[0] || null;
  if (state.nowPlaying && state.ready.length && String(state.ready[0].id) === String(state.nowPlaying.id)) {
    next = state.ready[1] || null;
  }
  // Устаревший state.ready может держать кандидатом трек, который уже звучит
  // в главной деке (после свапа кроссфейда): ищем другой элемент ready.
  var playingId = els.player.dataset.trackId ? String(els.player.dataset.trackId) : '';
  if (next && playingId && String(next.id) === playingId) {
    next = null;
    for (var i = 0; i < state.ready.length; i++) {
      var cand = state.ready[i];
      if (!cand) continue;
      if (String(cand.id) === playingId) continue;
      if (state.nowPlaying && String(cand.id) === String(state.nowPlaying.id)) continue;
      next = cand;
      break;
    }
  }
  return next;
}

// Общий следующий трек для preload, подписи «Дальше» и кроссфейда.
function nextTrack() {
  return peekNextReadyTrack();
}

function maybePreloadNext() {
  if (crossfade.active || crossfade.paused) return;
  var next = nextTrack();
  if (!next || !next.audio_url) return;
  // Не предзагружаем трек, который уже в главной деке (устаревший state.ready).
  if (els.player.dataset.trackId && String(next.id) === String(els.player.dataset.trackId)) return;
  if (state.preloadedId === String(next.id)) return;
  state.preloadedId = String(next.id);
  els.nextPlayer.dataset.trackId = String(next.id);
  els.nextPlayer.src = next.audio_url;
  try { els.nextPlayer.load(); } catch (e) { /* noop */ }
}

/* ---- Кроссфейд: триггер в timeupdate главной деки, played только после swap ---- */
function equalPowerRamps(curGain, nextGain, t0, dur, fromProg) {
  var steps = 24, i, p, cur, nxt;
  for (i = 0; i <= steps; i++) {
    p = Math.max(0, Math.min(1, (fromProg * dur + (dur * i) / steps) / dur));
    cur = Math.cos(p * Math.PI / 2);
    nxt = Math.sin(p * Math.PI / 2);
    curGain.gain.setValueAtTime(cur, t0 + (dur * i) / steps);
    nextGain.gain.setValueAtTime(nxt, t0 + (dur * i) / steps);
  }
}
function scheduleCrossfadeFinish(token, ms) {
  if (crossfade.timer) clearTimeout(crossfade.timer);
  crossfade.timer = setTimeout(function () {
    if (crossfade.token !== token) return;
    if (crossfade.paused) { scheduleCrossfadeFinish(token, ms); return; }
    finishCrossfade(token);
  }, ms);
}
function maybeStartCrossfade() {
  if (crossfade.active || crossfade.paused || state.replaying || pausedByUser) return;
  if (state.advancing) return;
  var dur = els.player.duration;
  if (!isFinite(dur) || dur <= 0) return;
  var cf = getCrossfadeSec();
  if (!cf || cf <= 0) return;
  var remaining = dur - els.player.currentTime;
  if (remaining > cf || remaining < 0) return;
  var from = findTrackById(els.player.dataset.trackId) || state.nowPlaying;
  if (!from || String(from.id) !== String(els.player.dataset.trackId || '')) return;
  if (crossfade.doneFromId && String(crossfade.doneFromId) === String(from.id)) return;
  var to = nextTrack();
  if (!to || !to.audio_url) return;
  // Кроссфейд в тот же самый трек (устаревший state.ready) не начинаем.
  if (String(to.id) === String(from.id)) return;
  if (state.preloadedId !== String(to.id) || els.nextPlayer.dataset.trackId !== String(to.id)) maybePreloadNext();
  if (els.nextPlayer.dataset.trackId !== String(to.id)) return;
  // Сброс next-деки в ноль мог не сработать (файл ещё не загружен): тогда
  // кроссфейд стартовал бы из середины входящего трека. Пробуем ещё раз,
  // а если не вышло — не начинаем кроссфейд (трек доиграет, придёт ended).
  try { els.nextPlayer.currentTime = 0; } catch (e) { /* noop */ }
  if (els.nextPlayer.currentTime > 0.5) {
    try { els.nextPlayer.currentTime = 0; } catch (e) { /* noop */ }
    if (els.nextPlayer.currentTime > 0.5) return;
  }
  crossfade.active = true;
  crossfade.paused = false;
  crossfade.fromTrack = from;
  crossfade.toTrack = to;
  crossfade.durSec = cf;
  crossfade.startedAt = Date.now();
  crossfade.progress = 0;
  var token = ++crossfade.token;
  var useGraph = !!(audioGraph.ready && audioGraph.ctx && audioGraph.curGain && audioGraph.nextGain);
  crossfade.useGraph = useGraph;
  if (useGraph) {
    try {
      els.player.volume = 1;
      els.nextPlayer.volume = 1;
    } catch (e) { /* noop */ }
    var ctx = audioGraph.ctx;
    if (ctx.state === 'suspended') ctx.resume().catch(function () {});
    var t0 = ctx.currentTime + 0.03;
    crossfade.startCtx = t0;
    try {
      audioGraph.curGain.gain.cancelScheduledValues(0);
      audioGraph.nextGain.gain.cancelScheduledValues(0);
      audioGraph.curGain.gain.setValueAtTime(1, t0);
      audioGraph.nextGain.gain.setValueAtTime(0, t0);
      equalPowerRamps(audioGraph.curGain, audioGraph.nextGain, t0, cf, 0);
    } catch (e) { useGraph = false; crossfade.useGraph = false; resetDeckGains(); }
  }
  if (!useGraph) {
    // Fallback без WebAudio: next-дека стартует с той же громкостью, что и основная.
    try { els.nextPlayer.volume = volFromSlider(); } catch (e) { /* noop */ }
  }
  var pr = els.nextPlayer.play();
  if (pr && pr.catch) pr.catch(function () { /* noop */ });
  // +100 мс: таймер завершения не должен срабатывать раньше последнего
  // setValueAtTime кривой; при раннем ended сработает onDeckEnded.
  scheduleCrossfadeFinish(token, Math.max(200, cf * 1000 + 100));
}
function finishCrossfade(token) {
  if (token !== undefined && crossfade.token !== token) return;
  if (!crossfade.active) return;
  var from = crossfade.fromTrack;
  var to = crossfade.toTrack;
  if (!to || !to.audio_url) { cancelCrossfade(true); return; }
  crossfade.doneFromId = from ? String(from.id) : null;
  crossfade.lastSwapId = String(to.id);
  crossfade.lastSwapFromId = from ? String(from.id) : null;
  crossfade.active = false;
  crossfade.paused = false;
  crossfade.fromTrack = null;
  crossfade.toTrack = null;
  if (token !== undefined) crossfade.token++;
  suppressPauseBriefly();
  try { els.player.pause(); } catch (e) { /* noop */ }
  suppressPauseBriefly();
  // Входящий трек уже звучал на next-деке — запоминаем позицию ДО остановки,
  // иначе после свапа он начнётся с 0:00 (слышно рестарт/двойное звучание).
  var pos = 0;
  try {
    var nt = els.nextPlayer.currentTime;
    if (isFinite(nt) && nt > 0) pos = nt;
  } catch (e) { /* noop */ }
  // Позиция входящего трека не может превышать длительность кроссфейда:
  // если next-дека играла не с нуля/дольше фейда, входящий стартовал бы
  // глубоко внутри (и на loadedmetadata клампился бы к концу дорожки).
  var cfDur = crossfade.durSec || getCrossfadeSec() || 0;
  if (pos > cfDur + 1) pos = cfDur;
  if (!(pos > 0)) pos = 0;
  if (DEBUG_AUDIO && window.console && console.log) {
    console.log('[cf] finish ' + (from ? from.id : '?') + ' -> ' + to.id +
      ' pos=' + pos.toFixed(2) + ' cfDur=' + cfDur.toFixed(2) +
      ' el=' + (crossfade.startedAt ? ((Date.now() - crossfade.startedAt) / 1000).toFixed(2) : '?'));
  }
  pauseNextPlayer();
  // После свапа next-дека не должна звучать: её хвост дал бы эхо поверх
  // нового трека, пока nextGain ещё не сброшен в 0.
  if (!els.nextPlayer.paused) {
    try { els.nextPlayer.pause(); } catch (e) { /* noop */ }
  }
  resetDeckGains();
  els.player.dataset.trackId = String(to.id);
  els.player.src = to.audio_url;
  pendingResume = null;
  pendingAutoplay = false;
  state.nowPlaying = to;
  lastShownTrackId = null;
  state.playIntent = true;
  pausedByUser = false;
  renderPlayerHead();
  renderNextLabel();
  maybePreloadNext();

  // Позицию выставляем на loadedmetadata (клэмп по duration) и только потом play().
  var started = false;
  var guardTimer = null;
  var onIncomingMeta = function () { startIncoming(); };
  function startIncoming() {
    if (started) return;
    started = true;
    if (guardTimer) { clearTimeout(guardTimer); guardTimer = null; }
    els.player.removeEventListener('loadedmetadata', onIncomingMeta);
    if (pos > 0) {
      try {
        var dur = els.player.duration;
        var target = (isFinite(dur) && dur > 0)
          ? Math.min(pos, Math.max(0, dur - 0.25))
          : pos;
        els.player.currentTime = Math.max(0, target);
      } catch (e) { /* noop */ }
    }
    // Повторный гарантированный сброс уже после остановки обеих дек и загрузки
    // нового src: снимает любые оставшиеся события кривой кроссфейда.
    resetDeckGains();
    savePlaybackPosition(true);
    safePlay();
  }
  els.player.addEventListener('loadedmetadata', onIncomingMeta);
  // Страховка: если loadedmetadata не придёт (кэш/битый файл) — всё равно играем.
  guardTimer = setTimeout(function () {
    if (started) return;
    started = true;
    els.player.removeEventListener('loadedmetadata', onIncomingMeta);
    safePlay();
  }, 1200);
  els.player.load();
  // played — только после swap, чтобы сервер не удалил файл раньше времени.
  if (from) markPlayedAndAdvance(from);
}
function freezeCrossfade() {
  if (!crossfade.active || crossfade.paused) return;
  crossfade.paused = true;
  crossfade.active = false;
  if (crossfade.timer) { clearTimeout(crossfade.timer); crossfade.timer = null; }
  if (audioGraph.ready && audioGraph.ctx && audioGraph.curGain && audioGraph.nextGain) {
    var now = audioGraph.ctx.currentTime;
    var p = crossfade.durSec > 0 ? Math.max(0, Math.min(1, (now - crossfade.startCtx) / crossfade.durSec)) : 0;
    crossfade.progress = p;
    try {
      audioGraph.curGain.gain.cancelScheduledValues(0);
      audioGraph.nextGain.gain.cancelScheduledValues(0);
      audioGraph.curGain.gain.setTargetAtTime(Math.cos(p * Math.PI / 2), now, 0.02);
      audioGraph.nextGain.gain.setTargetAtTime(Math.sin(p * Math.PI / 2), now, 0.02);
    } catch (e) { /* noop */ }
  }
  try { els.nextPlayer.pause(); } catch (e) { /* noop */ }
}
function resumeCrossfade() {
  if (!crossfade.paused) return;
  crossfade.active = true;
  crossfade.paused = false;
  var token = ++crossfade.token;
  var cf = crossfade.durSec || getCrossfadeSec() || 3;
  var p = crossfade.progress || 0;
  var pr = els.nextPlayer.play();
  if (pr && pr.catch) pr.catch(function () { /* noop */ });
  if (crossfade.useGraph && audioGraph.ready && audioGraph.ctx && audioGraph.curGain && audioGraph.nextGain) {
    var t0 = audioGraph.ctx.currentTime + 0.03;
    crossfade.startCtx = t0 - p * cf;
    try {
      audioGraph.curGain.gain.cancelScheduledValues(0);
      audioGraph.nextGain.gain.cancelScheduledValues(0);
      equalPowerRamps(audioGraph.curGain, audioGraph.nextGain, t0, cf, p);
    } catch (e) { /* noop */ }
  }
  scheduleCrossfadeFinish(token, Math.max(200, (1 - p) * cf * 1000));
}
function onDeckTimeupdate(deck) {
  updateTimes();
  if (deck === els.player) {
    maybeStartCrossfade();
    savePlaybackPosition(false);
  }
}
function onDeckEnded(deck) {
  setPlayIconFromAudio();
  var deckId = deck.dataset.trackId || '';
  if (deck === els.nextPlayer) {
    if (crossfade.active && crossfade.toTrack && deckId === String(crossfade.toTrack.id)) {
      // Следующая дека доиграла раньше таймера — завершаем склейку сейчас.
      if (!crossfade.paused) finishCrossfade(crossfade.token);
    }
    return;
  }
  // Главная дека: stale ended (чужой id) игнорируем.
  if (deckId && state.nowPlaying && deckId !== String(state.nowPlaying.id) && !(state.replaying && state.replayTrack && deckId === String(state.replayTrack.id)) && !(crossfade.toTrack && deckId === String(crossfade.toTrack.id))) {
    if (!crossfade.active) return;
  }
  if (crossfade.active && crossfade.fromTrack && deckId === String(crossfade.fromTrack.id)) {
    finishCrossfade(crossfade.token);
    return;
  }
  // Stale ended от старого src после свапа кроссфейда: новая загрузка уже
  // сбросила currentTime, а событие ещё от старого файла — не списываем
  // новый трек как доигранный.
  var dd = els.player.duration;
  var atRealEnd = els.player.ended === true || (isFinite(dd) && dd > 0 && els.player.currentTime >= dd - 0.75);
  if (!atRealEnd) return;
  var t = state.replaying ? state.replayTrack : (deckId ? findTrackById(deckId) : state.nowPlaying);
  if (t) markPlayedAndAdvance(t);
}
function onDeckPause(deck) {
  setPlayIconFromAudio();
  if (deck !== els.player) return;
  if (Date.now() < suppressPauseUntil) return;
  // Firefox (в отличие от Chrome) шлёт pause перед ended на естественном конце
  // трека. Это НЕ пауза пользователя и не повод замораживать кроссфейд: иначе
  // active=false, paused=true, gains застывают на хвосте кривой (curGain≈0.09),
  // а следующий основной трек играет почти в тишину.
  if (deck.ended) return;
  var d = deck.duration;
  if (isFinite(d) && d > 0 && deck.currentTime >= d - 0.15) return;
  if (crossfade.active || crossfade.paused) {
    pausedByUser = true;
    state.playIntent = false;
    freezeCrossfade();
    setPlayIconFromAudio();
    return;
  }
  pausedByUser = true;
  state.playIntent = false;
}

function skipCurrent() {
  if (!canSkipCurrent()) return;
  wantResumeAfterReconnect = null;
  // Skip всегда мгновенный: отменяем фейд, гасим nextPlayer, восстанавливаем гейны.
  if (crossfade.active || crossfade.paused) cancelCrossfade(true);
  if (state.advancing) return;
  manualSkipFadePending = true;
  manualSkipFadeDeadline = Date.now() + 15000;
  var t = state.replaying ? state.replayTrack : state.nowPlaying;
  if (state.replaying) {
    clearSavedPlaybackPosition(t ? t.id : null);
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
  if (!waveCtx) return;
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
  if (!waveCtx) return;
  if (!canvasW) sizeCanvas();
  if (!fakeBars.length && !els.player.getAttribute('src')) {
    if (canvasW && canvasH) waveCtx.clearRect(0, 0, canvasW, canvasH);
    return;
  }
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
  if (!waveCtx) return;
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
  // Seek во время фейда отменяет склейку: снап обратно на текущий трек.
  if (crossfade.active || crossfade.paused) cancelCrossfade(false);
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
    // 48 kHz совпадает с файлами (Ogg Opus 48 кГц): граф не ресемплит вход.
    // Если браузер/устройство не даёт запросить частоту — обычный контекст.
    var ctx;
    try {
      ctx = new AC({sampleRate: 48000});
    } catch (e) {
      ctx = new AC();
    }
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
    master.gain.value = volFromSlider();

    // Цепочка: source -> f1..f10 -> analyser -> master -> destination
    // Мастер-гейн нужен, потому что громкость <audio> на WebAudio-пути
    // в Chrome не влияет на звук, идущий через граф.
    // Кроссфейд: curGain на основной деке, nextGain — на втором плеере.
    var curGain = ctx.createGain();
    curGain.gain.value = 1;
    source.connect(curGain);
    var nextGain = ctx.createGain();
    nextGain.gain.value = 0;
    var nextSource = null;
    try {
      nextSource = ctx.createMediaElementSource(els.nextPlayer);
      nextSource.connect(nextGain);
    } catch (e) {
      nextSource = null;
      nextGain = null;
    }
    var eqIn = filters.length ? filters[0] : analyser;
    if (filters.length) {
      filters.forEach(function (f, i) {
        f.connect(i + 1 < filters.length ? filters[i + 1] : analyser);
      });
    }
    curGain.connect(eqIn);
    if (nextGain) nextGain.connect(eqIn);
    analyser.connect(master);
    master.connect(ctx.destination);

    audioGraph.ctx = ctx;
    audioGraph.filters = filters;
    audioGraph.analyser = analyser;
    audioGraph.master = master;
    audioGraph.curGain = curGain;
    audioGraph.nextGain = nextGain;
    audioGraph.nextSource = nextSource;
    audioGraph.ready = true;

    applyVolume();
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
  var tracks = (state.history || []).filter(function (t) { return !!t && t.id != null; });
  var ordered = tracks.map(function (t, i) { return { t: t, i: i }; })
    .sort(function (a, b) { return trackStartKey(b.t, b.i) - trackStartKey(a.t, a.i); })
    .map(function (x) { return x.t; });
  // Дедуп истории по id+status+audio_url+title+duration+времени старта,
  // чтобы поллинг не перерисовывал зря, но и не пропускал реальные изменения.
  var key = ordered.map(function (t) {
    return t.id + ':' + (t.status || '') + ':' + (t.audio_url ? '1' : '0') +
      ':' + (t.title || '') + ':' + (t.duration_sec || '') + ':' + (trackStartIso(t) || '');
  }).join(',');
  if (key === lastHistoryKey) {
    // Но закладки могли поменяться — их применим лёгкой синхронизацией ниже.
    syncHistoryBookmarks();
    return;
  }
  lastHistoryKey = key;

  els.historyList.innerHTML = '';
  els.historyEmpty.classList.toggle('hidden', ordered.length > 0);

  ordered.forEach(function (t) {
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

    var hasAudio = !!t.audio_url;
    if (!hasAudio) {
      row.classList.add('history-row--unavail');
      row.title = 'Файл недоступен (удалён сервером или генерация не удалась)';
      row.setAttribute('aria-disabled', 'true');
    } else {
      row.title = 'Слушать';
    }
    var startLabel = fmtClock(trackStartIso(t));
    var sub = [startLabel, langLabel(t.lang), t.duration_sec ? fmtTime(t.duration_sec) : '']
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
      if (!hasAudio) return;
      startReplay(t);
    });

    var bm = row.querySelector('.bookmark-btn');
    bm.classList.toggle('is-fav', isFav(t));
    bm.setAttribute('aria-pressed', isFav(t) ? 'true' : 'false');
    bm.title = isFav(t) ? 'Убрать из избранного' : 'Сохранить в избранное';
    bm.addEventListener('click', function (ev) {
      ev.stopPropagation();
      toggleFavorite(t);
      bm.classList.toggle('is-fav', isFav(t));
      bm.setAttribute('aria-pressed', isFav(t) ? 'true' : 'false');
      bm.title = isFav(t) ? 'Убрать из избранного' : 'Сохранить в избранное';
    });

    els.historyList.appendChild(row);
  });
}

function syncHistoryBookmarks() {
  Array.prototype.forEach.call(els.historyList.children, function (row) {
    var id = row.dataset.trackId;
    var bm = row.querySelector('.bookmark-btn');
    if (bm) {
      var saved = !!state.favorites[id];
      bm.classList.toggle('is-fav', saved);
      bm.setAttribute('aria-pressed', saved ? 'true' : 'false');
      bm.title = saved ? 'Убрать из избранного' : 'Сохранить в избранное';
    }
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
    wantResumeAfterReconnect = null;
    disarmAutoplayUnlock();
    savePlaybackPosition(true);
    setPlayIconFromAudio();
    return;
  }

  pausedByUser = false;
  state.playIntent = true;

  if (crossfade.paused) {
    resumeCrossfade();
    safePlay();
    setPlayIconFromAudio();
    return;
  }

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
  var routed = !!(audioGraph.ready && audioGraph.ctx && audioGraph.master);
  // На WebAudio-пути громкость задаёт только master.gain; volume элементов
  // держим = 1. Firefox применяет volume до MediaElementSource, из-за чего
  // nextPlayer.volume=1 в кроссфейде звучал громче, а после свапа — тише.
  try { els.player.volume = routed ? 1 : v; } catch (e) { /* noop */ }
  try { els.nextPlayer.volume = routed ? 1 : v; } catch (e) { /* noop */ }
  if (routed) {
    try {
      audioGraph.master.gain.setTargetAtTime(v, audioGraph.ctx.currentTime, 0.02);
    } catch (e) {
      audioGraph.master.gain.value = v;
    }
  }
}

els.vol.addEventListener('input', applyVolume);

if (els.setCrossfade) {
  els.setCrossfade.addEventListener('input', function () {
    state.crossfadeDirty = true;
    state.crossfadeUserSet = true;
    syncCrossfadeLabel();
  });
  els.setCrossfade.addEventListener('change', function () {
    postMode(null);
  });
}

[els.setSeed, els.setSampler, els.setSteps, els.setRedo, els.setScoreBatch, els.setDuration]
  .forEach(function (el) {
    el.addEventListener('input', function () { state.settingsDirty = true; });
    el.addEventListener('change', function () {
      // dirty снимает только syncModeUi после подтверждения сервером.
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
  var done = false;
  var restore = function () {
    if (done) return;
    done = true;
    els.generateBtn.disabled = false;
    els.generateBtn.textContent = 'Сгенерировать';
    pollState();
  };
  // Сначала отправляем текущие настройки (как раньше), затем просим сервер
  // сделать ещё один трек сверх очереди: ручная кнопка работает и при
  // заполненном буфере (POST /api/radio/generate расходует один слот).
  postMode(null)
    .then(function () { return apiPost('/api/radio/generate', {}); })
    .then(restore)
    .catch(restore);
});

if (els.genPauseBtn) {
  els.genPauseBtn.addEventListener('click', function () {
    // toggle: пауза = заморозить активный воркер + не запускать новые треки.
    var next = !isGenerationPaused();
    // Оптимистично показываем новое состояние; сервер подтвердит в ответе.
    if (!state.cache || typeof state.cache !== 'object') state.cache = {};
    state.cache.generation_paused = next;
    renderGenerationControls();
    postGenerationControl('/api/radio/generation/pause', { paused: next });
  });
}

if (els.genStopBtn) {
  els.genStopBtn.addEventListener('click', function () {
    if (state.genStopping) return;
    state.genStopping = true;
    renderGenerationControls();
    postGenerationControl('/api/radio/generation/stop', {}).then(function () {
      state.genStopping = false;
      renderGenerationControls();
    });
  });
}

if (els.setTurbo) {
  els.setTurbo.addEventListener('change', function () {
    state.turboDirty = true;
    updateTurboBadge();
    postMode({ turbo: !!els.setTurbo.checked });
  });
}

if (els.setResumePlayback) {
  els.setResumePlayback.addEventListener('change', function () {
    state.resumePlayback = !!els.setResumePlayback.checked;
    saveResumePlaybackSetting();
    if (!state.resumePlayback) {
      clearSavedPlaybackPosition(null);
      wantResumeAfterReconnect = null;
      disarmAutoplayUnlock();
    } else if (state.playIntent && els.player.getAttribute('src') && !els.player.ended) {
      savePlaybackPosition(true);
    }
  });
}

function onDiversityChange() {
  state.diversityDirty = true;
  updateDiversityUiState();
  postMode(null);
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

// Слушатели привязаны к самим элементам: resetAudioGraph() заменяет <audio>
// свежими (createMediaElementSource нельзя вызвать на том же элементе дважды)
// и вызывает эту функцию заново.
function bindDeckEvents() {
  els.player.addEventListener('play', function () {
    applyPendingResume();
    applyManualSkipFadeOnPlay();
    setPlayIconFromAudio();
    savePlaybackPosition(true);
    if (audioGraph.ctx && audioGraph.ctx.state === 'suspended') {
      audioGraph.ctx.resume().catch(function () {});
    }
  });
  [els.player, els.nextPlayer].forEach(function (deck) {
    deck.addEventListener('pause', function () {
      onDeckPause(deck);
      if (deck === els.player) savePlaybackPosition(true);
    });
    deck.addEventListener('ended', function () { onDeckEnded(deck); });
    deck.addEventListener('timeupdate', function () { onDeckTimeupdate(deck); });
  });
  els.player.addEventListener('loadedmetadata', function () {
    if (!applyPendingResume()) updateTimes();
    setPlayIconFromAudio();
  });
  els.player.addEventListener('error', function () {
    // Файл мог уже исчезнуть с сервера — просто ждём следующий поллинг.
    setPlayIconFromAudio();
  });
}
bindDeckEvents();

// ?debug в URL: плавающая диагностика звукового тракта (состояние ctx,
// частоты, громкости обеих дек и текущий трек).
var DEBUG_AUDIO = /[?&#]debug\b/.test(location.search + location.hash);

function updateAudioDebug() {
  if (!DEBUG_AUDIO) return;
  var box = document.getElementById('audioDebug');
  if (!box) {
    box = document.createElement('pre');
    box.id = 'audioDebug';
    box.style.cssText = 'position:fixed;left:8px;bottom:8px;margin:0;padding:6px 8px;' +
      'background:rgba(0,0,0,.72);color:#9fe8ff;font:11px/1.35 monospace;z-index:9999;' +
      'pointer-events:none;white-space:pre;border-radius:6px';
    document.body.appendChild(box);
  }
  var g = audioGraph;
  box.textContent =
    'ctx: ' + (g.ctx ? g.ctx.state + ' @' + g.ctx.sampleRate + ' Hz' : 'none') + '\n' +
    'player.paused: ' + els.player.paused + '  nextPlayer.paused: ' + els.nextPlayer.paused + '\n' +
    'curGain: ' + (g.curGain ? g.curGain.gain.value.toFixed(3) : '-') +
    '  nextGain: ' + (g.nextGain ? g.nextGain.gain.value.toFixed(3) : '-') + '\n' +
    'trackId: ' + (els.player.dataset.trackId || '-');
}

// «Сбросить звук»: закрыть AudioContext, заменить обе деки свежими <audio>
// (createMediaElementSource на том же элементе дважды не создаётся) и собрать
// граф заново — лечит залипшее состояние ctx/дек без перезагрузки страницы.
function resetAudioGraph() {
  var trackId = els.player.dataset.trackId || '';
  var src = els.player.getAttribute('src') || '';
  var position = 0;
  var wasPlaying = false;
  try {
    position = els.player.currentTime || 0;
    wasPlaying = !els.player.paused && !els.player.ended;
  } catch (e) { /* noop */ }
  if (crossfade.active || crossfade.paused) cancelCrossfade(true);
  suppressPauseBriefly();
  try { els.player.pause(); } catch (e) { /* noop */ }
  pauseNextPlayer();
  // next-дека пересоздаётся пустой: сбрасываем preloadedId, иначе один кроссфейд пропустится.
  state.preloadedId = null;

  var old = audioGraph.ctx;
  audioGraph.ctx = null;
  audioGraph.filters = [];
  audioGraph.analyser = null;
  audioGraph.master = null;
  audioGraph.curGain = null;
  audioGraph.nextGain = null;
  audioGraph.nextSource = null;
  audioGraph.ready = false;
  audioGraph.failed = false;
  if (old) {
    try {
      var closing = old.close();
      if (closing && closing.catch) closing.catch(function () {});
    } catch (e) { /* noop */ }
  }

  var fresh = document.createElement('audio');
  fresh.id = 'player';
  fresh.preload = 'auto';
  els.player.parentNode.replaceChild(fresh, els.player);
  els.player = fresh;
  var freshNext = document.createElement('audio');
  freshNext.id = 'nextPlayer';
  freshNext.preload = 'auto';
  freshNext.className = els.nextPlayer.className || 'hidden-audio';
  els.nextPlayer.parentNode.replaceChild(freshNext, els.nextPlayer);
  els.nextPlayer = freshNext;
  bindDeckEvents();

  if (src) {
    els.player.dataset.trackId = trackId;
    els.player.src = src;
    els.player.load();
  }
  ensureAudioGraph();
  applyVolume();
  applyEqGains();

  if (src) {
    els.player.addEventListener('loadedmetadata', function () {
      try {
        var end = isFinite(els.player.duration) ? els.player.duration : position;
        if (position > 0) els.player.currentTime = Math.max(0, Math.min(position, Math.max(0, end - 0.25)));
      } catch (e) { /* noop */ }
      if (wasPlaying) safePlay();
    }, { once: true });
  }
  updateAudioDebug();
}

document.addEventListener('visibilitychange', function () {
  if (document.visibilityState === 'hidden') savePlaybackPosition(true);
});
window.addEventListener('pagehide', function () { savePlaybackPosition(true); });
window.addEventListener('beforeunload', function () { savePlaybackPosition(true); });

/* ============================ Инициализация ============================ */

function init() {
  loadEqState();
  loadResumePlaybackSetting();
  renderGoalPills();
  renderLangPills();
  renderGenreCards();
  renderInstruments();
  renderEqPresets();
  renderEqSliders();
  syncEqUi();
  applyStorageToUi();

  if (els.instrumentsClear) {
    els.instrumentsClear.addEventListener('click', function () {
      if (!state.instrumentsSel || !state.instrumentsSel.length) return;
      applyInstrumentsSelection([]);
    });
  }

  applyVolume();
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
  setInterval(paintNextLabel, 1000);
  if (els.resetAudioBtn) {
    els.resetAudioBtn.addEventListener('click', function () { resetAudioGraph(); });
  }
  if (DEBUG_AUDIO) {
    updateAudioDebug();
    setInterval(updateAudioDebug, 500);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
