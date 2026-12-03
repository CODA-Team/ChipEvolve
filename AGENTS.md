# 工作区规则

## Git 版本管理与远程同步（永久工程纪律）

- 区分已实现、已通过工程检查、已业务验收、已提交、已同步和已发布；后一个状态不能由前一个状态推导。代码修改完成不等于交付完成，业务验收仍由老板确认。
- 日常已授权切片在通过约定工程门禁后，必须完成：逐文件/片段差异审查 → 静态/针对性/回归检查 → 更新实际进度、架构及验收记录 → 明确暂存本片已确认内容 → 创建可追溯 Commit → 推送到已授权精确远程分支 → 核验远程交付分支 HEAD 与本地交付 Commit 一致 → 报告 Commit Hash、远程分支、推送/核验结果及剩余未同步内容。
- 未经授权的分支不得推送。`main` 的合并、默认分支切换、标签/Release、部署和其他发布操作需单独确认。
- 涉及子模块变更时，先完成其检查、提交并推送到 `CODA-Team/ChipEvolve` 对应 `modules/<模块名>` 授权分支，核验预期消费者可获取该提交，再更新根 gitlink 和 `SOURCE_MANIFEST.json`，最后提交/推送并核验根仓库。不得引用本机独有或消费者不可访问的提交；模块没有新变更且 Pin 已公开时，不制造空提交。
- 按实际目标 URL 与分支核对 remote，不因别名叫 `origin` 就推送。Flow、DPLEvolve、GoalEvolve 和 TimingECOAgent 的第三方/研究上游只读；平台发布只发 `CODA-Team/ChipEvolve` 的授权模块分支。TimingECOAgent 必须使用 `platform` remote。
- 禁止 `force push`、擅自 `rebase/amend` 已发布历史、删除他人分支或覆盖其他开发者提交。遇到远程冲突、权限不足、分支保护或网络故障时停止相关同步并报告。
- 不用 `git add .`、`git add -A` 无差别混入无关修改；不提交密钥、凭据、`.venv`、数据库、容器镜像或 `var/` 运行产物。

## 工程设计与成熟度口径

- 保持单一职责所有权、低耦合和明确公共契约；不堆叠过度的兼容垫片或重复导出。统一接口须保留 Flow 候选集合、Goal 四 Student、DPL 原生晋升、ECO 合法 no-op 等差异。
- 严格区分数据合法性、约束可行性、独立验证和采用决策：`NaN`/`Inf`/缺字段等损坏输入直接拒绝；有限但超限的真实实验结果保留为诊断证据；达标并不自动代表验证通过或采用。
- 独立模块按实际交付形式（Wheel / HTTP）验证构建、安装与测试；不得用跨源码 `PYTHONPATH`/`sys.path` 注入或兼容软链接绕过模块边界。
- 工具链 profile、资源准入、来源身份、回归/实测和远程同步均属于后端成熟度；TUI/Web 只在老板明确验收前置条件后解锁。

## 仓库与模块边界

- 本工作区包含九个独立 Git 子模块（五个 Agent 位于 `agent/`，加上 `execution-foundation`、`data-foundation`、`data-interface`、`toolkits`），版本固定在 `SOURCE_MANIFEST.json`。
- 根业务编排包为 `chip_evolve/`，CLI 入口为 `chip-evolve.py`；历史归档见 [docs/history.md](docs/history.md)（`archive-2026-12-03` Git 标签），不再保留在工作树中。
- 正式 Analysis Agent 在 `agent/query-agent/`；派发实验前按 [agent/README.md](agent/README.md) 核对适用阶段、交接输入和验收条件。
- Data Interface 是纯 Python SDK，不新增后台服务或数据库；运行数据写入 `var/`，不写入源码目录。
- 默认通过 `dev.py` 使用各项目独立的 `.venv` 环境，避免用户 `site-packages` 和本机代理串扰。
- 资源配置应结合实际任务峰值和机器容量，通过 `chip_evolve/core/profiles/resources-v1.json` 与 `admin/release/stack.py` 合理设置并发与预算，避免用硬编码小限额阻塞真实任务或合理并发。
