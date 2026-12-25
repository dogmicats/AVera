// The screenshot and direct MP4 link work without a script or a dialog.
(() => {
  const dialog = document.getElementById('demo-player');
  if (!dialog || !dialog.showModal) return;
  const video = dialog.querySelector('video');
  const heading = document.getElementById('demo-title');
  let origin;

  function close() {
    video.pause();
    dialog.close();
  }
  function fallback() {
    if (!dialog.open || !origin) return;
    const message = document.createElement('span');
    message.setAttribute('role', 'status');
    origin.closest('figcaption').before(message);
    close();
    message.textContent = '演示暂时无法播放，可以点上图放大查看。';
  }
  document.querySelectorAll('a[data-demo]').forEach(link => {
    link.setAttribute('aria-haspopup', 'dialog');
    link.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      link.closest('figure').querySelector('[role="status"]')?.remove();
      origin = link;
      heading.textContent = link.dataset.demo;
      dialog.showModal();
      video.muted = true;
      video.src = link.href;
      video.play().catch(error => {
        // Browsers with restricted playback can still use the native play control.
        if (origin === link && !['AbortError', 'NotAllowedError'].includes(error.name)) fallback();
      });
    });
  });
  video.addEventListener('error', fallback);
  dialog.querySelector('button').addEventListener('click', close);
  dialog.addEventListener('click', event => { if (event.target === dialog) close(); });
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    video.pause();
    video.removeAttribute('src');
    video.load();
    origin?.focus({ preventScroll:true });
    origin = null;
  });
  window.addEventListener('pagehide', () => { if (dialog.open) close(); });
})();
