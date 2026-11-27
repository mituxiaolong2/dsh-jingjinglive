/**
 * dsh-memory —— 浏览器半身：设置里的一页「记忆体」
 *
 * 三块：
 *  ① 状态：三层记忆文件数、索引条数、最近修改、显存占用
 *  ② 本地模型：启停状态 + 启动/停止按钮（bonsai 27B，游戏时自动延后）
 *  ③ 任务：每天/每周跑的记忆体任务清单
 *
 * 数据全走同源 `/api/memory/*`，模型控制与统计都在 Node/Python 侧，前端只负责显示和触发。
 */
window.__ModuleLoader__.load({
  id: 'dsh-memory',
  factory: (require) => {
    const module = { exports: {} }
    const exports = module.exports
    const React = require('react')
    const { createElement: h, useState, useEffect, useCallback } = React

    const API = '/api/memory'
    const inject = ['slots']

    const T = {
      nav: '记忆体',
      title: '记忆体',
      sub: '三层记忆的状态、定时任务、本地模型开关都在这儿。',
      loading: '读取中…',
      refresh: '刷新',
      files: '记忆文件',
      realtime: '实时层',
      shortEx: '短期层',
      longEx: '长期层',
      meta: '索引条数',
      newest: '最近修改',
      vram: '显存占用',
      model: '本地模型',
      modelName: 'bonsai 27B（本地推理，不花钱）',
      running: '运行中',
      stopped: '已停止',
      starting: '启动中…',
      stopping: '停止中…',
      start: '启动模型',
      stop: '停止模型',
      gameHint: '检测到游戏（显存 >4GB）时会自动延后启动，玩完空闲再拉起。',
      idleHint: '空闲 10 分钟自动停止，平时不占显存。',
      tasks: '记忆体任务',
      tasksHint: '定时任务由 Windows 计划任务/内置调度执行，这里只做展示。',
      failed: '读取失败',
    }

    const S = {
      page: { padding: '4px 2px 24px', fontSize: 13, color: 'inherit' },
      h3: { fontSize: 16, fontWeight: 600, margin: '18px 0 6px' },
      sub: { fontSize: 12, opacity: 0.62, marginBottom: 10, lineHeight: 1.6, color: 'inherit' },
      card: {
        background: 'rgba(128,128,128,0.10)', border: '1px solid rgba(128,128,128,0.24)',
        borderRadius: 12, padding: '14px 16px', marginBottom: 10,
      },
      grid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(132px, 1fr))', gap: 10 },
      stat: { background: 'rgba(128,128,128,0.09)', borderRadius: 10, padding: '10px 12px' },
      statLabel: { fontSize: 11, opacity: 0.6, marginBottom: 4 },
      statValue: { fontSize: 18, fontWeight: 600 },
      row: { display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' },
      dot: (on) => ({
        width: 8, height: 8, borderRadius: 4,
        background: on ? '#10B981' : '#6B7280',
        boxShadow: on ? '0 0 8px #10B98188' : 'none',
        display: 'inline-block', marginRight: 6,
      }),
      btn: (kind) => ({
        border: 'none', borderRadius: 8, padding: '8px 16px', fontSize: 13, fontWeight: 600,
        cursor: 'pointer', color: '#0B1220',
        background: kind === 'stop' ? '#EF4444' : '#3B82F6',
      }),
      table: { width: '100%', borderCollapse: 'collapse', fontSize: 12 },
      th: { textAlign: 'left', padding: '6px 8px', opacity: 0.55, fontWeight: 500 },
      td: { padding: '6px 8px', borderTop: '1px solid rgba(128,128,128,0.20)' },
      mono: { fontFamily: 'Consolas, monospace', opacity: 0.7 },
    }

    async function callJson(path, init) {
      const res = await fetch(API + path, { cache: 'no-store', ...(init || {}) })
      const body = await res.json().catch(() => ({}))
      return body
    }

    function fmtTime(iso) {
      if (!iso) return '—'
      try {
        const d = new Date(iso)
        const pad = (n) => String(n).padStart(2, '0')
        return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
      } catch { return '—' }
    }

    function SettingsPage() {
      const [data, setData] = useState(null)
      const [tasks, setTasks] = useState([])
      const [busy, setBusy] = useState('')
      const [err, setErr] = useState('')

      const load = useCallback(async () => {
        try {
          const [st, tk] = await Promise.all([callJson('/status'), callJson('/tasks')])
          if (st?.ok) setData(st); else setErr(T.failed)
          if (tk?.ok) setTasks(tk.tasks || [])
          setErr('')
        } catch (e) {
          setErr(`${T.failed}：${e?.message ?? e}`)
        }
      }, [])

      useEffect(() => {
        load()
        const timer = setInterval(load, 5000)
        return () => clearInterval(timer)
      }, [load])

      const toggle = async (action) => {
        setBusy(action)
        try {
          const r = await callJson('/model', {
            method: 'POST',
            headers: { 'content-type': 'application/json' },
            body: JSON.stringify({ action }),
          })
          setErr(r?.ok ? '' : (r?.message || '操作失败'))
        } catch (e) {
          setErr(String(e?.message ?? e))
        }
        setBusy('')
        await load()
      }

      const mem = data?.memory || {}
      const model = data?.model || {}
      const running = Boolean(model.running)

      return h('div', { style: S.page },
        h('div', { style: { fontSize: 20, fontWeight: 700, marginBottom: 4 } }, T.title),
        h('div', { style: S.sub }, T.sub),

        err ? h('div', { style: { ...S.card, borderColor: '#EF4444', color: '#DC2626' } }, err) : null,

        h('div', { style: S.h3 }, T.files),
        h('div', { style: S.card },
          h('div', { style: S.grid },
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.realtime),
              h('div', { style: S.statValue }, mem.realtime ?? '—')),
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.shortEx),
              h('div', { style: S.statValue }, mem.shortEx ?? '—')),
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.longEx),
              h('div', { style: S.statValue }, mem.longEx ?? '—')),
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.meta),
              h('div', { style: S.statValue }, mem.metaLines ?? '—')),
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.newest),
              h('div', { style: { ...S.statValue, fontSize: 14 } }, fmtTime(mem.newestIso))),
            h('div', { style: S.stat },
              h('div', { style: S.statLabel }, T.vram),
              h('div', { style: { ...S.statValue, fontSize: 14 } },
                model.vram_used_mb != null ? `${model.vram_used_mb} MB` : '—')),
          )),

        h('div', { style: S.h3 }, T.model),
        h('div', { style: S.card },
          h('div', { style: S.row },
            h('div', { style: { flex: '1 1 260px' } },
              h('div', { style: { fontSize: 13, fontWeight: 600 } },
                h('span', { style: S.dot(running) }), running ? T.running : T.stopped),
              h('div', { style: { fontSize: 11, opacity: 0.6, marginTop: 4 } }, T.modelName)),
            h('button', {
              style: S.btn(running ? 'stop' : 'start'),
              disabled: Boolean(busy),
              onClick: () => toggle(running ? 'stop' : 'start'),
            }, busy ? (busy === 'stop' ? T.stopping : T.starting) : (running ? T.stop : T.start)),
          ),
          h('div', { style: { ...S.sub, marginTop: 10, marginBottom: 0 } },
            model.game_active ? T.gameHint : T.idleHint),
        ),

        h('div', { style: S.h3 }, T.tasks),
        h('div', { style: S.sub }, T.tasksHint),
        h('div', { style: S.card },
          h('table', { style: S.table },
            h('thead', null,
              h('tr', null,
                h('th', { style: S.th }, '任务'),
                h('th', { style: S.th }, '时间'),
                h('th', { style: S.th }, '脚本'))),
            h('tbody', null,
              tasks.map((t, i) => h('tr', { key: `${t.name}-${i}` },
                h('td', { style: S.td }, t.name),
                h('td', { style: S.td }, t.when),
                h('td', { style: { ...S.td, ...S.mono } }, t.script)))))),
      )
    }

    function apply(ctx) {
      ctx.slots.inject('settings.section', () => ctx.slots.register({
        name: 'settings.section',
        id: 'memory',
        order: 46,
        label: () => T.nav,
      }, () => h(SettingsPage)))
    }

    exports.apply = apply
    exports.inject = inject
    exports.name = 'dsh-memory'
    return module.exports
  },
})
