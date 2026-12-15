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
      { id: 'mix',     label: 'Всё',             icon: '🌐', desc: 'Микс всех жанров' },
      { id: 'workout', label: 'Тренировка',      icon: '💪', desc: 'Энергия и драйв' },
      { id: 'focus',   label: 'Фокус и работа',  icon: '🎧', desc: 'Спокойно, без отвлечений' },
      { id: 'chill',   label: 'Вечер и релакс',  icon: '🌙', desc: 'Вечерний вайб' },
      { id: 'drive',   label: 'Дорога',          icon: '🚗', desc: 'В ритме поездки' },
      { id: 'party',   label: 'Вечеринка',       icon: '🪩', desc: 'Танцевать' },
      { id: 'sleep',   label: 'Сон',             icon: '😴', desc: 'Тихие и спокойные треки' }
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
