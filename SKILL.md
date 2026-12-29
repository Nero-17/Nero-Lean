---
name: nero-lean
description: Organize Lean 4 paper formalization, FRS readiness, dependency maps, concurrent verification and token-efficient repair. Use for Lean project planning, proof decomposition, scheduling, integration and acceptance audits.
---

# NeroLean

先读[统一规则](RULES.md)。首次接手查[安装说明](INSTALL.md)，按需查[18条方法](ARCHITECTURE.md)、[执行手册](PLAYBOOK.md)和[命令指南](USAGE.md)。没有远端时先完成纸面工作。遇到缺失的项目授权、冻结声明或验证记录，先核查原件。禁止凭示例生成批准。

1. **General** 记录原始时限、版本和停止状态。按纸面清单生成私有Paper.json，运行nero_cli.py plan。检查依赖环、分组、共识池和回填任务。paper只允许纸面工作，downstream仅做获准的难点贯通，ready后复核真实回执。
2. **Speed** 在独立私有目录初始化共享池。原父会话核实身份后登记。让解题者按优先级领题，核实真实开工，交稿后续领。验算者按批准策略运行有界验算，负责人签收，唯一写入者合并。耗时任务隔离，普通任务继续。
3. **Economy** 用packet提取共享背景与差异，诊断按diagnose分流。需要新数学内容时才请求模型。失败只返相应任务，保留已验证项。
4. **终验** 使用PLAYBOOK.md最后一节逐项核对原文与最终版本。报告实测范围、剩余前提、返工和耗时。未授权时不发布项目文件。

工具按[模块表](Core/modules.json)定位。每组使用自己的私有计划与回执目录。不要将旧队列直接指向新目录。
