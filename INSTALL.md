# 把NeroLean交给另一位使用者

交接时发送完整的`nero-lean.zip`即可。包内有规则、工作流、脚本、测试和合成样例。接收者保留自己的全局指令、账号与工作目录。

## 1. 安装

解压后把整个`nero-lean`文件夹放入下列位置之一。已有同名目录先备份到技能目录之外，避免混装。

|范围|安装后的入口|
|---|---|
|个人全部项目| macOS或Linux的`~/.agents/skills/nero-lean/SKILL.md`，Windows的`%USERPROFILE%\.agents\skills\nero-lean\SKILL.md` |
|当前项目|仓库根目录的`.agents/skills/nero-lean/SKILL.md`|

确认只有一层nero-lean目录。若使用GitHub源码压缩包，把含SKILL.md的目录改名为nero-lean。打开Codex检查技能列表。如未刷新，重新启动客户端。参见[官方技能指南](https://developers.openai.com/codex/skills/)。

## 2. 第一次调用

把论文交给Codex，发送以下请求即可开始纸面阶段，无需远端登录。

> $nero-lean 请先只做General。读取这篇论文，列出全文证明义务、FRS各项证据、LeanMap和最难的下游接合点。没有证据的项标为未知，先不要运行Lean。

应得到原文位置、依赖方向、共同见证、待补条件和准入结论。没有论文时可要求讲解Examples/Paper.json。示例为暂停状态，包含两个独立节点和一个接合节点。

## 3. 启用执行工具

由接收者提供获准的Google Cloud Linux主机、项目路径、可用资源和代码访问方式。将整个技能目录同步到受信任的远端。使用Python 3.11或更高版本，建议3.12。Lean、Lake及项目锁定的依赖由项目准备。模型适配器、分布式构建和实际项目回放需要单独配置。安装本包不会开通云资源、创建会话或授予写权限。

在远端技能根目录做以下自检。

~~~sh
python3 -B nero_cli.py plan Examples/Paper.json
python3 -B nero_cli.py packet Examples/Paper.json left right
python3 -B check.py
~~~

预期计划返回paper，初始就绪项是left和right，任务包共享一份domain。若未提供匹配的Mathlib源码，库检索实测会跳过。不要把样例评分或回执用于实际项目。

正式执行见[命令指南](USAGE.md)。每篇论文单独建立私有计划和0700工作目录，明确授权主机、角色、并发上限、批准回执和终验方式。只在获准时启用备份等外部操作。对正在运行的项目，先核对原写入者和未完成租约，避免两套队列同时写入。

## 4. 更新与卸载

停派并保存项目证据后，用完整新目录替换旧目录。卸载只移走技能目录，保留项目、证明与验收记录。无需改动接收者的AGENTS.md。
