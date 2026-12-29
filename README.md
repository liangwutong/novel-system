# 叙章

叙章是一套面向网络小说的自主创作系统。作者提供大纲、人物设定、叙述视角和预期篇幅，系统将创作任务拆分到全书、分卷、章节和场景。章节定稿后，系统根据正文已经发生的事实更新记忆，重新评估后续安排。

本地工作台可以独立使用。新建作品、导入和编辑书稿、回查原文、对比版本、查阅参考书以及导出 TXT 或 Word 均可在本机完成。自动创作需单独部署模型网关并配置授权。

## 快速开始

从仓库根目录运行以下命令。安装脚本支持 Apple Silicon macOS 和 x86-64 Linux，需要系统提供 Python 3、curl 和网络连接。脚本将固定版本的 uv、Python 3.12.16 和依赖安装到项目内。

```sh
sh scripts/bootstrap.sh
. scripts/env.sh
uv run --frozen novel doctor
.venv/bin/python -B -s -m ops.studio --open
```

打开 [http://127.0.0.1:8672/](http://127.0.0.1:8672/)。macOS 完成安装后也可双击 **启动叙章.command**。按 Ctrl+C 停止服务。

第一次使用时，从空书架选择「新建作品」填写委托，或选择「导入书稿」载入已有正文。书架、版本和参考书保存在 `workspace/studio/`，请单独备份。工作台面向单机单用户，仅监听本机地址。操作步骤及正式模式的前置条件见[工作台指南](ops/studio/README.md)。

## 创作流程

| 环节 | 处理方式 | 实现 |
| --- | --- | --- |
| 委托解析 | 提取约束、核对原文依据，区分既有事实和未来目标 | [book](src/novel/book/) |
| 分层滚动规划 | 远期保留关键目标和行动依赖，临近创作时细化场景、执行者及结果 | [planning](src/novel/planning/) |
| 正文生成 | 按岗位和叙事视角组织前文、人物经历、写作任务与可用范例 | [writing](src/novel/writing/) |
| 审校和定稿 | 对照原句提取事件、复核矛盾、组织返修，采用的版本和事实一起提交 | [verify](src/novel/verify/) · [commit](src/novel/commit/) |
| 长期叙事记忆 | 按故事时间、人物认知与披露范围检索状态及证据 | [memory](src/novel/memory/) |
| 动态重规划 | 沿结果依赖追踪变化，仅调整受到影响的待写内容 | [行动依赖](contracts/actions.md) · [重规划](contracts/replan.md) |
| 参考作品学习 | 从短片段定位叙事情境，按需回读完整场景和连续情节，分别核对选读及发送范围 | [library](src/novel/library/) · [learning](src/novel/learning/) |

工作台与底层模块的能力范围有所不同。独立故事单元可进入收束流程，跨卷交接与长篇整书收束仍需进一步验证。

## 模型和数据

- **默认离线**。示例配置使用回放模式。缺少固定回复时会停止，不会自动改用真实服务。通过 `.venv/bin/python -m ops.prompts check` 核对提示词和岗位配置。
- **正式调用**。模型网关统一处理发送审批、凭据、预算预占、用量结算和异常恢复。真实调用会产生费用。需独立配置身份、许可、账本和预算，运行参数见[模型接口](contracts/model-wire.md)和[网关](src/novel/gateway/)。
- **本地检索**。工作台支持本地搜索与回读。程序化参考书库支持向量检索和候选重排序，按需准备[本地语义模型](ops/encoder/README.md)、[作品服务](ops/site/README.md)和[已核验的参考材料](contracts/study-txt.md)。导入参考书不会自动获得向外部服务发送原文的权限。

## 开发和测试

```sh
. scripts/env.sh
uv run --frozen novel --help
.venv/bin/python -m ops.tasks check --full
sh scripts/ci.sh
```

离线检查使用独立进程及系统网络隔离，需要宿主环境支持相应的隔离工具。默认跳过需专用本地服务或额外模型资源的测试并报告数量。配齐资源后用 `sh scripts/ci.sh --with-site` 检查本机集成路径。更多技术细节见[模块契约](contracts/)、[数据库迁移](migrations/)和[测试用例](tests/)。
