# 副业雷达 · SideHustle Radar

AI 原生多源副业情报中心。Skill 是唯一面向用户的产品入口；后台负责情报导入、审核、权限和评分。内容用于拓展商业认知，不承诺收益。

## 一句话安装

将以下整句发给 Codex、WorkBuddy 或其他能安装技能的智能体：

> 请从 https://github.com/ljyoungs/AgentSkills/tree/main/skills/business/sidehustle-radar 获取完整技能包，按当前客户端支持的方式安装并验证能否发现 sidehustle-radar；先不要访问真实数据或执行付费操作。

合并前开发验证使用分支 feat/sidehustle-radar-v0.1，主分支链接在 PR 合并后生效。是否可安装、运行由实际客户端验证；本版本没有假设豆包、WorkBuddy 已经通过联调。

## 使用方式

例如：使用 sidehustle-radar，查找 AI 方向的副业，显示简介、类别、来源、资源数量和用户评分。
也可以请求查看完整内容、列出已获授权的资源或提交真实评价。没有教程的记录明确显示没有教程，不创作不存在的内容。

## 运行条件

- Python 3.11+，安装 httpx。
- RADAR_API_URL 指向可信后端；默认仅用于本机开发。
- 免费查询不需要令牌。会员内容、反馈需要 RADAR_USER_TOKEN。
- 用户端不需要管理员令牌，不使用自己的模型生成完整教程。
- 后台开发与验收见 [本地验证手册](docs/LOCAL_VALIDATION.md)。

## 当前能力与边界

已实现 FastAPI、SQLAlchemy 数据库模型、人工审核、JSON 批量导入、RSS 预览、可选 AI 简介/分类/标签加工、关键词检索、会员鉴权、资源交付、反馈审核、Skill CLI。AI 加工不生成教程，仅发送明确允许发送的标题和简介。
测试使用 SQLite、临时文件及模拟 LLM；数据库层支持 PostgreSQL 配置但未实际连接验证。管理员手动授予会员权益，不是支付订单。
未完成：真实来源适配器与数据授权确认、定时采集、完整运营后台界面、支付及退款、自助身份认证、MCP 传输层与客户端适配、生产部署和安全审计。当前不得当作商业生产版本。
