# data-interface

## ChipEvolve Facts · 一个模型工具，按问题取证

在 Python 3.10+ 中安装 `eda_ai_client` wheel。SDK 只依赖标准库。离线示例使用合成数据，可校验源文件和数值变换，无需账户、模型或服务。

```bash
python -m pip install --no-index ./eda_ai_client-*.whl
python examples/verify_example.py
```

## 一次取数，多次判断

从 0.2.3.dev39 起，宿主为一个登记的设计指定可读取的量。调用方直接提交原话，不需要写每题的输出格式。以下配置允许省略当前阶段，变化量默认从布局到全局布线。

```python
from eda_ai_client import read_sheet

approved = dict(
    text_design="ibex", stages=["place", "global_route"],
    current="global_route", baseline="place",
    stage_measures=["max_fanout", "setup_slack_ns", "added_count", "removed_count"],
)
questions = [
    "最高扇出至少50且建立裕量低于0纳秒吗？",
    "setup slack < -3.74 ps",
    "新增实例数和删除实例数分别是多少？",
]
sheet = read_sheet(client, run_id, questions, certified=approved)
```

读数看 `answer.values`。判断看 `answer.all_match` 和按原条件排列的 `answer.checks`。假值表示有证据证明至少一项不成立。没有证据的题会出现在 `summary.pending`。样本结论不能代替时序签核。可在同一清单中添加下节的 `stage_sections`，完整报表仍须显式指定阶段。

换阈值追问时，将已保存的原始工作表字节及独立保管的 SHA-256 交给 `read_sheet(None, run_id, ["最高扇出超过50吗？"], certified=approved, saved=raw, receipt=sha256, offline=True)`。SDK 会重新核对来源和数值，在本地判断新条件。见[测量清单契约](CONTRACT.md#stored-measurement-checklists)。

## 直接查询已存的阶段报表

从 0.2.3.dev38 起，使用标准字段的流程可以按报表范围配置，不用逐题编写样例和答案格式。宿主按实际运行登记的设计和阶段创建以下清单。允许的报表种类按需缩减。

```python
from eda_ai_client import read_sheet, task_outputs

approved = dict(
    text_design="ibex",
    stages=["place", "global_route"],
    stage_sections=["inventory", "core", "clocks", "max", "min"],
)
questions = [
    "布局阶段的实例、标准单元、宏、网络各有多少？",
    "全局布线阶段的设计规模、核心区几何和时钟列表",
    "global_route worst max path, worst min path",
]
sheet = read_sheet(client, run_id, questions, certified=approved)
if not sheet["summary"]["pending"]:
    values = task_outputs(sheet, {k: row["answer"] for k, row in sheet["results"].items()})
```

每句写清一个阶段。同阶段的多道题可合并为一次读取，每道题只交付自己要求的报表。计数、核心区、时钟、已存 max 和 min 检查中裕量最差的样本是五类完整报表。需要筛选、其他单位、因果解释或新分析时，保留原条件继续调查。不能根据样本推断时序签核。此清单只读，和下文的完整任务清单分开使用。详见[范围和证据契约](CONTRACT.md#stored-section-checklists)。

## 直接读取带格式和单位的任务文件

SDK 0.2.3.dev32 支持一个完整任务或同设计任务数组。宿主预先审核标准任务及其单位、排序等规则，在有序清单中用 `tasks` 保存。调用方只提供本次问题文件。

有一批已人工核定的标准题时，可离线生成清单。下例默认读取全局布线阶段，指定端点的路径要求重算。请按本次流程选择这些规则。

```python
from eda_ai_client import compile_checklist

approved = compile_checklist(
    reviewed_tasks, stages=["place", "global_route"],
    current="global_route", path_check="setup", exact_paths="fresh",
)
```

保存返回的 JSON 为 `approved.json`。同一规则下可替换对象名的重复题会合并，含义冲突会给出题号。

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" --certified approved.json --questions tasks.json --save evidence.json
```

`read_sheet(client, run_id, tasks, certified=approved)` 只读。检查 `summary.pending`。整批答案都有可信来源后，调用 `task_outputs(sheet, answers_by_id)` 得到按原顺序排列的答案。单题对象返回一个对象，单元素列表仍返回列表。见[输入与交付契约](CONTRACT.md#typed-tasks)。勿将用户输入直接当作审核清单。

### 只交问题文字

从 0.2.3.dev37 起，宿主可在上面的 `compile_checklist` 调用里加 `text_design="chip"`，把已审核的交付规则用于这个设计。假设审核过下面这句英文及其交付规则，调用方只需提供问题数组。

```python
from eda_ai_client import read_sheet

questions = ["At global_route, report instance, standard-cell, macro and net counts."]
sheet = read_sheet(client, run_id, questions, certified=approved)
```

同样的 JSON 数组可用作 `--questions` 文件。唯一命中时，`items` 中的 `inherited_rules` 为真，`request` 记录实际问题、目标设计和继承的规则。清单没有启用此选项时仍须提供完整任务。请保留完整原话。若交付条件有变化，用完整任务显式表达并重新核定。不要混合两种输入。工具不会替调用方授权计算。

从 SDK 0.2.3.dev34 起，连接报表中的对象名可以保留 OpenDB 的原生写法。例如，原始问题中的 `top\\ALU/Y\[2\]` 无需人工改写。用 JSON 序列化器保存问题，保留模板原来的引号。仍须由服务唯一定位对象。同一批的连接问题如果只差默认数量与明确取三项，且每个阶段的证据都确认上限为三，可以共用一次读取。

## 宏引脚和实例功耗先查清单，再按需计算

SDK 0.2.3.dev29 配合数据服务 0.2.2.dev17。给出流程运行号和完整问题，先读阶段清单。

```python
from eda_ai_client import read_sheet

sheet = read_sheet(client, run_id, [
    '全局布线 宏引脚 "top/mem/A[0]" 的原生坐标、方向和连接网',
    'global_route power of macro "top/mem"',
])
print(sheet["summary"]["pending"])
```

`needs_analysis` 表示已识别请求，仍需确认原始对象、证据和计算授权。清单只读。
获授权后用[可恢复引脚计算](CONTRACT.md#native-pin-geometry)和[实例功耗](CONTRACT.md#instance-power)。
保存请求键和回执，提交丢包可用同一键重试，查结果只需回执。

## 目标阶段的负裕量有多少是新出现的

使用 SDK 0.2.3.dev26、数据服务 0.2.2.dev15，补查还需要执行服务及 Toolkits 0.1.1.dev4。用同一个流程的两个原始阶段，先给基线，再给目标。无需查路径名。

```bash
chip-timing --url "$DATA_URL" --run "$RUN" --from place --to global_route --save review.json
```

默认只读。默认检查 setup 和 hold，也可用 `--check setup` 或 `--check hold`。输出的 `receipt` 是当前文件的 SHA-256，请独立保存。完整记录里有每条负裕量的原始定位、已有基线或缺失原因。只在明确允许执行原生分析后使用下面的命令。首次就允许补查时可用新文件并去掉 `--resume`。

```bash
chip-timing --url "$DATA_URL" --run "$RUN" --from place --to global_route \
  --save review.json --resume --complete-missing
```

重复使用相同文件和参数。已保存执行号时 `--resume` 只轮询，未拿到提交响应时需再带 `--complete-missing` 以相同请求号恢复。一次只用一个进程写入可信文件。写入后保管最新摘要。可用 `--wait 0` 立即查状态，默认等 120 秒。返回码 0 表示所有目标负裕量样本都有基线，3 表示尚有未决项或作业未成功，2 表示参数或核验等错误。检查范围限于已存目标样本，不代表全设计通过。

```bash
chip-timing --save review.json --replay "$SHA256" --brief
chip-timing --save review.json --replay "$SHA256" --columns newly_negative already_negative unresolved
```

离线核验不访问服务。短报可直接用于中文交付。指定列时每个检查一行，先 setup 后 hold，仅查一类时只返回一行。每行依次为指定的计数，始终同时核对未决数和退出码。用 `--rows` 查看逐条记录。这三个输出选项互斥，短报和计数不打印摘要。SDK 可调用 `review_timing(client, run, before, after, save, complete_missing=False)`、`replay_timing(raw, receipt)`，并把返回的 `summary` 交给 `timing_counts` 或 `timing_brief`。详见[补查契约](CONTRACT.md#timing-completion)。

## 对已核验的负裕量样本追问排名

SDK 0.2.3.dev33。对同一份 `explain_timing` 返回值可以反复筛选，无需服务或模型。

```python
from eda_ai_client import focus_timing

focus_timing(evidence, "setup new loss 3")      # 新转负中裕量降幅最大的三条
focus_timing(evidence, "hold all wire 5 10")    # 连线项使裕量减少至少 10 ps，最多五条
```

只统计目标阶段已采样的违例。缺基线会影响排名时返回 `needs_baseline`，不交付部分排名。详见[筛选契约](CONTRACT.md#timing-selection)。

从 0.2.3.dev35 起，若要查多条退化路径反复出现的不利段，核验时加 `segments=True`。示例按覆盖路径数取前三个连线段。每条路径的损失门槛为 0.5 ps。

```python
evidence = explain_timing(raw, receipt, reports=reports, segments=True)
focus_timing(evidence, "setup all shared-wire 3 0.5")
```

只统计总裕量进一步变差的目标违例，每段至少覆盖两条路径。结果中的合计按路径累加，不能据此推断物理原因或修复收益。

从 0.2.3.dev36 起，可直接判断覆盖路径数。下面检查同一段连线是否在至少 16 条退化违例上各损失至少 0.9 ps。先看 `status`，仅在 `available` 时使用布尔值 `meets`。缺基线时没有该字段。

```python
result = focus_timing(evidence, "setup all shared-wire >=16 0.9")
```

### 只够排查几个段，怎样覆盖更多不同路径

从 0.2.3.dev40 起，使用上面带有段证据的 `evidence`。例如，最多排查三个段，看它们合起来覆盖多少条退化路径。

```python
result = focus_timing(evidence, "setup all cover 3")
if result["status"] == "available":
    print(result["covered"], result["regressions"], result["proven_optimal"])
    for segment in result["segments"]:
        print(segment["from_pin"], segment["to_pin"], segment["additional_paths"])
```

`cover-cell` 或 `cover-wire` 可限定种类。每条路径仅在第一次覆盖时计入新增，完整证据仍保留重叠。检查 `uncovered` 可以区分加大预算可能有帮助的路径和没有符合条件的重复段的路径。只有 `proven_optimal` 为真时才证明了覆盖条数最优。详见[契约](CONTRACT.md#distinct-path-coverage)。

### 多个问题只核验一次

从 0.2.3.dev41 起，可传入完整问题数组。下面两句共用 setup 的选择。第二句的数字在宿主审核过的文字中替换，输入方不能自己定义规则。

```python
from eda_ai_client import compile_timing_requests, explain_timing, focus_timing

questions = ["both all cover 3/2", "建立违例排查，按不同退化路径覆盖选最多3个重复不利段。"]
templates = {"建立违例排查，按不同退化路径覆盖选最多{n}个重复不利段。": ["setup all cover {n}"]}
plan = compile_timing_requests(questions, check="both", templates=templates)
evidence = explain_timing(raw, receipt, reports=reports, segments=plan["segments"])
results = [focus_timing(evidence, q) for q in plan["selections"]]
for item in plan["items"]:
    if "reason" in item:
        print(item["question"], item["reason"])
        continue
    matches = [results[i - 1] for i in item["selections"]]
    print(item["question"], [r["status"] for r in matches])
```

双检查的 3/2 指 setup 最多三段、hold 最多两段。仅当每个结果都为 `available` 时才算该题完成。未知限制、歧义和超出本次检查范围的要求会保留原话。见[清单契约](CONTRACT.md#timing-request-lists)。

从 0.2.3.dev42 起，排查范围、数量、覆盖目标和逐路径损失下限可分句表达。不同操作可在一条消息内分别写明，任一操作缺条件都会保留整条消息待查。下例中，前半句覆盖两类检查，后半句单独按 setup 裕量降幅排名。程序只读一次证据，调用方按三个序号取结果。

```python
question = (
    "在所有退化的建立和保持违例中，各选3个重复不利段，尽量覆盖更多不同路径。"
    "另外列出setup全部违例中裕量降幅最大的前2条路径。"
)
plan = compile_timing_requests([question], check="both")
assert plan["selections"] == ["setup all cover 3", "hold all cover 3", "setup all loss 2"]
```

内置句式仍有边界。用两个独立问题时也可以直接传两项数组，每项都有自己的处理状态。宿主审核的模板只能匹配完整原话。

## 每条负裕量变化是怎么构成的

SDK 0.2.3.dev31 可基于上面的工作表读取两个阶段的原生证据。在线命令的 `--resume` 复用原工作表，首次读取时去掉该选项并选一个新文件。仅在明确授权时加 `--complete-missing`。

```bash
chip-timing --url "$DATA_URL" --kernel "$KERNEL_URL" --run "$RUN" \
  --from place --to global_route --save review.json --resume --explain reports
chip-timing --save review.json --replay "$SHA256" --explain reports --brief
```

第一条命令返回摘要、两种排名、回执和报告摘要列表。使用其最新回执执行第二条命令，保留工作表和私有报告目录。加 `--rows` 查看全部路径。没有基线的行不做分解。完整性检查失败时不会从别的阶段或最新作业猜测答案。

宿主可用 `compile_timing("从布局到全局布线，分解负裕量变化")` 或 `compile_timing("place global_route both")` 得到传给 `review_timing` 的 `before`、`after`、`check`。返回 `None` 时保留原要求继续调查。程序不会从问题文本推断授权。用 `explain_timing(raw, receipt, reports=directory, client=client)` 生成同一份分解，离线时省略客户端。详见[数值与证据约定](CONTRACT.md#negative-slack-breakdown)。

## 不知道路径名，怎么查时序退化

SDK 0.2.3.dev25 和数据服务 0.2.2.dev14 支持一次读取两个阶段的已存时序样本。

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" --save timing.json '从布局到全局布线，检查时序退化'
```

单独检查某一类可用 `布局 → 全局布线，setup 时序退化前 3 条`。先看每侧的负裕量有多少能配对，再看配对中新转负的样本和退化排名。两次最差记录可能来自不同端点。相同起终点也可能经过不同的数据引脚。时钟设置、约束文件或寄生参数的变化会限制结论。程序不判断原因或发起补查。

```python
from eda_ai_client import EdaAiClient, StageSession

def review(url, run_id):
    stages = StageSession.from_run(EdaAiClient(data_url=url), run_id, ["place", "global_route"])
    result = stages.ask("从布局到全局布线，检查时序退化")
    if result["status"] != "available":
        return result
    gaps = stages.select_timing_gaps(result["receipt"], check="setup")
    return result, gaps
```

`gaps` 含后一个阶段无法配对的负裕量样本。每条都有原始名称、条件、裕量和原因。按需传入 `side="before"` 查看前一阶段。两次读取共用已经核验的证明，提取清单无需网络。详见[接口契约](CONTRACT.md#paired-timing-regressions)。

## 只有运行号，怎样一次交付多项检查

安装 SDK 0.2.3.dev30。给出数据服务、流程运行号和每项的完整原话。

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" \
  'place clocks' '全局布线，哪条网扇出最高？' '从布局到全局布线，实例变化'
```

要把完成项直接交给调用程序，加 `--save answers.json`。屏幕只列统计、待查原话、文件和摘要。文件必须是新路径。模型只需看到待查项。退出码 0 表示全部可用，2 表示仍有未完成项，1 表示输入或读取出错。程序不会提交 EDA 作业。

```python
from eda_ai_client import EdaAiClient, read_sheet

batch = read_sheet(EdaAiClient(data_url=url), run_id, questions)
for item in batch["items"]:
    result = batch["results"][item["id"]]
    if result["status"] == "available":
        print(item["question"], result["answer"], result["receipt"])
pending = batch["summary"]["pending"]
```

`questions` 是非空字符串列表。可用 `--questions questions.json` 读取同样的数组。缺少阶段、要求归因或需要新计算的项保留待查。若已收集同一端点的原始条件补查，SDK 会查找唯一匹配并让服务复核来源。

### 一条路径只写一次

首问写明阶段顺序、setup 或 hold、原始起终点和所需读数。下面的引脚名要换成设计里的真实名称。一个清单只用一个起始问题时，其余各项可以写“同一路径”或“same path”。这些问题共用一次取证。普通短问不需要报表配置。

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" --save path.json \
  '从布局到全局布线，setup 路径 core/A/Q → core/B/D，各阶段的裕量和末阶段减首阶段的裕量差' \
  '同一路径，实例数和网数' 'same path, cell delay and wire delay'
chip-sheet --run "$RUN" --reuse path.json --receipt "$SHA" --offline '同一路径，网数'
```

把首次返回的摘要单独保存为 `SHA`。离线简写要求完整清单中只有一份可用的原始路径证明。多条路径、多份证明、混合问题或缺失字段时，请显式指定阶段和路径，或补充所需证据。涉及重算、额外条件或归因的要求会留在待办里。已存样本缺路径不能证明设计中没有这条路径。末阶段减首阶段只反映观测差异。

### 按待办题号重算路径

已有联网清单时，从回执取 `record`、`receipt` 和待办 `id`。要新算时，在完整短问前加“重算”。读取清单只检查证据，有旧值也不会拿来交付重算题。下例的第一步会留下待办并以 2 退出。

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" --save path.json \
  '重算从布局到全局布线，setup 路径 core/A/Q → core/B/D，各阶段的裕量、数据路径引脚序列和末阶段减首阶段的裕量差'

# 仅在已授权重算时执行。SHA 是第一步单独保存的 receipt。
chip-trace --url "$DATA_URL" --sheet path.json --receipt "$SHA" --item 1 \
  --fresh path.job --deliver result.json
```

- `fresh-path` 对应 `--fresh`，重算所列全部阶段。普通查询只缺已存样本时，`complete-path` 对应 `--complete-missing`，只补 `analysis_stages` 中的阶段。缺其他证据时不能这样处理。
- 已排队时将 `--fresh path.job` 换成 `--resume path.job`，其余参数不变。提交答复丢失或某阶段未提交时，用原提交命令重试。同一份清单和相同模式下，相同快照、端点和检查可共用计算。另起一份联网清单表示新的意图。
- 只交付 `available`。完整结果写入新文件，回执含文件摘要 `sha256` 和事实摘要 `receipt`。题目要求末减首时，回执也给出 `slack_change_ns`，无需再把引脚列表送进模型。离线重放的文件不能用于提交。详见[交接契约](CONTRACT.md#pending-path-calculations)。

### 同样的工程报表换一批对象

固定工作流可以把已核对的报表放进 `approved.json`。例如下面的报表只交付按包围盒中心曼哈顿距离和名称升序排列的两个近邻及距离。配置者负责事先确认单位、范围、排序、完整性和字段。不要把模型推测或用户上传的格式直接设为可信。

```json
[
  {
    "id": "near",
    "question": "At place, return the two closest cells to U1, by Manhattan distance. Give names and distances in um.",
    "answer_schema": {
      "type": "object",
      "properties": {
        "instances": {
          "type": "array",
          "items": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "distance_um": {"type": "number"}}
          }
        }
      }
    }
  }
]
```

```bash
chip-sheet --url "$DATA_URL" --run "$RUN" --certified approved.json \
  --save answers.json \
  'At place, return the two closest cells to core/U7, by Manhattan distance. Give names and distances in um.'
```

传新问题时，只有唯一匹配才执行。上例只允许换对象名。额外限制、改单位或改数量都会保留待查。单独传 `--certified approved.json` 则执行原清单。Python 入口使用 `certified=reports`，传入已读取的数组。模板不包含上一轮的答案、快照或回执。

如果流程已确定阶段顺序，可以把报表数组放进以下配置的 `reports` 字段。当前阶段 `current` 和路径类型 `path_check` 按需提供。指定路径报表必须有检查类型。使用 max 或 min 表达的报表需要先核对导出器语义。下例只交付当前阶段同一起终点的 setup 裕量，传入新的完整原话时可替换两个引脚名。

```json
{
  "stages": ["place", "global_route"],
  "current": "global_route",
  "path_check": "setup",
  "reports": [
    {
      "id": "slack",
      "question": "For setup path A/Q -> B/D, report slack.",
      "answer_schema": {"type": "object", "properties": {"slack_ns": {"type": "number"}}}
    }
  ]
}
```

如果流程要求所有指定起终点的路径都重新分析，在有序清单中加 `"exact_paths": "fresh"`，同时指定 `path_check`。原报告最差路径仍查原始报告。允许同一种矩形相交问题更换坐标时加 `"vary_regions": true`。区域由坐标确定，`around` 后的名称只作说明。重复匹配的模板会留待查。

获准批量计算时，调用方保管原始清单字节、可信摘要和私有作业目录。先核对待办给出的模式和阶段。下面示例明确重算第 1 项，只补第 3 项缺少的阶段。

```python
from eda_ai_client.sheet_trace import analyze_sheet_paths

batch = analyze_sheet_paths(client, saved, receipt=sha,
                            items={"1": "fresh", "3": "missing"}, directory=job_dir)
```

只交付 `batch["results"]` 中状态为 `available` 的项。传入 `resume_only=True` 时只恢复已有回执，可导入完成结果，不提交新作业。详见[路径计算契约](CONTRACT.md#pending-path-calculations)。

同一次运行重试时，在原命令中加 `--reuse answers.json --receipt "$SHA"`，另选一个新文件保存结果。摘要使用第一次返回并单独保存的值。在线重新确认快照和补查清单，只重取未完成或缺失的事实。另加 `--offline` 后完全不访问服务，仅使用原来精确匹配的证明。详见[清单契约](CONTRACT.md#stage-work-lists)。

## 先把整批原话交给 SDK

宿主已经选好一份结果时，只需给出完整问题。一次传一组，程序会合并兼容的读取。已答部分直接展示，留在本机的证明可供追问。

```python
from eda_ai_client import EdaAiClient, FactSession

with EdaAiClient(data_url=data_url) as client:
    session = FactSession.from_results(client, result)
    batch = session.ask_many(["设计摘要", "最差hold路径", "WNS", "为什么时序变差"])
    for question, row in batch["results"].items():
        if row["status"] == "available":
            print(question, row["answer"])
        else:
            print("待调查", question)
    more = session.ask_many(["面积", "总功耗"], saved=batch["proofs"])
```

两份结果按基线、候选的顺序传入，提问用 `["候选评审", "比较功耗", "实例变化"]`。流程阶段使用 `StageSession.from_run(client, run_id, ["global_route"], current="global_route")` 绑定，再调用同一个 `ask_many`。例如 `["M2-M9 拥塞热点前3个", "M2-M9 网格溢出排名"]`。排名只在原层范围内复用。

传入 `saved` 后只查本批保存的完整证明，空字典也禁止联网。保存到磁盘时，请将可信摘要单独保管。原始读数有 `receipt`，从大报告提取的答案保留 `source_receipt` 和筛选条件。未答项保留完整原话及状态。详见[批量读取契约](CONTRACT.md#batch-reads)。

## 直接问读数是否满足条件

单份结果可以问 `session.ask("功耗低于2.3mW吗？")`。有两份结果时，用原来的入口指定方向。

```python
session = FactSession.from_results(client, baseline, candidate)
questions = ["功耗至少降了5微瓦且建立裕量损失不超过2皮秒吗？", "为什么功耗下降"]
batch = session.ask_many(questions)
row = batch["results"][questions[0]]
if row["status"] == "available":
    print(row["answer"]["matched"], row["answer"]["checks"])
again = session.ask_many(["功耗下降超过10微瓦吗？"], saved=batch["proofs"])
```

`matched=False` 表示读数不满足所问条件。证据缺失、问题不完整或询问原因时保留原题待查。两份结果比较绝对值要点明候选，例如 `候选总功耗低于2.3mW且建立裕量大于38ps`。差值为候选减基线。判断只适用于已记录的角和条件，不能决定采用。见[条件与回放](CONTRACT.md#measured-conditions)。

追问也可沿用比较对象的全称，例如“候选运行的功耗比基线方案低吗”“候选的建立松弛量大于基线的建立松弛量吗”“候选的面积或总功耗是否低于基线”。若比较绝对值和变化量，分别说清楚所指对象。无须先让模型把原话翻译成条件式。

“降功耗至少 5 微瓦了吗？”和 `delta_POWER_TOTAL<=-5uW` 代表同一条件。“两项时序裕量都没变差吗？”同时检查建立和保持两项有符号裕量各自不低于基线。需要核对解析方向时，查看 `checks` 中每项的 `field`、`change`、`op` 和 `limit`。

核对通过的条件会返回 `expression`，例如 `delta_POWER_TOTAL<=-5uW and delta_WS>=-2ps`。程序会重新解析并逐项核对，不能精确还原时返回空值。确认它与原意一致后，可以把这条短式交给另一对已绑定的结果重新计算。原始条件、证据和比较范围各自保留。

已固定同一来源和一组候选时，可用一次 `screen_results(client, baseline, candidates, tradeoffs=True, checks=["功耗下降", "候选建立裕量>38ps"])` 分别列出所有匹配者。先看整组证据是否齐全，再检查 `answer["checks"]` 里每个问题的状态。没有匹配者与问题待查分开返回。前沿之外的候选也会参与判断。详见[分组条件](CONTRACT.md#cohort-conditions)。

## 看全局布线的网格和重叠实例

```bash
chip-facts --url "$DATA_URL" --run "$RUN" --ask '全局布线 M2-M9 拥塞热点前3个' --text --save grid.json
```

一次返回合并排名、网格坐标、容量、使用量、溢出、原表行号、重叠标准单元数和宏名单。只看排名用 `全局布线 M2-M9 网格溢出排名`。连续层用 `M2-M9`，仅两个层用 `M2,M9`。先看有溢出的网格数。溢出全部为零时，排第一也可能只是利用率最高。几何重叠不能证明拥塞原因。

需要服务端配置原生报告根目录和含生产者清单的同阶段快照。证据不足时停止。保留单独可信的 SHA-256，可用 `chip-facts --stage "global_route=$SID" --replay grid.json --receipt "$SHA" --text` 离线核对。详见[网格契约](CONTRACT.md#routing-grid-questions)。

## 一个阶段先用一条命令

已有流程快照时，给出数据服务地址和运行 ID 即可读阶段概览。只关心部分字段时，可以省掉不相关的查询。

```bash
chip-facts --url "$DATA_URL" --run "$RUN" --brief global_route
chip-facts --url "$DATA_URL" --run "$RUN" --brief place --fields clocks,max --answer-only
chip-facts --url "$DATA_URL" --run "$RUN" --ask 'place 时所有时钟周期都不大于 1 ns 吗？'
```

`max`、`min` 分别取已保存的对应类型检查中裕量最低的一条，包含异步组。完整回执能核对来源。只看实际结果时可用 `--answer-only`。筛选多个运行可以重复指定 `--run`。

```bash
chip-facts --url "$DATA_URL" --run "$A" --run "$B" --exceptions-only \
  --ask '从布局到全局布线，实例数和网数是否都没有增加？' --save proofs.json
```

这条命令对每个运行单独比较两个阶段。`matched` 是满足条件的运行数，`unmatched` 是不满足的运行数，`unavailable` 是未能核实的运行数。遇到后者仍会列出可用结果，并以退出码 2 报告不完整。输出和证明可能包含设计机密，请只保存在授权范围内。

```python
from eda_ai_client import EdaAiClient, StageSession

def clocks_and_worst(url, run):
    session = StageSession.from_run(EdaAiClient(data_url=url), run, ["place"])
    report = session.brief("place", fields="clocks,max")
    if report["status"] != "available":
        return report
    return session.select_brief(report["receipt"], fields="max")
```

最后一行只复用已核实的记录。自然语言入口支持完整短句，未知条件需进一步调查。宿主已有可信输出格式时，可用 [阶段报告契约](CONTRACT.md#stage-reports) 直接指定字段。

## 多个候选中找极值

给一份基线和同一目标下的多个候选。结果必须含已注册的 ORFS 最终快照。固定任务可直接给字段名和筛选条件。

```bash
chip-facts --url "$DATA_URL" --result "$BASE" --candidate "$A" --candidate "$B" \
  --min POWER_TOTAL --where 'WS>=base,HOLD_WS>=base,AREA<=base' --save comparisons.json
chip-facts --result "$BASE" --candidate "$A" --candidate "$B" \
  --saved-comparisons comparisons.json --receipt "$SHA256" \
  --ask '最高 WS，满足面积不超过基准' --text
```

第一次输出的 `receipt` 是新文件的 SHA-256，需由宿主独立保存为第二次的 `SHA256`。回放重新验证每个候选的比较证明，使用新问题中写明的完整条件。缺证据时不返回全组极值。并列时保留全部。空集表示没有候选满足条件。

`base` 是对应指标的基线值，`delta_AREA` 是候选面积减基线面积。多个条件须同时成立。WS 和 HOLD_WS 使用带符号的最差裕量，单位 ns。总功耗使用 W，实例面积使用 µm²。这里只比较实测数据，平台另行检查冻结约束。详见[筛选契约](CONTRACT.md#final-ppa-screening)。

## 评审多个候选的功耗与时序

```bash
chip-facts --url "$DATA_URL" --result "$BASE" --candidate "$A" --candidate "$B" \
  --tradeoffs --text
```

一次读取可得六项指标的帕累托前沿，以及降低功耗至少要让出的裕量。添加 `--loss-ps 0,0.167,2` 可直接问三档预算。要求面积和两项 TNS 不变差，setup 与 hold 最差裕量的损失分别不超过该档上限。总功耗必须降低。SDK 没有平台的冻结约束和搜索状态，宿主可通过 `screen_results(..., tradeoffs=True, eligible=run_ids)` 限定排名。查看[取舍规则和追问边界](CONTRACT.md#power-and-timing-tradeoffs)。

## 只交给宿主一句话

宿主知道运行 ID 时，可以先把问题原样交给 SDK。能完整解析的请求只读取已有证据。下面这句同时取时钟表和已保存的最差 max 路径。

```bash
chip-facts --url "$DATA_URL" --run "$RUN" --ask '全局布线的时钟表和最差 max 路径'
chip-facts --url "$DATA_URL" --run "$RUN" --current place --ask '时钟表'
```

```python
from eda_ai_client import EdaAiClient, EdaAiError, StageSession

def stored_answer(url, run, question):
    try:
        session = StageSession.for_question(EdaAiClient(data_url=url), run, question)
        return session.ask(question)
    except (ValueError, EdaAiError) as exc:
        return {"status": "needs_investigation", "reason": str(exc)}
```

先检查结果是否为 `available`。缺少阶段、对象不明确、要求不同单位、增加过滤条件或要求解释原因时，可能需要补充信息。已知目标字段可直接用 `--brief` 和 `--fields`。SDK 不会启动模型或补算。

## 只有运行名时，直接问阶段和对象

```bash
chip-facts --url "$DATA_URL" --run "$RUN" \
  --ask '从布局到全局布线，复核网络连接 "N"' --fields load_count,drivers,load_change
```

把 N 换成实际网络名。也可以问 `全局布线 复核宏连接 "M"`、`布局 实例连接 "U"`、`从布局到全局布线，复核共网 "A" 与 "B"`。默认返回一个有界的报告和收据。省略 `--fields` 可以查看可用值。用 `--save proof.json` 将完整证据保存在宿主。收据另存，证明包中可能有私有路径。

```python
from eda_ai_client import EdaAiClient, StageSession

def read(url, run, name):
    client = EdaAiClient(data_url=url)
    stages = ["place", "global_route"]
    session = StageSession.from_run(client, run, stages)
    result = session.links(stages, kind="net", name=name, fields="load_change")
    if result["status"] != "available":
        return result
    return session.select_links(result["receipt"], fields="instance_count,macro_count")
```

同一收据的追问只在本地取字段。服务必须已有唯一匹配的流程快照。出现歧义时请明确绑定快照。未识别的附加要求仍需调查。详见[连接报告契约](CONTRACT.md#connectivity-reports)。

## 先试一条原话

宿主一次绑定阶段。已知当前阶段后，用户可以省略阶段名。只有问实例变化时才需要基准。模型无需选择表、调用顺序或证据字段。

```python
from eda_ai_client import EdaAiClient, StageSession

def answer(url, place_id, route_id, question):
    with EdaAiClient(data_url=url) as client:
        stages = {"place": place_id, "global_route": route_id}
        session = StageSession(client, stages, current="global_route", baseline="place")
        result = session.ask(question)
        if result["status"] == "needs_investigation":
            return session.prepare(question)  # 仅供后续调查，可能没有证据
        return result
```

```bash
chip-facts --url "$DATA_URL" --stage "place=$PLACE_ID" --stage "global_route=$ROUTE_ID" \
  --current global_route --baseline place --ask '新增实例数和标准单元数分别是多少？'
```

也可问“最高扇出至少50且建立裕量低于0纳秒吗？”。只查需要的记录。时间取已存样本中裕量最小的路径，扇出取最高扇出 SIGNAL 网的负载引脚数。返回的 `all_match=false` 表示至少一项条件不成立。缺证据时没有总判断。需要复核时用 `--save proof.json` 保留完整回执包。

## 追踪同一条路径

已知运行、观察顺序、两个引脚和检查类型，就能直接问。无需先枚举快照或字段。

```bash
chip-trace --url "$DATA_URL" --run "$RUN" --stage place --stage global_route \
  --path "$START_PIN" "$END_PIN" --check setup --ask '各阶段的单元延迟和连线延迟'
```

同一路径要反复问，首次把上面的 `--ask '…'` 换成 `--save trace.json` 保存全量只读证据。单独保存响应中的 `receipt`。只读部分字段时也可以保存，但后续只能复用已读取的章节。离线追问时无需服务地址、原始参数或执行权限。

```bash
chip-trace --replay trace.json --receipt "$SHA" --at global_route --ask '实例数和网数'
chip-trace --replay trace.json --receipt "$SHA" --ask '末阶段减首阶段的裕量差'
```

已有完成并导入的定向任务时，使用原服务、原任务文件和最终成功回执取回证据。它只读取已交付的观测，不会轮询、导入或提交。后续可用上面的 `--replay` 追问。

```bash
chip-trace --url "$DATA_URL" --collect "$JOB" --receipt "$FINAL_SHA" --save collected.json
```

原始结果缺一个阶段会阻止全量比较。要同时交付独立问题，用下文的 `reader.reports`。只问某一阶段时直接指定该阶段。检查类型与顺序由宿主确认。不能由观测差值推断原因。

指定阶段顺序、起点、终点和 setup 或 hold。只要几个值时，用 `--fields` 选择要交付的字段。

```bash
chip-trace --url "$DATA_URL" --stage "place=$PLACE_ID" --stage "global_route=$ROUTE_ID" \
  --path "$START_PIN" "$END_PIN" --check setup --fields slack_change_ns,slack_ns,net_count
```

这条命令只读。缺少样本时返回 `partial` 和具体阶段，不能据此断言路径不存在。已授权原生计算时，在命令末尾加 `--complete-missing "$JOB"` 仅补缺失阶段，或加 `--fresh "$JOB"` 重新计算所有指定阶段。每个独立任务使用新的私有文件名。排队或等待写入后用 `chip-trace --url "$DATA_URL" --resume "$JOB"` 继续取回已提交的结果。可追加 `--fields slack_change_ns`。如提交回复丢失、文件中还没有执行编号，重试相同的原命令和文件。保留任务文件，服务端才能用同一个键去重。

```python
from eda_ai_client import EdaAiClient, StageSession

session = StageSession(EdaAiClient(data_url=url), {"place": place_id, "global_route": route_id})
path = dict(startpoint=start_pin, endpoint=end_pin, check="setup")
order = ["place", "global_route"]
# 调用方已经知道交付要求
values = session.trace(order, **path, fields="slack_ns,slack_change_ns")
# 已选好路径，分别提出跨阶段和单阶段问题
reader = session.path_reader(order, **path)
batch = reader.reports({
    "trend": {"fields": "slack_ns,slack_change_ns"},
    "size": {"at": "global_route", "question": "实例数和网数"},
    "pins": {"at": "global_route", "question": "数据路径引脚序列"},
})
print(batch["results"]["size"], batch["pending"])
# 留存 batch["proofs"]，只把未完成的问题交给调查者。
# 需要模型提出候选字段时才调用以下两行
tool = reader.tool()
proposal = reader.call({"fields": ["net_count", "instance_count"]})
```

模型选择只得到 `needs_investigation`，有候选结果时检查 `proposal["evidence"]`。宿主仍需核验问题、字段与适用范围。既定格式可传 `schema=` 或 `--schema FILE`，文件只包含内层 answer 对象的类型契约。单阶段可直接选字段，多阶段的逐阶段字段位于 `stages`。默认展开全部分组，长路径建议显式选字段。更多细节见 [契约](CONTRACT.md#exact-path-traces)。

## 让宿主处理实例名和功耗任务

已知道快照和实例名，且这一次计算已经获得授权时，只需一条命令。把 `job.json` 放在该任务的专属工作目录。等待超时、进程中断、提交回包丢失都可原样重试。另一次新计算请换新文件。

```bash
chip-power --url "$DATA_URL" --snapshot "$ROUTE_ID" --name 'top/u[2]' --save job.json --answer-only
```

成功时上层可以直接交付 `answer` 内的 `internal_w`、`switching_w`、`leakage_w`、`total_w` 四个数。退出码 2 仍在等待，1 表示失败或异常。这两种情况都没有可交付的功耗。去掉 `--answer-only` 会保留原始报告标识和摘要。已有回执可用 `chip-power --url "$DATA_URL" --resume job.json` 只读核查。

收到原话时可先用下面的两个只读入口。它们不会提交计算。

```bash
chip-facts --stage "global_route=$ROUTE_ID" --current global_route --ask '实例 "top/u[2]" 的功耗是多少？'
chip-facts --url "$DATA_URL" --stage "global_route=$ROUTE_ID" --current global_route --mentions '确认一下 top/u[2] 和 top/u[3] 的名字'
```

第一条只给出 `needs_analysis` 计划。第二条用快照核对原文里的对象，返回 `needs_investigation` 和出现位置。两者均退出 2。出现一次也可能是在说“不要运行”，上层须另行判断操作、对象与授权。查网或引脚可加 `--kind net` 或 `--kind pin`。详见[契约](CONTRACT.md#instance-power)。

## 一次拿到阶段体检

宿主绑定同一设计、修订和运行中的两个阶段。目标阶段需要物理数据和已存时序样本。模型可以原样转交问题，宿主也可直接调用 SDK。

```bash
chip-facts --url "$DATA_URL" --stage "place=$PLACE_ID" --stage "global_route=$ROUTE_ID" \
  --ask '从布局到全局布线，阶段体检' --save stage-proof.json

chip-facts --url "$DATA_URL" --stage "place=$PLACE_ID" --stage "global_route=$ROUTE_ID" \
  --ask '布局到全局布线，建立裕量 < 0 ns 且 最高扇出 ≥ 50'
```

第一条对比规模、实例增删和换型，复核目标阶段已存的最差 setup 与 hold 路径，并核对最高扇出 SIGNAL 网的接收范围。第二条只返回所问的数值、逐项判断和合取结果。条件由提问者给出，判断成立不表示满足设计规范。仅在 `status=available` 时引用结论。`partial` 需补证，`needs_investigation` 提供语法示例，示例不会自动执行。

向模型暴露单个工具时，运行带相同阶段参数的 `chip-facts --question-schema`，将 `question` 交给 `StageSession.ask`。只在确实需要任意字段选择时暴露完整 `--schema`。其他工程问题见 [公共契约](CONTRACT.md#stage-inspections)。

## 用实验结果直接提问

服务在线时可绑定一次已完成实验的 result.json。模型和用户无需记住快照编号。

```bash
chip-facts --url "$DATA_URL" --result "$BASE" --ask 'WNS是多少？'
chip-facts --url "$DATA_URL" --result "$BASE" --ask '最差setup路径的最大slew和电容'
chip-facts --url "$DATA_URL" --result "$BASE" --candidate "$NEW" --ask '候选评审' --save review.json
```

```python
from eda_ai_client import EdaAiClient, FactSession

def ask(data_url, result, question):
    session = FactSession.from_results(EdaAiClient(data_url=data_url), result)
    reply = session.ask(question)
    proof = session.proof(reply["receipt"]) if "receipt" in reply else None
    return reply, proof
```

已有的 `FactSession(client, result["snapshot_ids"])` 也可以直接使用 `session.ask(question)`。

这是有限的中英文问法。支持 `设计概览`、`top 3 worst hold paths`、`实例 "U1" 的位置`、`网络 "n1" 的扇出`、`实例对 "A" 和 "B"`。比较请同时绑定两份实验结果，可问 `对比WS和面积`、`单元替换统计`。裸 WS 表示 setup 的带符号最差裕量，WNS 截断在零，裸功耗表示总功耗。最差路径仅限已存样本，默认 setup。

只有 `available` 可直接返回。`partial` 请保留缺失项。`needs_investigation` 表示未能完整识别或绑定不明确，短句无法识别时不会读取。若已读取但字段不足，响应可能带有收据。请进入调查或补充条件，避免强迫模型从一组不适用的工具中选择。后两种情况 CLI 退出码为 2，输入或服务错误为 1。

## 原样转交问题与跨阶段查询

在模型调用之前可直接把用户原话交给 `session.ask(question)`。必须使用函数调用时，可把 `session.question_tool()` 绑定到 `session.ask(**arguments)`。这个短接口只接收完整问题，不能选新快照。需要精确参数时保留原有的 `session.tool()` 和 `session.call(arguments)`。

已有实验的物理和时序快照可分开绑定。可问 `哪条网扇出最高？`、`离 U2 最近的 5 个实例`、`最差建立路径端点位置` 或 `setup 路径复核 A/Q → B/D`。最后两种要求两份快照引用同一设计数据库。严格区分已存时序样本和指定端点的原生复核。

同一运行有多阶段快照时可显式绑定阶段。每个阶段名对应一份具备所需数据的快照。多阶段方向始终取自问题，顺序与绑定顺序无关。

```bash
chip-facts --url "$DATA_URL" --stage place="$P" --stage global_route="$G" --ask '从布局到全局布线，实例 U2 移动了多远？'
chip-facts --url "$DATA_URL" --stage global_route="$G" --ask '全局布线，扇出前 5 条' --save rank.json
```

```python
from eda_ai_client import StageSession

session = StageSession(client, {"place": p, "global_route": g})
answer = session.ask("place → global_route turnover")
trace = session.ask("place → global_route hold 路径变化 A/Q → B/D")
loads = session.ask("place → global_route 网络变化 data[3]")
pins = session.ask('global_route 引脚统计 ["A","B"]')
```

`needs_analysis` 给出待授权的端点请求。读请求永远不会提交作业。已有补查结果时，构造会话时传入 `supplements={"endpoint_job": supplemental_id}`，然后调用 `session.ask("global_route worst setup to B/D", supplement="endpoint_job")`。作业的父快照、过滤条件、输入哈希及分析条件必须匹配。

需要固定字段、明确的执行入口或限制说明时，见 [接口契约](CONTRACT.md)。

## 模型自选参数

服务在线时，宿主只需绑定允许本次会话访问的快照。下面的代码将一个函数交给支持函数调用的模型。应用负责把模型返回的 JSON 参数传给 `call`，向模型回传 `answer` 所在的紧凑结果，并留存证明。模型不会获得 HTTP、脚本或任务提交权限。

```python
from eda_ai_client import EdaAiClient, FactSession

session = FactSession(EdaAiClient(data_url="http://127.0.0.1:18924"),
                      {"chip": "tutorial-finish"})
tools = [session.tool()]  # Responses API. Other hosts can use tools[0]["parameters"].
arguments = {"snapshot": "chip", "task": "metrics", "names": ["WS", "WNS", "AREA"]}
result = session.call(arguments)
proof = session.proof(result["receipt"])  # no second round trip
if result["status"] == "available":
    print(result["answer"])
else:
    print(result["missing"])
```

也可以直接运行以下命令。替换快照 ID 即可连接现有设计。离线回放应使用经可信渠道取得的原收据。

```bash
chip-facts --bind chip=tutorial-finish --schema
chip-facts --bind chip=tutorial-finish --call '{"snapshot":"chip","task":"metrics","names":["WS","WNS","TNS","AREA"]}' --save proof.json
chip-facts --bind chip=tutorial-finish --replay examples/example-proof.json --receipt 2e517f4947070fdddebed1e2c181c22842bea64585d8763a309f3bbfbc50a87f
```

`--call -` 从标准输入读 JSON。完整、部分、失败分别退出 0、2、1。详见 [接口契约](CONTRACT.md)。示例文件随接入包和源码提供，安装 wheel 后也可以只用 CLI。

独立项目，负责对外接口契约和标准库 Python SDK。安装包名称与原实现保持一致，保留其文件 Git 历史。

从上级工作区使用：

```bash
python3 dev.py data-interface check
python3 dev.py data-interface shell
```

Data Interface 没有独立服务进程，没有运行依赖。
公开契约见 CONTRACT.md，SDK 通过 `from eda_ai_client import EdaAiClient` 使用。
默认显式传入 Data Foundation 的 data_url；原始产物工具另需 Execution Foundation
的 kernel_url。SDK 不导入任何应用内部源码。

先前 API 和工具使用说明见 docs/original-project-readme.md（原 monorepo 安装路径
已成为历史示例）。迁移来源见 MIGRATION_SOURCE.json；完整工作区说明见上级 README。

## 0.2 boundary

发布 15 个工具 schema、标准库 HTTP SDK 和 py.typed。设计目录、名称解析、快照选择、指标归属都由服务处理；执行 run 的过滤/分页及产物 kind 过滤传到 EF。SDK 不做 N+1 聚合。名称与 object_id 必须显式区分，URL 编码保留斜杠、加号、百分号和字面 net: 前缀。

curl/urllib 同样能调用这些 API。SDK 的收益是多 Agent 复用同一参数和错误语义，不能宣称查询或模型推理更快。调用者检查 status、missing 和 evidence 后再使用结果；breaking changes 必须升级契约。
# Explicit analysis operations (SDK 0.2.2)

Fact methods and `read_query` use GET and do not start an EDA process. The SDK
also exposes an explicit creation boundary for a caller that chooses to obtain
new evidence:

```python
result = client.create_analysis(snapshot_id, "timing-overview", {
    "startpoint": "source/Q", "endpoint": "sink/D", "check": "setup",
    "limit": 1, "wait_seconds": 120,
})
native = client.create_native_query(snapshot_id, {
    "script": "report_wns", "with_timing": True, "wait_seconds": 0,
})
observed = client.get_native_query(native["data"]["run_id"], wait_seconds=10)
```

Creation options, scope resolution, input availability, results and errors are
owned by Data Foundation. Toolkits builds native operations and Execution
Foundation manages their tasks. The SDK preserves the public envelope and has
no execution engine, parser or database. `get_native_query` only reads or waits
for an existing task. Neither read method calls a creation method.
