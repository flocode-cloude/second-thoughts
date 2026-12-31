
/* Stands in for the server: answers the same requests as second_thoughts/web.py, from made-up data in this file */
{
  const made = @@DATA@@
  // The data was made for one fixed day. Move every date so that it ends today at the same time of day
  const noon = s => new Date(s + 'T12:00:00'), text = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  const days = Math.round((new Date().setHours(12, 0, 0, 0) - noon(made.day)) / 864e5)
  const {data, entries} = JSON.parse(JSON.stringify(made).replace(/\d{4}-\d\d-\d\d/g, s => { const d = noon(s); d.setDate(d.getDate() + days); return text(d) }))
  const now = new Date().setHours(15, 50, 0, 0), today = text(new Date())
  data.now = now
  for (const m of data.reports) m.at += now
  for (const c of data.calls) c[0] += now
  const before = {}
  let signedIn = true, count = 0
  const area = id => data.areas.find(b => b.name === id.split('/')[0]), entry = id => area(id).entries.find(e => e.id === id)
  const recount = b => { b.count = b.entries.length; b.sources = {}; for (const e of b.entries) b.sources[e.source] = (b.sources[e.source] || 0) + 1 }
  const own = (id, words, result) => {
    const report = `inbox/${today}-web-view-${String(++count).padStart(8, '0')}`
    data.reports.unshift({id: report, from: 'web-view', at: now, state: 'done', locked: false, source: 'owner', text: words, proof: 'Decided in the web view', quote: '', result, area: id.split('/')[0], direct: true, seconds: null})
    return {report, result}
  }
  const change = f => { const old = JSON.stringify(data), r = f(); before[r.report] = old; return r }
  const answer = {
    '/api/data': () => data,
    '/api/entry': q => entries[q.get('id')],
    '/api/report': q => data.reports.find(m => m.id === q.get('id')),
    '/api/code': () => ({code: '123456'}),
    '/api/sign-in': (q, d) => { signedIn = true; data.me = d.name; data.devices.push({name: d.name, since: today}); return {ok: true} },
    '/api/sign-out': (q, d) => { data.devices = data.devices.filter(g => g.name !== d.name); if (d.name === data.me) signedIn = false; return {ok: true} },
    '/api/settle': (q, d) => change(() => {
      const s = data.disputed.find(x => x.id === d.id), e = entry(d.id), result = [`settled: ${d.id}@${++e.version}`]
      e.state = 'valid'
      if (d.choice === 'new' || d.choice === 'text') Object.assign(e, {statement: d.text || s.counter_statement, source: 'owner', date: today})
      if (d.choice === 'both') { area(d.id).entries.unshift({...e, id: d.id + '-2', version: 1, statement: s.counter_statement, source: 'owner', date: today}); entries[d.id + '-2'] = {text: '', proof: ''}; result.push(`new: ${d.id}-2@1`) }
      data.disputed = data.disputed.filter(x => x !== s); recount(area(d.id))
      return own(d.id, d.text || {old: 'The existing statement is right', new: 'The newly reported statement is right', both: 'Both statements are right'}[d.choice], result)
    }),
    '/api/set-aside': (q, d) => change(() => { const b = area(d.id); b.entries = b.entries.filter(e => e.id !== d.id); recount(b); return own(d.id, 'No longer needed', [`set aside: ${d.id}@${d.version + 1}`]) }),
    '/api/undo': (q, d) => { const old = JSON.parse(before[d.report]); for (const k in data) delete data[k]; Object.assign(data, old); return {undo: true} },
  }
  window.fetch = async (path, options = {}) => {
    const url = new URL(path, 'http://demo.invalid'), body = options.body ? JSON.parse(options.body) : null
    const ok = signedIn || url.pathname === '/api/sign-in', d = ok ? answer[url.pathname](url.searchParams, body) : {error: 'Not signed in'}
    return {ok, status: ok ? 200 : 401, json: async () => JSON.parse(JSON.stringify(d))}
  }
}
