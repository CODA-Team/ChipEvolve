# data-foundation

[Engineering facts v1](docs/facts-v1.md) 提供只读工程问答、证据收据、合成样例和复核方法。模型可直接读取已存样本的时序路径及延迟分解，也能按原生对象名查一至三个阶段的[连接报告](docs/facts-v1.md#connectivity-reports)。

[原始布线网格](docs/facts-v1.md#routing-grid-ranking)支持按溢出量跨层排名，并一次核对入选网格与同阶段实例的正面积重叠。

独立项目，负责设计事实、快照、查询与独立数据库。安装包名称与原实现保持一致，保留其文件 Git 历史。

指定实验结果通过 `POST /snapshots/from-run` 导入，JSON 为 `{"run_id":"生产任务ID","artifact_id":"快照产物ID"}`。成功响应保留 `snapshot` 与 `record_counts`，并返回持久化的 `import_receipt`。相同请求再次提交会返回已有快照，不重复下载或注册。

`GET /imports/{artifact_id}` 查询导入状态、生产任务、快照、尝试次数与错误；读取不会调用执行服务。失败记为 `failed`，修复原因后可再次显式提交。`POST /imports/ready` 扫描所有成功任务页，每个失败产物最多自动尝试三次，之后仍可显式重试。快照、成功标记和成功回执在同一事务写入。

此前旧数据库中被错误标成已导入的产物不在本次修改中自动清理；旧服务和历史数据库保持原位，修复历史记录需要单独核对消费者及真实快照。

从上级工作区使用：

```bash
python3 dev.py data-foundation check
python3 dev.py data-foundation shell
```

Data Foundation 安装 contracts/client wheel，原始产物通过公开 HTTP API 获取。
独立数据库默认在上级 var/data-foundation；新服务端口 18924。
使用 `python3 dev.py data-foundation serve` 启动；`--kernel-url`、`--native-root`
显式配置外部执行服务和原始 flow 目录。默认不接入旧运行状态。
smoke.py 使用已安装的包启动临时进程，不依赖原 monorepo 目录。
source_fingerprint 覆盖服务及已安装公共包；外部 producer 的溯源属于快照证据。

先前 API 和工具使用说明见 docs/original-project-readme.md（原 monorepo 安装路径
已成为历史示例）。迁移来源见 MIGRATION_SOURCE.json；完整工作区说明见上级 README。

## 0.2 ownership

本服务拥有 `/designs` 聚合、`/scope` 唯一快照选择、按精确名称/ID解析对象，以及按 snapshot 校验 run 所有权的 canonical metrics。多个候选返回 partial，零候选返回 not_found，不隐式取最新。
快照导入只接受实际产物 producer 或公开声明的 analysis parent；原始产物通过执行服务注册身份关联。精确报告路径优先匹配，ZIP 与包内成员哈希分别记录，冲突来源不绑定权威产物。

直接 Python 可以扫描 JSON 或建立内存字典；小数据下可能更快、更省空间。本服务的价值是跨进程持久查询、共同作用域和来源约束。合成 50k 对象测试不代表真实芯片性能；详见 ../admin/ACCEPTANCE_REPORT.md。

## Read and analysis boundaries (0.2.1)

Timing point queries derive nanoseconds and femtofarads from the declared point
units. Legacy points can use the existing SI defaults. Unknown load units omit
the derived `load_ff` field. HTTP requests and portable snapshot imports reject
non-finite JSON numbers. Snapshot storage and HTTP responses enforce finite JSON.

GET and `POST /query` are read-only. `resolve=1`, native pin inventory/geometry,
analysis setup, native area comparison and instance power no longer execute via GET.
Use `POST /snapshots/{id}/analyses/{operation}` for these explicit operations;
`timing-overview`, `pin-engineering`, `pin-inventory`, `analysis-setup`,
`net-inventory`, `instance-power`, `compare-inventory` retain their existing calculation
implementations during Toolkit migration. Object operations receive `name` in the JSON body.

For native instance-pin coordinates, POST to `/snapshots/{id}/analyses/pin-engineering`
with `{"name":"top/u/Q","fields":"pin.position_success,pin.position_um,instance.orientation,native_connection.net_name"}`.
An ITerm uses OpenDB getAvgXY. A port uses getFirstPinLocation and has no instance.
Omit `instance.orientation` for a port. The service checks the projection before
starting a job. The native wait is up to 120 seconds. Check `status`,
`native_query.status` and `pin.position_success` before using either coordinate.
For projected replies, GET `delivery.full_details` to inspect the original
native report. It contains the getter result in DBU. Request the joined
fields together on the first POST. A repeated unkeyed POST may run OpenROAD again.

For a connected macro ITerm, use the recoverable form on the same route from
0.2.2.dev17. POST only the exact stored `name`, `object_id` such as `iterm:12`,
and a stable `request_id` (1–64 ASCII letters, digits, underscores or hyphens).
A lost response can be recovered with the identical POST. Save `data.ticket`.
GET the same route with all ticket fields except `snapshot_id` and an optional
`wait_seconds` from 0 through 120. A successful submission means a ticket is
available. Only a verified report with `position_success=true` yields
`position_dbu` and `position_um`. Orientation and net are in `data.pin` and
come from the original database. An unsuccessful getter leaves the position
missing. The job runs the fixed Toolkits getAvgXY script without timing inputs.

`POST /snapshots/{id}/timing-queries` explicitly submits STA. Status GET does not
import results; `POST /timing-queries/{run}/import` with `{}` explicitly imports.
When a timing-overview analysis returns before its task finishes, read the Run ID
and state in `data.query_execution`. The requested `fields` apply to the finished
facts. Follow `data.availability.fresh_path_facts.status_query` until the task
succeeds, import that Run ID, then open `engineering_query` from the original
response to read the child snapshot with the original filters and fields.
`POST /imports/ready` explicitly imports completed bundles. Any configured auto-import
is a startup operation, never a read side effect.

For historical databases use `--read-only --no-auto-import`; registration and
analysis POSTs then return HTTP 403. The existing DB is opened in SQLite `mode=ro`.

Historical snapshots can be mounted with repeated `--archive-db <path>` while
new snapshots go into the independently configured `--db`. Archive SQLite
connections use `mode=ro`; duplicate snapshot IDs across databases are rejected.
The global catalog is combined, while scoped fact queries use the owning DB's
physical tables and indexes. `--archive-kernel-url` is used only for original
artifact reads; `--kernel-url` owns new execution and result import.

Cross-experiment comparison is explicit: use `mode=experiment` on timing-path or
metric comparisons. The default stage mode still requires one run/revision.
Experiment mode keeps the two scopes distinct, computes observed matched-path
arrival/required/slack deltas, and exposes registered input hashes and unknowns.
It does not label a changed-constraint result as physical improvement.

## Repeated engineering inspections

New registrations prepare a narrow per-snapshot instance table and the first ten ranked SIGNAL nets in the snapshot transaction. Preparation checks declared populations and requires unambiguous instance names, known masters and integer coordinates for the instance table. Writes to source records or projected cells invalidate the corresponding catalog entry. Readers use original records for missing projections. Comparisons across databases use the original join. Existing archives require no migration.

To accelerate an older **writable copy** offline, stop its writer and run

```bash
python -m openroad_app_data_foundation.prepare_inspections --db "$STORE" \
  --snapshot "$PLACE_ID" --snapshot "$ROUTE_ID"
```

This modifies the copy and its file digest. Keep immutable archives intact. The command checks all requested IDs before opening a writer, commits once per snapshot and reports the ready counts. Repeated execution skips published entries. An incomplete population can leave a component unprepared.

For a scoped numeric request use `GET /snapshots/{id}/facts` with `task=measure` and URL-encoded `measures`. For example, `net_count,setup_slack_ns` reads two values. With `to` set to a different stage of the same run, design and revision, `added_count>3,setup_slack_ns<0` checks the change and destination sample. Only change terms require and permit `to`. Use 1–8 distinct terms, either all observations or all comparisons. The response includes scope, domain, verified values or individual comparisons and their conjunction. A missing dependency produces a partial response without a verdict. Counts check population totals, classifications use native macro flags and paths are limited to stored samples. The broader stage review still requires all sections.

The read-only facts tasks `critical_review`, `fanout_review`, `region_counts` and `inventory_history` use native object IDs, exact geometry boundaries or explicitly ordered scopes. `stage_review` compares two stages of one design, revision and run. It covers exact-name turnover, inventories, destination setup and hold samples, and the highest fanout SIGNAL net. Its optional `criteria` selector compares measured quantities against caller-supplied thresholds. Missing sections suppress the aggregate decision. The same proof receipt covers the selected scopes, predicates and result. No fresh analysis is implied.

For timing changes without known endpoints use [timing_regressions](docs/facts-v1.md#paired-timing-regressions). It scans both stored samples, separates newly negative checks from unmatched negative samples and decomposes the largest paired slack losses. Inputs and raw report references remain in the full receipt.

## 单实例功耗的提交与恢复

在接入执行服务且允许显式分析的实例中，向 `POST /snapshots/{id}/analyses/instance-power` 提交 `{"name":"top/u[2]","request_id":"unique-job-key"}`。可加原生 `scene`。只接受原始实例名，按原始库、约束、时钟和 RC 设置运行 OpenROAD。提交响应的 `available` 只表示已取得 `data.ticket`。执行服务负责同键去重，键在该执行服务中应全局唯一。丢失回包可用相同键和完全相同请求重试。改参数后须用新键。

把回执中的 `snapshot_id` 放在路径，其他字段作为查询参数，对同一路径发 GET，可加 `wait_seconds=0..120`。单独轮询，不放入批量查询。核对任务摘要后释放数据库连接，再等待执行服务。排队、运行和失败都只返回 `partial` 和执行状态。仅在成功、身份与原始报告的大小和 SHA-256 均匹配、四项原生值有限时提供 W 数值。需要保留原始快照与执行产物。任务定义或输入变化可能使旧回执无法恢复。

无 `request_id` 的旧调用仍同步等待，非成功保留 `native_query` 和原生结果路径，即使只请求 `fields=power_w`。旧调用没有重试去重保障。只读问答不会发起分析。

## 指定路径核验与补查 · 0.2.2.dev10

`GET /snapshots/{id}/facts?task=path_trace&check=setup&startpoint=A%2FQ&endpoint=B%2FD&to=ROUTE&sections=peaks,footprint` 只读。一个设计、修订、运行中的一至三个不同阶段，按首阶段、可选 via、可选 to 的顺序查询。逐阶段要求唯一匹配、有效时序输入、数据点顺序、完整证据和一致的分组与角。列出时钟与寄生条件。只报告末减初的观测差值。默认 timing，可加 pins、peaks、footprint、increments。物理项核验原始数据库摘要、映射、连接及放置，老快照缺覆盖时需要重新导出。只对 `阶段.no_stored_match` 提示可补查。

显式提交仍走 `POST /snapshots/{id}/timing-queries`。双端点恢复模式要求 from_pin、to_pin、path_count=20、endpoint_path_count=1、32 位小写十六进制 request_id 和 UTC requested_at。用同一组参数重试，执行服务核验幂等键。GET 状态返回真实任务和父快照。读取原始输入走读连接。显式 `POST /timing-queries/{run}/import` 可传 snapshot_id、parent_snapshot_id、wait_seconds（0 到 120 的整数）。核对成功执行、唯一产物与导入身份。写锁繁忙返回 HTTP 202 和 `waiting_for_writer`，由调用方继续同一任务。原有空对象导入保留。普通问答不执行、不导入。

针对性测试覆盖三阶段、缺样本、错父快照、不同输入摘要、时钟条件、连通性、重复请求和写入繁忙。正式组合导出由 Toolkit 0.1.1.dev3 提供。

For negative target samples, [the worksheet and explicit completion API](docs/facts-v1.md#negative-sample-worksheet-and-explicit-completion)
retains all paired negatives and can submit a bounded directed batch for
missing baselines. Configure the upgraded tool worker before using the POST.
