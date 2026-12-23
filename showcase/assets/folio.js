// The three links lie over the original illustrations in a single NAS screenshot.
// Keep the MP4 links usable when scripts, native dialogs or captions are unavailable.
(() => {
  'use strict';
  if (typeof HTMLDialogElement === 'undefined' || !HTMLDialogElement.prototype.showModal) return;
  const captions = {
    '00:11': [
      [0,2.42,'七年前，我失去了父母。'], [2.65,6.36,'高中退学后，一直独自养育着弟弟。'],
      [12.7,13.96,'姐。'], [14,15.1,'你回来了。'], [15.26,17.64,'那个，能借我点钱吗？']
    ],
    '01:52': [
      [.68,1.44,'对吧？'],[1.55,3.67,'加奈，你最喜欢这种事了。'],[3.81,6.14,'上次声音也挺大的。'],
      [6.48,10.83,'也许吧。你干嘛特地说出来啊？'],[11.39,12.72,'对不起。'],[12.97,14.14,'那再见啦。'],
      [14.21,15.75,'嗯，我挂了。'],[15.79,16.91,'好，再见。']
    ],
    '03:32': [
      [0,2.32,'我也跟你一起去道歉。'],[2.35,4.62,'想办法让他们原谅我们吧。'],
      [4.64,6.05,'太乱来了。'],[6.32,9.21,'姐姐你也会有危险的。'],
      [11.26,13.6,'你是我唯一的弟弟。'],[13.75,15.19,'我怎么能丢下你不管？']
    ]
  };
  for (const link of document.querySelectorAll('[data-play]')) {
    link.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const start = link.dataset.play;
      const dialog = document.createElement('dialog');
      dialog.className = 'excerpt';
      const description = 'IPX-643　/　第一章　' + start;
      dialog.setAttribute('aria-label', description);
      const clip = document.createElement('video');
      clip.id = 'chapter-video';
      clip.setAttribute('aria-label', description);
      clip.controls = true;
      clip.playsInline = true;
      clip.preload = 'none';
      clip.src = link.href;
      if (window.VTTCue && clip.addTextTrack && captions[start]) {
        const track = clip.addTextTrack('subtitles', '简体中文', 'zh');
        for (const [begin, end, words] of captions[start]) {
          track.addCue(new VTTCue(begin, end, words));
        }
        track.mode = 'showing';
      }
      const footer = document.createElement('footer');
      const label = document.createElement('strong');
      label.textContent = description;
      const original = document.createElement('a');
      original.href = link.href;
      original.className = 'text-link';
      original.textContent = '打开片段 ↗';
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'btn';
      close.textContent = '关闭';
      const error = document.createElement('p');
      error.hidden = true;
      error.setAttribute('role', 'alert');
      error.textContent = '片段没能加载，可以直接打开视频，或用系统播放器观看。';
      clip.addEventListener('error', () => {
        if (dialog.open) error.hidden = false;
      }, {once:true});
      footer.append(label, original, close);
      dialog.append(clip, error, footer);
      close.addEventListener('click', () => dialog.close());
      dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close(); });
      dialog.addEventListener('close', () => {
        clip.pause();
        clip.removeAttribute('src');
        clip.load();
        dialog.remove();
        link.focus({preventScroll:true});
      }, {once:true});
      document.body.append(dialog);
      dialog.showModal();
      close.focus();
      // A blocked autoplay leaves the browser's own play button available.
      clip.play().catch(() => {});
    });
  }
})();
