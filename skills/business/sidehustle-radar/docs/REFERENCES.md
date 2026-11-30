# V0.4 参考项目与决策记录

调研日期：2026-11-30。以下为公开项目文档及先前讨论中的热门项目参考；不是运行验证，也不是复制源码。

| 项目 | 参考内容 | 本版决策 |
| --- | --- | --- |
| [TrendRadar](https://github.com/sansan0/TrendRadar) | V6.12.0 文档中的定时搜索、过滤、去重 | 参考扫描规则、运行日志和人工审核；独立实现，不引入其整套推送/舆情平台 |
| [Folo](https://github.com/RSSNext/Folo) | AI RSS 阅读器、分类时间线、信息阅读体验；调研页面约 39.3k Star，AGPL-3.0 | 参考分类-列表-详情交互；原创轻量网页，不复制代码或图标 |
| [RSSHub](https://github.com/DIYgod/RSSHub) | 多源 RSS 路由 | 现有 RSS/Atom 适配保留；暂不引入新服务，逐个来源核对使用许可 |
| [中国独立开发者项目列表](https://github.com/1c7/chinese-independent-developer) | 国内商业项目发现 | 候选情报发现入口；不整体复制第三方内容 |
| [Hacker News API](https://github.com/HackerNews/API) | 官方 Show/Ask/New Stories API | 直接按官方接口实现有界扫描，作为官方接口例外，不以 Star 作为门槛 |

## 两种方案比较

A：部署 TrendRadar / RSSHub / Folo 全套系统，再做付费与资源服务。优点：功能多、来源覆盖；缺点：多套数据、协议、权限、部署及许可证义务，原有后端难复用。

B：复用当前 FastAPI、数据模型、管理员权限与 RSS worker，新增少量固定来源适配及统一导入和浏览网站。优点：低依赖、单一数据和权限；缺点：公开扫描覆盖较窄、没有成熟阅读器的完整富文本能力。

本版选择 B，先验证真实数据质量与完整业务闭环。未复用上述项目代码或资源；GitHub 与 HN API 的实际权限、配额和数据商业使用须按用途确认。没有在本环境运行参考项目或真实扫描，其他项目的最新维护与许可证状态仍需在实际引入前复核。

反方：GitHub Star 和 HN 热度不等于商业价值；少量样本可能漏掉机会。文件夹分组不是自动理解项目，提取文本可能缺失图片、表格、格式或扫描件内容。资料导入先预览目录，人工审核，完整原文件保留。新增网站会增加维护成本，所以复用原有身份和权限，避免两套业务。多阶影响：数据增加 -> 审核和存储成本上升 -> 需质量门槛、保留来源、去重和稳定检索。最低成本验证：先用隔离样本跑通，再在许可真实来源进行小规模扫描并人工抽查相关性。

## V0.5 公开来源及质量参考（2026-12-01）

- [TrendRadar](https://github.com/sansan0/TrendRadar)：调研页面约64k Star，V6.12.0 的主动搜索、质量筛选漏斗及跨天去重作为架构参考；不复制代码，不把热榜当作赚钱案例。
- [Folo](https://github.com/RSSNext/Folo)：约39.4k Star，AGPL-3.0；继续参考多源阅读体验，不复制代码。
- [HN Algolia API](https://hn.algolia.com/api)：支持关键词、故事/评论、时间和分页；替代仅查看少量最新帖子。官方接口例外，不受 Star 门槛。
- [V2EX 副业节点](https://www.v2ex.com/go/sidehustle) 与 [JSON Feed](https://www.v2ex.com/feed/sidehustle.json)：节点约146主题，已查阅实际 JSON 结构，含原始日期及 content_html；[V2EX API](https://www.v2ex.com/help/api) 支持个人令牌与节点分页。数据访问与商业分发需区分。
- [Reddit Data API Terms](https://redditinc.com/policies/data-api-terms)：商业用途需要批准；[接口文档](https://www.reddit.com/dev/api/)；缺少有效许可/令牌不发送请求。正式商用还需按批准用途实施内容删除与保留规则。
- [X 官方开发文档](https://github.com/xdevplatform/docs/blob/main/x-api/posts/search/quickstart/recent-search.mdx)：近期搜索7天，按实际额度与许可启用。

比较：A) 扩大 GitHub 扫描数量，短期容易增加数据，但多数只有技术描述。B) 从副业专门节点、实际收入及成本讨论、官方商业案例构成多源漏斗，并保留反面证据。本版采用 B。关键词规则先挡噪音，编辑/AI再核实，而不是从 Star 或点赞推出盈利。现有模型只做明确允许的标题简介加工。规则可能误杀短帖或批评营销的帖子，故提供人工复查，不自动删库。21条真实来源索引只是初始研究样本，不能代替持续真实采集；后续以样本相关率、重复率和来源可追溯率验证。
