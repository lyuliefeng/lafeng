/* 拉风迷你窗：右上角常驻小条，展示在跑任务的进度与速度；点击回到主界面 */
(() => {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const fmtSpeed = (n) => {
    if (!(n > 0)) return '';
    if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB/s';
    if (n >= 1024) return (n / 1024).toFixed(0) + ' KB/s';
    return n + ' B/s';
  };

  async function tick() {
    const name = $('#name');
    const stat = $('#stat');
    const bar = $('#bar');
    const fill = $('#fill');
    try {
      const res = await window.lafeng.api('GET', '/api/tasks');
      const tasks = (res && res.data && res.data.tasks) || [];
      const running = tasks.filter((t) => t.status === 'running');
      const paused = tasks.filter((t) => t.status === 'paused');
      const queued = tasks.filter((t) => t.status === 'queued');
      stat.classList.remove('idle');
      bar.classList.remove('indet', 'paused');

      if (running.length) {
        const p = running[0];
        name.textContent = running.length > 1 ? `${running.length} 个任务下载中 · ${p.title || p.url}` : (p.title || p.url);
        const pct = Math.min(100, Math.max(0, Math.round((p.progress || 0) * 100)));
        const speed = running.reduce((s, t) => s + (t.speed || 0), 0);
        const indet = !p.total && p.kind !== 'direct' && !(p.progress > 0);
        const hasBytes = !p.total && (p.downloaded > 0 || speed > 0);
        if (indet && !hasBytes) {
          bar.classList.add('indet');
          stat.textContent = '解析中…';
        } else if (!p.total) {
          stat.textContent = `${speed > 0 ? fmtSpeed(speed) : ''}`.trim();
          bar.classList.add('indet');
        } else {
          fill.style.width = pct + '%';
          stat.textContent = `${pct}% · ${fmtSpeed(speed) || '…'}`;
        }
      } else if (paused.length) {
        name.textContent = `${paused.length} 个任务已暂停`;
        stat.textContent = '已暂停';
        stat.classList.add('idle');
        bar.classList.add('paused');
        fill.style.width = Math.round((paused[0].progress || 0) * 100) + '%';
      } else if (queued.length) {
        name.textContent = `${queued.length} 个任务排队中`;
        stat.textContent = '排队';
        stat.classList.add('idle');
        fill.style.width = '0%';
      } else {
        name.textContent = '拉风 · 点击回到主界面';
        stat.textContent = '空闲';
        stat.classList.add('idle');
        fill.style.width = '0%';
      }
    } catch (_) {
      name.textContent = '拉风';
      stat.textContent = '连接中…';
      stat.classList.add('idle');
    }
    setTimeout(tick, 700);
  }

  document.getElementById('card').addEventListener('click', () => {
    if (window.lafeng && window.lafeng.exitMini) window.lafeng.exitMini();
  });
  tick();
})();
