# NeroLean

**[首次安装与交接](INSTALL.md)** · [下载完整Skill包](https://github.com/Nero-17/Nero-Lean/releases/latest/download/nero-lean.zip)

**先固定数学结构，再沿同一张LeanMap安排并行证明和知识复用。**

|模块|主要工作|代码|
|---|---|---|
|General|FRS、按节提取、依赖图、按图分工、逐层拼接、准入|[数学结构设计](General/)|
|Speed|关键路径、持续派工、增量编译与隔离验算|[架构](Speed/Architecture/) · [工程](Speed/Engineering/)|
|Economy|任务上下文、同类合批、知识复用与定向返修|[架构](Economy/Architecture/) · [工程](Economy/Engineering/)|

[完整架构](ARCHITECTURE.md) · [规则](RULES.md) · [Skill](SKILL.md) · [执行模板](PLAYBOOK.md) · [命令与数据](USAGE.md) · [模块索引](MODULES.md)

仓库根目录即Skill目录。安装时完整复制到技能目录下的nero-lean，包含Core、General、Speed、Economy、Tests和Examples。保留[第三方许可](Core/vendor/LICENSE)及[来源](Core/vendor/NOTICE.md)。生产配置和证明候选保存在工作区之外。

在获准的Google Cloud Linux项目目录中使用Python 3.11以上版本。以下示例只读取计划，样例默认暂停。

~~~sh
python3 -B nero_cli.py plan Examples/Paper.json
python3 -B nero_cli.py packet Examples/Paper.json left right
python3 -B nero_cli.py modules
python3 -B check.py
~~~

[核心调度](Core/Scheduler/workflow.py)连接任务图、共识池、共享队列和严格验算。数学拆分、身份核实、正式写入、独立内核回放和全文签收需要相应执行者或项目工具。测试包含合成数据与模拟回执，实测比较方法见[执行手册](PLAYBOOK.md)。
