'use strict'
const $ = id => document.getElementById(id)
const all = selector => document.querySelectorAll(selector)
const {runs, benchmark} = recording

function add(parent, tag, text) {
  const item = document.createElement(tag)
  if (text !== undefined) item.textContent = text
  parent.append(item)
  return item
}
function select(group, data, value) {
  all(group).forEach(b => b.setAttribute('aria-pressed', String(b.dataset[data] === value)))
}
const descriptions = {
  A: 'A completion notice arrived on Monday. A return followed on Wednesday.',
  F: 'Same ticket, new provider ID. Both downstream lookups follow the changed mapping.',
  B: 'The provider answered with an unavailable status. File access still succeeded.',
  denied: 'Only the provider directory grant was removed. The data is still there.',
  restored: 'The provider grant is back. The original file and the original three checks return.'
}
const assignments = {
  verify_return: 'Verify the return.',
  verify_recredit: 'Confirm merchant re-credit.',
  compare_delivery: 'Compare delivery attempts with receipt logs.',
  recheck_provider: 'Recheck the provider.',
  manual_review: 'Review the ticket manually.'
}
let current = 'A'
let timer
function showCase(key, stage = 4) {
  current = key
  const r = runs[key]
  const blocked = r.reader_errno === 13
  const unavailable = r.calls[1].refs.includes('U1')
  const ready = stage === 4
  const id = r.calls[1].queried_id
  select('[data-case]', 'case', key)
  $('change').textContent = descriptions[key]
  $('detail').href = 'demo/index.html#' + key
  $('reads').replaceChildren()
  const summaries = [
    'Dashboard completed',
    blocked ? 'File open denied · EACCES' : unavailable ? 'Unavailable' : 'Provider returned the payout',
    'Completion receipt logged'
  ]
  r.calls.forEach((call, i) => {
    const seen = i < stage
    const li = add($('reads'), 'li')
    li.className = !seen ? 'waiting' : call.error_code || (i === 1 && unavailable) ? 'warn' : ''
    add(li, 'code', call.tool)
    add(li, 'strong', seen ? summaries[i] : i === stage ? 'Reading…' : 'Waiting')
    const value = call.queried_id + (i === 0 ? ' → ' + id : '')
    add(li, 'span', seen ? value + (call.refs.length ? '  [' + call.refs.join(', ') + ']' : '') : '—')
  })
  $('again').disabled = !ready
  $('note').hidden = !ready
  $('checks').replaceChildren()
  $('rule').textContent = ready ? r.route.rule_id : ''
  $('verdict').textContent = !ready ? 'Checking the evidence…' : blocked ? 'Manual review required' :
    unavailable ? 'Recheck the provider' : 'Keep the ticket open'
  $('why').textContent = !ready ? 'Replaying the recorded tool calls.' :
    (blocked ? 'OpenShell blocked the provider read. No financial verdict.' :
      unavailable ? 'The reader succeeded. The provider could not confirm the outcome. [U1]' :
      'The provider recorded a return. No matching return receipt appears in the covered window. [P3, WQ1]') +
    ' Do not resend or promise a refund.'
  if (ready) for (const check of r.route.checks) {
    const li = add($('checks'), 'li')
    add(li, 'strong', check.team + '  ·  ')
    li.append(assignments[check.id])
  }
  $('runMeta').textContent = ready ?
    'CLI ' + (r.elapsed_ms / 1000).toFixed(3) + ' s   ·   Exit ' + r.exit_code + '   ·   ' +
    (blocked ? 'Explanation skipped' : 'Explanation accepted with zero tools') :
    'Accelerated replay   ·   ' + stage + ' of 3 reads attempted'
}
function changeCase(key, play = false) {
  clearInterval(timer)
  if (!play) return showCase(key)
  let i = 0
  showCase(key, i)
  timer = setInterval(() => {
    showCase(key, ++i)
    if (i === 4) clearInterval(timer)
  }, 820)
}
function openDesk(key, play) {
  changeCase(key, play)
  $('investigation').focus({preventScroll:true})
  $('investigation').scrollIntoView()
}
$('begin').onclick = () => openDesk(current, true)
$('again').onclick = () => changeCase(current, true)
all('[data-case]').forEach(b => b.onclick = () => changeCase(b.dataset.case))
showCase('A')

function inspect(key) {
  const r = runs[key], probe = r.probe
  const denied = !r.provider_grant
  const restored = key === 'restored'
  select('[data-proof]', 'proof', key)
  $('grant').textContent = (denied ? '− ' : '+ ') + '/evidence/provider'
  $('outcome').textContent = denied ? 'Access denied at file open' :
    restored ? 'Same bytes, same handoff' : 'The reader found the return'
  $('explain').textContent = denied ?
    'The correct ID reached the reader. Linux denied access to the file. Support takes over without a financial verdict. A provider outage would send Operations to retry.' :
    (restored ? 'The hash matches the original file. ' : 'The file opened under a read-only grant. ') +
    'Operations verifies the return and merchant re-credit. Engineering checks delivery.'
  $('inspectCase').onclick = () => openDesk(key, false)
  $('facts').replaceChildren()
  const status = errno => errno ? 'EACCES · ' + errno : 'Allowed'
  for (const [name, value] of [
    ['Effective paths', r.landlock.applied + ' applied · ' + r.landlock.skipped + ' skipped'],
    ['Independent read', status(probe.error)], ['OpenClaw reader', status(r.reader_errno)],
    ['Write probe', status(probe.write_error)], ['Support route', r.route.rule_id + ' · exit ' + r.exit_code]
  ]) {
    add($('facts'), 'dt', name)
    const field = add($('facts'), 'dd', value)
    if (String(value).startsWith('EACCES')) field.className = 'blocked'
  }
}
for (const b of all('[data-proof]')) {
  const key = b.dataset.proof, r = runs[key]
  add(b, 'code', r.landlock.applied + ' paths  /  ' + (r.reader_errno ? 'EACCES' : 'Read OK'))
  b.onclick = () => inspect(key)
  const line = add($('hashes'), 'section')
  add(line, 'strong', b.firstElementChild.textContent)
  add(line, 'code', 'File SHA-256  ' + (r.probe.sha256 || 'No bytes read'))
  add(line, 'code', 'Policy SHA-256  ' + r.policy_hash)
}
inspect('denied')
for (const [metric, label] of [[benchmark.completed,'Investigations'],[benchmark.lookups,'Read-only lookups'],
  [benchmark.checks,'Assigned checks'],[(benchmark.median_ms / 1000).toFixed(2) + ' s','Median CLI time']]) {
  const item = add($('numbers'), 'div')
  add(item, 'strong', metric)
  add(item, 'span', label)
}
function openText(title, body) {
  $('docTitle').textContent = title
  $('copy').textContent = body
  $('textModal').showModal()
  $('copy').scrollTop = 0
}
$('note').onclick = () => openText('Recorded support note', runs[current].note)
$('qa').onclick = () => openText('What the QA results cover', [
  '144 offline attempts and 20 live investigations, including two permission controls. All six OpenShell controls passed.',
  '23,614 comparisons matched, zero failed and 369 remain unverified.',
  '345 lacked independent expectations. 18 lacked direct evidence of the internal attempt ID. Six report lines fell outside the wording rules.',
  'After a capture correction, 12 separate retests matched the ID field. They do not change the original score. Overall independent verification remains incomplete.'
].join('\n\n'))

const cinema = $('cinema'), video = cinema.querySelector('video')
for (const b of all('[data-time]')) b.onclick = () => {
  if (!cinema.open) cinema.showModal()
  video.currentTime = Number(b.dataset.time)
  video.play().catch(() => { /* Native controls and the local MP4 link remain available. */ })
}
cinema.onclose = () => video.pause()
for (const modal of all('dialog')) {
  modal.querySelector('.close').onclick = () => modal.close()
  modal.onclick = event => {
    if (event.target !== modal) return
    const box = modal.getBoundingClientRect()
    if (event.clientX < box.left || event.clientX > box.right ||
        event.clientY < box.top || event.clientY > box.bottom) modal.close()
  }
}
