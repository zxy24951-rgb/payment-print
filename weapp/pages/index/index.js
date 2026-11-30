const cfg = require('../../config.js')

const MAX_BYTES = cfg.maxMB * 1024 * 1024

function originOf(url) {
  try {
    return new URL(url).origin
  } catch (e) {
    return String(url).replace(/\/upload\/?$/, '')
  }
}

function sizeText(bytes) {
  if (!bytes && bytes !== 0) return '未知大小'
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  return (bytes / 1024 / 1024).toFixed(2) + ' MB'
}

Page({
  data: {
    files: [],
    uploading: false,
    progress: 0,
    log: '尚未上传。先从微信聊天或相册选图。'
  },

  chooseChat() {
    wx.chooseMessageFile({
      count: 20,
      type: 'image',
      success: (res) => {
        const list = (res.tempFiles || []).map((f) => ({
          path: f.path,
          size: f.size,
          name: f.name
        }))
        this.addFiles(list, '微信聊天')
      },
      fail: (err) => this.fail('选择聊天图片失败', err)
    })
  },

  chooseAlbum() {
    wx.chooseMedia({
      count: 20,
      mediaType: ['image'],
      sourceType: ['album', 'camera'],
      sizeType: ['original'],
      success: (res) => {
        const list = (res.tempFiles || []).map((f) => ({
          path: f.tempFilePath,
          size: f.size,
          name: '相册图片'
        }))
        this.addFiles(list, '相册')
      },
      fail: (err) => this.fail('选择相册图片失败', err)
    })
  },

  addFiles(list, source) {
    const current = this.data.files.slice()
    const seen = new Set(current.map((f) => f.path))
    let skipped = 0
    list.forEach((f) => {
      if (!f.path || seen.has(f.path)) return
      seen.add(f.path)
      if (f.size && f.size > MAX_BYTES) {
        skipped += 1
        return
      }
      current.push({
        path: f.path,
        size: f.size || 0,
        nameText: f.name || (source + '图片'),
        sizeText: sizeText(f.size)
      })
    })
    this.setData({
      files: current,
      log: '已从' + source + '添加 ' + list.length + ' 张，跳过 ' + skipped +
        ' 张（超过 ' + cfg.maxMB + ' MB）。当前待上传 ' + current.length + ' 张。'
    })
  },

  remove(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const files = this.data.files.slice()
    files.splice(idx, 1)
    this.setData({ files: files, log: '已删除 1 张，剩余 ' + files.length + ' 张。' })
  },

  clear() {
    this.setData({ files: [], log: '已清空待上传列表。' })
  },

  testConnection() {
    const url = originOf(cfg.uploadUrl) + '/api/state'
    wx.request({
      url: url,
      method: 'GET',
      timeout: 15000,
      success: (res) => {
        if (res.statusCode === 200 && res.data && res.data.ok) {
          this.setData({
            log: '连接正常：' + url + '\n待处理 ' + (res.data.inbox || 0) +
              ' 张，打印机 ' + (res.data.printer || '未配置')
          })
        } else {
          this.setData({ log: '连接返回异常：HTTP ' + res.statusCode + '\n' + JSON.stringify(res.data) })
        }
      },
      fail: (err) => this.fail('连接失败，检查隧道和电脑服务', err)
    })
  },

  upload() {
    const files = this.data.files
    if (!files.length) {
      this.setData({ log: '没有待上传的图片。' })
      return
    }
    if (!cfg.uploadUrl || cfg.uploadUrl.indexOf('your-domain') >= 0) {
      this.setData({ log: '请先在 weapp/config.js 里填 uploadUrl。' })
      return
    }
    this.setData({ uploading: true, progress: 0, log: '开始上传 ' + files.length + ' 张…' })

    const uploadOne = (file, index) => new Promise((resolve) => {
      wx.uploadFile({
        url: cfg.uploadUrl,
        filePath: file.path,
        name: 'images',
        formData: { token: cfg.token || '' },
        timeout: 60000,
        success: (res) => {
          let ok = false
          let msg = ''
          try {
            const body = JSON.parse(res.statusCode === 200 ? res.data : '{}')
            ok = !!body.ok && body.saved > 0
            msg = ok ? ('已保存 ' + body.saved + ' 张') : (body.error || '未保存')
          } catch (e) {
            msg = '返回格式异常'
          }
          resolve({ ok: ok && res.statusCode === 200, msg: msg, status: res.statusCode })
        },
        fail: (err) => resolve({ ok: false, msg: err.errMsg || '上传失败' })
      })
    })

    let saved = 0
    const failed = []
    const step = (i) => {
      if (i >= files.length) {
        const left = files.filter((_, n) => failed.indexOf(n) >= 0)
        this.setData({
          uploading: false,
          progress: 100,
          files: left,
          log: '上传完成：成功 ' + saved + ' 张，失败 ' + failed.length +
            ' 张。\n回到电脑控制台核对后点【立即结算】。'
        })
        return
      }
      uploadOne(files[i], i).then((r) => {
        if (r.ok) saved += 1
        else failed.push(i)
        const pct = Math.round(((i + 1) / files.length) * 100)
        this.setData({
          progress: pct,
          log: '上传中 ' + (i + 1) + '/' + files.length + '：' + r.msg
        })
        step(i + 1)
      })
    }
    step(0)
  },

  fail(title, err) {
    this.setData({ log: title + '：' + (err && err.errMsg ? err.errMsg : JSON.stringify(err || {})) })
  }
})
