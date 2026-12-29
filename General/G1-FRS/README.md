# G1-FRS

G1 用全文FRS评估原证明、解析化和严格证书。简洁性、证书、Lean可行性、并行性、可核验性、成本依次占20%、15%、25%、15%、15%、10%。先优化纸面证明，按未取整下界评估。

实现文件包括[frs.py](frs.py)、[routes.py](routes.py)。

[工作原理](../../ARCHITECTURE.md#general) · [操作与接口](../../USAGE.md) · [模块表](../../MODULES.md)

测试入口为[完整回归](../../check.py)。直接关联的测试见下方。

[test_audit.py](../../Tests/test_audit.py)、[test_frs.py](../../Tests/test_frs.py)、[test_handoff_api.py](../../Tests/test_handoff_api.py)、[test_native_ledger.py](../../Tests/test_native_ledger.py)、[test_org_ledger.py](../../Tests/test_org_ledger.py)、[test_repair_worker.py](../../Tests/test_repair_worker.py)、[test_routes.py](../../Tests/test_routes.py)
