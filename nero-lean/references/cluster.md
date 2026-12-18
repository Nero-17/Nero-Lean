# NeroLean 3 分布式构建与回放研究

[准入规则](global-rule.md)适用于以下所有操作。适配器使用外部[DistriLake固定源码](https://github.com/TitiSkywalker/DistriLake/tree/b2926fb373bd81bab31dd52b097e6163358bde01)，按[CLI](https://github.com/TitiSkywalker/DistriLake/blob/b2926fb373bd81bab31dd52b097e6163358bde01/distrilake-rs/crates/dlake-cli/src/main.rs)、[配置](https://github.com/TitiSkywalker/DistriLake/blob/b2926fb373bd81bab31dd52b097e6163358bde01/distrilake-rs/crates/dlake-core/src/config.rs)和[版本2数据格式](https://github.com/TitiSkywalker/DistriLake/blob/b2926fb373bd81bab31dd52b097e6163358bde01/distrilake-rs/crates/dlake-core/src/dlake.rs)设计。代码由项目方在受信环境单独安装。当前验证范围为Python离线测试和模拟SSH，尚无真实集群性能结论。

## 离线规划

从仓库根目录运行。示例为虚构数据，默认关闭实测。

```sh
python nero-lean/scripts/cluster.py plan examples/Cluster.dlake --shards 2
python nero-lean/scripts/cluster.py configs examples/Cluster.json
python -B -m unittest discover -s tests
```

两个分支分别依赖同一基础模块。单次总权重10，关键路径7，两片各重7和5，重复2。只剩一个顶层模块时只生成一片。模块指令数用于构建估算，内核回放需要另测。分片成本不含启动、传输和合并。下界和权重不能换算为实测秒数。

## 第二阶段的实测步骤

1. 先在完整范围评审表上核实FRS下界、六项硬条件、冻结和下游验算日志。复制示例JSON到私有目录。填写版本、证据、验收、环境指纹和缓存状态。项目负责人根据实际情况确认whole_scope、paused和approved_gce_sandbox。脚本依赖人工核实的记录，私网地址本身无法证明云平台或授权。
2. 在已有受信GCE私网上选用独立Linux主机，检查节点磁盘、负载、端口、既有SSH主机指纹。每机Python 3.11+、相同的Lean与Lake版本、依赖及选项。在相同绝对路径的独占目录（如/mnt/nero-bench/run01）预置bin/distrilake、project和依赖。禁止链接主目录、共享写盘或挂载生产缓存。按上游要求检查Lake目标可被完整解析。拒绝部分覆盖。预先确认既有私网连通，禁止为实验开放公网。通信共享密钥不提供加密。
3. 在独立采集副本目录运行 `./bin/distrilake profile project --out project.dlake --jobs 4`，记录采集成本。无性能计数权限时可选 `--no-cost`，此时为等权实验。核对产物缓存状态。向每机分别复制同一份原始profile，另保存只读原件。用profile中的fingerprint、原件与二进制各自的SHA256填写表格。从独立的项目目标清单填写expected_modules。全程冻结checkout。
4. configs输出按peers排序的TOML字符串数组。每机把对应字符串解码到实验目录的peer.toml，私下加入同一非空secret_key并限制文件权限。勿把密钥写入review、命令行或仓库。控制端采用现有SSH配置，需可通过私网IP直连所有节点。
5. 控制端运行 `python nero-lean/scripts/cluster.py run review.json --dag project.dlake --out run.jsonl`。先在所有节点重新采集无成本profile比对源码和依赖图，再并发check，全部成功后并发build，最后各机执行lake build。timeout_s为每个阶段每台节点的秒数上限。输出按阶段记录墙钟、节点退出码和远端日志路径。异常后先检查远端残留进程和缓存再重试，使用新输出名。构建可能清除失效产物并重写profile，勿把它当作原始输入再次喂给冷启动测试。
6. 保留原验收程序并检查其实际覆盖。基线采用原项目多核构建。交替运行同版基线和候选，按等总槽位与扩容分组，冷、热、同一处变更各自配对。分开记录采集、复制、调度、构建、Lake复核、回放和独审。记录失败与回退。只在两臂同标准通过后，用[成本工具](../scripts/cost.py)比较总墙钟、核秒、模型用量及费用，单列一次性成本和重复运行摊销。

## 分布式内核回放的边界

[Lean 4.36内核回放实现](https://github.com/leanprover/lean4/blob/v4.36.0/src/Lean/Replay.lean)递归加入引用的声明，互归纳类型需要一起处理，构造器和递归器另行比对。实现会跳过unsafe与partial，且可加入公理。必须核查实际工具链的实现及项目公理政策。

当前原型生成分片计划和检查回执。由项目已有的内核验证器负责实际回放。每片从同一受信外部环境开始，按拓扑顺序重放该片全部项目模块，禁止预装待检查声明。共享前驱在各片重复检查。聚合前用完整声明清单核对每项归属和内容哈希，显式处理私有同名、互递归组、额外公理和跳过项。不同分支单独通过仍可能合并冲突。

计划按最长路径优先把终端模块分给当前最轻分片，逐片向上补齐依赖。若只有一个总入口，可研究对其直接前驱各做预检，再在原环境回放整个入口。重复成本过高时保持原流程。后续研究使用实测回放代价重新分配任务，并在任一声明变动时失效其下游结果。

将原始profile、不可变产物清单（源码、工具链、依赖、检查器及全部产物摘要）和原始回放日志分别保留。按分片编号从0起在receipts.json同目录存放shard-0.log等。receipts.json为数组，每项含shard、snapshot（清单文件SHA256）、fingerprint、modules（与计划顺序一致）、kernel_ok、axioms_ok、skipped、log_sha256。缺片、跳过、失配均拒绝。

```sh
python nero-lean/scripts/cluster.py audit project.dlake --shards 2 --snapshot manifest.json --receipts receipts.json
```

audit只比对登记的模块、版本和日志摘要，依赖项目验证器真实填写状态。它不验证声明内容或日志语义。任何分片结果都须经过同版整体验收。
