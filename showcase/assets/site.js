// Site-only interactions. No requests, persistent storage, analytics or account integration.
(() => {
  'use strict';
  const get = (selector, root = document) => root.querySelector(selector);
  const all = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const toggle = get('.nav-toggle');
  const nav = get('#nav');
  const setMenu = (open) => {
    nav.classList.toggle('open', open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? '关闭导航' : '打开导航');
  };
  toggle.hidden = false;
  toggle.addEventListener('click', () => setMenu(!nav.classList.contains('open')));
  document.addEventListener('click', event => {
    if (!toggle.contains(event.target)) setMenu(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && nav.classList.contains('open')) {
      setMenu(false);
      toggle.focus();
    }
  });
  document.addEventListener('focusin', event => {
    if (!event.target.closest('.mast')) setMenu(false);
  });
  window.matchMedia('(max-width:820px)').addEventListener('change', () => setMenu(false));
  document.documentElement.classList.add('js');

  const hero = get('.hero.module-stage');
  const frames = hero ? all('.frame', hero) : [];
  const mast = get('.mast');

  if (hero && frames.length) {
    const barWrap = get('.scene-bar-wrap', hero);
    const modulePanels = frames.map(btn => document.getElementById(btn.getAttribute('aria-controls')));
    const sceneIds = frames.map(btn => btn.dataset.scene || '');
    const counterNum = get('.counter strong', hero);
    const movePrev = get('[data-move="-1"]', hero);
    const moveNext = get('[data-move="1"]', hero);
    let activeModule = 0;

    function syncStickyMetrics() {
      if (!barWrap) return;
      const h = Math.ceil(barWrap.getBoundingClientRect().height);
      if (h > 0) document.documentElement.style.setProperty('--sticky-bar', h + 'px');
    }

    function scrollToStageTop(behavior = 'smooth') {
      const mastH = mast ? mast.offsetHeight : 76;
      const top = Math.max(0, Math.round(hero.getBoundingClientRect().top + window.scrollY - mastH));
      window.scrollTo({ top, behavior });
    }

    function select(index, opts = {}) {
      const { userAction = false, scroll = 'none' } = opts;
      const clamped = Math.max(0, Math.min(frames.length - 1, index));
      activeModule = clamped;
      frames.forEach((btn, i) => {
        const isCurrent = activeModule === i;
        btn.setAttribute('aria-selected', String(isCurrent));
        btn.tabIndex = isCurrent ? 0 : -1;
        if (modulePanels[i]) modulePanels[i].hidden = !isCurrent;
      });
      if (counterNum) counterNum.textContent = String(activeModule + 1).padStart(2, '0');
      if (movePrev) movePrev.disabled = activeModule === 0;
      if (moveNext) moveNext.disabled = activeModule === frames.length - 1;
      if (userAction && location.hash) {
        history.replaceState(null, '', location.pathname + location.search);
      }
      if (scroll === 'if-scrolled') {
        const mastH = mast ? mast.offsetHeight : 76;
        if (hero.getBoundingClientRect().top < mastH - 24) {
          scrollToStageTop('smooth');
        }
      }
    }

    frames.forEach((btn, index) => {
      btn.addEventListener('click', () => select(index, { userAction: true, scroll: 'if-scrolled' }));
      btn.addEventListener('keydown', event => {
        if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
        event.preventDefault();
        let next = activeModule;
        if (event.key === 'Home') next = 0;
        if (event.key === 'End') next = frames.length - 1;
        if (event.key === 'ArrowLeft') next = (index - 1 + frames.length) % frames.length;
        if (event.key === 'ArrowRight') next = (index + 1) % frames.length;
        select(next, { userAction: true, scroll: 'if-scrolled' });
        frames[activeModule].focus();
      });
    });

    if (movePrev) movePrev.addEventListener('click', () => select(activeModule - 1, { userAction: true, scroll: 'if-scrolled' }));
    if (moveNext) moveNext.addEventListener('click', () => select(activeModule + 1, { userAction: true, scroll: 'if-scrolled' }));

    function panelIndexFor(target) {
      if (!target) return -1;
      return modulePanels.findIndex(panel => panel && (panel === target || panel.contains(target)));
    }

    function openScene() {
      if (!location.hash || location.hash === '#') return false;
      const id = decodeURIComponent(location.hash.slice(1));
      const sceneIdx = sceneIds.indexOf(id);
      if (sceneIdx >= 0) {
        select(sceneIdx);
        scrollToStageTop('instant');
        requestAnimationFrame(() => scrollToStageTop('instant'));
        return true;
      }
      const target = document.getElementById(id);
      const pIndex = panelIndexFor(target);
      if (pIndex >= 0) {
        select(pIndex);
        if (target === modulePanels[pIndex]) {
          scrollToStageTop('instant');
          requestAnimationFrame(() => scrollToStageTop('instant'));
        } else {
          target.scrollIntoView({ block: 'start', behavior: 'instant' });
          requestAnimationFrame(() => target.scrollIntoView({ block: 'start', behavior: 'instant' }));
        }
        return true;
      }
      return false;
    }

    document.addEventListener('click', event => {
      const link = event.target.closest('a[href^="#"]');
      if (!link) return;
      const hash = link.getAttribute('href');
      if (!hash || hash === '#') return;
      const id = decodeURIComponent(hash.slice(1));
      if (id === hero.id) {
        event.preventDefault();
        scrollToStageTop('smooth');
        return;
      }
      const target = document.getElementById(id);
      const pIndex = panelIndexFor(target);
      if (pIndex >= 0 && pIndex !== activeModule) {
        select(pIndex);
      }
    });

    if (barWrap) barWrap.hidden = false;
    syncStickyMetrics();
    window.addEventListener('resize', syncStickyMetrics);
    if ('ResizeObserver' in window && barWrap) {
      new ResizeObserver(syncStickyMetrics).observe(barWrap);
    }
    if (!openScene()) select(0);
    window.addEventListener('hashchange', openScene);
  }

  const toc = all('.toc a:not(.jump)');
  if (toc.length) {
    const sections = toc.map(a => document.getElementById(a.hash.slice(1)));
    let pending = false;
    function syncToc() {
      let active = sections.findIndex(section => !section.hidden);
      sections.forEach((section, i) => {
        if (!section.hidden && section.getBoundingClientRect().top < 170) active = i;
      });
      if (window.scrollY > 0 && window.innerHeight + window.scrollY + 3 >= document.body.scrollHeight) {
        sections.forEach((section, i) => { if (!section.hidden) active = i; });
      }
      toc.forEach((link, i) => {
        link.hidden = sections[i].hidden;
        if (i === active) link.setAttribute('aria-current','location');
        else link.removeAttribute('aria-current');
      });
      pending = false;
    }
    document.addEventListener('scroll', () => {
      if (!pending) {
        pending = true;
        requestAnimationFrame(syncToc);
      }
    }, {passive:true});
    window.addEventListener('resize', syncToc);
    window.addEventListener('load', syncToc);
    if (get('.searchbox')) {
      const box = get('.searchbox');
      const input = get('input',box);
      const reset = get('button',box);
      const entries = all('.faq details');
      box.hidden = false;
      function filter() {
        const terms = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        let count = 0;
        entries.forEach(entry => {
          const data = (entry.textContent + ' ' + entry.dataset.terms).toLowerCase();
          entry.hidden = !terms.every(term => data.includes(term));
          if (!entry.hidden) count++;
        });
        all('.faq').forEach(section => {
          section.hidden = !get('details:not([hidden])',section);
        });
        get('.no-match').hidden = count !== 0;
        reset.hidden = !input.value;
        get('output',box).textContent = count + ' 项';
        syncToc();
      }
      input.addEventListener('input',filter);
      reset.addEventListener('click', () => {
        input.value = '';
        filter();
        input.focus();
      });
      filter();
    }
    syncToc();
  }
  function openTarget() {
    const target = document.getElementById(location.hash.slice(1));
    if (target?.tagName === 'DETAILS') {
      if (target.hidden) get('.searchbox button')?.click();
      target.open = true;
      target.scrollIntoView({block:'start',behavior:'instant'});
    }
  }
  window.addEventListener('hashchange',openTarget);
  openTarget();

  const pathQuiz = get('.where-quiz');
  if (pathQuiz) {
    const messages = {
      computer: '这是电脑的 D 盘。AVera 运行在 NAS 上，用的是容器里的路径。',
      container: '/media/JAV 对应硬盘上的 /volume1/video/JAV。',
      disk: '这是 NAS 上的目录。映射到容器里，/volume1/video 就是 /media。'
    };
    pathQuiz.hidden = false;
    pathQuiz.addEventListener('change',event => {
      get('output',pathQuiz).textContent = messages[event.target.value];
    });
  }
  const steps = get('.steps');
  if (steps) {
    const result = get('output',steps);
    const total = all('input',steps).length;
    function update() {
      const done = all('input:checked',steps).length;
      result.textContent = done === total ? '片库、收藏和续播都正常' : done + ' / ' + total;
    }
    result.hidden = false;
    steps.addEventListener('change',update);
    update();
  }
  // Browsers can treat sibling file:// URLs as a different origin and ignore download.
  if (location.protocol === 'file:') {
    const note = get('#install-note');
    const download = get('.install-kit a[download]');
    if (note && download) {
      download.href = URL.createObjectURL(new Blob([note.textContent, '\n'], { type: 'text/plain;charset=utf-8' }));
    }
  }
  all('button.copy').forEach(button => {
    const code = get('code',button.closest('.example'));
    const original = button.cloneNode(true);
    let timer;
    button.hidden = false;
    button.addEventListener('click',async () => {
      try {
        await navigator.clipboard.writeText(code.textContent);
        button.textContent = '已复制';
      } catch {
        const panel = code.closest('details');
        if (panel) panel.open = true;
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        button.textContent = '已选中，请手动复制';
      }
      clearTimeout(timer);
      timer = setTimeout(() => button.replaceChildren(...original.cloneNode(true).childNodes),3200);
    });
  });
  if (typeof HTMLDialogElement !== 'undefined' && HTMLDialogElement.prototype.showModal) {
    all('[data-zoom]').forEach(link => link.addEventListener('click',event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const dialog = document.createElement('dialog');
      dialog.setAttribute('aria-label','查看界面大图');
      const thumbnail = get('img',link);
      const matchedSource = thumbnail.currentSrc || thumbnail.src;
      const sameShot = Boolean(link.querySelector('picture')) && !link.href.endsWith('/group.png');
      const img = thumbnail.cloneNode();
      img.src = sameShot ? matchedSource : link.href;
      img.loading = 'eager';
      img.removeAttribute('class');
      img.removeAttribute('width');
      img.removeAttribute('height');
      const area = document.createElement('div');
      area.className = 'zoom-area';
      if (link.pathname.endsWith('/novel.png')) area.classList.add('long-page');
      area.tabIndex = 0;
      area.setAttribute('role','region');
      area.setAttribute('aria-label',img.alt);
      area.append(img);
      const footer = document.createElement('footer');
      const detail = document.createElement('button');
      detail.type = 'button';
      detail.className = 'text-link';
      detail.setAttribute('aria-pressed','false');
      detail.textContent = '放大细看';
      const changeScale = (x,y) => {
        const large = area.classList.toggle('large');
        detail.textContent = large ? '查看全图' : '放大细看';
        detail.setAttribute('aria-pressed',String(large));
        if (link.href.endsWith('/group.png')) {
          img.style.width = large ? Math.min(img.naturalWidth, Math.floor(area.clientWidth / .318)) + 'px' : '';
        }
        area.scrollLeft = large ? img.width*x-area.clientWidth/2 : 0;
        area.scrollTop = large ? img.height*y-area.clientHeight/2 : 0;
      };
      detail.addEventListener('click',() => {
        changeScale(link.href.endsWith('/group.png') ? .83 : .5,.5);
        area.focus({preventScroll:true});
      });
      img.addEventListener('click',e => {
        const box = img.getBoundingClientRect();
        changeScale((e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height);
      });
      const original = document.createElement('a');
      original.href = img.src;
      original.textContent = '打开原图 ↗';
      original.className = 'text-link';
      const close = document.createElement('button');
      close.textContent = '关闭';
      close.className = 'btn';
      close.addEventListener('click',() => dialog.close());
      footer.append(detail, original, close);
      dialog.append(area, footer);
      dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
      dialog.addEventListener('close', () => {
        dialog.remove();
        link.focus({preventScroll:true});
      },{once:true});
      document.body.append(dialog);
      dialog.showModal();
      close.focus();
    }));
  }
})();
