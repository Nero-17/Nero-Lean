# E3-Automation

E3 登记、去重、收发、资源监测和错误分流由程序处理，数学判断由执行者完成。

实现文件包括[observe_feed.py](observe_feed.py)、[repair_feed.py](repair_feed.py)、[queue_publisher.py](queue_publisher.py)、[queue_service.py](queue_service.py)、[storage_check.py](storage_check.py)。

[工作原理](../../../ARCHITECTURE.md#economy) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_publisher.py](../../../Tests/test_publisher.py)
