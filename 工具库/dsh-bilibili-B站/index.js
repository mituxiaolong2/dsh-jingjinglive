/**
 * dsh-bililearn（B站内容学习）—— 插件入口（2026-11-15 第一部分）
 *
 * 只做两件事：
 *   ① 注册 5 个工具（状态 / 登录 / 搜索 / 取稿 / 额度）
 *   ② 暴露 /api/bililearn/* 给设置面板（登录、额度按钮、状态）
 *
 * 真正的活都交给 `bililearn.py`：Python 那边能跑 yt-dlp、whisper、WBI 签名，
 * 这里只做"翻译"，不在 JS 里重写一遍。
 */
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { defineToolCompat } from './define-tool.js';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const execFileAsync = promisify(execFile);

export const inject = ['tools'];

/** 项目目录（与 plugin 同目录）。必须用 fileURLToPath：中文路径在 pathname 里是百分号编码的 */
const HERE = dirname(fileURLToPath(import.meta.url));
const CLI = join(HERE, 'bililearn.py');

const ROUTE_PREFIX = '/api/bililearn';

/** 跑 python CLI，返回 stdout/stderr；失败也返回文本（由调用方判断）。 */
async function runCli(args, timeout = 120_000) {
  try {
    const { stdout, stderr } = await execFileAsync('python', ['-X', 'utf8', CLI, ...args],
      { timeout, windowsHide: true, maxBuffer: 8 * 1024 * 1024 });
    return { ok: true, out: (stdout || '').trim(), err: (stderr || '').trim() };
  } catch (e) {
    return { ok: false, out: (e?.stdout || '').trim(), err: (e?.stderr || String(e?.message || e)).trim() };
  }
}

/** 把 CLI 的 JSON 输出解析出来（失败给 null）。 */
function tryJson(text) {
  try { return JSON.parse(text); } catch { return null; }
}

export async function apply(ctx) {
  const log = (msg) => { try { ctx?.logger?.info?.(`[bililearn] ${msg}`); } catch { /* 忽略 */ } };

  // ── 工具 ────────────────────────────────────────────────────────────────
  const tools = [
    {
      name: 'bili_status',
      description: 'B站内容学习的总状态：账号、碗数（1 碗=1 个视频，每天送 1 碗，每天最多 3 个）、今日已学、累计花掉的人民币、最近学习历史。',
      parameters: {
        model: { type: 'string', enum: ['api', 'local'], description: 'api（按碗）/ local（本地模型无限）。默认 api。' },
      },
      async run({ model = 'api' } = {}) {
        const r = await runCli(['quota', 'status', '--model', model], 30_000);
        return tryJson(r.out) || { ok: false, raw: r.out, err: r.err };
      },
    },
    {
      name: 'bili_login',
      description: 'B站账号登录：生成扫码二维码（推荐，绕开浏览器 Cookie 加密），或直接用 SESSDATA。登录后才能拿字幕 A1 与官方 AI 文字 A2。',
      parameters: {
        qr: { type: 'boolean', description: '生成扫码登录二维码（之后用 bili_login 再调用一次 poll 查询结果）。' },
        poll: { type: 'boolean', description: '查询扫码结果；成功会自动保存登录态。' },
        sessdata: { type: 'string', description: '直接给 SESSDATA 值。' },
      },
      async run({ qr = false, poll = false, sessdata = '' } = {}) {
        const args = ['login'];
        if (qr) args.push('--qr');
        else if (poll) args.push('--qr-poll');
        else if (sessdata) args.push('--sessdata', String(sessdata));
        const r = await runCli(args, 120_000);
        const j = tryJson(r.out);
        return { ok: r.ok, data: j, text: r.out || r.err };
      },
    },
    {
      name: 'bili_learn',
      description: '学习一个 B站视频（一条龙）：topics 看主题池 / refresh 刷候选 / pool 列候选 / pick 选片 / read 三轨取稿 / journal 写六字段手账 / persona 留一句认识 / question 给我留个问题。',
      parameters: {
        action: { type: 'string', required: true,
          enum: ['topics', 'set-topics', 'refresh', 'pool', 'pick', 'read', 'journal', 'persona', 'question', 'questions'],
          description: '要做哪一步。' },
        keys: { type: 'string', description: 'set-topics 用：逗号分隔的主题键（ai,code,science,human,society,exam,product,money,life,art）。' },
        target: { type: 'string', description: 'read/pick/journal/question 用的 BV 号或链接。' },
        encounter: { type: 'string', description: 'journal：遇见（事实）' },
        inference: { type: 'string', description: 'journal：推断（我的理解，可能错）' },
        revision: { type: 'string', description: 'journal：修正（推翻了什么）' },
        missing: { type: 'string', description: 'journal：缺失（我没看到什么）' },
        nextResponse: { type: 'string', description: 'journal：下次怎么回应' },
        authorView: { type: 'string', description: 'journal：作者观点' },
        line: { type: 'string', description: 'persona：想留下的一句认识' },
        text: { type: 'string', description: 'question：想问你的问题' },
      },
      async run(a = {}) {
        const action = String(a.action || '');
        let args = [];
        if (action === 'topics') args = ['topics', 'get'];
        else if (action === 'set-topics') args = ['topics', 'set', '--keys', String(a.keys || '')];
        else if (action === 'refresh') args = ['pool', 'refresh'];
        else if (action === 'pool') args = ['pool', 'list'];
        else if (action === 'pick') args = ['pool', 'pick', '--bvid', String(a.target || '')];
        else if (action === 'read') args = ['read', String(a.target || ''), '--asr'];
        else if (action === 'journal') args = ['journal', '--bvid', String(a.target || ''),
          '--encounter', String(a.encounter || ''), '--inference', String(a.inference || ''),
          '--revision', String(a.revision || ''), '--missing', String(a.missing || ''),
          '--next-response', String(a.nextResponse || ''), '--author-view', String(a.authorView || '')];
        else if (action === 'persona') args = ['persona', '--line', String(a.line || ''), '--source', String(a.target || '')];
        else if (action === 'question') args = ['question', 'add', '--bvid', String(a.target || ''), '--text', String(a.text || '')];
        else if (action === 'questions') args = ['question', 'list'];
        else return { ok: false, message: `未知 action：${action}` };
        const r = await runCli(args, 900_000);
        return { ok: r.ok, text: r.out || r.err };
      },
    },
    {
      name: 'bili_fun',
      description: '刷 B站（第三部分，用本地 Bonsai，不花钱）：只在电脑空闲（20 分钟没键鼠操作）时刷 5 分钟内短视频，遇到梗就解读收藏；用户要用电脑时一键停并关本地模型。action: status / round / stop。',
      parameters: {
        action: { type: 'string', required: true, enum: ['status', 'round', 'stop'],
          description: 'status 看状态；round 刷一轮；stop 停刷并关闭本地模型。' },
      },
      async run({ action = 'status' } = {}) {
        const args = action === 'round' ? ['loop', '--once'] : (action === 'stop' ? ['stop'] : ['status']);
        const r = await execFileAsync('python', ['-X', 'utf8', join(HERE, 'fun.py'), ...args],
          { timeout: 900_000, windowsHide: true, maxBuffer: 4 * 1024 * 1024 }).catch(e => ({
            stdout: e?.stdout || '', stderr: String(e?.message || e) }));
        return { ok: true, text: ((r.stdout || '') + (r.stderr || '')).trim() };
      },
    },
  ];

  for (const t of tools) {
    try {
      ctx.tools.register(defineToolCompat(t));
    } catch (e) {
      log(`注册 ${t.name} 失败：${e?.message ?? e}`);
    }
  }

  // ── 设置面板接口 ──────────────────────────────────────────────────────────
  try {
    if (typeof ctx?.inject === 'function') {
      ctx.inject(['webServer'], (scoped) => {
        scoped.effect(() => scoped.webServer.register({
          kind: 'prefix',
          path: ROUTE_PREFIX,
          handler: (req, res) => handle(req, res),
        }), 'dsh-bililearn: settings routes');
      });
    }
  } catch (e) {
    log(`设置接口没挂上：${e?.message ?? e}`);
  }

  async function handle(req, res) {
    const url = new URL(req.url ?? '/', 'http://localhost');
    const route = url.pathname.startsWith(ROUTE_PREFIX)
      ? url.pathname.slice(ROUTE_PREFIX.length) : url.pathname;
    const method = String(req.method ?? 'GET').toUpperCase();
    const send = (code, body) => {
      const text = JSON.stringify(body);
      res.statusCode = code;
      res.setHeader('content-type', 'application/json; charset=utf-8');
      res.end(text);
    };
    const readBody = () => new Promise((resolve) => {
      let buf = '';
      req.on('data', (c) => { buf += c; });
      req.on('end', () => { try { resolve(JSON.parse(buf || '{}')); } catch { resolve({}); } });
      req.on('error', () => resolve({}));
    });

    try {
      if (route === '/status' && (method === 'GET' || method === 'HEAD')) {
        const model = url.searchParams.get('model') || 'api';
        const r = await runCli(['quota', 'status', '--model', model], 30_000);
        const st = tryJson(r.out) || {};
        const who = tryJson((await runCli(['whoami'], 30_000)).out) || {};
        return send(200, { status: st, account: who });
      }
      if (route === '/login' && method === 'POST') {
        const body = await readBody();
        const args = ['login'];
        if (body.sessdata) args.push('--sessdata', String(body.sessdata));
        if (body.fromBrowser) args.push('--from-browser', String(body.fromBrowser));
        const r = await runCli(args, 180_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/qr/start' && method === 'POST') {
        const r = await runCli(['login', '--qr'], 60_000);
        const j = tryJson(r.out) || {};
        let dataUrl = '';
        try {
          const { readFileSync } = await import('node:fs');
          const png = join(process.env.USERPROFILE || '', '.dsh', 'bililearn', 'qr.png');
          dataUrl = 'data:image/png;base64,' + readFileSync(png).toString('base64');
        } catch { dataUrl = ''; }
        return send(200, {
          ok: r.ok, key: j.key, url: j.url, png: dataUrl,
          message: j.url ? '用 B站 App 扫码，扫完在手机上点「确认登录」' : (r.out || r.err),
        });
      }
      if (route === '/qr/png' && method === 'GET') {
        const png = join(process.env.USERPROFILE || '', '.dsh', 'bililearn', 'qr.png');
        try {
          const { readFileSync } = await import('node:fs');
          const buf = readFileSync(png);
          res.statusCode = 200;
          res.setHeader('content-type', 'image/png');
          res.setHeader('cache-control', 'no-store');
          return res.end(buf);
        } catch {
          return send(404, { ok: false, message: '还没有二维码' });
        }
      }
      if (route === '/qr/poll' && method === 'POST') {
        const r = await runCli(['login', '--qr-poll'], 60_000);
        const j = tryJson(r.out) || {};
        return send(200, { ok: r.ok, code: j.code, saved: j.saved, who: j.who, message: j.message || (r.out || r.err) });
      }
      if (route === '/topics' && (method === 'GET' || method === 'HEAD')) {
        const r = await runCli(['topics', 'get'], 30_000);
        return send(200, tryJson(r.out) || { ok: false });
      }
      if (route === '/topics' && method === 'POST') {
        const body = await readBody();
        const keys = Array.isArray(body.keys) ? body.keys.join(',') : String(body.keys || '');
        const r = await runCli(['topics', 'set', '--keys', keys], 30_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/pool' && (method === 'GET' || method === 'HEAD')) {
        const r = await runCli(['pool', 'list'], 60_000);
        return send(200, { ok: r.ok, text: r.out || '' });
      }
      if (route === '/pool' && method === 'POST') {
        const body = await readBody();
        if (body.action === 'pick') {
          const r = await runCli(['pool', 'pick', '--bvid', String(body.bvid || '')], 30_000);
          return send(200, { ok: r.ok, message: r.out || r.err });
        }
        const r = await runCli(['pool', 'refresh'], 180_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/journal' && method === 'POST') {
        const b = await readBody();
        const r = await runCli(['journal', '--bvid', String(b.bvid || ''),
          '--encounter', String(b.encounter || ''), '--inference', String(b.inference || ''),
          '--revision', String(b.revision || ''), '--missing', String(b.missing || ''),
          '--next-response', String(b.nextResponse || ''), '--author-view', String(b.authorView || '')], 60_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/persona' && method === 'POST') {
        const b = await readBody();
        const r = await runCli(['persona', '--line', String(b.line || ''), '--source', String(b.bvid || '')], 30_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/questions' && (method === 'GET' || method === 'HEAD')) {
        const r = await runCli(['question', 'list'], 30_000);
        return send(200, tryJson(r.out) || { ok: false });
      }
      if (route === '/questions' && method === 'POST') {
        const b = await readBody();
        const r = await runCli(['question', 'add', '--bvid', String(b.bvid || ''),
          '--text', String(b.text || '')], 30_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/fun' && (method === 'GET' || method === 'HEAD')) {
        const r = await execFileAsync('python', ['-X', 'utf8', join(HERE, 'fun.py'), 'status'],
          { timeout: 60_000, windowsHide: true }).catch(e => ({ stdout: e?.stdout || '' }));
        return send(200, tryJson((r.stdout || '').trim()) || { ok: false });
      }
      if (route === '/fun/stop' && method === 'POST') {
        const r = await execFileAsync('python', ['-X', 'utf8', join(HERE, 'fun.py'), 'stop'],
          { timeout: 120_000, windowsHide: true }).catch(e => ({ stdout: e?.stdout || '' }));
        return send(200, tryJson((r.stdout || '').trim()) || { ok: true });
      }
      if (route === '/quota' && method === 'POST') {
        const body = await readBody();
        const tier = ['small', 'big', 'huge'].includes(body.tier) ? body.tier : 'small';
        const r = await runCli(['quota', 'add', '--tier', tier], 30_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      if (route === '/read' && method === 'POST') {
        const body = await readBody();
        if (!body.target) return send(400, { ok: false, message: '缺少 target（BV号/链接）' });
        const args = ['read', String(body.target)];
        if (body.asr !== false) args.push('--asr');
        if (body.model === 'local') args.push('--model', 'local');
        const r = await runCli(args, 900_000);
        return send(200, { ok: r.ok, message: r.out || r.err });
      }
      return send(404, { ok: false, message: `unknown route ${route}` });
    } catch (e) {
      return send(500, { ok: false, message: String(e?.message ?? e) });
    }
  }
}
