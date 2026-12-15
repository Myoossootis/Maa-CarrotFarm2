const {app, BrowserWindow, ipcMain, dialog, Menu} = require('electron')
const path = require('node:path')
const fs = require('node:fs')
const {spawn} = require('node:child_process')
const {createInterface} = require('node:readline')

const root = path.resolve(__dirname, '..')
const smoke = process.env.CARROT_DESKTOP_TEST === '1'
const home = smoke ? process.env.TMP : path.join(root, '.tmp/carrot_desktop/profile')
fs.mkdirSync(home, {recursive:true})
app.setPath('userData', home)
app.setPath('sessionData', home)
app.setPath('logs', home)
app.setAppUserModelId('Myoossootis.CarrotFarm2.Automation')
app.commandLine.appendSwitch('disable-http-cache')
if (smoke) app.disableHardwareAcceleration()

let win, child, closing = false, seq = 0
const pending = new Map()
const requested = process.argv.find(a=>a.startsWith('--page='))?.slice(7)
const page = ['lion','harvest','monitor','settings','autorun'].includes(requested) ? requested : 'lion'
const commands = new Set(['init','options','save','poll','read','track','open','monitor','start','pause','resume','stop'])

function disconnected() {
  for (const {reject} of pending.values()) reject(Error('本地执行器已断开，请关闭后重新打开软件。'))
  pending.clear()
  child = null
  if (closing) app.quit()
}

function startBridge() {
  child = spawn(path.join(root,'.venv/Scripts/python.exe'), ['-B','-u','-X','utf8','-m','tools.desktop_bridge'], {
    cwd:root, windowsHide:true, env:{...process.env, PYTHONIOENCODING:'utf-8', PYTHONDONTWRITEBYTECODE:'1'}
  })
  child.stderr.on('data', data => console.error(String(data)))
  child.on('error', disconnected)
  child.stdin.on('error', () => child?.stdin.destroy())
  child.on('exit', disconnected)
  createInterface({input:child.stdout}).on('line', line => {
    let response
    try { response = JSON.parse(line) } catch { return }
    const request = pending.get(response.id)
    if (!request) return
    pending.delete(response.id)
    if (response.error) request.reject(Error(response.error))
    else request.resolve(response.result)
  })
  ipcMain.handle('farm', (event, action, args) => {
    if (event.sender !== win.webContents || !commands.has(action)) throw Error('不支持的操作')
    if (!child || closing || !child.stdin.writable) throw Error('执行器已断开，请重新打开软件并核对运行记录。')
    const id = ++seq
    return new Promise((resolve,reject) => {
      pending.set(id, {resolve,reject})
      child.stdin.write(JSON.stringify({id,action,args})+'\n', error => {
        if (error) {
          pending.delete(id)
          reject(Error('请求状态未知，请核对记录，勿重复操作。'))
        }
      })
    })
  })
}

function shutdown() {
  if (closing) return
  closing = true
  if (win && !win.isDestroyed()) win.hide()
  if (child) child.stdin.end('{"action":"shutdown"}\n')
  else app.quit()
}

async function ready() {
  Menu.setApplicationMenu(null)
  startBridge()
  win = new BrowserWindow({
    width:1290, height:836, minWidth:990, minHeight:650, show:false, backgroundColor:'#f6f7f3',
    webPreferences:{preload:path.join(__dirname,'preload.cjs'), sandbox:true, contextIsolation:true,
                    nodeIntegration:false, backgroundThrottling:false, spellcheck:false}
  })
  win.webContents.setWindowOpenHandler(() => ({action:'deny'}))
  win.webContents.on('will-navigate', event => event.preventDefault())
  win.webContents.session.setPermissionRequestHandler((_wc,_permission,reply) => reply(false))
  win.webContents.on('render-process-gone', shutdown)
  win.on('close', event => {
    if (child) {
      event.preventDefault()
      shutdown()
    }
  })
  await win.loadFile(path.join(__dirname,'index.html'), {hash:page})
  if (smoke) {
    await require('../tests/desktop_smoke.cjs')(win, home)
    shutdown()
  } else win.show()
}

if (!app.requestSingleInstanceLock()) app.quit()
else {
  // A second invocation must leave the existing window and the user's focus alone.
  app.whenReady().then(ready).catch(error => {
    if (smoke) console.error(error)
    else dialog.showErrorBox('萝卜家园启动失败', error.message)
    shutdown()
  })
}
