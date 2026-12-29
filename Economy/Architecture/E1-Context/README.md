# E1-Context

E1 按角色和节点提取必要原文、作用域、实例和直接前提，缺项按需补齐。

实现文件包括[task_packet.py](task_packet.py)、[packed_context.py](packed_context.py)、[prefill_context.py](prefill_context.py)。

[工作原理](../../../ARCHITECTURE.md#economy) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_context_worker.py](../../../Tests/test_context_worker.py)、[test_packed_context.py](../../../Tests/test_packed_context.py)、[test_packet_preflight.py](../../../Tests/test_packet_preflight.py)、[test_prefill_context.py](../../../Tests/test_prefill_context.py)、[test_strategy_selector.py](../../../Tests/test_strategy_selector.py)、[test_task_packet.py](../../../Tests/test_task_packet.py)
