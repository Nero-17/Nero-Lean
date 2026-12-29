# E2-Batching

E2 同背景任务批量取题和交稿，逐项验收，关键任务不等凑批。

实现文件包括[batch_worker.py](batch_worker.py)、[context_worker.py](context_worker.py)、[repair_worker.py](repair_worker.py)、[strategy_worker.py](strategy_worker.py)。

[工作原理](../../../ARCHITECTURE.md#economy) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_batch_worker.py](../../../Tests/test_batch_worker.py)、[test_context_worker.py](../../../Tests/test_context_worker.py)、[test_next15.py](../../../Tests/test_next15.py)、[test_repair_worker.py](../../../Tests/test_repair_worker.py)、[test_strategy_worker.py](../../../Tests/test_strategy_worker.py)
