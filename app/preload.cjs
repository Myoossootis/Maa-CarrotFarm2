const {contextBridge, ipcRenderer} = require('electron')
contextBridge.exposeInMainWorld('farm', {
  request: (action, args = {}) => ipcRenderer.invoke('farm', action, args)
})
