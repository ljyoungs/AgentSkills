# V0.8.1 后台全界面统一与会员阅读器

## 启动和操作

在项目目录安装 requirements.txt，然后执行：

```powershell
python scripts/start_local.py --starter --port 8771
```

网站 http://127.0.0.1:8771/，后台 /ops。独立合成验收：另一个终端运行 python scripts/start_local.py --demo --port 8772。通过启动器提示的本地令牌文件登录。不要公开令牌。
研究库有32条公开来源索引，无实际会员教程；合成库仅用于验收，所有样本均明确标注，不对外发布。历史实例与数据库未被覆盖。

## 界面工作区

- 工作台：真实统计、获取/整理/审核状态、任务和日志。
- 公开资讯：主动发现页面按来源与规则、执行记录、质量复查分区；订阅按任务配置/日志分区；来源权限独立管理。
- 会员资源：项目列表、课程导入、外部数据接口；文件夹先选择，再检查分组和导入。
- 内容管理：草稿审核队列、原始材料对照和项目编辑；基础信息、封面目录与正文、文件、核读依据分别展示，全部仍是同一表单、同一版本校验。
- 运营管理：用户、会员权益、真实反馈。保留原有 API、采集进程和权限；不开发新的聊天、支付或专属爬虫。

## 阅读器与接口

原有 GET /intelligence/{id}/content 的默认响应不变。传 render=true 时在原响应中增加 reading.html 和 reading.images，仅通过原会员鉴权及来源权限后返回。
POST /admin/portal/reading-preview 仅限管理员，安全格式化当前输入，不写入数据库、不调用模型、不加载附件。

Markdown-it-py 与 nh3 渲染标题、列表、表格、引用、代码块等，保留原始正文，支持格式化/原文切换。第三方 HTML 中脚本、样式、事件属性、iframe 等不执行；原文仅以安全文本查看。外部图片不主动访问。对于已经存在、唯一命名且已核实允许交付的本地 PNG/JPEG/WebP 附件，可在原正文中引用 resource:文件名（或者同名相对图片路径）；会员点击加载图片后仍通过原有下载接口、重新鉴权、类型签名检查、大小限制10 MiB，使用临时 blob 显示。未关联或无权图片提示未关联；可通过原附件下载。离开页面释放 blob。不能恢复导入时原本缺失的图片或版式，任意原网页视觉也不会原样复制。数据库没有新增字段。

## 约束与取舍

参考已通过用户验收的蛙蛙资源网式门户、V0.8 运营框架、此前 TrendRadar/RSSHub/Folo 研究。沿用现有页面与稳定后端，采用工作区分组与统一样式，避免另造一套前端/采集框架。Markdown 解析与 HTML 安全清理采用成熟开源依赖，官方资料 https://markdown-it-py.readthedocs.io/en/latest/security.html 和 https://nh3.readthedocs.io/en/stable/。比较纯文本阅读、手写解析器与成熟解析/清理；选后者，隔离安装并实测。测试使用 markdown-it-py 4.3.0、nh3 0.3.8。最强反方：界面完成不代表实际会员资料价值已验证；安全渲染与格式支持不能代替文件安全扫描、授权核查及完整原文。真实商业资源、支付、自助账号、百度网盘云端接入、实际外部采集、生产 PostgreSQL 等仍为后续独立事项。

## 实际验收

Windows Python 3.12、真实 Chrome/Playwright。包内 unittest 70/70 通过，无跳过；新增3项测试覆盖：
- 安全解析、格式、原文完整性、重复/缺失图片处理；恶意 HTML、远程图片不执行/请求。
- 格式化接口和会员/来源/附件权限；未授权图片无法读取，撤销会员后拒绝。
- 实际浏览器遍历工作台、主动发现、日志、质量、订阅、来源、资料分组、外部导入入口、项目编辑预览、审核对照、评价与会员；390px 手机端无页面横向溢出；授权图片实际解码显示、原文切换、退出恢复锁定，页面 JS 异常0。
两个本地实例已运行。另存18张实际页面截图，截图、数据库、测试令牌不进入 Git。上述测试不使用真实外部账号、不支付、不产生模型调用费用。

Repository regression: 28/28 passed; catalog, package boundaries, Markdown links and JavaScript syntax passed. Actual screenshot review covered the dashboard and formatted member reader.
