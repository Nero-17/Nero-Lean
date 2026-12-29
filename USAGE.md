# 从纸面计划到验收

所有路径均相对Skill根目录。运行命令前核实授权的Google Cloud主机和项目目录。工具只面向可信负责人和已审阅的输入。身份字段用于对账，不能给不可信客户端当作鉴权。Lean代码、插件和适配器可执行代码，应在受控隔离环境运行。

## 从原文到任务

复制[示例计划](Examples/Paper.json)到私有目录。paper按sections、subsections、results、work登记原文。每个work指定唯一id与输出、预计seconds、deps、uses以及contract。contract给出模块名、目标、冻结类型与见证。knowledge每项有text、scope、source、version，可用requires指向其他定义。owners可将节点分配给已有管理路径。对提前组合分别建立条件证明节点和依赖所有真实前提的接合节点。

~~~sh
python3 -B nero_cli.py plan "$PLAN"
python3 -B nero_cli.py packet "$PLAN" left right
python3 -B nero_cli.py diagnose < "$REPORT"
~~~

plan报告评分、冻结计划摘要、初始就绪任务和预计最长链。counts.workers是工作项数。packet只生成所选题的共用资料和差异；未准入时仅限纸面检查。ready且review.auto_tactics为true时附加策略建议，仍须独立验算。正式派发前复核题目是否保留局部定义和变量。diagnose读取含first_error和steps的回执，不会自动重试。

## 受信任的共享池

review中scores依次为六项下界或区间字符串，gates为六项Y/N/U。指定whole_scope、frozen、paused、evidence与真实的revision。负责人核准后才填写approved_gce_sandbox、trial、trial_log和trial_sha256。trial_log使用严格验算生成的成功JSON回执，检查主机、版本、声明和编译审计步骤，负责人另行核实真实下游。共享池计划只使用任务图，移除其他工作负载字段。改动冻结文件后须停派、对账和重新审批。

~~~sh
python3 -B nero_cli.py pool "$PLAN" "$PRIVATE_ROOT" init < "$REQUEST"
python3 -B nero_cli.py pool "$PLAN" "$PRIVATE_ROOT" status </dev/null
~~~

每次调用以操作名替换init，通过标准输入给出JSON对象。除status和stop外，请求必须含独立核准的plan_sha256。使用项目独占0700目录。生产授权、人员与审批记录保留在项目私有区。

|操作|输入与结果|
|---|---|
|init|以计划中的owner、merger、workers、slots初始化并登记冻结任务。中断后按同一计划重试。|
|enroll|manager_id及actors数组，每人填id、唯一原生path和role，角色为leader、solver或verifier。由父会话核对真实身份。|
|claim、start|先以actor_id领取，再携actor_id与lease确认实际开工。依赖未确认的任务等待。|
|submit|actor_id、lease、source绝对路径，修订时附previous_sha。返回next，未开启新工作时不计开工。|
|verify|指定actor_id、policy_sha256、jobs和limit。受信验算者并行消费已交稿件。|
|review|manager_id、task、验算lease、receipt_sha256和accepted，审核通过才进入待合并。|
|receive、confirm|merger以actor_id取稿。正式写入后提交actor_id、lease、official_receipt和official_sha256。回执须绑定project、version、task、module、sha256及accepted。|
|isolate、retry、reconcile|负责人核实任务、租约和原因。重派须有released、evidence和evidence_sha256。数学错误回原作者，其他异常先隔离。|
|stop、resume|manager_id停派。恢复须用户授权，完成对账、清除对应停派标记后附authorized、evidence与evidence_sha256。|

验算策略文件为私有根目录的lanes-policy.json。负责人审核enabled、hostname、project、version、plan_sha256、actor_id、lean_bin、lean_sha256、lean_path、dependency_sha256、max_timeout和approved。approved每条仅含task与原计划的module、targets、frozen_types、witnesses。对策略文件本身另核SHA-256。各槽独立复制候选，检查声明归属、类型、见证与公理，结果绑定源码和原始回执。必要的上游导入由项目在获准路径提供。操作失败时先查status与回执，不盲目重交。

## 可选适配器

nero_cli.py后接适配器名和该适配器原生参数。适配器使用各自的审查配置，调用前仍须核准阶段、主机和写端。不要在同一任务上同时启动不同队列。

|命令|用途|
|---|---|
|workload|按独立工作负载配置选择单文件、模板、模块、批次、依赖图或替代路线，参考Examples/Auto.json。|
|native、review、writer|已有原生项目账本、逐级复核、常驻验算写端。|
|pipeline、batch、compact、strategy、lanes|短批流水线、定向返修、压缩上下文、确定性候选与独立通道。|
|cluster、join、audit、compare|分布式构建规划、真实下游调用、审计、成本对照。|

历史协议字段只用于兼容已有输入。公开工具不携带任何实际项目的身份、主机白名单和部署配置。迁移时应从原账本核对在途租约、停派标记、源文件摘要及未完成回填，确认旧写端退出后再切换。
