'use strict'
const $ = id => document.getElementById(id)
const esc = s => String(s ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const paths = {
  autorun:'M13 2 4 14h7l-1 8 10-13h-8z',
  lion:'M4 4h16v6a8 8 0 0 1-16 0zM4 6H1q0 7 4 7m15-7h3q0 7-4 7m-7 5v3m-5 0h10',
  harvest:'M2 9h20l-2 11H4zM7 9l4-6m6 6-4-6m-5 10v3m4-3v3m4-3v3',
  monitor:'M3 4h18v13H3zM9 21h6m-3-4v4M6 11h3l2-4 3 7 2-3h2',
  settings:'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10M13 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m5 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0m-8 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  start:'M6 4v16l13-8z',pause:'M8 5v14m8-14v14',stop:'M5 5h14v14H5z',
  open:'M13 4H4v16h16v-9M11 13 21 3m-6 0h6v6',
  list:'M8 6h13M8 12h13M8 18h13M3 6h.5M3 12h.5M3 18h.5',
  read:'M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5',
  close:'M5 5l14 14M5 19 19 5',arrow:'m9 6 6 6-6 6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
  log:'M6 2h12v20H6zM9 7h6m-6 5h6m-6 5h4',
  leaf:'M4 20 15 9M7 17Q0 5 20 4q-1 19-13 13Z',
  ok:'m4 12 5 5L20 6'
}
const icon = key => `<svg aria-hidden="true" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="${paths[key]}"/></svg>`
const pages = {lion:'狮王任务',harvest:'订单与生产',monitor:'实时监控',autorun:'自动运行',settings:'设置'}
const phases = {idle:'待启动',starting:'启动中',running:'运行中',pausing:'等待暂停',paused:'已暂停',stopping:'正在结束',stopped:'已结束',completed:'执行结束',failed:'任务受阻'}
const request = (action,args) => window.farm.request(action,args)
const state = {page:'lion', phase:'idle', active:false, busy:false, pending:false, tracking:false, history:[], tab:'orders', drafts:new Map()}
let toastTimer, lastError = '', raw = false
function toast(message) {
  $('toast').textContent = message
  $('toast').hidden = false
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => $('toast').hidden=true,3500)
}
function notice(text='', scope='') {
  $('notice').dataset.scope=scope
  $('notice').hidden = !text
  $('notice').innerHTML = `<span>${esc(text)}</span><button class="plain" aria-label="关闭提示">${icon('close')}</button>`
  $('notice').querySelector('button').onclick = () => notice()
}
function reason(error) {
  return String(error.message || error).replace(/^Error invoking remote method 'farm': Error: /,'')
    .replace(/^\[错误\]\s*/,'').replace(/^[\w.]+(?:Error|Exception):\s*/, '')
}
function explain(error) {
  const text = reason(error)
  if (/贡献页面改变|贡献列表未移动/.test(text)) return '未能核对本人贡献。请回到农场，切回脚本窗口再开始。核对期间请勿操作游戏。'
  if (/游戏正位于前台|游戏已最小化/.test(text)) return '请恢复游戏窗口，再切回脚本。确认没有待处理弹窗后重新开始。'
  if (/Normal-order package/.test(text)) return '当前客户端的普通订单流程尚未验证，已停止。'
  if (/Decoded snapshot is stale/.test(text)) return '本次数据已过期或系统时间异常，已丢弃旧值。'
  if (/expected one game window|未找到游戏|no game window/i.test(text)) return '请先打开一个萝卜家园窗口，进入农场后点击「读取」。'
  return text
}
function log(text, type='记录', detail=text) {
  if (!text && !detail) return
  state.history.push({time:new Date().toTimeString().slice(0,8),text,type,detail})
  if (state.history.length > 300) state.history.shift()
}
function workerLine(line) {
  const original = line.replaceAll(state.task.entry, state.task.label)
    .replace('循环停止：run_limit','已到本轮累计上限').replace('循环停止：period_target','本期目标已完成').replace('循环停止：quota_exhausted','本期可接次数已用完')
  if (/Error:|Exception:|\[错误\]/.test(line)) {
    const message = reason(line)
    if (!/^(script=|退出码|Traceback|File )/.test(message) && message) lastError = explain(message)
    log('', '诊断', line)
  } else if (/^退出码|^\[任务\] (开始 |任务未完成)|^正在执行 /.test(line)) log('', '诊断', line)
  else {
    const parts = original.match(/^\[([^\]]+)\]\s*(.+)/)
    log(parts ? parts[2] : original, parts ? parts[1] : '任务', line)
  }
}
function paintLogs() {
  if (!$('logs')) return
  const box = $('logs')
  const follow = box.scrollTop + box.clientHeight >= box.scrollHeight - 35
  const items = state.history.filter(item=>raw || item.text)
  box.innerHTML = items.map(item=>`<div class="event"><time>${item.time}</time><b class="${item.type==='受阻'?'error':''}">${esc(item.type)}</b><span>${esc(raw ? item.detail : item.text)}</span></div>`).join('') || '<p class="empty">暂无运行记录</p>'
  if (follow) box.scrollTop = box.scrollHeight
}
function controls() {
  const {active,busy,pending,phase,page,offline,tracking} = state
  const paused = phase==='paused'
  $('phase').className='tag '+(state.disconnected?'error':tracking?'':phase==='failed'?'error':active?'':'idle')
  const phaseName=state.disconnected?'连接中断':tracking?(pending?'只读更新中':'只读跟踪中'):!active && page==='lion'?'仅查看':phases[phase]
  $('phase').innerHTML='<i class="dot"></i>'+phaseName
  $('track').hidden = !tracking && (page!=='lion' || active)
  $('track').disabled = busy || offline || state.disconnected || (!tracking && (pending || active))
  $('track').innerHTML = icon(tracking?'stop':'clock')+(tracking?'结束跟踪':'开始只读跟踪')
  $('track').className = tracking?'stop':'primary'
  for (const id of ['start','pause','stop']) $(id).hidden = !active && page!=='autorun'
  $('start').innerHTML = icon('start')+(paused?'继续运行':page==='autorun'?'开始运行':'自动运行')
  $('start').disabled = busy || tracking || offline || (active && !paused) || (!active && pending) || !state.config || state.disconnected
  $('pause').disabled = state.disconnected || busy || !active || !['running','starting'].includes(phase)
  $('stop').disabled = state.disconnected || !active || phase==='stopping'
  $('open').disabled = active || pending || offline || tracking || busy || state.disconnected
  $('connection').disabled = pending || offline || busy || state.disconnected
  if ($('reconnect')) $('reconnect').disabled = offline || tracking || active || pending || state.disconnected
  if ($('watchHint')) $('watchHint').textContent = !tracking ? '仅查看本地快照，未接取或消耗道具。' :
    state.nextCheck ? '下次检查 '+shortTime(state.nextCheck)+'　·　只读跟踪不刷新共享看板。' : '正在核对本地数据…'
  for (const b of document.querySelectorAll('[data-read]')) {
    b.disabled = pending || busy || offline || state.disconnected
    b.innerHTML=icon('read')+(pending?'读取中':page==='lion'?'读取看板':'读取')
  }
  for (const elm of document.querySelectorAll('[data-edit], #options input, #options select')) elm.disabled = state.disconnected || active || busy
  if ($('source')) $('source').textContent = active?'运行中已锁定':state.config.source
}
function receipt() {
  const r = state.ledger
  if (r.error) return `<p class="error pad">${esc(r.error)}</p>`
  if (!r.season) return '<p class="pad sub">暂无循环记录。开始后会先核对本期贡献。</p>'
  return `<div class="metrics">
    <div><small>第 ${esc(r.season)} 期 · 上次核验</small><strong>${esc(r.count)}<em> / 26 次</em></strong><progress max="26" value="${Number(r.count)}"></progress></div>
    <div><small>本期积分</small><strong>${esc(r.points)}</strong></div>
    <div><small>本轮完成</small><strong>${esc(r.completed)}<em> 个</em></strong></div>
    <div><small>刷新 / 礼券支出</small><strong>${esc(r.refreshes)}<em> 次 / </em>${esc(r.spent)}</strong></div>
  </div>${r.details.filter(s=>s!=='当前没有在途轮次').map(s=>`<p class="checkpoint">${esc(s)}</p>`).join('')}`
}
function form() {
  const {spec,values}=state.config
  const names = {refreshes:['最多刷新','次','1–200'],budget:['刷新预算','礼券','2–10000'],maximum:['累计完成上限','个','1–26'],poll:['无候选时检查间隔','秒','10–3600']}
  return Object.entries(spec).map(([key,opt],index)=>{
    const v=values[key]
    const title = ({狮王运行目标:'运行目标',狮王刷新档位:'刷新档位',狮王选取限额:'刷新限制',狮王循环参数:'循环设置'})[key] || key
    let body
    if (opt.type==='checkbox') body=`<div class="choices">${opt.cases.map(c=>`<label><input type="checkbox" data-key="${esc(key)}" value="${esc(c.name)}" ${v.includes(c.name)?'checked':''}>${esc(c.label)}</label>`).join('')}</div>`
    else if (opt.type==='select') body=`<select aria-label="${esc(key)}" data-key="${esc(key)}">${opt.cases.map(c=>`<option value="${esc(c.name)}" ${v===c.name?'selected':''}>${esc(c.label)}</option>`).join('')}</select>`
    else body=opt.inputs.map(i=>{
      const short = key.startsWith('狮王') && names[i.name]
      return `<label class="param" title="${esc(i.label)}"><span>${esc(short?short[0]:i.label)}</span><span class="value"><input data-key="${esc(key)}" data-name="${esc(i.name)}" aria-label="${esc(i.label)}" value="${esc(v[i.name])}" placeholder="${short?short[2]:''}">${short?'<small>'+short[1]+'</small>':''}</span></label>`
    }).join('')
    return `<section><h3>${esc(title)}</h3>${opt.description?`<small>${esc(opt.description)}</small>`:''}${body}
    ${key==='狮王运行目标'?'<small id="goalHint"></small>':''}
    ${key==='狮王刷新档位'?'<small id="tierHint"></small>':''}
    ${key==='狮王循环参数'?'<small id="limitHint"></small>':''}</section>`
  }).join('') || '<section><p>此模板没有额外参数。</p></section>'
}
function hints() {
  const values=state.config.values
  if ($('goalHint')) {
    const target=values['狮王运行目标']
    const hint=target==='只完成一个餐厅UP'?'只等餐厅 UP，不接普通任务刷槽。餐厅订单可免费换。':
      target==='只完成一个牛肉UP'?'只等可执行的牛肉 UP。确认领奖和贡献后停止。':'优先已接和本人升级的 UP。无合适 UP 时可接普通收获任务，用礼券刷新。'
    $('goalHint').textContent=hint
  }
  if ($('tierHint')) {
    const tiers = values['狮王刷新档位']
    $('tierHint').textContent = !tiers.length?'请至少选择一档。':(tiers.length===2?'两档都选时优先使用 20 礼券。':'')+'升级费用另计，旧记录沿用原预算。'
  }
  if ($('limitHint')) {
    const n = state.ledger.completed || 0
    const targeted = values['狮王运行目标']!=='连续执行'
    $('limitHint').textContent = '本轮已完成 '+n+' 个。'+(targeted?'单个目标也沿用本轮额度和上限。':n<26 && state.ledger.count!==26?'如只想再做 1 个，请填 '+(n+1)+'。':'')+'本期满 26 次停止。'
  }
}
function home() {
  const task=state.task, lion=task.entry.includes('Lion'), has=Object.keys(state.config.spec).length
  const title=task.entry==='RunLionLoop'?'狮王连续循环':task.label
  $('content').innerHTML=`<div class="home"><div class="column">
    <div class="hero">
      <div><span class="tag">${icon('leaf')}${task.entry==='RunLionLoop'?'收获与餐厅 UP':esc(task.kind)}</span></div>
      <h2 title="${esc(task.label)}">${esc(title)}</h2>
      <div><button id="choose" data-edit>${icon('list')}切换模板 ${icon('arrow')}</button></div>
    </div>
    ${lion?'<div class="panel summary" id="receipt">'+receipt()+'</div>':''}
    <div class="panel fill">
      <div class="bar"><h2 class="title">${icon('log')}运行记录</h2><button class="link" id="raw">${raw?'简洁记录':'详细日志'}</button></div>
      <div class="scroll" id="logs"></div>
      <div class="foot sub">${icon('clock')} ${state.active?'运行期间请勿操作游戏。按 Esc 可停止。':state.tracking?'正在只读跟踪。结束跟踪后可启动任务。':'自动操作可能让游戏切到前台。需要使用微信时，建议使用狮王页的只读跟踪。'}</div>
    </div></div>
    <div class="panel fill config"><div class="bar"><h2 class="title">${icon('settings')}任务设置</h2><small id="source"></small></div>
    <div id="options" class="scroll">${form()}<section class="description"><h3>运行说明</h3><p>${esc(task.detail)}</p></section></div>
    ${has?`<div class="foot"><button class="link" data-edit id="defaults">恢复默认</button><button class="primary" data-edit id="save">保存配置</button></div>`:''}
    </div></div>`
  $('choose').onclick = picker
  $('raw').onclick = ()=>{ raw=!raw; $('raw').textContent=raw?'简洁记录':'详细日志';paintLogs() }
  $('options').oninput = ({target:el})=>{
    const {key,name}=el.dataset
    const v=state.config.values
    if (el.type==='checkbox') v[key]=[...$('options').querySelectorAll('input:checked')].filter(i=>i.dataset.key===key).map(i=>i.value)
    else if (name) v[key][name]=el.value.trim()
    else v[key]=el.value
    state.config.source='未保存'
    $('source').textContent='未保存'
    hints()
  }
  if (has) {
    $('defaults').onclick=()=>{state.config.values=structuredClone(state.config.defaults);state.config.source='未保存';draw()}
    $('save').onclick=()=>action('save')
  }
  paintLogs()
  hints()
}
function picker() {
  const modal=$('modal')
  modal.innerHTML=`<div class="bar"><h2>选择运行模板</h2><button class="plain" aria-label="关闭">${icon('close')}</button></div>
    <input id="filter" placeholder="搜索狮王、订单、饲料…" aria-label="搜索模板">
    <div class="scroll" id="templates"></div>`
  modal.querySelector('button').onclick=()=>modal.close()
  function list() {
    const keyword=$('filter').value.trim().toLowerCase()
    const groups = new Map()
    for (const task of state.tasks) {
      if (!(task.label+task.kind).toLowerCase().includes(keyword)) continue
      const group=task.entry.includes('Lion')?'狮王任务':/订单|调度/.test(task.kind)?'订单':task.kind==='高级周期'?'高级周期':'日常与生产'
      if (!groups.has(group)) groups.set(group,[])
      groups.get(group).push(task)
    }
    $('templates').innerHTML=[...groups].map(([name,items])=>`<h3>${name}</h3>${items.map(t=>`<button data-entry="${esc(t.entry)}" class="${state.task===t?'selected':''}"><span>${esc(t.label)}</span><small>${esc(t.loop)}</small></button>`).join('')}`).join('') || '<p class="empty">没有匹配的模板</p>'
    for (const b of $('templates').querySelectorAll('button')) b.onclick=()=>{modal.close();selectTask(b.dataset.entry)}
  }
  $('filter').oninput=list
  list()
  modal.showModal()
}
async function selectTask(entry, page='autorun') {
  if (state.busy || state.active) return
  state.busy=true
  controls()
  try {
    const config=state.drafts.get(entry) || await request('options',{entry})
    state.drafts.set(entry,config)
    state.task=state.tasks.find(x=>x.entry===entry)
    state.config=config
    state.page=page
    notice()
    draw()
  } catch (error) {notice(explain(error))}
  finally {state.busy=false;controls()}
}
function table(rows,labels,fields,message='暂无数据，请点击右上角「读取」。') {
  if (!rows?.length) return `<p class="empty">${esc(message)}</p>`
  return `<table><thead><tr>${labels.map(l=>'<th>'+l+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+fields.map(f=>'<td>'+esc(r[f])+'</td>').join('')+'</tr>').join('')}</tbody></table>`
}
function shortTime(unix) {
  return new Date(unix * 1000).toLocaleTimeString('zh-CN',{hour12:false})
}
function personalSummary(data) {
  const view=data?.overview
  if (!view) return `<div class="hero intro">
    <span class="tag">${icon('leaf')} 电脑版 · 只读</span>
    <h2>${state.pending?'正在读取个人任务':'查看个人任务和农场进度'}</h2>
    <p>只读跟踪定时检查进度、饲料和产出时间，不切换游戏页面。</p></div>`
  const metrics=[['本人进度',(view.progress??'—')+' / '+(view.target??'—')],['还差',view.remaining],['普通饲料',view.feed],['礼券',view.vouchers]]
  const notes=[...view.notes]
  if (view.event) notes.push(view.event.label+' '+shortTime(view.event.at))
  if (view.expires) notes.push('截止 '+new Date(view.expires*1000).toLocaleString('zh-CN',{hour12:false}))
  return `<div class="panel status-panel">
    <div class="bar"><h2 class="title">${icon('leaf')}${esc(view.title)}</h2><small>采集于 ${esc(data.stats[4][1])}</small></div>
    <div class="metrics">${metrics.map(([label,value])=>`<div><small>${label}</small><strong>${esc(value??'—')}</strong></div>`).join('')}</div>
    ${notes.length?'<p class="checkpoint">'+notes.map(esc).join('　·　')+'</p>':''}</div>`
}
function dataPage() {
  const data=state.data, review=data?.lion
  const read=`<div class="row"><small>${esc(data?.stats[4][1] || '尚未读取')}</small><button data-read></button></div>`
  const groups={orders:[['订单','所需材料'],['title','materials']],posts:[['岗位与员工','计划','进度','完成时间'],['title','plan','progress','finish']],inventory:[['物品','数量'],['name','count']]}
  const tabs=Object.entries({orders:'订单',posts:'员工生产',inventory:'库存'}).map(([k,v])=>`<button class="${k===state.tab?'selected':''}" data-tab="${k}">${v}</button>`).join('')
  const stats=data?data.stats.slice(0,4).map(([k,v])=>`<div><small>${esc(k)}</small><strong>${esc(v)}</strong></div>`).join(''):''
  const html = {
    lion:`${personalSummary(data)}
      <div class="panel fill"><div class="bar"><h2>狮王看板</h2>
      <div class="row"><small>${review?'本期已完成 '+esc(review.completed??'—')+' / 26 次':''}</small><button data-read></button></div></div>
      <div class="scroll"><div class="pad sub">${esc(review?.next || '在电脑版微信中打开狮王看板，点击「读取看板」核对本人已接和已升级任务。')}
        ${(review?.blockers||[]).map(s=>'<p class="warn">'+esc(s)+'</p>').join('')}</div>
        ${review?table(review.rows,['类型','槽位','任务编号','内容','限制'],['kind','slot','id','text','blockers'],'暂无可展示的任务。'):
        '<ol class="review-order"><li>先核对本人已接任务</li><li>优先保留本人升级的 UP</li><li>评估其他可做的 UP</li></ol>'}</div>
        <div class="foot"><small id="watchHint"></small><button id="go" data-edit>配置狮王循环 ${icon('arrow')}</button></div></div>`,
    harvest:`${stats?'<div class="metrics panel">'+stats+'</div>':''}
      <div class="panel fill"><div class="bar"><div class="row">${tabs}</div>${read}</div>
      <div class="scroll">${table(data?.[state.tab],...groups[state.tab])}</div></div>`,
    settings:`<div class="panel scroll pad"><h2>运行环境</h2>${state.settings.map(s=>'<p class="info">'+esc(s)+'</p>').join('')}
      <p class="info">桌面版本　v${esc(state.version)}　·　游戏客户端　${esc(data?.version || '未读取')}</p>
      <details><summary>诊断步骤</summary>${state.diagnostics.map(s=>'<p>'+esc(s)+'</p>').join('')}</details></div>`,
    monitor:`<div class="home"><div class="panel fill"><div class="bar"><h2>后台画面</h2><button id="reconnect">连接预览</button></div>
      <div class="viewer"><p id="screenMessage">仅在手动连接后取帧，请勿最小化游戏。</p><img id="screen" alt="后台监控画面" hidden></div></div>
      <div class="panel fill"><div class="bar"><h2>农场快照</h2>${read}</div><div class="scroll">
      ${table(data?.stats?.slice(0,4).map(([k,v])=>({k,v})),['项目','数量'],['k','v'])}
      <p class="pad sub">画面仅供查看，切换页面会断开预览。右侧数据按读取时间显示。</p></div></div></div>`
  }
  $('content').innerHTML=`<div class="column full">${html[state.page]}</div>`
  if ($('go')) $('go').onclick=()=>selectTask('RunLionLoop')
  if ($('reconnect')) $('reconnect').onclick=()=>monitor(true)
  for (const b of document.querySelectorAll('[data-tab]')) b.onclick=()=>{state.tab=b.dataset.tab;draw()}
  for (const b of document.querySelectorAll('[data-read]')) b.onclick=()=>action('read')
}
function draw() {
  $('heading').textContent=pages[state.page]
  for (const b of document.querySelectorAll('#nav button')) b.classList.toggle('active',b.dataset.page===state.page)
  if (state.page==='autorun') home()
  else dataPage()
  controls()
}
async function monitor(on) {
  if (state.offline) return
  try {await request('monitor',{full:on})}
  catch(error){notice(explain(error))}
}
function navigate(page) {
  if (!state.config || state.page===page) return
  if (state.page==='monitor') monitor(false)
  state.page=page
  draw()
}
async function track() {
  if (state.busy || state.offline) return
  const enabled = !state.tracking
  state.busy=true
  controls()
  try {
    await request('track',{enabled})
    state.tracking=enabled
    state.nextCheck=null
    state.pending=enabled || state.pending
    state.data=null
    $('connection').textContent=enabled?'正在读取…':'跟踪已结束'
    notice()
    log(enabled?'开始只读跟踪个人任务，不发送游戏输入。':'已结束跟踪。','跟踪')
    draw()
  } catch(error) {notice(explain(error))}
  finally {state.busy=false;controls()}
}
async function action(name) {
  if (state.busy && name!=='stop') return
  if (name==='start' && state.page!=='autorun' && state.phase!=='paused') return navigate('autorun')
  if (name==='start' && state.phase==='paused') name='resume'
  state.busy=true
  controls()
  try {
    const args = ['save','start'].includes(name)?{entry:state.task.entry,values:state.config.values}:{full:state.page==='lion'}
    const result=await request(name,args)
    notice()
    if (name==='read' || name==='open') {
      state.pending=true
      if (name==='open') {
        state.data=null
        if (state.page!=='autorun') draw()
      }
      $('connection').textContent=name==='read'?'正在读取…':'正在打开游戏…'
    } else if (name==='save' || name==='start') {
      state.config.source='本地保存'
      if (name==='save') toast('配置已保存')
      else {
        lastError=''
        state.active=true
        state.phase='starting'
        log('开始核对「'+state.task.label+'」的配置与游戏状态。','启动')
        draw()
      }
    }
  } catch(error){ notice(explain(error)) }
  finally {state.busy=false;controls()}
}
function consume(result) {
  const previous=state.phase
  const wasTracking=state.tracking
  const wasPending=state.pending
  const previousCheck=state.nextCheck
  if (typeof result.tracking==='boolean') {
    state.tracking=result.tracking
    state.pending=result.reading
    state.nextCheck=result.nextCheck
  }
  const redraw=state.active!==result.active
  state.phase=result.phase
  state.active=result.active
  if (result.ledger && state.config) {
    state.ledger=result.ledger
    if ($('receipt')) $('receipt').innerHTML=receipt()
    hints()
  }
  for (const line of result.lines) workerLine(line)
  if (previous!==state.phase) {
    if (state.phase==='failed') {
      const text=lastError||explain(result.message)
      notice(text)
      log(text,'受阻')
    } else if (state.phase!=='starting') log(result.message.replaceAll(state.task.entry,state.task.label),phases[state.phase])
  }
  if (result.readError || 'background' in result) {
    state.pending=false
    if (result.readError) {
      state.data=null
      $('connection').textContent=state.tracking?'读取失败，等待重试':'读取失败，点击重试'
      notice(explain(result.readError),'read')
      log(explain(result.readError),'读取')
    } else if (typeof result.background==='string') {
      $('connection').textContent='等待游戏就绪'
      toast(result.background)
    } else {
      state.data=result.background
      if ($('notice').dataset.scope==='read') notice()
      $('connection').innerHTML='<i class="dot ok"></i> 已读取 · 客户端 '+esc(state.data.version)
      log('已读取农场数据，未操作游戏。','读取')
    }
    if (state.page!=='autorun') draw()
  }
  if ($('screen') && (result.png || result.monitorError)) {
    $('screen').hidden=!result.png
    $('screenMessage').hidden=!!result.png
    if (result.png) $('screen').src='data:image/png;base64,'+result.png
    else $('screenMessage').textContent=result.monitorError
  }
  if ((redraw || wasTracking!==state.tracking) && state.page==='autorun') draw()
  if (result.lines.length || previous!==state.phase || result.readError || result.background) paintLogs()
  if (redraw || previous!==state.phase || wasPending!==state.pending || wasTracking!==state.tracking ||
      previousCheck!==state.nextCheck || result.discarded || result.readError || result.background) controls()
}
function connectionLost(error) {
  Object.assign(state,{disconnected:true, tracking:false, pending:false, nextCheck:null, data:null})
  $('connection').textContent='执行器已断开'
  notice(explain(error))
  if (state.page==='autorun') controls()
  else draw()
}
async function poll() {
  try {
    consume(await request('poll'))
    if (!state.offline) setTimeout(poll,state.page==='monitor'?140:state.active||state.pending?450:1500)
  } catch(error) {
    connectionLost(error)
  }
}
async function init() {
  Object.assign(state, await request('init'))
  $('nav').innerHTML=Object.entries(pages).map(([key,label])=>`<button data-page="${key}">${icon(key)}${label}</button>`).join('')
  for (const b of document.querySelectorAll('#nav button')) b.onclick=()=>navigate(b.dataset.page)
  $('connection').onclick=()=>{if (!state.pending && !state.offline) action('read')}
  $('version').textContent='Windows　/　v'+state.version
  $('track').onclick=track
  $('open').innerHTML=icon('open')+'打开游戏'
  for (const key of ['pause','stop','open','start']) {
    const b=$(key)
    if (['pause','stop'].includes(key)) b.innerHTML=icon(key)+b.textContent
    b.onclick=()=>action(key)
  }
  log('已载入 '+state.tasks.length+' 个任务模板。打开工作台不会启动游戏或任务。','就绪')
  const initial=location.hash.slice(1)
  await selectTask(state.tasks[0].entry, Object.hasOwn(pages,initial) ? initial : 'lion')
  if (!state.config) {
    $('content').textContent='未能加载任务配置。请检查本地配置后重新打开。'
    return
  }
  if (!state.offline) poll()
}
init().catch(error=>notice(explain(error)))
