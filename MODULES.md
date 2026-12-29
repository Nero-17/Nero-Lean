# 模块索引

[执行规则](RULES.md) · [架构说明](ARCHITECTURE.md) · [输入与输出](USAGE.md)

- [General/G1-FRS](General/G1-FRS/) · G1 用全文FRS评估原证明、解析化和严格证书。简洁性、证书、Lean可行性、并行性、可核验性、成本依次占20%、15%、25%、15%、15%、10%。先优化纸面证明，按未取整下界评估。
- [General/G2-Decomposition](General/G2-Decomposition/) · G2 按章节并行提取正文、附录、未编号步骤和外引，逐项建立覆盖表。文献可按获准边界作显式前提，应用条件和推论仍要验证。
- [General/G3-LeanMap](General/G3-LeanMap/) · G3 构建LeanMap，前提指向使用者，登记参数代入、共同见证、预组合与实际回填，消除循环和重复任务。
- [General/G4-Organization](General/G4-Organization/) · G4 按数学依赖划分子图，共识池统一定义和版本。管理者只调度监督和复核，具体提取、细拆、证明、拼接和送验交给无下属执行者。单人独立任务可自行执行。
- [General/G5-Integration](General/G5-Integration/) · G5 假定子结论成立，在纸面逐层检查能否推出上级结论，冻结量词、接口、定义和共同见证。
- [General/G6-Admission](General/G6-Admission/) · G6 全文FRS下界至少80，命题精确、依赖无环、外引明确、计算可严格核验、缺口登记和实现路线可信六项全部通过且冻结后才开始Lean。首阶段禁止试写试编。先复评剩余改写收益，在授权Google Cloud VPS核准版本和工作目录，完成至少5分钟优化规划。真实难点和下游调用通过后才批量展开。核心路线、声明、见证变化时全文退回纸面复评。
- [Speed/Architecture/S1-Parallelization](Speed/Architecture/S1-Parallelization/) · S1 把冻结前驱作为显式参数，提前写条件证明，真实前提到达后代入复验。
- [Speed/Architecture/S2-CriticalPath](Speed/Architecture/S2-CriticalPath/) · S2 按最长剩余耗时链优先，兼顾即将闭合的上层结论和等待时间。
- [Speed/Architecture/S3-TaskPool](Speed/Architecture/S3-TaskPool/) · S3 各组并发派发，按原生身份、权限与冲突自动登记，交稿入队和续领原子完成。领取与实际开工分报。复用原生队员，禁止自动建独立会话或自动批准。
- [Speed/Architecture/S5-Reinforcement](Speed/Architecture/S5-Reinforcement/) · S5 瓶颈处补拆或并行尝试不同路线，按去重交付和关键路径变化扩编，停派跨重启保留。
- [Speed/Engineering/S4-Incremental](Speed/Engineering/S4-Incremental/) · S4 按源码、依赖闭包、工具链和选项复用导入与快照，失效时沿图增量复验。
- [Speed/Engineering/S6-Verification](Speed/Engineering/S6-Verification/) · S6 解题人数、独立验算槽与唯一正式写端分开配置。共享只读依赖，隔离可写输出。分布式构建与分片回放先隔离小试，保留完整终验。
- [Economy/Architecture/E1-Context](Economy/Architecture/E1-Context/) · E1 按角色和节点提取必要原文、作用域、实例和直接前提，缺项按需补齐。
- [Economy/Architecture/E2-Batching](Economy/Architecture/E2-Batching/) · E2 同背景任务批量取题和交稿，逐项验收，关键任务不等凑批。
- [Economy/Architecture/E5-Knowledge](Economy/Architecture/E5-Knowledge/) · E5 共识池记录成功用例和失败原因，跨论文复用先核版本、权限和适用条件。
- [Economy/Engineering/E3-Automation](Economy/Engineering/E3-Automation/) · E3 登记、去重、收发、资源监测和错误分流由程序处理，数学判断由执行者完成。
- [Economy/Engineering/E4-Repair](Economy/Engineering/E4-Repair/) · E4 仅把证明错误的首错、目标和失败稿摘要交原作者修复。声明、环境、公理与未知故障隔离核查。
- [Economy/Engineering/E6-ModelRouting](Economy/Engineering/E6-ModelRouting/) · E6 优先检查可信缓存、确定性策略和模板，候选仍须独立严格验算。
- [Core/Scheduler](Core/Scheduler/) · Scheduler
- [Core/ConsensusPool](Core/ConsensusPool/) · ConsensusPool
- [Core/Verification](Core/Verification/) · Verification
- [Core/Audit](Core/Audit/) · Audit
- [Benchmarks](Benchmarks/) · Benchmarks
