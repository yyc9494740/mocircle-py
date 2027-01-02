/* 墨圈 MoCircle 前端逻辑 */
'use strict';

const $ = (s) => document.querySelector(s);
const state = { token: null, user: null, sandbox: true, devMode: false, tipPost: null, amount: null };

// ---------- 工具 ----------
// GitHub Pages 前端跨域调 Railway API；同源部署时保持相对路径
const API_ORIGIN = location.hostname.endsWith('github.io') ? 'https://mocircle-py-production.up.railway.app' : '';
async function api(path, opts = {}) {
  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
  if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
  const r = await fetch(API_ORIGIN + path, { ...opts, headers });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || ('请求失败 ' + r.status));
  return data;
}
function toast(msg, ms = 2600) {
  const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden');
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add('hidden'), ms);
}
function fmtTime(iso) {
  const d = new Date(iso), now = Date.now(), diff = (now - d) / 1000;
  if (diff < 3600) return Math.max(1, Math.floor(diff / 60)) + ' 分钟前';
  if (diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
  return (d.getMonth() + 1) + '月' + d.getDate() + '日';
}
function esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

// ---------- Pi SDK ----------
function piReady() { return typeof window.Pi !== 'undefined'; }
let piInited = false;
// 轮询等待 SDK 加载完成（非阻塞）：__sdkFailed 提前结束，超时放弃
function waitPiReady(ms) {
  return new Promise(res => {
    if (piReady()) return res(true);
    const t0 = Date.now();
    const iv = setInterval(() => {
      if (piReady()) { clearInterval(iv); res(true); }
      else if (window.__sdkFailed || Date.now() - t0 > ms) { clearInterval(iv); res(false); }
    }, 120);
  });
}
// 兜底初始化：确保 Pi.init 恰好执行一次（SDK 晚加载/用户先点登录的竞态）
function ensurePiInit() {
  if (piReady() && !piInited) {
    try { window.Pi.init({ version: '2.0', sandbox: state.sandbox }); piInited = true; } catch (e) { /* ignore */ }
  }
  return piInited;
}

function showDiag(msg, persistent) {
  const d = $('#diag');
  d.innerHTML = msg;
  d.classList.remove('hidden');
  refreshHostAppRow();
  if (!persistent) { clearTimeout(d._h); d._h = setTimeout(() => d.classList.add('hidden'), 8000); }
}

async function getHostAppInfo() {
  try {
    if (!window.Pi || !window.Pi.getPiHostAppInfo) return 'SDK 无此方法';
    const r = await Promise.race([
      window.Pi.getPiHostAppInfo(),
      new Promise((_, rej) => setTimeout(() => rej(new Error('5秒超时')), 5000)),
    ]);
    return r && r.hostApp ? String(r.hostApp) : JSON.stringify(r);
  } catch (e) { return '获取失败: ' + (e.message || e); }
}

function refreshHostAppRow() {
  const el = document.getElementById('hostAppRow');
  if (!el) return;
  getHostAppInfo().then(info => { el.textContent = info; });
}

function envDiagHTML() {
  const bridge = window.PiAppBridge || window.PiBridge || (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.PiAppBridge);
  const rows = [
    ['Pi SDK 脚本', piReady() ? '✅ 已加载' : (window.__sdkFailed ? '❌ 加载失败' : '⚠ 状态未知')],
    ['Pi 宿主环境(SDK官方检测)', '<span id="hostAppRow">检测中…</span>'],
    ['Pi 原生桥接', bridge ? '✅ 检测到（Pi Browser 注入）' : '⚠ 未检测到（可能不是 Pi Browser 内置环境）'],
    ['HTTPS', location.protocol === 'https:' ? '✅' : '❌ 需要 https'],
    ['SDK 模式', state.sandbox ? 'sandbox（测试网）' : '生产模式'],
    ['运行环境', /pibrowser/i.test(navigator.userAgent) ? '✅ 疑似 Pi Browser' : '⚠ 普通浏览器（Pi 登录需在 Pi Browser 内打开）'],
  ];
  return '<b>环境自检</b><br>' + rows.map(r => r[0] + '：' + r[1]).join('<br>') +
    '<br><br>若 SDK 加载失败：国内网络无法直连 sdk.minepi.com。请开启 VPN（全局/增强模式，确保覆盖 Pi Browser 流量）后刷新重试。';
}

function onIncompletePaymentFound(payment) {
  // 中断的支付：交给后端恢复（已上链→完成，未上链→取消）
  if (!payment || !payment.identifier || !state.token) return;
  api('/api/tips/recover', { method: 'POST', body: JSON.stringify({ paymentId: payment.identifier }) })
    .then(r => console.warn('恢复支付:', r.recovered))
    .catch(e => console.warn('恢复支付失败:', e.message));
}

async function initPi() {
  try {
    const cfg = await api('/api/config');
    state.sandbox = cfg.sandbox; state.devMode = cfg.devMode;
    // URL 参数覆盖：?sandbox=0 强制生产模式（A/B 排查沙盒授权通道用）
    const sp = new URLSearchParams(location.search).get('sandbox');
    if (sp === '0' || sp === 'false') state.sandbox = false;
  } catch (e) { /* 配置拉取失败也不挡帖子流，沿用默认 sandbox */ }
  // 后台等 SDK（不挡帖子流）：最多给 SDK 8 秒加载
  await waitPiReady(8000);
  if (piReady()) {
    ensurePiInit();
  } else {
    showDiag(envDiagHTML(), true); // SDK 连不上就自动弹自检（帖子流已可见，不影响浏览）
  }
}

async function login() {
  if (state.devMode && !piReady()) {
    const username = prompt('【开发模式】输入模拟用户名：');
    if (!username) return;
    const r = await api('/api/auth/dev-login', { method: 'POST', body: JSON.stringify({ username }) });
    return setSession(r.token, r.user);
  }
  if (!piReady()) { showDiag(envDiagHTML(), true); return; }
  ensurePiInit(); // 兜底：SDK 已就绪但 Pi.init 还没跑（刚加载完），先初始化再授权
  showDiag('<b>登录中…</b><br>已向 Pi Browser 发起授权请求，等待响应。<br><br>若长时间停在这里：① 把 Pi Browser 更新到最新版本 ② 确认 VPN 为全局模式', true);
  try {
    const auth = await Promise.race([
      window.Pi.authenticate(['username', 'payments', 'in_app_notifications'], onIncompletePaymentFound),
      new Promise((_, rej) => setTimeout(() => rej(new Error('授权请求 20 秒无响应')), 20000)),
    ]);
    const r = await api('/api/auth/verify', { method: 'POST', body: JSON.stringify({ accessToken: auth.accessToken }) });
    setSession(r.token, r.user);
  } catch (e) {
    showDiag('<b>登录失败 / 无响应</b><br>' + esc(String((e && (e.message || e.error)) || e)) +
      '<br><br><b>排查建议：</b><br>1. 应用商店把 Pi Browser 更新到最新版（SDK 与旧版 App 桥接可能不兼容）<br>2. VPN 保持全局模式（沙箱授权可能访问测试网域名）<br>3. 换普通浏览器打开本网址重试（会走网页授权流程）' +
      '<br><br>' + envDiagHTML(), true);
  }
}

function setSession(token, user) {
  state.token = token; state.user = user;
  $('#whoami').textContent = '@' + user.username;
  $('#loginBtn').classList.add('hidden');
  $('#composer').classList.remove('hidden');
  $('#diag').classList.add('hidden');
  renderPosts();
  toast('欢迎，' + user.username + '！');
}

// ---------- 信息流 ----------
async function renderPosts() {
  const { posts } = await api('/api/posts?limit=50');
  const box = $('#posts');
  $('#feedEmpty').classList.toggle('hidden', posts.length > 0);
  box.innerHTML = posts.map(p => `
    <article class="card post" data-id="${p.id}">
      <div class="meta">
        <span class="author">@${esc(p.authorName)}</span>
        <span class="time">${fmtTime(p.createdAt)}</span>
      </div>
      <div class="content">${esc(p.content)}</div>
      <div class="actions">
        <button class="act like" data-id="${p.id}">❤ ${p.likes}</button>
        <button class="act tip" data-id="${p.id}" ${p.authorUid === (state.user && state.user.uid) ? 'disabled title="不能打赏自己"' : ''}>💎 打赏</button>
        <span class="tip-sum">${p.tipCount > 0 ? '已收到 ' + p.tipTotal + ' Pi · ' + p.tipCount + ' 次' : '还没有打赏'}</span>
      </div>
    </article>`).join('');

  box.querySelectorAll('.like').forEach(b => b.onclick = () => likePost(b.dataset.id, b));
  box.querySelectorAll('.tip').forEach(b => b.onclick = () => openTip(b.dataset.id, posts));
}

async function likePost(id, btn) {
  if (!state.token) return toast('请先 Pi 登录');
  try {
    const r = await api('/api/posts/' + id + '/like', { method: 'POST' });
    btn.textContent = '❤ ' + r.likes;
    btn.classList.toggle('liked');
  } catch (e) { toast(e.message); }
}

// ---------- 发帖 ----------
function initComposer() {
  const ta = $('#postText');
  ta.addEventListener('input', () => { $('#charCount').textContent = ta.value.length + ' / 2000'; });
  $('#publishBtn').onclick = async () => {
    const content = ta.value.trim();
    if (!content) return toast('写点什么吧');
    try {
      await api('/api/posts', { method: 'POST', body: JSON.stringify({ content }) });
      ta.value = ''; $('#charCount').textContent = '0 / 2000';
      toast('发布成功'); renderPosts();
    } catch (e) { toast(e.message); }
  };
}

// ---------- 打赏 ----------
function openTip(postId, posts) {
  if (!state.token) return toast('请先 Pi 登录');
  const p = posts.find(x => x.id === postId);
  if (!p) return;
  if (state.user && p.authorUid === state.user.uid) return toast('不能打赏自己的帖子');
  state.tipPost = p; state.amount = null;
  $('#tipTarget').textContent = '@' + p.authorName;
  $('#tipQuote').textContent = p.content.slice(0, 80);
  $('#tipConfirm').disabled = true;
  $('#tipStatus').textContent = '';
  document.querySelectorAll('.amounts button').forEach(b => b.classList.remove('sel'));
  $('#tipModal').classList.remove('hidden');
}

function initTipModal() {
  document.querySelectorAll('.amounts button').forEach(b => {
    b.onclick = () => {
      document.querySelectorAll('.amounts button').forEach(x => x.classList.remove('sel'));
      b.classList.add('sel');
      state.amount = Number(b.dataset.amt);
      $('#tipConfirm').disabled = false;
    };
  });
  $('#tipCancel').onclick = () => $('#tipModal').classList.add('hidden');
  $('#tipConfirm').onclick = doTip;
}

async function doTip() {
  if (!state.amount || !state.tipPost) return;
  const p = state.tipPost, amt = state.amount;
  const btn = $('#tipConfirm'); btn.disabled = true;
  $('#tipStatus').textContent = '正在发起支付…';

  if (!piReady()) {
    // 开发模式：直接模拟完成一笔打赏（仅 DEV_MODE 下服务端接受）
    try {
      $('#tipStatus').textContent = '【开发模式】模拟打赏…';
      const fakeId = 'dev-' + Date.now().toString(36);
      await api('/api/tips/dev-complete', { method: 'POST', body: JSON.stringify({ postId: p.id, amount: amt }) });
      $('#tipModal').classList.add('hidden');
      toast('模拟打赏成功 +' + amt + ' Pi');
      renderPosts(); loadBoard();
    } catch (e) { $('#tipStatus').textContent = '失败：' + e.message; }
    btn.disabled = false;
    return;
  }

  try {
    window.Pi.createPayment(
      {
        amount: amt,
        memo: '打赏 @' + p.authorName + ' 的帖子',
        metadata: { type: 'tip', post_id: p.id, to: p.authorUid },
      },
      {
        onReadyForServerApproval: async (paymentId) => {
          $('#tipStatus').textContent = '服务端确认中…';
          await api('/api/tips/approve', { method: 'POST', body: JSON.stringify({ paymentId }) });
        },
        onReadyForServerCompletion: async (paymentId, txid) => {
          $('#tipStatus').textContent = '上链确认中…';
          await api('/api/tips/complete', { method: 'POST', body: JSON.stringify({ paymentId, txid }) });
          $('#tipModal').classList.add('hidden');
          toast('打赏成功！感谢你的心意 💎');
          renderPosts(); loadBoard();
        },
        onCancel: (paymentId) => {
          $('#tipStatus').textContent = '已取消';
          btn.disabled = false;
        },
        onError: (error, payment) => {
          $('#tipStatus').textContent = '支付出错：' + (error && error.message || error);
          btn.disabled = false;
        },
      }
    );
  } catch (e) {
    $('#tipStatus').textContent = '失败：' + e.message;
    btn.disabled = false;
  }
}

// ---------- 排行榜 ----------
async function loadBoard() {
  try {
    const r = await api('/api/leaderboard');
    $('#creatorBoard').innerHTML = rankRows(r.creators, c => c.earned + ' Pi', '还没有创作者收到打赏');
    $('#tipperBoard').innerHTML = rankRows(r.tippers, t => t.total + ' Pi', '还没有人送出打赏');
  } catch (e) { /* 忽略 */ }
}
function rankRows(list, fmt, emptyText) {
  if (!list || !list.length) return '<li class="empty-row">' + emptyText + '</li>';
  return list.map((x, i) => `<li><span class="no">${i + 1}</span><span>@${esc(x.username || x.name || '')}</span><span class="amt">${fmt(x)}</span></li>`).join('');
}

// ---------- Tab ----------
function initTabs() {
  document.querySelectorAll('.tab').forEach(t => {
    t.onclick = () => {
      document.querySelectorAll('.tab').forEach(x => x.classList.remove('active'));
      t.classList.add('active');
      $('#feed').classList.toggle('hidden', t.dataset.tab !== 'feed');
      $('#board').classList.toggle('hidden', t.dataset.tab !== 'board');
      $('#composer').classList.toggle('hidden', t.dataset.tab !== 'feed' || !state.user);
      if (t.dataset.tab === 'board') loadBoard();
    };
  });
}

// ---------- 启动 ----------
(async function main() {
  $('#loginBtn').onclick = login;
  $('#diagBtn').onclick = () => {
    const d = $('#diag');
    d.classList.contains('hidden') ? showDiag(envDiagHTML(), true) : d.classList.add('hidden');
  };
  initComposer(); initTipModal(); initTabs();
  await renderPosts();   // 帖子流先渲染（不等 SDK，SDK 连不上也能浏览）
  loadBoard();
  initPi().catch(e => console.warn(e)); // Pi 初始化后台跑：等 SDK 到了再 init，连不上就弹自检
})();
