// 微信小程序上传配置
// 1. uploadUrl 填你自己的公网 HTTPS 域名，后面接 /upload；本机 8765 由内网穿透映射到这里
// 2. token 与电脑 config.json 里的 access_token 保持一致；电脑没设口令就留空
// 3. maxMB 与电脑 config.json 的 max_upload_mb 保持一致
module.exports = {
  uploadUrl: 'https://your-domain.example.com/upload',
  token: '',
  maxMB: 10
}
