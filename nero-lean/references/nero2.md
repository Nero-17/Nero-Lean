本文件中的Lean工作仅在[第二阶段](global-rule.md)执行。

# NeroLean 2 证明路线实验

从论文中选一个会影响下游结论的难点。两条路线各自从相同的实际输入走到同一处调用。先登记题面、允许前提、依赖版本、资源、时间上限和验收标准。保留旧实现供复测和回退。

以下命令从仓库根目录运行，Python 3.10+，仅依赖标准库。生成目录和证据文件应使用新路径。所有Lean输入须来自已审阅的可信项目。只在获准的计算环境里执行Lean。

## 1. 共同见证与量词

```bash
python nero-lean/scripts/nero.py examples/Shared.json --out review
python nero-lean/scripts/audit.py review/manifest.json --packet first
python nero-lean/scripts/audit.py review/manifest.json --strict
```

示例故意让一个共同的加法单位元依赖于输入，并让两个使用者选取不同来源。最后一条命令应返回1。检查review/audit.json中的quantifier_scope、witness_conflict和type_drift。把shared的lean_type改为expected_type，统一unit的来源，再审查未证明的依赖。

- targets列出必须交付的结论。nodes各含唯一id、statement、deps和status。open表示待证，conditional表示仍带前提，verified由负责人根据证据登记。
- witnesses把需共用的对象名映到构造来源。每个目标单独合并其所有前驱的来源。同名异源需要先证相容性。仅给两个对象相同的标签无法证明相容性。
- expected_quantifiers和quantifiers依次列出forall:x、exists:y等条目。检查每个存在量依赖的全称量。nero.py可从expected_type与lean_type提取简单前缀。复杂绑定、依赖类型、嵌套量词要人工标注并用Lean复核。类型文本变动即提示复查。
- 每个requires条目须有上游provides。把联合像、可枚举性、检查可靠性、搜索完备性和终止性分别命名。对计算任务另列有限验证的可判定性。assumptions逐项对照顶层allowed_assumptions。
- 工具检查显式登记的事实。没有登记的见证、前提和证明范围仍须对照原文。ready_for_lean_check只表示可送检。

## 2. 反向依赖与任务压缩

ranked按未解决节点影响的目标数排序，同一目标经多条路径到达只计一次。unused列出当前目标未用到的节点。环、重名或缺失依赖会中止。先处理多个目标共用的构造，再并行证明各个性质。可在上层把待证项列为显式前提。

```bash
python nero-lean/scripts/nero.py examples/Chain.lean --target stepThree --out chain-review
```

简单的单文件声明可从lp4导入，初始均记作open。跨模块、局部记号或复杂依赖应手工核对清单。发给组员的task.json只保留本题、直接前驱、有关提示及公共约束。必要的定义和可用导入放入public_inputs和imports。总负责人保留完整依赖图。

## 3. 替代证明探索

每个task目录含baseline.txt、rewrite.txt和fresh.txt。分别沿用原证明、重写瓶颈和独立构思。独立组使用新上下文，只接收审过的fresh.txt。用public_statement去除题面中的旧方法提示。核对公开输入、Lean类型与导入中是否还含旧路线。首版交付后再比较实际数学方法，归并同法变体。

methods.json按前驱特征和tags推荐方法，逐项列出可否定它的检验。候选包括证书、良基下降、共同构造、坐标消元、解析估计、抽象化、初等化和库内复用。可传入lemmas限定库引理。提供闭合的单行lean_type时生成独立的Probe文件。它们使用相同声明尝试不同策略。检查器与简单策略只覆盖局部目标，较长的替代证明由研究员继续推导。

```bash
# On the approved Lean host, from the pinned Lake project
python /path/to/nero-lean/scripts/search.py /path/to/examples/Shared.json --target first --out trials --timeout 30
```

逐个试验，默认在第一项成功时停。保留失败日志和每次耗时。只用已审查且符合原命题的目标。探针成功后还需检查下游接合。发现未证假设或同一数学方法时，单列该结果。

## 4. 同口径成本

```bash
python nero-lean/scripts/cost.py examples/Costs.json
```

示例为模拟数字。每对结果使用相同的target、environment和acceptance标识，分别包含题面与输入、版本与资源及缓存策略、验收范围。可用对应记录的哈希。保留原始记录，程序只比较标识。每臂填status、失败次数failures和实际墙钟wall_s，计入排队、重试、接合及验收。可选cpu_s、model_tokens、cached_tokens、tool_tokens和usd。缓存命中包含在模型总量中。工具文本可能与模型输入重合。未知数据留空或填null。

setup单独记录新路线一次性迁移成本。净节省等于旧路线开销减新路线开销再减迁移成本。只有已知迁移成本且每批有正收益时才计算回本批数。任一臂未通过时不报告整批节省。pooled墙钟为串行等价总和。并行实验另以整批起止时间计量。不同范围的生成、编译和回放单独记录。

交替运行旧新、新旧，分开冷启动与热缓存。相同数学方法的不同写法可用来估计噪声。小样本优先列原始值。若连续两轮无实质进展或触及预设时限，切回已验证实现并登记失败原因。

## 5. 严格接合

在固定版本已构建的可信Lake项目上操作。先审查Join.json，固定目标的准确类型、导入、下游结论与真实调用。示例使用Nat.add_zero。可设置downstream.parameters绑定变量，设置consumer检查另一个声明直接使用目标。详见join.py的说明。

```bash
scripts=/path/to/nero-lean/scripts
spec=/path/to/examples/Join.json
pin=$(python "$scripts/join.py" generate "$spec" Check.lean)
python "$scripts/join.py" run "$spec" Check.lean "$pin" evidence.json
python "$scripts/join.py" audit "$spec" Check.lean "$pin" evidence.json
```

生成的检查文件核对宇宙参数个数、类型的定义相等性、下游证明中的实际调用及三份公理清单。只接受propext、Classical.choice、Quot.sound的子集。源码与记录摘要用于发现文件变化。离线审计依赖可信的运行记录。仍须对照论文逐项查覆盖、检查外部前提、同版完整构建并独立回放内核。
