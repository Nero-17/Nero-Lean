# S4-Incremental

S4 按源码、依赖闭包、工具链和选项复用导入与快照，失效时沿图增量复验。

实现文件包括[source_index.py](source_index.py)、[resident.py](resident.py)。

[工作原理](../../../ARCHITECTURE.md#speed) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_auto.py](../../../Tests/test_auto.py)、[test_incremental.py](../../../Tests/test_incremental.py)
