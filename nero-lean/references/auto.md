# NeroLean 5统一调度

调度前按[第6i条](global-rule.md)核对任务表的起点、截止时刻与终验预留。默认连续48小时覆盖纸面改写至全部终验。各智能体在同一截止时刻内自主调整两阶段用时，严格遵守FRS准入。续派、重启和退回第一阶段均沿用原计时。

## 第五版的自动选择

保留四代接口。升级时重新生成并复核输入指纹。新参数写在私有配置顶层。负责人在共享范围内为不同论文配置同一个knowledge_db，按工作量设置proof_trials和sessions。示例片段仅说明字段。

```json
{"sessions":2,"proof_trials":{"exampleName":["by rfl","by assumption"]},"knowledge_db":"../shared-private/hints.db","public_only":false}
```

1. source进入短文件流程后，单行具名定理的简单by exact自动试直接项。proof_trials可为多个单行声明列出已审阅的替换体。Lean Beam须与工具链一致且在PATH上。每次运行最多启动min(jobs,sessions,候选组数)个独立会话，默认sessions为2，按组复用。缺失或异常时保留原证明，resident设为false关闭。临时文件只在独占项目中创建。所有源码、配置、候选与环境须受信，正则检查无沙箱能力。
2. modules仅在原生module、普通公开依赖、完整dependencies及closure_reviewed、public_only同时满足时，允许忽略.olean.private变化。负责人核准所有隐式依赖、宏和导入方式。哈希包括公开产物、IR和传递输入。遇复杂语法回退完整键，终点强制重编。complete为true禁用缓存。终验总是全量。
3. profile.json记录耗时最高的十次检查、调度顺序和回退。候选按通过且文本最短选择，耗时只作分析。冷编译组合失败时另编original目录的原稿。以report.json各次检查为准，warm首条含启动开销。默认tree和original均须走项目正式验收。
4. knowledge_db使用现有私有目录下的SQLite文件。省略该字段关闭共享。只收成功整组探测中实际编译的主文件单行声明与出处，缓存命中不重复收录。--find和失败诊断自动查同环境其他论文，结果只供定位。跨机器须由负责人维护同一受信范围的同步，避免共享可写网络盘。
5. 历史耗时按最长剩余依赖链排序，首次每节点按1估算。内存、存储和完整性失败暂停该节点试修，其他错误沿用首错定位与限时试修。完整日志与筛选结果留在私有目录。


进入项目先读[FRS规则](global-rule.md)。以下命令从仓库根目录示范，安装后可把脚本路径换成技能目录的绝对路径。控制器用Python 3.11+。只接收受信项目负责人审阅的配置、源码、模型适配器和构建脚本。所有实际Lean操作限已授权Google Cloud Linux VPS的独占副本。保留原验收程序。

```sh
python -B nero-lean/scripts/auto.py examples/Auto.json
```

示例停在第一阶段。默认命令只读取配置、给出决策，并在准入后计算待复核的fingerprint。第一阶段只做纸面评审与历史材料查询。--find按名称、多个关键词和近似拼写查项目及Mathlib，可配--budget、--module、--body。libraries列检索根目录，index_db指向项目外私有SQLite索引。--impact A按deps查受影响模块，加--to B给出依赖路径。--log FILE提取已有日志的首错与分流。文本检索仅供导航。

## 进入第二阶段

复制示例到项目外私有目录。填写原版本、完整范围、评审证据、环境、验收、缓存、六项分数或整数区间、六项硬条件、冻结和暂停状态。每次从受信项目根目录运行。负责人核实授权和副本隔离，填写approved_gce_sandbox。先按项目规则完成算法规划。

1. 准入后填join，格式见仓库examples/Join.json。核对真实最难步骤和下游调用。运行默认命令，对照输入、环境与批准版本后将摘要填入fingerprint。禁止自动抄回未审的摘要。然后运行下列第一条命令。只有核实evidence.json、实际输入和原项目要求全部通过，才填trial为Y和trial_log为对应记录。评分和回执真实性由项目负责人核实。
2. 选择一项工作负载，重新比对摘要并登记。调度器按字段选择路径。变更核心声明、共同见证或数学路线须先整体退回第一阶段。第二条命令是可选的常驻调度进程。标准输入每行run启动一批，重新读取同一受信配置。stop、输入结束或暂停时退出。每批独立启动编译器，历史和产物缓存在批次间保留。无后台服务、自动轮询或外部传输。
3. --run使用不存在的输出目录。退出0表示对应探测通过，2表示仅准备好材料或参数错误，检查输出判别。每批检查report.json及原日志。下游检查使用evidence.json，DistriLake使用新JSONL文件，routes使用routes/report.json。

```sh
python -B nero-lean/scripts/auto.py review.json --run /mnt/nero-bench/test01
python -B nero-lean/scripts/auto.py review.json --worker /mnt/nero-bench/queue01
```

|工作负载|自动执行|
|---|---|
|source为单个路径|短文件整体验算。超过4096字符且有多条平铺声明时尝试冻结，语法不支持则回到整文件。split可显式指定布尔值。options见[拆分说明](workflow.md)。|
|batch为上次batch目录，contract为保管的摘要|检查冻结签名，组装.body，独立并行复验，重编Merged。条件结果和合并结果分列。复杂作用域须人工复核。|
|modules为模块名到源路径的对象|简单导入头提取依赖，复杂语法显式提供deps。模块名与导入路径一致。失败阻断下游，其他就绪任务继续。最终节点总重编。|
|templates为模板目录数组|共享背景合批，生成request.txt。缺答案时只准备请求。可给answer文件、auto_tactics为true，或经授权的本地adapter参数数组和approved_adapter为true。首项为绝对可执行路径，适配器负责权限、计量和限额。|
|routes为已评审的证明图，同时指定target|调用[替代路线试验](nero2.md)，检查候选策略和公理。|
|dag为已评审的.dlake路径|按[多机指南](cluster.md)准备配置和节点。此时fingerprint取固定profile指纹，同时核对dag_sha256和binary_sha256。--run接收新日志文件名。|

## 四代LeanPilot迁移

- 第一代模板含job.json（namespace、targets、hint）、template.txt（按顺序放双花括号包围的目标名，末尾换行）及short.txt或full.txt。context选short或full。答案每段首行为@@名称，随后是缩进正确的证明体。目标名跨模板唯一。edits为相对同一基线的独立局部答案路径列表，最后一个适用候选为选择结果。snapshot可取full、header、off。增量选项失败时独立重试，选定版本冷复验并检查模板目标公理。
- 第二代使用state指定项目外独占缓存目录，jobs限制并发，timeout_s为秒。按成功历史延长限时，保留原下限。dependencies列出完整外部依赖产物、工具链配置、选项和锁文件。只在核实全部路径只读、依赖闭包完整并填写closure_reviewed为true后启用复用。环境或隐含输入变化时更新environment与cache_salt。complete为true强制重编。复用只服务探测。诊断超时时插入临时标记，试验透明性和长obtain消去。可指定line及shape如E3,A2，分别表示存在量词与共同合取项。
- 第三代保留完整日志，输出首错和目标。重复失败按一小时历史抑制，同版或第三次重复时建议重新拆分。负载允许时自动在副本试验候选策略，命中后单独复验。suggest为false可关闭。建议不改原稿，不改变失败状态。
- 第四代保留[lp4.py](../scripts/lp4.py)冻结和重组，增加条件任务缓存和合并后整体验算。检查声明一致性、联合导入、公理及外部输入并运行同版独立内核回放后才能最终验收。

报告记录各次尝试、失败、时间、日志及摘录字符数。可在已有本地词表和tiktoken的环境填写tokenizer，按日志与诊断摘录分开计数。measured_model_tokens只录入实际模型计量，缺失为null。对照继续使用[cost.py](../scripts/cost.py)，固定输入、环境及验收，计入同步、重试、合并和终验。单机与多机分别测量。公开测试使用模拟编译器，未测量真实加速比。
