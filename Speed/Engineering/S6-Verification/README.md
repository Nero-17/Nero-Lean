# S6-Verification

S6 解题人数、独立验算槽与唯一正式写端分开配置。共享只读依赖，隔离可写输出。分布式构建与分片回放先隔离小试，保留完整终验。

实现文件包括[cluster.py](cluster.py)、[batch_lanes.py](batch_lanes.py)、[lite_lane.py](lite_lane.py)、[remote_consumer.py](remote_consumer.py)、[lanes.py](lanes.py)。

[工作原理](../../../ARCHITECTURE.md#speed) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_batch_lanes.py](../../../Tests/test_batch_lanes.py)、[test_cluster.py](../../../Tests/test_cluster.py)、[test_remote_consumer.py](../../../Tests/test_remote_consumer.py)、[test_workflow.py](../../../Tests/test_workflow.py)
