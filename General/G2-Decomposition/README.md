# G2-Decomposition

G2 按章节并行提取正文、附录、未编号步骤和外引，逐项建立覆盖表。文献可按获准边界作显式前提，应用条件和推论仍要验证。

实现文件包括[splitter.py](splitter.py)。

[工作原理](../../ARCHITECTURE.md#general) · [操作与接口](../../USAGE.md) · [模块表](../../MODULES.md)

测试入口为[完整回归](../../check.py)。直接关联的测试见下方。

[test_split.py](../../Tests/test_split.py)
