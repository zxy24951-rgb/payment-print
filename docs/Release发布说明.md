# Release 发布操作说明

本说明用于把 `PaymentPrint_Portable.zip`（解压即用的便携包）发布到 GitHub Release，供另一台电脑下载安装。

## 发布前检查

1. 源码已推送到 `main` 分支，远端内容与本地一致。
2. 在本机项目目录重新构建便携包，确保包里是最新代码：

   ```bash
   cd C:/Users/18081/WorkBuddy/2026-11-29-13-58-30/payment_print
   C:/Users/18081/AppData/Local/Python/bin/python.exe tools/build_portable.py
   ```

   产物位于上一级目录：`C:/Users/18081/WorkBuddy/2026-11-29-13-58-30/PaymentPrint_Portable.zip`（约 36 MB）。

3. 确认 ZIP 里没有真实付款截图：`inbox/`、`out/`、`done/`、`discard/` 应为空，`history.jsonl`、`uploads.jsonl`、`.token`、`config.json` 不应出现。

## 网页发布步骤

1. 打开仓库：https://github.com/zxy24951-rgb/payment-print
2. 在仓库首页右侧栏找到 **Releases**，点击进入；如果没有看到，点顶部 **Code** 标签页，右侧栏往下翻。
3. 点 **Draft a new release**（或 **Create a new release**）。
4. **Choose a tag**：
   - 首次发布：在输入框里填 `v1.0.0`，下方会出现 **Create new tag: v1.0.0 on publish**，选择它；
   - 后续更新：直接从下拉里选已有标签，或填新版本号如 `v1.0.1`。
5. **Target**：选 `main`（默认即为最新提交）。
6. **Release title**：填 `v1.0.0 A4 横放便携版`（版本号与标签一致）。
7. **Description**：写本次变更摘要。可直接复制 `CHANGELOG.md` 中对应版本的内容，例如：

   ```markdown
   - 版式：A4 横放，297 × 210 mm，长边左右各一张竖截图，等比不裁切
   - 打包：内置 Python 3.15 + Pillow + pywin32 + SumatraPDF，解压即用
   - 使用：解压后双击 START.bat，先在控制台选实际打印机并试打一张
   ```

8. **Attach binaries**：把 `PaymentPrint_Portable.zip` 拖进附件区域，或点 **Add binary** 选择该文件。等待上传完成（进度条走完）。
   - 不要上传 `config.json`、`.token`、任何真实截图或 `history.jsonl`。
9. 可选设置：
   - 测试版勾选 **Set as a pre-release**；
   - 正式版保持默认，GitHub 会自动标记为 **Latest**。
10. 点 **Publish release**。

## 发布后验证

1. Release 页面应显示 `v1.0.0` 标题、变更说明和附件 `PaymentPrint_Portable.zip`。
2. 点附件名即可下载；复制页面上的下载链接，在另一台电脑上测试能否下载。
3. 私有仓库的附件需要登录 GitHub 后才能下载；如果要给未登录的人用，把仓库改为 Public 或另传网盘。

## 后续版本迭代

```bash
# 1. 改代码后本地验证
python -m py_compile merge_print.py bridge_server.py
python merge_print.py --demo --demo-count 7

# 2. 同步源码到 GitHub（可让助手通过 API 推送）

# 3. 重新打包
python tools/build_portable.py

# 4. 网页发布：新建 v1.0.1 标签 → 上传新的 ZIP → Publish release
```

版本号规则：`vMAJOR.MINOR.PATCH`。版式或配置不兼容改动升 MAJOR，新增功能升 MINOR，修复问题升 PATCH。

## 常见问题

- **找不到 Releases 入口**：仓库首页右侧栏，或地址栏直接输入 `https://github.com/zxy24951-rgb/payment-print/releases`。
- **提示 tag 已存在**：说明该版本已发过。改用新版本号，或进入已有 Release 点 **Edit** 更新附件。
- **附件上传失败**：检查文件名和路径是否含特殊字符；ZIP 约 36 MB，确保网络稳定后重试。
- **下载需要登录**：私有仓库的正常行为；改 Public 或把 ZIP 另存到可公开访问的位置。
- **解压后打印没反应**：新电脑默认 `auto_print=false`（只出 PDF）。双击 `START.bat` → 打开控制台 → 打印设置里选实际打印机 → 先试打一张确认方向，再打开自动出纸。
