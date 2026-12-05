---
name: literature-workflow
description: "管理本地论文、精读与研究档案，执行桌面阅读器开发后的代码提交、GitHub 发布和本机升级。"
---

# 文献阅读

在用户指定项目中读取 `90_system/workspace.json`，使用其 `primary_skill.path`。根据本次问题读取实际文件；同一轮中已经核过且未变的材料可复用。

| 任务 | 从哪里开始 | 交付 |
|---|---|---|
| 桌面软件开发、修复或发版 | 按[桌面交付流程](references/desktop-delivery.md)核实软件仓库、版本和本机安装。 | 代码测试后提交并推送；交付新版时自主打包、公开发布并原位安装，逐项报告实测结果或阻塞。 |
| 查状态 | 全库读配置指定的 catalog；单篇用 `lit.cmd status Pxxxx` 只读查询。问继续位置才在 `00_project/state.md` 定位该篇段落。 | 分别报告阅读与人工核对状态；只查询时直接回答。 |
| 快速筛读 | 用户问“值不值得精读”时看摘要、主要结果与限制，按需打开对应原页。 | 给出与研究问题的关系、依据和待查点；新论文只读到这里时最多记为 skimmed。 |
| 局部答疑、续读 | 读对应笔记小节，按资料条目定位原页，用 `lit.cmd pages Pxxxx --start N` 取活动版该页。问评分就定位函数，续读从上次未完处开始。 | 解释指定问题，有新内容才写回，保留已有精读状态。 |
| 完整精读 | 用户要求读一篇新论文或完整重读时，读活动版正文、附录和已取得的补充件，按[精读规范](references/reading.md)与[研究判断](references/appraisal.md)执行。 | 七节正式笔记、按需归档的原图和关键研究资源。注明实际覆盖范围与缺件。 |
| 找论文、登记或核对书目 | 选文时读配置中的 source_list 和相关研究问题。登记与来源核对见[检索与书目](references/search-and-citations.md)。 | 检索日志、固定论文编号或版本。 |
| 专题比较、候选改进与实验 | 读对应研究范围、问题、输入论文及支撑比较的原页，按[专题与想法](references/synthesis-and-ideas.md)执行。 | 写入已有专题或想法档案；提出新颖性判断时补查近邻与反例。 |

登记、版本与状态操作使用项目 `lit.cmd`，[命令参考](references/commands.md)按需查阅。项目整体规划才恢复 state、research_brief、questions、catalog 四份项目记录。方法依据与[许可证来源](sources.json)随技能保留。

保护原文、编号历史和个人笔记区。Zotero 默认只读；人工核对须由用户确认。实质修改后检查档案，按需刷新索引并更新继续位置；清理本次临时文件及处理故障见[维护](references/maintenance.md)。
