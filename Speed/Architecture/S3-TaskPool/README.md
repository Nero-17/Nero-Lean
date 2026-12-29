# S3-TaskPool

S3 各组并发派发，按原生身份、权限与冲突自动登记，交稿入队和续领原子完成。领取与实际开工分报。复用原生队员，禁止自动建独立会话或自动批准。

实现文件包括[pool.py](pool.py)、[native_ledger.py](native_ledger.py)、[handoff_api.py](handoff_api.py)、[parallel_team.py](parallel_team.py)、[queue_store.py](queue_store.py)、[supply_plan.py](supply_plan.py)。

[工作原理](../../../ARCHITECTURE.md#speed) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_auto.py](../../../Tests/test_auto.py)、[test_batch_lanes.py](../../../Tests/test_batch_lanes.py)、[test_flow.py](../../../Tests/test_flow.py)、[test_handoff11.py](../../../Tests/test_handoff11.py)、[test_handoff_api.py](../../../Tests/test_handoff_api.py)、[test_n11_parallel.py](../../../Tests/test_n11_parallel.py)、[test_native_ledger.py](../../../Tests/test_native_ledger.py)、[test_org_ledger.py](../../../Tests/test_org_ledger.py)、[test_packed_context.py](../../../Tests/test_packed_context.py)、[test_publisher.py](../../../Tests/test_publisher.py)、[test_workflow.py](../../../Tests/test_workflow.py)
