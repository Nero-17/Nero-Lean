# Nero-Lean

把长证明拆成可以同时撰写、独立检查、最后接回原命题的Lean 4引理。

## NeroLean整体架构

**先设计数学结构，再沿同一张LeanMap安排并行工作与知识复用。**

|模块|主要设计|执行重点|
|---|---|---|
|[General · 通用方法](ARCHITECTURE.md#general)|数学结构设计、按图分工、逐层拼接|FRS准入、接口检查、难点验证|
|[Speed · 时间优化](ARCHITECTURE.md#speed)|关键路径、共享题库、提前接合|增量编译、独立验算槽、故障隔离|
|[Economy · Token优化](ARCHITECTURE.md#economy)|共识池、按题取材、同类合批|自动分流、局部返修、缓存复用|

[完整架构与18条方法](ARCHITECTURE.md) · [从两条估计到主定理的实例](ARCHITECTURE.md#example) · [项目模板与验收清单](PLAYBOOK.md)

架构文档描述整套工作方法。下方按版本列出本仓库已发布的工具及其使用条件。

Nero-Lean is a portable agent skill for parallel Lean 4 formalization. It integrates proof preparation, dependency scheduling, diagnostic routing and isolated checks from four LeanPilot generations. Your Lean project performs final verification.

**默认时限为连续48小时。** 每篇论文或独立定理从首次优化或改写证明开始计时，沿用原证明时从首次形式化准备开始，直到全部验收通过。各智能体自主分配两阶段用时，共享同一截止时刻。用户另定时限时按用户要求执行。详见[全局规则第6i条](nero-lean/references/global-rule.md)。

## NeroLean 6

[统一调度入口](nero-lean/scripts/auto.py)在准入和下游检查通过后，按私有配置自动调用[模型流水线](nero-lean/references/auto.md)。支持精简上下文、同背景合批、零模型策略、常驻适配器池、分级模型和局部修复。生成下一批证明时并行验算上一批。未配置模型时保留原流程。升级后重新核对指纹。

## NeroLean 5

统一入口自动安排常驻Lean Beam候选检查、公开接口缓存、证明耗时分析与简化、跨论文私有检索、关键路径排序和故障分流。参见[运行条件和配置](nero-lean/references/auto.md)。升级后重新审阅输入指纹，旧缓存保持隔离。参见[两题连续修改短测](BENCHMARK-V5.md)。

## NeroLean 4

[统一调度指南](nero-lean/references/auto.md)整合四代LeanPilot的通用工具。默认按FRS选择阶段，再按工作负载调用模板合批、快照试验、依赖调度、首错诊断、隔离试修、声明拆分与合并、替代路线或DistriLake。真实执行使用已授权的独立VPS副本和私有配置。

```sh
python -B nero-lean/scripts/auto.py examples/Auto.json
```

The default decision reads a review without starting Lean. The example stays in phase one. Use Python 3.11+ for the unified worker. Live cluster performance has not been measured.

## NeroLean 3

[分布式构建与内核回放研究](nero-lean/references/cluster.md)提供DistriLake实验适配器。可离线估算关键路径与分片重复量。真实构建需在受信私网的独立副本预装指定版本。分片工具规划依赖闭包并核对回执，内核检查由项目验证器执行，保留完整终验。

```bash
python nero-lean/scripts/cluster.py plan examples/Cluster.dlake --shards 2
```

## NeroLean FRS v1.1

[准入标准](nero-lean/references/global-rule.md)与[评分示例](nero-lean/references/workflow.md)严格分两阶段。第一阶段只优化纸面证明、评审与查阅已有证据。全文FRS未取整下界至少80、六项硬条件全部通过、核心定义与引理声明及共同见证冻结后才进入第二阶段。先用真实输入验算最难步骤及一次下游调用，通过后才扩大并行或开展集群实测。

## NeroLean 2

[五项功能与可复现实验](nero-lean/references/nero2.md)覆盖共同见证与量词检查、反向依赖排序、替代证明探索、成对成本比较和Lean下游接合。用Python 3.10+从仓库根目录试跑下面的示例。示例故意交换了量词并选取了不一致的见证。

```bash
python nero-lean/scripts/nero.py examples/Shared.json --out review
python nero-lean/scripts/cost.py examples/Costs.json
```

Review the dependency graph, isolate proof alternatives, compare matched trials and check an actual Lean application. [Quick start and limits](nero-lean/references/nero2.md).

## 主动寻找更容易形式化的证明

将自动发现替代证明列为长期研发方向。遇到困难引理，按[证明路线比较方法](nero-lean/references/workflow.md#比较证明路线)评估沿用、局部替换和全新设计。已有代码可退出主线，保留可回退版本。候选须满足原命题、外部前提与覆盖要求。

## 安装与使用

将仓库中的[nero-lean](nero-lean/SKILL.md)目录复制到本机技能目录。以下命令适用于使用默认技能目录的Bash环境。已有安装时请先检查本地改动。

```bash
git clone https://github.com/Nero-17/Nero-Lean.git
cd Nero-Lean
mkdir -p "$HOME/.codex/skills"
test ! -e "$HOME/.codex/skills/nero-lean" && cp -R nero-lean "$HOME/.codex/skills/"
```

加载技能后可以直接提出任务。

> 用$nero-lean把这篇论文的主定理从结论往回拆。先列准确声明和直接前驱，独立撰写耗时引理，合并后逐项核对原命题、外部前提和公理。

## Try the splitter (phase two only)

Run from the repository root with Python 3.10+ and a fresh output directory. No Python packages are required. In PowerShell, assign the output of the first command to a variable or paste the printed digest into the second command.

```bash
pin=$(python nero-lean/scripts/lp4.py freeze examples/Chain.lean work)
python nero-lean/scripts/lp4.py assemble work "$pin"
python -B tests/test_split.py
```

Inspect `work/jobs.json` and `work/tasks/stepThree.lean`. The third proof receives the second statement as a local hypothesis. Edit only the corresponding `.body` files, then rerun assemble with the original digest. On your approved Lean host, from a compatible project, run `lake env lean work/Merged.lean` with the correct relative path. Use your project's full build and kernel checks for acceptance.

## 工作原理

[工程手册](nero-lean/references/workflow.md)介绍并行拆解、批量编译、缓存复用、首错处理和完整验收。对已写好的短文件，通常一次整体验算更省时。对于需要长时间撰写的串行链，可以提前证明每一步的条件形式。

The splitter uses text patterns for simple declarations in trusted files. It cannot infer arbitrary Lean dependencies, run agents, or certify proofs. Keep the original source and compare the final declarations and assumptions with it. See the [supported subset](nero-lean/references/workflow.md#splitter).
