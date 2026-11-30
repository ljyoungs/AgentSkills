# Codex 本地开发验证手册

本手册仅用于开发者验证。首版以合成数据验证流程；不得将合成数据当作真实副业情报。请在独立开发数据库和本地资源目录操作，不访问正式生产库。

## 1. 启动

从当前技能目录执行（Windows PowerShell 示例）：

    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    $env:RADAR_ADMIN_TOKEN = (.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))")
    $env:RADAR_DATABASE_URL = "sqlite:///./radar-dev.db"
    $env:RADAR_RESOURCE_DIR = "./resources"
    .venv\Scripts\python.exe -m unittest discover -s tests -v
    .venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8000

不需要 Docker。不要输出管理员或用户令牌、不要提交本地数据库和资源目录。PostgreSQL 配置使用 postgresql+psycopg:// 用户自有数据库连接串；首次 create_all 只是开发初始化，生产迁移尚未实现。

浏览器打开 http://127.0.0.1:8000/docs ，使用 OpenAPI 调试界面。管理员请求的 authorization 头填写 Bearer 加上本机生成的管理员令牌。普通请求默认不填该头。

## 2. 建立隔离测试数据

以下 PowerShell 在另一个终端执行，管理员令牌由你在本地安全设置为相同值（不要把它发给聊天模型）。源与项目均为合成测试内容。

    $base = "http://127.0.0.1:8000"
    $admin = @{Authorization = "Bearer $env:RADAR_ADMIN_TOKEN"}
    $source = Invoke-RestMethod -Method Put -Uri "$base/admin/sources" -Headers $admin -ContentType "application/json" -Body (@{name="Synthetic validation source";allow_preview=$true;allow_member=$true;rights_note="Synthetic fixture only"} | ConvertTo-Json)
    $item = @{source_id=$source.id;external_id="test-project-1";title="Synthetic AI project";summary="Public test description";content="PRIVATE-TUTORIAL";category="AI";kind="project";tags=@("AI");has_tutorial=$true;published_at=1;resources=@(@{name="Synthetic text resource";file="sample.txt";deliverable=$true})}
    New-Item -ItemType Directory -Force resources | Out-Null
    Set-Content -Path resources/sample.txt -Value "synthetic resource"
    $draft = Invoke-RestMethod -Method Put -Uri "$base/admin/intelligence" -Headers $admin -ContentType "application/json" -Body ($item | ConvertTo-Json -Depth 8)
    $id = $draft.id
    Invoke-RestMethod -Method Put -Uri "$base/admin/intelligence/$id/status" -Headers $admin -ContentType "application/json" -Body '{"status":"published"}'
    $user = Invoke-RestMethod -Method Post -Uri "$base/admin/users" -Headers $admin
    $env:RADAR_USER_TOKEN = $user.token

先测试普通用户访问；然后由管理员手动授予一小时测试权益：

    $expiry = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() + 3600
    Invoke-RestMethod -Method Put -Uri "$base/admin/users/$($user.id)/membership" -Headers $admin -ContentType "application/json" -Body (@{member_until=$expiry} | ConvertTo-Json)

测试完成后令 member_until=0 验证立即失效。手动授权不是订单或真实支付。

## 3. 验证清单

- GET /health 返回 ok。
- 导入后是 draft；匿名不能查询，管理员审核发布后才可以。
- 重复导入同一 source_id 和 external_id 保持原 ID；相同文本的其他记录提示重复候选。
- Skill list/detail 返回公开字段；不得返回完整内容、附件路径或私有附件链接。
- 免费用户读取 content/resources 得到 403；会员获得确有授权的内容与资源；过期或撤销立即失效。
- 资源下载不能越过资源目录，且不自动执行任何文件。未授权资源不能获取。
- 提交评分后待审核；管理员审核批准后公开评分与评论；重新评分需要重新审核。
- 撤销来源的完整内容权限后，已开通会员也不能读取；撤销公开权限后项目消失。
- 没有教程的记录如实呈现，原始时间未知时显示未知。
- 通过 Codex 发现并调用技能；要求其实际运行 CLI 而不是口头模拟结果。
- 从仓库根目录另行运行 python scripts/validate_catalog.py 和 python -m unittest discover -s tests -v。

## 4. 导入和 AI 加工

管理员先记录实际来源的使用权及公开、会员交付权限；默认不公开、不交付。只有确定允许采集及使用的 RSS/数据才导入。

    python scripts/radar_ops.py rss-preview https://YOUR-AUTHORIZED-FEED --source-id 1 --output outputs-feed.json
    python scripts/radar_ops.py import-json outputs-feed.json

rss-preview 只提取 feed 中的标题、简介、标识和时间，不采集网站私有正文，不自动发布；JSON 导入接受 ItemInput 列表。外部原文或教程必须由有权使用的运营者提供。V0.2 已增加授权 RSS/Atom 自动调度；具体私有平台适配仍待授权与接入。

可选 AI 预览：先设置 RADAR_LLM_BASE_URL（兼容 OpenAI chat/completions 的受信服务基址，如含 /v1）、RADAR_LLM_API_KEY、RADAR_LLM_MODEL。仅对明确允许向模型发送的标题和简介使用：

    python scripts/radar_ops.py ai-preview outputs-feed.json --output outputs-enriched.json --allow-ai
    python scripts/radar_ops.py import-json outputs-enriched.json

不发送完整正文及附件；模型输出只用于草稿，运营人员检查后发布。模型响应可能不准确，不得伪造收益、教程、资源。模型失败不发布任何内容。

## 5. V0.2 运营后台与自动采集

保持 API 仅绑定本机。浏览器打开 http://127.0.0.1:8000/ops ，输入本机管理员令牌（只保存在当前页面内存）。分别检查数据源、采集任务、情报列表及草稿编辑、审核发布、评论审核和测试会员。页面不会自动采集第三方网站，管理员也不应把令牌发送给用户端 Agent。

添加 RSS 任务前必须确认具体来源允许所需采集/处理用途，填写真实权限备注。私有站点请先使用许可的导入方案；未实现站点登录爬虫。添加数据源后，在采集任务中使用实际 source_id 和允许采集的 HTTPS RSS 地址，enabled 为 true 启用，allow_ai 默认 false；只有确认允许向模型发送标题与简介并已配置模型时才开启。interval_minutes 最少 5 分钟。保存配置即安排下次执行。

在另一终端用与服务端相同的 RADAR_API_URL 和管理员令牌，设置允许访问的 feed 主机名（不要包含协议或路径，多个用逗号分隔）：

    $env:RADAR_FEED_HOSTS = "your-authorized-feed.example"
    .venv\Scripts\python.exe scripts/radar_worker.py --once
    .venv\Scripts\python.exe scripts/radar_worker.py --poll 30

--once 执行当前到期任务后退出，--poll 长时间运行。启动长轮询前先验证单次采集。worker 不携带来源会员凭据、不跟随重定向；限制 feed 大小、网络访问和任务租约。公网部署时仍需要隔离的网络出口 ACL 和完整安全审计。采集日志不保存模型密钥或异常响应正文。未变化的 feed 条目不会反复加工，也不会覆盖人工编辑；变化的条目重新进入草稿。采集与 AI 加工不自动发布。

后台 /ops 能查看任务状态、导入/跳过/失败数量。若真实 feed 返回无可解析条目、模型配置缺失或请求失败，应记录 failed 或 partial，而非假装采集成功。

## 6. 本地 MCP 适配（可选）

    .venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
    .venv\Scripts\python.exe scripts/radar_mcp.py

第二行只是 stdio 服务启动方式；正式运行由客户端管理进程。按当前客户端文档配置 command 为虚拟环境的 Python，args 为 scripts/radar_mcp.py 的绝对路径，并配置 RADAR_API_URL；用户身份按需提供 RADAR_USER_TOKEN，不提供管理员令牌。不要把真实令牌写进版本库或发给模型。以客户端实际工具发现和调用结果为准。Codex 首先验证 CLI，再验证 MCP。豆包和 WorkBuddy 后续单独适配；未实现共享远程 MCP 或 OAuth。

## 7. V0.2 本地回归要求与边界

在独立开发库完成全部测试：

    .venv\Scripts\python.exe -m unittest discover -s tests -v

此前 V0.1 的 7 个合成测试有通过记录；新增 3 项采集测试需要回拉后运行，不把代码存在当作测试通过。再从仓库根目录运行 python scripts/validate_catalog.py 和 python -m unittest discover -s tests -v。检查 /ops 实际交互、无权访问、增量采集日志和真实来源许可。使用新的开发库或对已有开发库先备份；新增的表由开发用 create_all 创建，生产数据库迁移未实现。

待办：真实公开及授权私有源接入、全量资源验证、PostgreSQL 联调、真实支付及撤权、身份自助授权、跨平台真实安装和生产加固。没有真实采集与付费证据之前，不使用真实运营指标或宣布商业化完成。

## 8. V0.3 本地完整交互验收

从技能目录启动隔离演示：

    python -m pip install -r requirements.txt
    python scripts/start_local.py --demo

打开 http://127.0.0.1:8000/ops ，读取 .radar-local/demo/admin-token.txt（已有环境变量则使用该值）。演示库仅含清楚标注的合成情报，不使用真实源、模型、支付或外部网络。demo-user-token.txt 提供演示用户令牌，首次生成时有效期 1 天，过期可在后台手动授予测试权益。重复启动保留已有项目编辑；如果要重置，请停止进程、备份并由你确认处理 .radar-local/demo 目录。不要向聊天模型或 GitHub 发送令牌。

普通本地开发模式：

    python scripts/start_local.py

默认使用独立的 .radar-local/dev SQLite 库；可以显式配置 RADAR_DATABASE_URL 和 RADAR_RESOURCE_DIR 使用自己的开发库。可使用 --port 8001 避免冲突；--worker 仅在你明确配置允许访问的 Feed 主机、来源与权限后使用。Windows 不需要 Docker。

交互验收：

1. 首页应显示实际数据库计数，不展示虚构收入。演示默认有 3 条已发布情报和 1 条待审核情报；已有演示编辑会改变统计。
2. 数据源管理：表单新增、修改公开/会员交付授权；无权来源不能发布，撤销权限应立即生效。
3. 情报库：关键词、分类、状态、来源、类型筛选；编辑免费简介、已有原文、标签，查看采集原始条目；保存后审核发布；下架后用户无法访问。批量导入接受 1—100 条标准 ItemInput JSON 数组，整批事务写入。
4. 资源：上传允许类型且不超过 50 MiB 的已有附件，默认不交付；人工确认安全与分发许可后再勾选交付、保存和发布。上传并非自动杀毒，未关联的附件需由运营者管理。测试成员可下载，免费用户不得访问。外部链接不得伪装为本地附件。
5. 采集：配置授权 RSS/Atom 地址并启动 worker；立即排队只代表等待领取；日志显示实际执行结果。重复条目不覆盖人工审核；变更条目保留人工维护的完整教程和资源、重新审核。
6. 用户反馈：由真实用户通过 Skill 发送评论或评分；批准后显示评分，撤回后不计入评分。
7. 会员：创建测试用户、开通和撤销手动权益，轮换令牌后验证旧令牌失效；所有操作均不等于真实支付。
8. Skill：安装完整技能包，配置 RADAR_API_URL；免费查询无需令牌，会员和反馈使用用户令牌。不要在用户端配置管理员令牌。

自动化验证（独立测试库）：

    python -m unittest discover -s tests -v
    python -m pip install playwright
    python -m playwright install chromium
    python -m unittest discover -s tests -p test_browser.py -v

浏览器测试依赖本地 Chromium，未安装 Playwright 时跳过；安装后应执行而不是视为通过。完整仓库校验仍需在仓库根目录执行。新增测试覆盖后台统计、原子导入、搜索、资源上传、令牌轮换、任务排队、反馈与浏览器主要交互。本次代码提交时尚未实际运行这些新增测试、真实 PostgreSQL、MCP 或商业源联调，验收结果必须由实际运行生成。

本版本仍是本地验收候选版。生产支付、授权私有数据源的独立适配、文件安全扫描及容量管理、远程 MCP、正式用户认证、数据库迁移、备份与生产安全策略仍有待实施或联调。
