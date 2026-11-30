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

rss-preview 只提取 feed 中的标题、简介、标识和时间，不采集网站私有正文，不自动发布；JSON 导入接受 ItemInput 列表。外部原文或教程必须由有权使用的运营者提供。真实来源适配与自动调度是后续工作。

可选 AI 预览：先设置 RADAR_LLM_BASE_URL（兼容 OpenAI chat/completions 的受信服务基址，如含 /v1）、RADAR_LLM_API_KEY、RADAR_LLM_MODEL。仅对明确允许向模型发送的标题和简介使用：

    python scripts/radar_ops.py ai-preview outputs-feed.json --output outputs-enriched.json --allow-ai
    python scripts/radar_ops.py import-json outputs-enriched.json

不发送完整正文及附件；模型输出只用于草稿，运营人员检查后发布。模型响应可能不准确，不得伪造收益、教程、资源。模型失败不发布任何内容。

## 5. 本次验证边界和待办

7 项单元/接口测试使用 SQLite 内存数据库、临时附件、合成 RSS 和模拟 LLM，覆盖上述核心权限与导入反馈机制的主要分支；未消耗真实模型额度，未连接真实付费源。真实数据导入、PostgreSQL、实际 CLI 网络请求、实际客户端安装、完整仓库回归由 Codex 回拉验证。支付、MCP、定时任务、完整运营管理前端、内容授权和生产加固均未交付；禁止直接暴露为公网商业服务。后续优先把授权来源配置、自动采集日志、原文/附件审核、支付适配、真实客户端接入补齐。
