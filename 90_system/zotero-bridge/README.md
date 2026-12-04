# Zotero 本地笔记桥接

此插件供精读笔记库使用。源码面向 Zotero 7–10 的插件接口；本轮只有模拟行为检查，尚未完成用户实机验收。安装包为 `literature-notes-bridge-1.0.0.xpi`。

1. 在 Zotero 的“工具 → 插件”中，使用齿轮菜单“从文件安装插件”，选择本目录的 XPI。
2. 回到精读笔记库，打开已关联论文，点击连接/授权操作。
3. Zotero 弹窗列出项目路径；确认后，允许该项目创建 MD 文件链接、更新它自己生成的原生笔记。
4. 日后完成精读或保存已完成的笔记，由项目收尾流程自动导出；也可以手动补同步。

MD 仍以项目 `20_papers/Pxxxx/close-reading.md` 为正式文件。Zotero 下的 MD 是同一文件的链接；原生笔记是单向派生副本。请在本地 MD 修改内容，Zotero 中手工改过的派生笔记会触发冲突，不会覆盖。插件不会更改阅读、人工核对状态、PDF 或用户的其他笔记。

本篇的 PNG/JPEG/WebP 图片通过 `Zotero.Attachments.importEmbeddedImage` 导入原生笔记；重复导出按图片哈希复用。外部图片不会自动联网获取，会明确显示未导入及部分完成。公式保留原始 TeX，需在实机验收其显示效果。表格与标题会转换，复杂排版以正式 MD 为准。群组书库不允许本地链接文件，故可导出原生笔记，MD 关联状态显示为部分完成。

请求仅发送到本机 `127.0.0.1:23119/literature-notes/`。插件拒绝带浏览器 Origin 的请求，并校验自定义客户端头及项目授权令牌；不会向外部服务器发送研究材料。Zotero 自身已有同步设置仍按其设置运行。授权令牌在 Windows 用户目录使用 DPAPI 加密，Zotero 只保存令牌 SHA-256 与项目路径；不会写入项目档案。禁用插件将停止接口，卸载插件将清除授权。插件与桌面应用重启后可以复用本机授权。

插件成功响应使用日志过滤器遮蔽授权响应。不过 Zotero 自身的详细 Debug 日志可能记录请求认证头；同步期间请关闭详细调试日志，不要分享包含认证头的调试日志。如曾分享，应卸载并重装插件、重新授权以更换令牌。

插件使用 Zotero JavaScript API 与 Connector Server 扩展机制：

- https://www.zotero.org/support/dev/client_coding/javascript_api
- https://www.zotero.org/support/dev/client_coding/connector_http_server
- https://www.zotero.org/support/dev/zotero_7_for_developers
- https://www.zotero.org/support/dev/web_api/v3/local_api

接口：GET `status` 仅查能力；POST `authorize` 会弹用户确认；POST `export` 只更新已授权项目的关联条目。授权一次只对应一个项目。库或笔记已变更、路径越界、图像缺失会停止本次操作，保留待重试状态。

开发检查：`node 90_system/zotero-bridge/test_bridge.cjs`。打包只包含 manifest.json、bootstrap.js，不包含本项目论文、笔记或授权信息。
