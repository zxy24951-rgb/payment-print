# 付款截图拼版打印

把手机截图（微信 / 支付宝付款凭证）通过局域网上传到电脑，手动结算后拼成一张 A4 横放的 PDF，静默打印到 Windows 打印机。

当前版本：**v1.0.0**（A4 横放 + 解压即用的便携包）

## 功能

- 手机浏览器 / 微信打开上传页，一次上传任意张截图；电脑控制台拖拽上传也行
- **手动结算**：上传后不会自动打印，核对完张数再点按钮，避免传一半就出纸
- **A4 横放**：297 × 210 mm，长边左右各一张竖截图，等比缩放、不裁切、不拉伸、不旋转
- N 张 → `ceil(N / 2)` 页，合成**一个多页 PDF，一次打印作业**打完；只有一张（含奇数尾页）时只占左半页、右半留白，不整页居中
- 可视化控制台：状态灯、缩略图核对、历史 PDF 预览 / 补打、打印设置、实时日志
- SumatraPDF 静默打印；`auto_print=false` 时只出 PDF 不出纸（dry-run）
- 便携包内置精简 Python、Pillow、pywin32、SumatraPDF，换电脑免安装

详细使用说明见 [`docs/使用说明.md`](docs/使用说明.md)，部署说明见 [`docs/安装说明.md`](docs/安装说明.md)，单页导航见 [`docs/开始使用.html`](docs/开始使用.html)。如需在手机上**直接从微信聊天会话选图**，见 [`docs/微信小程序从聊天选图说明.md`](docs/微信小程序从聊天选图说明.md)。

## 目录结构

```
payment_print/
├─ merge_print.py          拼版 + 打印核心
├─ bridge_server.py        HTTP 上传页 + 控制台 + 状态接口
├─ console.html            控制台页面（离线单文件）
├─ config.json             本机配置（不入库）
├─ config.example.json     配置模板（入库）
├─ start.bat               本机启动器（优先用包内 Python）
├─ docs/                   安装 / 使用 / Release / 小程序选图说明
├─ weapp/                  微信小程序：从微信聊天会话直接选图上传
├─ tools/
│  ├─ build_portable.py    构建便携包 + ZIP
│  ├─ verify_portable.py   在模拟新电脑路径下端到端验证
│  └─ SumatraPDF-*.exe     第三方二进制（不入库，需自行下载）
├─ demo/                   中性占位图与版式示例（由 --demo 生成，不入库）
└─ inbox/ out/ done/ discard/ processing/   运行数据（不入库）
```

## 本机快速开始

```bash
# 1. 从模板生成本机配置
cp config.example.json config.json

# 2. 编辑 config.json：填打印机名，确认 page / batch_size
# 3. 下载 SumatraPDF 便携版放到 tools/（见下），然后启动
python bridge_server.py
# 或直接双击 start.bat

# 4. 打开控制台
# http://127.0.0.1:8765/
```

依赖：Python 3.10+ 与 Pillow（`pip install Pillow`）。静默打印需要
`tools/SumatraPDF-3.6.1-64.exe`，从官网 https://www.sumatrapdfreader.org/ 下载便携版解压后放入。
`pywin32` 可选（`pip install pywin32`），用于控制台的打印机下拉框；缺失时可在 `config.json` 手写打印机名。

## 版本库规则（重要）

**源码进 Git，运行数据和安装包不进 Git。**

| 内容 | 处理方式 |
| --- | --- |
| `inbox/ out/ done/ discard/ processing/` | 真实付款截图和历史，**绝不提交** |
| `config.json` | 本机打印机、端口、可能的口令；用 `config.example.json` 模板替代 |
| `runtime/`、`*.zip`、`_portable_build/` | 构建产物，用 Release 发布 |
| `tools/SumatraPDF-*.exe` | 第三方二进制，自行下载，不入库 |
| `demo/*.png`、`demo/*.pdf` | `--demo` 生成的示例，可随时重建，不入库 |

`.gitignore` 已按上表配置。每次提交前用 `git status` 核对一遍。

## 迭代流程

```bash
# 1. 从 main 建分支
git checkout -b feat/你的改动

# 2. 改代码 / 文档，本地验证
python -m py_compile merge_print.py bridge_server.py
python merge_print.py --demo --demo-count 7      # 应输出 4 页、3508x2480 横向
# 需要验证便携包时（会生成 36MB ZIP）：
python tools/build_portable.py
python tools/verify_portable.py

# 3. 提交（约定式提交信息）
git add .
git commit -m "feat: 说明这次改了什么"
git push -u origin feat/你的改动

# 4. 在云仓库开 PR / MR，合并到 main

# 5. 合并后打版本标签
git checkout main && git pull
git tag -a v1.0.1 -m "说明"
git push origin v1.0.1

# 6. 重新打包，把 ZIP 上传到该标签的 Release / 制品库
python tools/build_portable.py
# 产物：../PaymentPrint_Portable.zip
```

建议的提交前缀：`feat:` 新功能、`fix:` 修复、`docs:` 文档、`refactor:` 重构、`chore:` 构建/依赖。
版本号遵循 `vMAJOR.MINOR.PATCH`：版式或配置不兼容改动升 MAJOR，新增功能升 MINOR，修复升 PATCH。

## 安全

- 服务只监听局域网，**不要**做公网端口映射
- 多人环境在控制台设置访问口令，口令会写入 `config.json`（已忽略，不会入库）
- 付款截图属敏感信息，归档目录 `app\done\` 请自行定期清理
- 提交前务必确认 `git status` 里没有真实截图或日志
