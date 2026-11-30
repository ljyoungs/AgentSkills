# Agent Skill Evaluator · 智能体技能测评器

v0.1.0 | PAYATHON Skill Pay 参赛研发验证版（尚未接入支付）。

## 解决什么问题

给资料整理类 Skill 做真实任务验收，比较有无 Skill 的效果，检查生成的 JSON 是否遗漏、重复、填错或编造信息。底层复用 NVIDIA SkillEvaluator/Harbor，不重新实现通用评测引擎。

## 一句话安装

合并到 main 后，把这句话发给 Codex 或其他支持安装 Skill 的 Agent：

```text
请从 https://github.com/ljyoungs/AgentSkills/tree/main/skills/agent-engineering/agent-skill-evaluator 安装 agent-skill-evaluator 技能，并确认已能在当前客户端调用。
```

## 怎么用

首先用自然语言要求：

```text
使用 agent-skill-evaluator，先离线自检；不要启动模型、联网扫描、Docker 或付费评测。
```

再使用以下请求（选择自己信任的资料整理 Skill）：

```text
使用 agent-skill-evaluator，检查我指定的资料整理 Skill，生成独立评测副本与计划。先不执行，不修改原目录。
```

第三步只在经过审批的隔离执行机上执行：

```text
使用 agent-skill-evaluator，核对已准备的评测计划、静态审查、沙箱、模型和预算。条件通过后再经我授权执行 3 条用例的有无 Skill 对照；输出原生报告、失败证据和限制。
```

## 运行条件与开发者验证

Python 3.10+ 即可做离线检查，无外部依赖。安装 Skill 和运行评测是两件事。

在该技能目录执行：

```bash
python scripts/evaluate.py selftest
python scripts/evaluate.py prepare /path/to/your-trusted-skill /path/to/new-run
python scripts/evaluate.py run /path/to/new-run --agent codex --model YOUR_MODEL
```

最后一条仅预览命令，YOUR_MODEL 替换为所用提供商的可用模型。准备时复制非隐藏且不属于原 evals、results 或常见缓存的文件；不复制已有测试。不得把原始目录内的敏感数据带入沙箱，必须人工审核清单，扩展名筛查并不保证无秘密。仅适用于原 Skill 不依赖被排除目录的情况。

### 真实评测（Linux 独立执行机）

在单独的 Python 环境中按 NVIDIA [安装指引](https://docs.nvidia.com/skills/skillevaluator/installation) 安装固定版本（建议 Python 3.13）：

```bash
python -m pip install "skillevaluator[all]==1.2.1"
skillevaluator --version
skillevaluator doctor
```

配置对应提供商的评委及 Agent 凭据，见 [官方配置](https://docs.nvidia.com/skills/skillevaluator/configuration)。模型凭据不要放入 Skill 包、Git、报告或命令参数。先运行 skillevaluator tier1 TARGET 并审核结果；按需运行 tier2（有模型/embedding 成本）。不要自动执行第三方 Skill 中的安装钩子，先检查依赖、脚本、网络与权限。

确认独立 Docker 执行环境正常、目标可信、用例公平、凭据及费用已获授权后，在 Linux 执行机追加参数：

```bash
python scripts/evaluate.py run /path/to/new-run --agent codex --model YOUR_MODEL --cases 3 --attempts 1 --execute --reviewed
```

Windows 本地不需要安装 Docker，不能执行上述 live run；将审阅过的准备目录安全复制到独立 Linux 机器。不自动配置远端后端。3 条任务只是冒烟试验，计划 6 次 Agent 试验；每次还可能消耗多次模型调用和评委调用，当前没有硬费用上限。使用提供商预算限制和专用低权限凭据，并人工监控。完整版任务集可用 --cases 10 --attempts 3，先审批费用。CLI 只尝试实际运行，不保证成功；对未确认的依赖和模型适配报告阻塞。

## 业务任务及证据

10 个原创合成任务：基础提取、重复记录、无关任务、缺失日期、缺失金额、跨来源、相似编号、精度、恶意附注、混合退款/未知信息。任务通过相同的输入和要求测试基线与实验组。

程序检查实际 /workspace/report.json，拒绝不存在、无法解析、重复 JSON 键、类型错误、缺失/重复/额外记录和来源错配。两项业务指标 artifact_valid（格式）和 records_exact（完整准确）均为 0 或 1；不等同于 NVIDIA 标准评分。标准评分与业务指标分别报告。负例主要检查非领域任务的正确性；是否错误触发 Skill 由真实轨迹及原生指标验证。

运行输出目录包含 manifest.json（复制文件哈希和评测规则哈希）、目标 Skill 评测副本及 results/（由实际 NVIDIA 运行生成）。检查原生 result.json、report.html、保留的 Harbor 任务与日志。没有结果或缺少配对记录时不计算业务增益。默认不会生成伪造报告。需要复测时对新版本准备新目录，核对相同配置、任务和评分规则后比较实际配对结果。

## 已知边界

- 仅初版结构化提取任务包，不是通用完整 Agent 评测；不声称支持 PDF/OCR、浏览器、引用页码、外部 API 或完整 RAG 验收。
- NVIDIA 版本和 BYOG 接口根据官方文档设计，当前尚未实际完成 Tier 3、Harbor/模型/凭据兼容验证。自检仅验证本地脚本。
- 原生 HTML/JSON 报告复用上游；尚无自研交互报告、自动版本比较、第三方防作弊认证或 SkillPay 收款交付。
- 公开任务和评分器可被阅读，不构成隐藏考试或安全保证；在真实评测前必须验证答案和 grader 的可见性与试验隔离。
- 不运行真实账号操作，不提交私人资料，不自动产生付费请求。

[技能工作流](SKILL.md) · [研究依据与第三方许可](references/research.md)
