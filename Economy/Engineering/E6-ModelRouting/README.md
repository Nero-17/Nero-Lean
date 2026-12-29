# E6-ModelRouting

E6 优先检查可信缓存、确定性策略和模板，候选仍须独立严格验算。

实现文件包括[batch_routing.py](batch_routing.py)、[context_route.py](context_route.py)、[strategy_selector.py](strategy_selector.py)、[strategy.py](strategy.py)、[proof_worker.py](proof_worker.py)、[model_cli.py](model_cli.py)。

[工作原理](../../../ARCHITECTURE.md#economy) · [操作与接口](../../../USAGE.md) · [模块表](../../../MODULES.md)

测试入口为[完整回归](../../../check.py)。直接关联的测试见下方。

[test_auto.py](../../../Tests/test_auto.py)、[test_batch_routing.py](../../../Tests/test_batch_routing.py)、[test_context_route.py](../../../Tests/test_context_route.py)、[test_flow.py](../../../Tests/test_flow.py)、[test_incremental.py](../../../Tests/test_incremental.py)、[test_strategy_selector.py](../../../Tests/test_strategy_selector.py)、[test_strategy_worker.py](../../../Tests/test_strategy_worker.py)
