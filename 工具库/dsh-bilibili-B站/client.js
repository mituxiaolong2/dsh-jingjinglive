/**
 * dsh-bililearn —— 浏览器半身：设置里的一页「B站内容学习」。
 *
 * 三块：
 *  ① 账号：SESSDATA 登录 / 从浏览器导入 / 当前账号
 *  ② 额度：+1 日常 / +3 奖励 / +5 大功臣；今天能学几个、已经学了几个
 *  ③ 状态：正在用 API 还是本地模型、今天有没有学、进度
 *
 * 数据全走同源 `/api/bililearn/*`，校验与落盘都在 Python 侧，前端只负责显示和触发。
 */
window.__ModuleLoader__.load({
  id: 'dsh-bilibili',
  factory: require => {
    const module = { exports: {} };
    const exports = module.exports;
    const React = require('react');
    const { createElement: h, useState, useEffect, useCallback, useMemo } = React;

    const API = '/api/bililearn';
    const inject = ['slots'];

    const T = {
      nav: 'B站',
      title: 'B站',
      sub: '让鲸鲸真的看懂 B站——取稿（字幕/官方文字/本地转写）、学习额度、账号状态都在这儿。',
      loading: '读取中…',
      refresh: '刷新',
      account: '账号',
      accountHint: '有登录态才能拿字幕（A1）和官方 AI 文字（A2）；没有就自动退回本地 whisper（A3）。',
      sessdata: 'SESSDATA',
      sessdataPh: '粘贴 SESSDATA（不会回显）',
      login: '保存登录',
      fromBrowser: '从浏览器导入',
      qrLogin: '扫码登录（推荐）',
      qrHint: '打开 B站 App 扫码 → 手机上点「确认登录」→ 这里会自动变成已登录。',
      qrWait: '等待扫码…',
      qrDone: '扫码成功',
      qrFail: '二维码过期或没扫',
      loggedIn: '已登录',
      notLoggedIn: '未登录',
      quota: '学习额度',
      quotaHint: '额度是零食不是钱：1 碗 = 1 个视频，每天自动送 1 碗保底，每天最多看 3 个。右边人民币是真实消耗统计（只记账，不扣碗）。',
      balance: '剩余碗数',
      small: '+1 小碗',
      big: '+3 大碗',
      huge: '+5 超大碗',
      today: '今天已学',
      cap: '每日上限',
      learned: '已学',
      status: '当前状态',
      model: '学习用的模型',
      apiModel: 'API（按额度）',
      localModel: '本地 Bonsai（无限）',
      canLearn: '可以继续学',
      paused: '暂停中',
      recent: '学习历史（视频 / 时长 / 花销）',
      readTitle: '直接读一个视频',
      readPh: 'BV 号或链接',
      read: '开始取稿',
      reading: '取稿中…（ASR 可能要几分钟）',
      result: '结果',
      saveOk: '已保存',
      err: '失败',
    };

    const CSS = `
    .bl-wrap{display:flex;flex-direction:column;gap:14px;padding:4px 2px}
    .bl-card{background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.10);border-radius:14px;padding:14px 16px}
    .bl-card h3{margin:0 0 6px;font-size:15px;font-weight:700}
    .bl-sub{margin:0 0 12px;font-size:12px;opacity:.62;line-height:1.5}
    .bl-row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:10px}
    .bl-input{flex:1;min-width:220px;padding:8px 10px;border-radius:9px;border:1px solid rgba(255,255,255,.16);background:rgba(0,0,0,.25);color:inherit;font-size:13px}
    .bl-btn{padding:8px 14px;border-radius:9px;border:1px solid rgba(255,255,255,.18);background:rgba(255,255,255,.07);color:inherit;font-size:13px;cursor:pointer}
    .bl-btn:hover{background:rgba(255,255,255,.13)}
    .bl-btn:disabled{opacity:.5;cursor:default}
    .bl-btn.primary{background:#2f6fd0;border-color:#3f86ee}
    .bl-kv{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;font-size:13px;margin-top:8px}
    .bl-kv b{opacity:.6;font-weight:500}
    .bl-pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:12px;background:rgba(255,255,255,.10)}
    .bl-ok{color:#7ee2b8}
    .bl-warn{color:#ffcf7a}
    .bl-bad{color:#ff9d9d}
    .bl-pre{margin-top:10px;padding:10px;border-radius:9px;background:rgba(0,0,0,.28);font-size:12px;line-height:1.55;white-space:pre-wrap;max-height:220px;overflow:auto}
    .bl-note{margin-top:8px;font-size:12px;opacity:.72}
    `;

    function Card({ title, sub, children }) {
      return h('div', { className: 'bl-card' },
        h('h3', null, title),
        sub ? h('p', { className: 'bl-sub' }, sub) : null,
        children);
    }

// 第二部分 UI 片段：主题池 / 候选 / 手账 / 人格 / 问题
// 由构建脚本插入 client.js 的 SettingsPage 内

    function Chip({ on, children, onClick }) {
      return h('button', {
        className: 'bl-btn' + (on ? ' primary' : ''),
        style: { padding: '6px 10px', fontSize: '12px' },
        onClick,
      }, children);
    }

    function SettingsPage() {
      const [history, setHistory] = useState(null);
      const [account, setAccount] = useState(null);
      const [sessdata, setSessdata] = useState('');
      const [busy, setBusy] = useState('');
      const [msg, setMsg] = useState(null);
      const [qr, setQr] = useState(null);
      const [qrState, setQrState] = useState('');
      const [fun, setFun] = useState(null);

      const refresh = useCallback(async () => {
        setBusy('load');
        try {
          const r = await fetch(`${API}/status`);
          const j = await r.json();
          setHistory(j.history || null);
          setAccount(j.account || null);
          try {
            const f = await fetch(`${API}/fun`).then(x => x.json());
            setFun(f && !Array.isArray(f) ? f : null);
          } catch { /* 忽略 */ }
        } catch (e) {
          setMsg({ kind: 'bad', text: String(e?.message ?? e) });
        } finally {
          setBusy('');
        }
      }, []);

      useEffect(() => { refresh(); }, [refresh]);
      // 每 20 秒刷新刷B站状态（本地模型是否在跑），页面隐藏时不轮询
      useEffect(() => {
        const tick = () => {
          if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return;
          fetch(API + '/fun').then(r => r.json()).then(f => {
            if (f && !Array.isArray(f)) setFun(f);
          }).catch(() => {});
        };
        const id = setInterval(tick, 20000);
        const onVis = () => { if (document.visibilityState === 'visible') tick(); };
        document.addEventListener('visibilitychange', onVis);
        return () => { clearInterval(id); document.removeEventListener('visibilitychange', onVis); };
      }, []);

      const startQr = async () => {
        setQrState('start');
        setQr({ ts: Date.now() });
        try {
          const r = await fetch(`${API}/qr/start`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
          const j = await r.json();
          if (!j.ok) { setQrState('fail'); setMsg({ kind: 'bad', text: j.message || T.qrFail }); return; }
          if (j.png) setQr({ png: j.png });
          setQrState('waiting');
          const started = Date.now();
          const tick = async () => {
            const rr = await fetch(`${API}/qr/poll`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
            const jj = await rr.json();
            if (jj.code === 0 || jj.saved) {
              setQrState('done');
              setMsg({ kind: 'ok', text: `${T.qrDone}${jj.who?.uname ? '：' + jj.who.uname : ''}` });
              await refresh();
              return;
            }
            if (Date.now() - started > 120_000) { setQrState('fail'); setMsg({ kind: 'bad', text: T.qrFail }); return; }
            setTimeout(tick, 2500);
          };
          setTimeout(tick, 2500);
        } catch (e) {
          setQrState('fail');
          setMsg({ kind: 'bad', text: String(e?.message ?? e) });
        }
      };

      const post = async (path, body, label) => {
        setBusy(label);
        setMsg(null);
        try {
          const r = await fetch(`${API}${path}`, {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify(body || {}),
          });
          const j = await r.json();
          setMsg({ kind: j.ok ? 'ok' : 'bad', text: j.message || (j.ok ? T.saveOk : T.err) });
          await refresh();
        } catch (e) {
          setMsg({ kind: 'bad', text: String(e?.message ?? e) });
        } finally {
          setBusy('');
        }
      };

      const recent = history?.recent || [];
      const stopFun = async () => {
        setBusy('fun');
        try {
          await fetch(`${API}/fun/stop`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
          setMsg({ kind: 'ok', text: '已停刷B站，本地模型已关闭，电脑归你' });
          await refresh();
        } finally { setBusy(''); }
      };

      return h('div', { className: 'bl-wrap' },
        h(Card, { title: T.title, sub: T.sub },
          h('div', { className: 'bl-row' },
            h('span', { className: `bl-pill ${account?.isLogin ? 'bl-ok' : 'bl-bad'}` },
              account?.isLogin ? `已登录：${account.uname}` : '未登录'),
            h('button', { className: 'bl-btn', onClick: refresh, disabled: !!busy },
              busy === 'load' ? T.loading : T.refresh))),

        h(Card, { title: T.account, sub: T.accountHint },
          h('div', { className: 'bl-kv' },
            h('b', null, '状态'),
            h('span', { className: account?.isLogin ? 'bl-ok' : 'bl-bad' },
              account?.isLogin ? `${T.loggedIn}：${account.uname}（UID ${account.mid}，Lv${account.level}）` : T.notLoggedIn)),
          h('div', { className: 'bl-row' },
            h('input', {
              className: 'bl-input', type: 'password', placeholder: T.sessdataPh,
              value: sessdata, onChange: e => setSessdata(e.target.value),
            }),
            h('button', {
              className: 'bl-btn primary', disabled: !!busy || !sessdata.trim(),
              onClick: () => post('/login', { sessdata: sessdata.trim() }, 'login'),
            }, busy === 'login' ? '…' : T.login),
            h('button', {
              className: 'bl-btn', disabled: !!busy,
              onClick: () => post('/login', { fromBrowser: 'edge' }, 'browser'),
            }, busy === 'browser' ? '…' : T.fromBrowser),
            h('button', {
              className: 'bl-btn primary', disabled: qrState === 'waiting',
              onClick: startQr,
            }, T.qrLogin)),
          qr ? h('div', { className: 'bl-row', style: { alignItems: 'flex-start', gap: '14px' } },
            h('img', {
              src: qr.png || `${API}/qr/png?ts=${qr.ts}`, alt: 'B站登录二维码',
              style: { width: '168px', height: '168px', borderRadius: '10px', background: '#fff', padding: '6px' },
            }),
            h('div', null,
              h('div', { className: 'bl-note' }, T.qrHint),
              h('div', { className: 'bl-note' + (qrState === 'done' ? ' bl-ok' : '') },
                qrState === 'waiting' ? T.qrWait : qrState === 'done' ? T.qrDone : ''))) : null,
          msg ? h('div', { className: 'bl-note ' + (msg.kind === 'ok' ? 'bl-ok' : 'bl-bad') }, msg.text) : null),

        h(Card, { title: '学习历史', sub: '学完一个视频按宿主账单结算真实花销；本地模型记 0。' },
          h('div', { className: 'bl-kv' },
            h('b', null, '今天'), h('span', null, `${history?.videos_today ?? 0} 个`),
            h('b', null, '花销'), h('span', null, `今天 ¥${Number(history?.rmb_today ?? 0).toFixed(4)}（累计 ¥${Number(history?.rmb_total ?? 0).toFixed(4)}）`)),
          recent.length === 0
            ? h('div', { className: 'bl-note' }, '还没有学习记录')
            : h('div', { className: 'bl-pre' }, recent.map(r =>
                `${r.at?.slice(5, 16) || ''}  ${r.bvid}  ${(r.track || '').padEnd(10)} ${String(r.minutes ?? 0).padStart(4)}分钟  ¥${Number(r.cost).toFixed(4)}  ${r.title?.slice(0, 20) || ''}`
              ).join('\n'))),

        h(Card, { title: '刷B站（本地模型，不花钱）',
          sub: '什么时候刷由我自己判断；你在打游戏（显存 > 4GB）或正在用电脑时，我会自动延后，等你闲下来再刷。' },
          h('div', { className: 'bl-kv' },
            h('b', null, '本地 Bonsai'), h('span', null, fun?.engine ? '开着' : '关着'),
            h('b', null, '状态'), h('span', null, fun?.running ? '正在刷' : (fun?.stopped_by_user ? '已停（你要用电脑）' : (fun?.hint || '待命'))),
            h('b', null, '已刷轮次'), h('span', null, String(fun?.rounds ?? 0))),
          h('div', { className: 'bl-row' },
            h('button', { className: 'bl-btn primary', onClick: stopFun, disabled: !!busy },
              busy === 'fun' ? '…' : '我要用电脑')),
          h('div', { className: 'bl-note' }, '刷到的梗存进 B站梗/memes.jsonl，封面进表情包库。')),
      );
    }

    function apply(ctx) {
      ctx.effect(() => {
        const style = document.createElement('style');
        style.setAttribute('data-plugin', 'dsh-bilibili');
        style.textContent = CSS;
        document.head.appendChild(style);
        return () => style.remove();
      }, 'dsh-bilibili: styles');

      ctx.slots.inject('settings.section', () => ctx.slots.register({
        name: 'settings.section',
        id: 'bilibili',
        order: 44,
        label: () => T.nav,
      }, () => h(SettingsPage)));
    }

    exports.apply = apply;
    exports.inject = inject;
    exports.name = 'dsh-bilibili';
    return module.exports;
  },
});
