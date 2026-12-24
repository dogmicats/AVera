// The two MP4 links and native controls also work without this enhancement.
(() => {
  'use strict';
  const film = document.getElementById('film');
  if (!film) return;
  const video = film.querySelector('video');
  const start = film.querySelector('.start-film');
  const open = document.querySelector('[data-play-film]');
  const editions = [...film.querySelectorAll('.editions a')];
  const lists = [...film.querySelectorAll('.cues')];
  const error = film.querySelector('.film-error');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let edition = 0;
  let pending = null;
  let attempt = 0;

  function centerPlayer() {
    const box = video.getBoundingClientRect();
    const mast = document.querySelector('.mast').offsetHeight;
    if (box.top < mast || box.bottom > innerHeight) {
      film.scrollIntoView({ block: 'start', behavior: reduced.matches ? 'instant' : 'smooth' });
    }
  }

  function markCue() {
    const buttons = [...lists[edition].children];
    const now = pending ?? video.currentTime;
    const current = buttons.filter(node => Number(node.dataset.at) <= now + 0.02).pop();
    for (const node of buttons) {
      if (node === current) node.setAttribute('aria-current', 'time');
      else node.removeAttribute('aria-current');
    }
  }

  function unavailable() {
    start.hidden = true;
    video.controls = true;
    error.hidden = false;
  }

  function seek() {
    if (pending !== null && video.readyState >= 1) {
      video.currentTime = pending;
      pending = null;
    }
  }

  function play(at = null, focus = false) {
    const key = ++attempt;
    error.hidden = true;
    start.hidden = true;
    video.controls = true;
    pending = at;
    seek();
    markCue();
    if (focus) video.focus({ preventScroll: true });
    centerPlayer();
    video.play().catch(reason => {
      if (key !== attempt || reason.name === 'AbortError') return;
      if (reason.name === 'NotAllowedError') start.hidden = false;
      else unavailable();
    });
  }

  function choose(index) {
    if (edition === index) return;
    ++attempt;
    video.pause();
    pending = null;
    edition = index;
    const link = editions[index];
    video.controls = false;
    video.poster = link.dataset.cover;
    video.src = link.getAttribute('href');
    video.setAttribute('aria-label', index ? '从收藏到选片，AVera 30 秒介绍，画面内含中文字幕' :
      '今晚看什么？AVera 完整介绍，画面内含中文字幕');
    error.querySelector('a').href = video.src;
    start.querySelector('.play-name').textContent = index ? '播放短版' : '播放完整版';
    start.querySelector('.play-duration').textContent = index ? '00:30' : '03:51';
    start.hidden = false;
    error.hidden = true;
    editions.forEach((a, i) => {
      lists[i].hidden = i !== index;
      if (index === i) a.setAttribute('aria-current','true');
      else a.removeAttribute('aria-current');
    });
    markCue();
  }

  function route() {
    if (!['#film', '#trailer'].includes(location.hash)) return;
    choose(location.hash === '#trailer' ? 1 : 0);
    film.scrollIntoView({ block: 'start', behavior: 'instant' });
  }

  function setHash(hash) {
    if (location.hash !== hash) history.replaceState(null, '', hash);
  }

  editions.forEach((link, i) => link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    const resume = !video.paused;
    const same = edition === i;
    choose(i);
    setHash(i ? '#trailer' : '#film');
    if (resume || same) play();
    else centerPlayer();
  }));
  film.querySelectorAll('[data-at]').forEach(button => button.addEventListener('click', () => {
    play(Number(button.dataset.at));
  }));
  start.addEventListener('click', () => play(null, true));
  open.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    event.preventDefault();
    choose(0);
    setHash('#film');
    play(null, true);
  });
  video.addEventListener('loadedmetadata', seek);
  video.addEventListener('timeupdate', markCue);
  video.addEventListener('error', unavailable);
  // The interactive novel opens a different clip in a dialog.
  document.addEventListener('play', event => {
    if (event.target !== video && event.target instanceof HTMLVideoElement) video.pause();
  }, true);
  window.addEventListener('hashchange', route);
  film.querySelector('.cue-lists').hidden = false;
  video.controls = false;
  start.hidden = false;
  markCue();
  route();
})();
