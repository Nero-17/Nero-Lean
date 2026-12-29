# G3-LeanMap

G3 构建LeanMap，前提指向使用者，登记参数代入、共同见证、预组合与实际回填，消除循环和重复任务。

实现文件包括[outline_map.py](outline_map.py)、[dependency_graph.py](dependency_graph.py)、[nero.py](nero.py)。

[工作原理](../../ARCHITECTURE.md#general) · [操作与接口](../../USAGE.md) · [模块表](../../MODULES.md)

测试入口为[完整回归](../../check.py)。直接关联的测试见下方。

[test_audit.py](../../Tests/test_audit.py)、[test_cluster.py](../../Tests/test_cluster.py)、[test_context_worker.py](../../Tests/test_context_worker.py)、[test_dependency_graph.py](../../Tests/test_dependency_graph.py)、[test_feedback_router.py](../../Tests/test_feedback_router.py)、[test_next15.py](../../Tests/test_next15.py)、[test_outline_map.py](../../Tests/test_outline_map.py)、[test_prefill_context.py](../../Tests/test_prefill_context.py)、[test_review_api.py](../../Tests/test_review_api.py)、[test_search.py](../../Tests/test_search.py)、[test_writer_api.py](../../Tests/test_writer_api.py)
