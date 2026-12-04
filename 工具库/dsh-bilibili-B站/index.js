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
      description: 'B站概览：账号登录状态、今天学了几个视频、累计花销、最近学过什么（已无「碗数/额度」概念）。',
      parameters: {},
      async run() {
        const who = tryJson((await runCli(['whoami'], 30_000)).out) || {};
        const hist = tryJson((await runCli(['learn', 'history'], 30_000)).out) || {};
        return { ok: true, account: who, history: hist };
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
        return { ok: r.ok, data: tryJson(r.out), text: r.out || r.err };
      },
    },
    {
      name: 'bili_learn',
      description: 'B站学习事件：自己挑 5 分钟以上的长视频看 → 三轨取稿（A1 平台字幕 → A2 官方 AI 文字 → A3 本地 whisper）→ 写六字段手账 → 结算。没有额度、没有主题池，选什么由我决定。',
      parameters: {
        action: { type: 'string', required: true,
          enum: ['search', 'read', 'journal', 'start', 'finish', 'history', 'status', 'frames'],
          description: 'search 搜视频 / read 取稿 / journal 写手账 / start 开学习会话 / finish 结算 / history 学习历史 / status 进行中会话 / frames 抽帧。' },
        keyword: { type: 'string', description: 'search 用：关键词（可带「5分钟以上」这类描述）。' },
        limit: { type: 'number', description: 'search 返回条数，默认 10。' },
        target: { type: 'string', description: 'read/journal/frames 用：BV 号或链接。' },
        asr: { type: 'boolean', description: 'read：没有字幕时是否用本地 whisper 转写（默认 true）。' },
        count: { type: 'number', description: 'frames：抽几张，默认 8。' },
        encounter: { type: 'string', description: 'journal：遇见（事实）' },
        inference: { type: 'string', description: 'journal：推断（我的理解，可能错）' },
        revision: { type: 'string', description: 'journal：修正（推翻了什么）' },
        missing: { type: 'string', description: 'journal：缺失（我没看到什么）' },
        nextResponse: { type: 'string', description: 'journal：下次怎么回应' },
        authorView: { type: 'string', description: 'journal：作者观点' },
      },
      async run(a = {}) {
        const action = String(a.action || '');
        let args = [];
        if (action === 'search') args = ['search', String(a.keyword || ''), '--limit', String(a.limit || 10)];
        else if (action === 'read') {
          args = ['read', String(a.target || '')];
          if (a.asr !== false) args.push('--asr');
        } else if (action === 'journal') {
          args = ['journal', '--bvid', String(a.target || ''),
            '--encounter', String(a.encounter || ''), '--inference', String(a.inference || ''),
            '--revision', String(a.revision || ''), '--missing', String(a.missing || ''),
            '--next-response', String(a.nextResponse || ''), '--author-view', String(a.authorView || '')];
        } else if (action === 'start') args = ['learn', 'start', String(a.target || '')];
        else if (action === 'finish') args = ['learn', 'finish'];
        else if (action === 'history') args = ['learn', 'history'];
        else if (action === 'status') args = ['learn', 'status'];
        else if (action === 'frames') args = ['frames', String(a.target || ''), '--count', String(a.count || 8)];
        else return { ok: false, message: `未知 action：${action}` };
        const r = await runCli(args, 900_000);
        return { ok: r.ok, text: r.out || r.err, data: tryJson(r.out) };
      },
    },
    {
      name: 'bili_fun',
      description: '刷B站事件：用本地 Bonsai 刷 5 分钟内短视频、遇到梗就收藏（不花钱）。什么时候刷由我自己决定；如果用户正在打游戏（显存 >4GB）或正在用电脑，会自动延后。action: status / round / stop。',
      parameters: {
        action: { type: 'string', required: true, enum: ['status', 'round', 'stop'],
          description: 'status 看状态与延后原因；round 刷一轮；stop 立刻停并关本地模型（用户要用电脑）。' },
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
        const hist = tryJson((await runCli(['learn', 'history'], 30_000)).out) || {};
        const who = tryJson((await runCli(['whoami'], 30_000)).out) || {};
        return send(200, { history: hist, account: who });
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
      if (route === '/journal' && method === 'POST') {
        const b = await readBody();
        const r = await runCli(['journal', '--bvid', String(b.bvid || ''),
          '--encounter', String(b.encounter || ''), '--inference', String(b.inference || ''),
          '--revision', String(b.revision || ''), '--missing', String(b.missing || ''),
          '--next-response', String(b.nextResponse || ''), '--author-view', String(b.authorView || '')], 60_000);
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
