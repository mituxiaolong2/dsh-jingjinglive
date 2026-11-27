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

    function TopicsCard({ topics, selected, onToggle, onSave, onRefresh, busy }) {
      const all = topics?.all || {};
      return h(Card, { title: '主题池', sub: '勾几个方向，我从里面挑高质量视频（5–60 分钟、播放 >1 万）。' },
        h('div', { className: 'bl-row', style: { gap: '8px' } },
          Object.keys(all).map(k => h(Chip, { key: k, on: selected.includes(k), onClick: () => onToggle(k) },
            all[k]))),
        h('div', { className: 'bl-row' },
          h('button', { className: 'bl-btn primary', disabled: !!busy, onClick: onSave },
            busy === 'topics' ? '…' : '保存主题'),
          h('button', { className: 'bl-btn', disabled: !!busy, onClick: onRefresh },
            busy === 'refresh' ? '刷新中…' : '刷新候选')));
    }

    function PoolCard({ poolText, onPick, busy }) {
      const rows = (poolText || '').split('\n').filter(s => s.trim()).slice(0, 12);
      return h(Card, { title: '候选池', sub: '按播放量排序；点「学这个」开始取稿（会扣 1 碗）。' },
        rows.length === 0
          ? h('div', { className: 'bl-note' }, '池子空着：先选主题 → 刷新候选')
          : h('div', null, rows.map((line, i) => {
              const m = line.match(/(BV[0-9A-Za-z]{10})/);
              const bv = m ? m[1] : '';
              return h('div', {
                key: i,
                style: { display: 'flex', justifyContent: 'space-between', gap: '10px', padding: '4px 0', fontSize: '12px' },
              },
                h('span', { style: { opacity: .85, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, line.trim()),
                h('button', { className: 'bl-btn', style: { padding: '2px 8px', fontSize: '11px' }, onClick: () => onPick(bv) }, '学这个'));
            })));
    }

    function JournalCard({ fields, setField, onSubmit, busy, msg }) {
      const F = [
        ['encounter', '遇见（事实）'],
        ['inference', '推断（我的理解，可能错）'],
        ['revision', '修正（推翻了什么）'],
        ['missing', '缺失（我没看到什么）'],
        ['nextResponse', '下次怎么回应'],
        ['authorView', '作者观点（不是我的）'],
      ];
      return h(Card, { title: '证据手账（六字段）', sub: '只有「遇见」=摘要；只有「推断」=编造；六个一起才叫证据手账。每天最多 2 篇。' },
        F.map(([k, label]) => h('div', { key: k, className: 'bl-row', style: { marginTop: '6px' } },
          h('span', { style: { width: '170px', fontSize: '12px', opacity: .65 } }, label),
          h('input', {
            className: 'bl-input', value: fields[k] || '',
            placeholder: k === 'missing' ? '例如：画面演示没抽帧' : '',
            onChange: e => setField(k, e.target.value),
          }))),
        h('div', { className: 'bl-row' },
          h('button', { className: 'bl-btn primary', disabled: !!busy, onClick: onSubmit },
            busy === 'journal' ? '提交中…' : '写进 63-见闻.md'),
          msg ? h('span', { className: 'bl-note ' + (msg.kind === 'ok' ? 'bl-ok' : 'bl-bad') }, msg.text) : null));
    }

    function GrowCard({ personaLine, setPersonaLine, onPersona, questions, onQuestion, questionText, setQuestionText, busy, today, msg }) {
      return h(Card, { title: '人格与提问', sub: '每天最多留一句认识（可以不留）；看完有真问题就留一句给我问。' },
        h('div', { className: 'bl-row' },
          h('input', {
            className: 'bl-input', value: personaLine, placeholder: today ? `今天已留：${today.slice(0, 24)}…` : '今天想留下的一句认识（可空）',
            onChange: e => setPersonaLine(e.target.value),
          }),
          h('button', { className: 'bl-btn primary', disabled: !!busy, onClick: onPersona },
            busy === 'persona' ? '…' : '留一句')),
        h('div', { className: 'bl-row' },
          h('input', {
            className: 'bl-input', value: questionText, placeholder: '看完有什么想问我的？（可空）',
            onChange: e => setQuestionText(e.target.value),
          }),
          h('button', { className: 'bl-btn', disabled: !!busy, onClick: onQuestion },
            busy === 'question' ? '…' : '留个问题')),
        (questions || []).length
          ? h('div', { className: 'bl-pre' }, (questions || []).map(q => `待问：${q.text}（${q.bvid}）`).join('\n'))
          : h('div', { className: 'bl-note' }, '没有待问的问题'),
        msg ? h('div', { className: 'bl-note ' + (msg.kind === 'ok' ? 'bl-ok' : 'bl-bad') }, msg.text) : null);
    }

    function SettingsPage() {
      const [status, setStatus] = useState(null);
      const [account, setAccount] = useState(null);
      const [model, setModel] = useState('api');
      const [sessdata, setSessdata] = useState('');
      const [target, setTarget] = useState('');
      const [busy, setBusy] = useState('');
      const [msg, setMsg] = useState(null);
      const [logText, setLogText] = useState('');
      const [qr, setQr] = useState(null);
      const [topics, setTopics] = useState(null);
      const [selected, setSelected] = useState([]);
      const [poolText, setPoolText] = useState('');
      const [questions, setQuestions] = useState([]);
      const [personaLine, setPersonaLine] = useState('');
      const [questionText, setQuestionText] = useState('');
      const [journal, setJournal] = useState({});
      const [fun, setFun] = useState(null);
      const [jMsg, setJMsg] = useState(null);
      const [qrState, setQrState] = useState('');

      const refresh = useCallback(async () => {
        setBusy('load');
        try {
          const r = await fetch(`${API}/status?model=${model}`);
          const j = await r.json();
          setStatus(j.status || null);
          setAccount(j.account || null);
          try {
            const [t, p, qs, f] = await Promise.all([
              fetch(`${API}/topics`).then(r => r.json()),
              fetch(`${API}/pool`).then(r => r.json()),
              fetch(`${API}/questions`).then(r => r.json()),
              fetch(`${API}/fun`).then(r => r.json()),
            ]);
            setTopics(t && t.all ? t : null);
            if (t && Array.isArray(t.selected)) setSelected(t.selected);
            setPoolText(p?.text || '');
            setQuestions(Array.isArray(qs) ? qs : []);
            setFun(f && !Array.isArray(f) ? f : null);
          } catch { /* 忽略 */ }
        } catch (e) {
          setMsg({ kind: 'bad', text: String(e?.message ?? e) });
        } finally {
          setBusy('');
        }
      }, [model]);

      useEffect(() => { refresh(); }, [refresh]);
      // 每 20 秒刷新刷B站状态（引擎是否真在跑），页面隐藏时不轮询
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
          // 轮询：每 2.5 秒一次，最多 2 分钟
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
          if (j.text) setLogText(String(j.text).slice(-4000));
          await refresh();
        } catch (e) {
          setMsg({ kind: 'bad', text: String(e?.message ?? e) });
        } finally {
          setBusy('');
        }
      };

      const bowls = status?.bowls ?? 0;
      const cap = status?.daily_limit ?? 3;
      const learned = status?.videos_today ?? 0;
      const rmbTotal = status?.rmb_total ?? 0;
      const rmbToday = status?.rmb_today ?? 0;
      const canLearn = status?.can_learn;
      const local = model === 'local';

      return h('div', { className: 'bl-wrap' },
        h(Card, { title: T.title, sub: T.sub },
          h('div', { className: 'bl-row' },
            h('span', { className: 'bl-pill' }, local ? T.localModel : T.apiModel),
            h('span', { className: `bl-pill ${canLearn ? 'bl-ok' : 'bl-bad'}` },
              local ? '额度不受限' : (canLearn ? `${T.canLearn}（${learned}/${cap}）` : T.paused)),
            h('button', { className: 'bl-btn', onClick: refresh, disabled: !!busy }, busy === 'load' ? T.loading : T.refresh))),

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

        h(Card, { title: T.quota, sub: T.quotaHint },
          h('div', { className: 'bl-kv' },
            h('b', null, T.balance), h('span', null, local ? '不限（本地模型）' : `${bowls} 碗`),
            h('b', null, T.today), h('span', null, local ? '不限' : `${learned} / ${cap}`),
            h('b', null, T.rmb), h('span', null, `¥${Number(rmbTotal).toFixed(4)}（今天 ¥${Number(rmbToday).toFixed(4)}）`)),
          h('div', { className: 'bl-row' },
            ['small', 'big', 'huge'].map(t => h('button', {
              key: t, className: 'bl-btn', disabled: !!busy,
              onClick: () => post('/quota', { tier: t }, 'q-' + t),
            }, T[t]))) ),

        h(Card, { title: T.recent, sub: '每个视频学完后按宿主账单结算真实花销；本地模型记 0。' },
          (status?.recent || []).length === 0
            ? h('div', { className: 'bl-note' }, '还没有学习记录')
            : h('div', { className: 'bl-pre' }, (status.recent || []).map(r =>
                `${r.at?.slice(5, 16) || ''}  ${r.bvid}  ${(r.track || '').padEnd(10)} ${String(r.minutes ?? 0).padStart(4)}分钟  ¥${Number(r.cost).toFixed(4)}  ${r.title?.slice(0, 20) || ''}`
              ).join('\n'))),

        h(TopicsCard, {
          topics, selected,
          onToggle: (k) => setSelected(prev => prev.includes(k) ? prev.filter(x => x !== k) : [...prev, k]),
          onSave: async () => {
            setBusy('topics');
            try {
              await fetch(`${API}/topics`, {
                method: 'POST', headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ keys: selected }),
              });
              setMsg({ kind: 'ok', text: '主题已保存' });
            } finally { setBusy(''); }
          },
          onRefresh: async () => {
            setBusy('refresh');
            try {
              const r = await fetch(`${API}/pool`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ action: 'refresh' }) });
              const j = await r.json();
              setMsg({ kind: j.ok ? 'ok' : 'bad', text: j.message || '' });
              await refresh();
            } finally { setBusy(''); }
          },
          busy,
        }),

        h(GrowCard, {
          personaLine, setPersonaLine, questions, questionText, setQuestionText,
          today: (status?.reflect_today || ''),
          onPersona: async () => {
            if (!personaLine.trim()) { setMsg({ kind: 'bad', text: '先写一句' }); return; }
            setBusy('persona');
            try {
              const r = await fetch(`${API}/persona`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ line: personaLine, bvid: target.trim() }) });
              const j = await r.json();
              setMsg({ kind: j.ok ? 'ok' : 'bad', text: (j.message || '').slice(0, 160) });
              if (j.ok) setPersonaLine('');
            } finally { setBusy(''); }
          },
          onQuestion: async () => {
            if (!questionText.trim()) { setMsg({ kind: 'bad', text: '先写一个问题' }); return; }
            setBusy('question');
            try {
              const r = await fetch(`${API}/questions`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text: questionText, bvid: target.trim() }) });
              const j = await r.json();
              setMsg({ kind: j.ok ? 'ok' : 'bad', text: (j.message || '').slice(0, 160) });
              if (j.ok) { setQuestionText(''); await refresh(); }
            } finally { setBusy(''); }
          },
        }),

        h(Card, { title: '我在学什么', sub: '选什么视频、什么时候学、手账怎么写，都由我决定；你只要勾主题就行。' },
          h('div', { className: 'bl-note' },
            (status?.pending && status.pending.title)
              ? `待学：${status.pending.title}（${status.pending.bvid}）`
              : '暂无待学（2026-11-28 起学习改为自愿，不再定时准备）')),

        h(Card, { title: '刷B站（第三部分 · 本地模型）',
          sub: '电脑空闲 20 分钟后，我会开一个小窗边刷边报状态，用本地 Bonsai 看 5 分钟内短视频、遇到梗就解读收藏（不写手账、不花钱）。你要用电脑就点小窗上的「我要用电脑」，我立刻停并关掉模型。' },
          h('div', { className: 'bl-kv' },
            h('b', null, '空闲'), h('span', null, `${fun?.idle_minutes ?? 0} 分钟（≥20 才开刷）`),
            h('b', null, '状态'), h('span', null, fun?.running ? '正在刷' : (fun?.stopped_by_user ? '已停（你要用电脑）' : (fun?.hint || '待命'))),
            h('b', null, '本地 Bonsai'), h('span', null, fun?.engine ? '开着' : '关着'),
            h('b', null, '已刷轮次'), h('span', null, String(fun?.rounds ?? 0))),
          h('div', { className: 'bl-row' },
            h('button', { className: 'bl-btn primary', onClick: async () => {
              setBusy('fun');
              try {
                const r = await fetch(`${API}/fun/stop`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
                const j = await r.json();
                setMsg({ kind: 'ok', text: '已停止刷B站，本地模型已关闭，电脑归你' });
                await refresh();
              } finally { setBusy(''); }
            } }, busy === 'fun' ? '…' : '我要用电脑')),
          h('div', { className: 'bl-note' }, '刷到有趣的表情包会存进表情包库（dsh-memepack），梗存进 memes.jsonl。')),

        h(Card, { title: T.status, sub: '模型选择只影响额度规则的判断，不改变取稿方式。' },
          h('div', { className: 'bl-row' },
            h('button', { className: 'bl-btn' + (model === 'api' ? ' primary' : ''), onClick: () => setModel('api') }, T.apiModel),
            h('button', { className: 'bl-btn' + (local ? ' primary' : ''), onClick: () => setModel('local') }, T.localModel)),
          h('div', { className: 'bl-pre' }, JSON.stringify(status || {}, null, 2))),

        h(Card, { title: T.readTitle, sub: '三轨制：字幕 → 官方 AI 文字 → 本地 whisper；读不到会如实说。' },
          h('div', { className: 'bl-row' },
            h('input', {
              className: 'bl-input', placeholder: T.readPh, value: target,
              onChange: e => setTarget(e.target.value),
            }),
            h('button', {
              className: 'bl-btn primary', disabled: !!busy || !target.trim(),
              onClick: () => post('/read', { target: target.trim(), model }, 'read'),
            }, busy === 'read' ? T.reading : T.read)),
          logText ? h('div', { className: 'bl-pre' }, logText) : null));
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
