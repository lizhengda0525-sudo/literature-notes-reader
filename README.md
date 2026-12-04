# 精读笔记库

Windows 本地 Markdown 文献笔记软件。PDF 在 Zotero 阅读，正式精读笔记保存在研究项目中，软件提供浏览、编辑、文献总览和资料对照。

## 下载与使用

从 [Releases](https://github.com/lizhengda0525-sudo/literature-notes-reader/releases) 下载安装包或免安装 ZIP。免安装版需要完整解压，不能只移动 EXE。首次启动选择包含 `90_system/workspace.json` 的已有文献项目。

- 文献总览：合并 `00_project/candidates.json` 和已登记论文元数据，按会议、年份、方法、全文、核对与阅读状态筛选，维护候选优先级。
- 精读笔记：直接读取和编辑每篇论文的 `close-reading.md`，支持双栏预览、图片插入、保存冲突检查与加密恢复草稿。
- 资料库：正文和补充材料中的编号图、表、公式按论文归档；代码与数据集支持跨论文查找。
- Zotero：只读查找书目并关联原文；可授权本地插件关联 MD 和单向更新原生阅读副本。用户修改过的原生副本会保留冲突，正式 MD 不变。

软件需要 Microsoft Edge WebView2 Runtime，不需要安装 Python。原生笔记中的公式当前保留 TeX 原式；MD 链接文件不由 Zotero 自动同步到其他设备。

## Zotero 本地插件

在 Zotero 7 或更新版本的插件管理器中从文件安装 `literature-notes-bridge-1.0.0.xpi`。打开已关联论文，点击“授权并同步本篇”，在 Zotero 中确认对应项目。也可以从软件同步面板定位内置 XPI。

项目配置 `zotero.notes.enabled` 控制精读收尾与桌面保存后的自动尝试，`md_link` 和 `native_note` 分别控制两类输出。默认配置关闭自动同步，需按自己的项目启用。授权仅保存在本机；工具不调用 Zotero 云端写接口，Zotero 自身同步遵循用户原有设置。

## 开发

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -r 90_system/desktop/requirements.freeze.txt
./.venv/Scripts/python.exe -B 90_system/scripts/desktop.py
```

构建时先运行 `python -B 90_system/zotero-bridge/build.py`，再使用 `build_desktop.py --compiler <ISCC.exe>`。GitHub Actions 从源码测试并构建 Windows 安装包和免安装包，发布页附 SHA-256 校验值。

此仓库仅包含通用软件、测试和模板，不包含任何个人研究项目、论文、笔记或访问凭证。软件功能检查不等同于论文内容的人工核对；实体窗口、不同屏幕缩放与真实 Zotero 联动由用户验收。
