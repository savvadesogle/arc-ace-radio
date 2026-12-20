'use strict';
/*
 * presets.js — фолбэк-пресеты «Нейро радио».
 *
 * Это офлайн-копия данных, которые сервер отдаёт через GET /api/presets.
 * Фронт сначала спрашивает сервер; если сервер недоступен или вернул
 * пустые списки, используются эти значения. ID зафиксированы контрактом
 * с сервером — не менять.
 */
(function () {
  window.RADIO_PRESETS = {
    goals: [
  { id: 'mix',     label: 'Всё',             icon: '🌐', desc: 'Все 28 жанров' },
  { id: 'workout', label: 'Тренировка',      icon: '💪', desc: 'Высокий темп' },
  { id: 'focus',   label: 'Фокус и работа',  icon: '🎧', desc: 'Спокойный темп; чаще без вокала' },
  { id: 'chill',   label: 'Вечер и релакс',  icon: '🌙', desc: 'Спокойный вечерний темп' },
  { id: 'drive',   label: 'Дорога',          icon: '🚗', desc: 'Средний темп' },
  { id: 'party',   label: 'Вечеринка',       icon: '🪩', desc: 'Танцевальная музыка' },
  { id: 'sleep',   label: 'Сон',             icon: '😴', desc: 'Медленно, тихо, инструментал' }
    ],
    langs: [
      { id: 'all',           label: 'Всё' },
      { id: 'ru',            label: 'Русское' },
      { id: 'en',            label: 'English' },
      { id: 'instrumental',  label: 'Без слов' }
    ],
    genres: [
      { id: 'pop',        label: 'Поп',            icon: '🎤' },
      { id: 'rock',       label: 'Рок',            icon: '🎸' },
      { id: 'hiphop',     label: 'Хип-хоп',        icon: '🎧' },
      { id: 'synthwave',  label: 'Синтвейв',       icon: '🌆' },
      { id: 'lofi',       label: 'Лоу-фай',        icon: '☕' },
      { id: 'house',      label: 'Хаус',           icon: '🔊' },
      { id: 'dnb',        label: 'Драм-н-бейс',    icon: '⚡' },
      { id: 'jazz',       label: 'Джаз',           icon: '🎷' },
      { id: 'indiefolk',  label: 'Инди-фолк',      icon: '🍃' },
      { id: 'ambient',    label: 'Эмбиент',        icon: '🌊' },
      { id: 'orchestral', label: 'Оркестр и кино', icon: '🎬' },
      { id: 'metal',      label: 'Метал',                    icon: '🤘' },
      { id: 'punk',       label: 'Панк',                     icon: '🔥' },
      { id: 'indiealt',   label: 'Инди и альтернатива',      icon: '🌿' },
      { id: 'rnb',        label: 'R&B и соул',               icon: '🎙' },
      { id: 'funkdisco',  label: 'Фанк и диско',             icon: '🕺' },
      { id: 'reggae',     label: 'Регги',                    icon: '🌴' },
      { id: 'blues',      label: 'Блюз',                      icon: '🎺' },
      { id: 'country',    label: 'Кантри',                    icon: '🤠' },
      { id: 'chanson',    label: 'Шансон',                    icon: '🍷' },
      { id: 'authorsong', label: 'Авторская песня',          icon: '✍' },
      { id: 'children',   label: 'Детская',                   icon: '🧸' },
      { id: 'techno',     label: 'Техно',                     icon: '🏭' },
      { id: 'trance',     label: 'Транс',                     icon: '✨' },
      { id: 'dubstep',    label: 'Дабстеп',                   icon: '🌪' },
      { id: 'classical',  label: 'Классика',                  icon: '🎻' },
      { id: 'latin',      label: 'Латина',                    icon: '💃' },
      { id: 'piano',      label: 'Классическое фортепиано',   icon: '🎹' }
    ],
    instrument_groups: [
      { id: 'keys',    label: 'Клавишные' },
      { id: 'strings', label: 'Струнные' },
      { id: 'guitars', label: 'Гитары и бас' },
      { id: 'winds',   label: 'Духовые' },
      { id: 'drums',   label: 'Ударные и перкуссия' },
      { id: 'synths',  label: 'Синтезаторы и электроника' }
    ],
    instruments: [
      { id: 'piano',           label: 'Фортепиано',              tag: 'piano',                 group: 'keys' },
      { id: 'epiano',          label: 'Электропиано',            tag: 'electric piano',        group: 'keys' },
      { id: 'organ',           label: 'Орган Хаммонда',          tag: 'hammond organ',         group: 'keys' },
      { id: 'pipe_organ',      label: 'Церковный орган',         tag: 'pipe organ',            group: 'keys' },
      { id: 'synth_pad',       label: 'Синт-пэд',                tag: 'synth pad',             group: 'keys' },
      { id: 'harpsichord',     label: 'Клавесин',                tag: 'harpsichord',           group: 'keys' },
      { id: 'accordion',       label: 'Аккордеон',               tag: 'accordion',             group: 'keys' },
      { id: 'violin',          label: 'Скрипка',                 tag: 'violin',                group: 'strings' },
      { id: 'cello',           label: 'Виолончель',              tag: 'cello',                 group: 'strings' },
      { id: 'string_section',  label: 'Струнный оркестр',        tag: 'string section',        group: 'strings' },
      { id: 'harp',            label: 'Арфа',                    tag: 'harp',                  group: 'strings' },
      { id: 'pizzicato',       label: 'Пиццикато',               tag: 'pizzicato strings',     group: 'strings' },
      { id: 'acoustic_guitar', label: 'Акустическая гитара',     tag: 'acoustic guitar',       group: 'guitars' },
      { id: 'electric_guitar', label: 'Электрогитара',           tag: 'electric guitar',       group: 'guitars' },
      { id: 'clean_guitar',    label: 'Чистая электрогитара',    tag: 'clean electric guitar', group: 'guitars' },
      { id: 'bass_guitar',     label: 'Бас-гитара',              tag: 'bass guitar',           group: 'guitars' },
      { id: 'upright_bass',    label: 'Контрабас',               tag: 'upright bass',          group: 'guitars' },
      { id: 'synth_bass',      label: 'Синт-бас',                tag: 'synth bass',            group: 'guitars' },
      { id: 'saxophone',       label: 'Саксофон',                tag: 'saxophone',             group: 'winds' },
      { id: 'trumpet',         label: 'Труба',                   tag: 'trumpet',               group: 'winds' },
      { id: 'flute',           label: 'Флейта',                  tag: 'flute',                 group: 'winds' },
      { id: 'clarinet',        label: 'Кларнет',                 tag: 'clarinet',              group: 'winds' },
      { id: 'harmonica',       label: 'Губная гармоника',        tag: 'harmonica',             group: 'winds' },
      { id: 'drum_kit',        label: 'Барабанная установка',    tag: 'drum kit',              group: 'drums' },
      { id: 'brushed_drums',   label: 'Щётки (brushed drums)',   tag: 'brushed drums',         group: 'drums' },
      { id: 'hand_drums',      label: 'Перкуссия (конги, бонги)', tag: 'hand percussion',      group: 'drums' },
      { id: 'tambourine',      label: 'Бубен-тамбурин',          tag: 'tambourine',            group: 'drums' },
      { id: 'electronic_drums', label: 'Электронные барабаны',   tag: 'electronic drums',      group: 'drums' },
      { id: 'synth_lead',      label: 'Синт-лид',                tag: 'synth lead',            group: 'synths' },
      { id: 'arpeggiator',     label: 'Арпеджиатор',             tag: 'arpeggiated synth',     group: 'synths' },
      { id: 'synth_pluck',     label: 'Синт-плак',               tag: 'synth pluck',           group: 'synths' },
      { id: 'choir_synth',     label: 'Хоровой синт',            tag: 'choir synth',           group: 'synths' },
      { id: 'theremin',        label: 'Терменвокс',              tag: 'theremin',              group: 'synths' }
    ],
    instrument_limit: 4,
    storage: {
      default_tracks_dir: 'C:\\ACE-Radio-Tracks',
      drives: [
        { drive: 'C:', root: 'C:\\', is_default: true },
        { drive: 'E:', root: 'E:\\' },
        { drive: 'F:', root: 'F:\\' },
        { drive: 'I:', root: 'I:\\' },
        { drive: 'T:', root: 'T:\\' },
        { drive: 'Z:', root: 'Z:\\' }
      ]
    }
  };
})();
