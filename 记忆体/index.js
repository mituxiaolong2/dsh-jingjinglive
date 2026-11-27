/**
 * dsh-memory —— 服务端半身
 *
 * 职责：把记忆体状态与本地模型开关暴露成同源接口，给设置里的「记忆体」页用。
 *   GET  /api/memory/status   记忆文件分层计数 / 索引条数 / 显存 / 模型状态
 *   GET  /api/memory/tasks    任务清单（名称、时间、脚本）
 *   POST /api/memory/model    动作：start | stop
 *
 * 模型控制统一走 model_gate.py（按需拉起 + 空闲回收 + 游戏避让），这里不重复实现。
 */
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const NAME = 'dsh-memory'
const ROUTE_PREFIX = '/api/memory'
const TOOLS_DIR = path.resolve('E:/DSH_work/5.插件/dsh-jingjinglive-鲸鲸生活/记忆体/src')
const GATE = path.join(TOOLS_DIR, 'model_gate.py')
const MEM_DIR = path.join(os.homedir(), '.dsh', 'memory')
// 2026-11-21：默认用 pythonw（GUI 子系统）——用 python 会在点"体检"时闪一个黑窗
const PY = process.env.DSH_MEMORY_PY || 'pythonw'

function log(msg) {
  console.log(`[${NAME}] ${msg}`)
}

function runPy(args, timeoutMs = 120000) {
  return new Promise((resolve) => {
    let out = ''
    let err = ''
    let child
    try {
      child = spawn(PY, ['-X', 'utf8', GATE, ...args], { windowsHide: true })
    } catch (e) {
      resolve({ ok: false, out: '', err: String(e?.message ?? e) })
      return
    }
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
    }, timeoutMs)
    child.stdout?.on('data', (d) => { out += String(d) })
    child.stderr?.on('data', (d) => { err += String(d) })
    child.on('close', (code) => {
      clearTimeout(timer)
      resolve({ ok: code === 0, code, out, err })
    })
    child.on('error', (e) => {
      clearTimeout(timer)
      resolve({ ok: false, out, err: String(e?.message ?? e) })
    })
  })
}

function memStats() {
  const stats = { realtime: 0, shortEx: 0, longEx: 0, other: 0, newest: null, metaLines: 0 }
  if (!fs.existsSync(MEM_DIR)) return stats
  for (const name of fs.readdirSync(MEM_DIR)) {
    if (!name.endsWith('.md')) continue
    const n = Number.parseInt(name.slice(0, 2), 10)
    if (Number.isNaN(n)) { stats.other += 1; continue }
    if (n === 0 || n === 11) stats.realtime += 1
    else if (n >= 20 && n <= 52) stats.shortEx += 1
    else if (n >= 70) stats.longEx += 1
    else stats.other += 1
    try {
      const mt = fs.statSync(path.join(MEM_DIR, name)).mtimeMs
      if (!stats.newest || mt > stats.newest) stats.newest = mt
    } catch { /* ignore */ }
  }
  const meta = path.join(MEM_DIR, '.meta.jsonl')
  if (fs.existsSync(meta)) {
    try {
      stats.metaLines = fs.readFileSync(meta, 'utf8').split('\n').filter(Boolean).length
    } catch { /* ignore */ }
  }
  return stats
}

const TASKS = [
  { name: '近三天摘要', when: '每天 23:30', script: 'session_digest.py' },
  { name: '会话归档', when: '每天 12:55', script: 'session_archive.py' },
  { name: '镜像备份', when: '每天 12:30', script: 'dsh-memory-backup.py' },
  { name: '全量备份', when: '每天 12:50', script: 'whale_backup.py' },
  { name: '记忆周检', when: '周日 13:00', script: 'memory_scheduler.py --weekly' },
  { name: '月复盘', when: '每月 1 号 13:05', script: 'memory_scheduler.py --monthly' },
  { name: '模型空闲回收', when: '每 5 分钟', script: 'model_gate.py watchdog' },
]

async function statusPayload() {
  const r = await runPy(['status'], 30000)
  let gate = {}
  try { gate = JSON.parse(r.out) } catch { /* ignore */ }
  const ms = memStats()
  return {
    ok: true,
    memory: { ...ms, newestIso: ms.newest ? new Date(ms.newest).toISOString() : null },
    model: gate,
  }
}

function json(res, code, body) {
  const data = JSON.stringify(body)
  res.writeHead(code, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(data)
}

async function handle(req, res) {
  const url = new URL(req.url ?? '/', 'http://localhost')
  const route = url.pathname.startsWith(ROUTE_PREFIX)
    ? url.pathname.slice(ROUTE_PREFIX.length)
    : url.pathname
  const method = String(req.method ?? 'GET').toUpperCase()

  if ((route === '/status' || route === '') && (method === 'GET' || method === 'HEAD')) {
    return json(res, 200, await statusPayload())
  }
  if (route === '/tasks' && method === 'GET') {
    return json(res, 200, { ok: true, tasks: TASKS })
  }
  if (route === '/model' && method === 'POST') {
    let body = ''
    await new Promise((resolve) => {
      req.on('data', (d) => { body += String(d) })
      req.on('end', resolve)
    })
    let action = 'start'
    try { action = JSON.parse(body || '{}').action || 'start' } catch { /* ignore */ }
    const args = action === 'stop' ? ['stop'] : (action === 'resume' ? ['ensure'] : ['ensure'])
    const r = await runPy(args, 180000)
    const msg = (r.out || r.err || '').trim().split('\n').filter(Boolean).pop() || ''
    return json(res, r.ok ? 200 : 500, { ok: r.ok, message: msg, action })
  }
  return json(res, 404, { ok: false, message: 'not found' })
}

export function apply(ctx) {
  try {
    if (typeof ctx?.inject === 'function') {
      ctx.inject(['webServer'], (scoped) => {
        scoped.effect(() => scoped.webServer.register({
          kind: 'prefix',
          path: ROUTE_PREFIX,
          handler: (req, res) => handle(req, res),
        }), `${NAME}: memory routes`)
      })
      log('记忆体接口已挂载：/api/memory/*')
    }
  } catch (e) {
    log(`接口没挂上：${e?.message ?? e}`)
  }
}

export const inject = ['tools']
export const name = 'dsh-memory'
