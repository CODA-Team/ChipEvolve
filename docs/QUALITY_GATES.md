# 质量门禁

运行本项目独立环境里的 pip check、pytest（contracts/runtime/guardian/registry/provenance/HTTP）、G1–G17 及负例、源码 mypy、变更 Python 的 Ruff/Black、git diff --check。GitHub Actions 执行相同门禁。

0.2 删除的账户/控制台/编排应用测试对应已经删除的职责；保留的执行行为必须继续验证。HTTP 新增幂等提交、进度、资源、原始产物/hash、取消、不存在的 run、旧入口失效、loopback 限制和不可伪造的执行上下文测试。

17 条规则没有放宽。应用相关门禁继续作为未来独立应用的规则并保留负例。记录的源码规模只能缩小；历史批准不能变成无限增长通行证。类型检查仅扫描各公共包的 src，构建输出不属于源码。

真实 OpenROAD 与 Codex 对照由上级 admin/benchmarks 运行。数据、wheel 安装、调用事件、资源和失败记录保存在上级 var/benchmarks，结论保存在工程验收报告。一次短命令可能因基础设施增加耗时，必须如实报告。

## Wave 2C 并发回归

取消请求与完成状态在同一写事务中判定。已终结的 run 返回 200，缺失的 run 返回 404。重试状态和事件一并提交。租约回收先撤销租约，在写事务外隔离进程，再原子提交 attempt、资源和 run 的结果。同一上传令牌的分块写入串行处理，重复偏移返回 409。

工程检查覆盖独立 SQLite 连接之间的竞争，以及网关路由的并发上传和字节完整性。沙箱禁止创建 loopback socket，实际 HTTP 连接测试由主机验收覆盖。

## Wave 3A 前端接口

`/logs` 按 `attempt_id` 返回 `next_offset`，省略 `attempt_id` 时各 attempt 共享字节预算。`/timeline` 返回 `event_id`，支持 `after_event_id` 和 1–1000 条的 `limit`。超出响应上限的提交返回带 `truncated: true` 的精简 201。网关设置 30 秒 socket 超时，可通过重复传入 `--cors-origin` 配置浏览器来源白名单。

本地验证通过 40 项 guardrail 和 31 项针对性测试，Wave 3A 的 Python 文件通过 Ruff，43 个源码文件通过 mypy。`core_total_loc=9084`，`store.py=1409`，`runtime.py=1030`。HTTP 处理器通过内存流验证，真实连接由主机验收覆盖。
