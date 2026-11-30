# 技术依据与许可

- [NVIDIA SkillEvaluator](https://github.com/NVIDIA/SkillEvaluator)：开源主评测框架。Tier 1 静态检查、Tier 2 语义去重、Tier 3 通过 Harbor 进行匹配的有/无 Skill 对照。本包调用官方 CLI，未复制上游源代码，不声称 NVIDIA 官方认证。
- [官方 CLI](https://docs.nvidia.com/skills/skillevaluator/cli-reference)、[数据集格式](https://docs.nvidia.com/skills/skillevaluator/eval-datasets)、[自定义评分器](https://docs.nvidia.com/skills/skillevaluator/custom-graders)、[安装版本差异](https://docs.nvidia.com/skills/skillevaluator/installation-options)：v0.1 使用 1.2.1 的公开 CLI、evals.json 与 Harbor reward contract；当前未安装实跑，升级需重新验证。
- [Harbor](https://github.com/harbor-framework/harbor)：通过上游运行隔离试验，不另造执行引擎。保留实际轨迹和产物。
- [SkillsBench](https://arxiv.org/abs/2602.12670)：参考匹配任务的有/无 Skill 对照与可执行验证器。
- [Terminal-Bench](https://arxiv.org/abs/2601.11868)：参考真实运行环境、任务定义和实际结果检查。
- [AgentRewardBench](https://arxiv.org/abs/2504.08942)：参考评分器自身校准与证据可靠性，不能将本文 Web Agent 研究结论直接视为本任务验证。
- [Anthropic: Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)：参考任务、试验、程序判定、模型评判、回归的分离。
- [SkillPay](https://skillpay.alipay.com/)：后续竞赛收款与交付待核实、实施；当前无真实支付。

所有业务样例、脚本和说明为本仓库原创内容（MIT）。第三方依赖由用户按官方途径独立安装，适用其各自许可证；未分发第三方代码、论文全文、模型权重或原始资产。参考方法不代表作者背书、性能保证或第三方认证。
