// Run only against our hidden local window. The Python bridge refuses all game and save requests.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

module.exports = async function smoke(win, folder) {
  if (process.env.CARROT_DESKTOP_TEST !== '1' || win.isVisible()) throw Error('Expected offline window')
  const js = async code=>{
    try { return await win.webContents.executeJavaScript(code) }
    catch (error) { throw Error(code.slice(0,120)+' — '+error.message) }
  }
  const wait = ms=>new Promise(resolve=>setTimeout(resolve,ms))
  async function until(condition) {
    for(let i=0;i<100;i++){
      if(await js(condition)) return
      await wait(70)
    }
    throw Error(condition+' timed out '+(await js('document.body.innerText.slice(0,400)')))
  }
  const capture = async name=>{
    await js('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))')
    await wait(320)
    fs.writeFileSync(path.join(folder,name+'.jpg'),(await win.webContents.capturePage()).toJPEG(88))
  }
  await until("state.config && !state.busy && state.page===location.hash.slice(1)")
  await js('document.fonts.ready.then(()=>true)')
  assert.equal(await js('state.offline'), true)
  assert.equal(await js('typeof require'), 'undefined')
  assert.equal(await js("state.task.entry"),'RunLionLoop')
  assert.equal(await js("Boolean(state.data || state.active || state.tracking || state.pending)"),false)
  for (const operation of ['sample','navigate','inventory','advance','cancel']) {
    await assert.rejects(js("window.farm.request('"+operation+"')"),/不支持/)
  }
  await assert.rejects(js("window.farm.request('track',{enabled:true})"),/禁用/)
  await js("navigate('lion')")
  assert.equal(await js("$('start').hidden && $('pause').hidden && $('stop').hidden && !$('track').hidden"),true)
  win.setContentSize(990,630)
  await capture('lion')
  const display = {
    stats:[['库存品类','63'],['订单','27'],['员工计划','8'],['生产槽位','42'],['采集时间','12:24:10']],
    version:'108',overview:{title:'牛肉收获 UP',progress:50,target:172,remaining:122,feed:0,vouchers:135,
      expires:1800000000,event:{label:'首批预计成熟',at:1799969000},
      notes:['员工待领 44 份，未计入任务进度','磨坊首批还缺甘蔗 1、土豆 2']},
    lion:{next:'优先核对本人已接任务，不接新任务',completed:8,blockers:[],
      rows:[{kind:'本人',slot:25,id:3879,text:'收获牛肉',blockers:''},{kind:'本人升级',slot:71,id:3879,text:'收获牛肉',blockers:'保留已有排产'}]}
  }
  const sample="consume({phase:'idle',message:'就绪',active:false,reading:false,tracking:true,nextCheck:1799969050,lines:[],background:"+JSON.stringify(display)+"})"
  await js(sample)
  assert.equal(await js("$('watchHint').textContent.includes('下次检查') && $('open').disabled && $('content').textContent.includes('122')"),true)
  assert.equal(await js("$('content').scrollWidth <= $('content').clientWidth && $('content').scrollHeight <= $('content').clientHeight && !$('track').hidden"),true)
  await capture('tracking')
  await js("consume({phase:'idle',active:false,reading:false,tracking:true,nextCheck:1799969050,lines:[],readError:'读取超时'})")
  assert.ok(await js("!state.data && !$('notice').hidden && $('connection').textContent.includes('等待重试')"))
  await js(sample)
  assert.ok(await js("state.data && $('notice').hidden && $('connection').textContent.includes('已读取')"))
  await js("notice('未决回执需核对');"+sample)
  assert.ok(await js("!$('notice').hidden && $('notice').innerText.includes('未决回执')"))
  await js("navigate('autorun')")
  assert.ok(await js("$('start').disabled && !$('track').hidden"))
  await js("navigate('lion'); consume({phase:'idle',active:false,reading:false,tracking:false,lines:[],readError:'游戏窗口改变'})")
  assert.ok(await js("!state.data && !$('content').textContent.includes('122')"))
  await js("notice(); $('go').click()")
  await until("document.querySelector('#choose') && !document.querySelector('#choose').disabled")
  win.setContentSize(1360,816)
  await capture('home')
  await js("$('choose').click()")
  await capture('picker')
  const entries=await js("Array.from(document.querySelectorAll('[data-entry]'),b=>b.dataset.entry)")
  assert.equal(entries.length,18)
  await js("$('modal').close()")
  win.setContentSize(990,630)
  await wait(150)
  for(const entry of entries){
    await js("$('choose').click();document.querySelector('[data-entry="+entry+"]').click()")
    await until("!state.busy && state.task.entry==='"+entry+"'")
    assert.equal(await js('document.body.scrollWidth<=innerWidth && $("options").scrollWidth<=$("options").clientWidth'),true,entry)
    assert.equal(await js("Object.keys(state.config.spec).length===new Set([...document.querySelectorAll('[data-key]')].map(x=>x.dataset.key)).size"),true)
  }
  await js("selectTask('RunLionLoop')")
  await js("$('defaults').click(); $('options').querySelector('input').click()")
  assert.equal(await js("$('source').textContent"),'未保存')
  for(const page of ['lion','harvest','monitor','settings','autorun']){
    await js("document.querySelector('[data-page="+page+"]').click()")
    assert.equal(await js('state.page'),page)
    assert.equal(await js("document.body.scrollWidth <= innerWidth && $('content').scrollWidth <= $('content').clientWidth"),true,page)
  }
  await js("consume({phase:'failed',active:false,lines:['[错误] RuntimeError: 贡献页面改变，不继续滚动','[错误] script=run_lion_loop.py'],message:'未完成'})")
  assert.match(await js("$('notice').innerText"),/回到农场/)
  assert.equal(await js("$('logs').innerText.includes('RuntimeError')"),false)
  assert.equal(await js("$('notice').hidden"),false)
  await capture('error')
  await js("$('raw').click()")
  assert.equal(await js("$('logs').innerText.includes('RuntimeError')"),true)
  for (const phase of ['running','paused','stopping','stopped']) {
    await js("consume({phase:'"+phase+"',active:"+ (phase!=='stopped') +",lines:[],message:'test'})")
    assert.equal(await js("$('choose').disabled"),phase!=='stopped')
    assert.equal(await js("$('pause').disabled"),phase!=='running')
    assert.equal(await js("$('stop').disabled"),['stopped','stopping'].includes(phase))
  }
  await js("navigate('lion');"+sample+";connectionLost(Error('执行器连接中断'))")
  assert.ok(await js("!state.data && !state.tracking && !$('content').textContent.includes('122')"))
  assert.ok(await js("$('phase').textContent.includes('中断') && $('track').disabled && $('connection').disabled && $('go').disabled"))
  fs.writeFileSync(path.join(folder,'passed'),String(entries.length))
}
