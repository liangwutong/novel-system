# T09 · 固定回复传输 v1

回放只在测试装配。测试入口创建 `tests.transport.Replay(runtime, fixture_bytes, expected_sha256, dependencies=当前依赖, receipts=已存回执)`，再交 `novel.bootstrap.transport.transport_for(config, replay=实例)`。仅 U11 replay 空间可用。生产代码只依赖注入的传输接口，不导入 tests。创建、匹配、调用、验收任一失败立即停止本次回放，禁止访问网络或创建真实客户端。

## T04、T05 的调用边界

调用形式为 `transport(frozen, fingerprint=原始请求指纹, verified=True)`。frozen 是 UTF-8 字节，只允许一份规范 JSON 对象。按计划 §1.5 用 ensure_ascii=False、sort_keys=True、separators=(",", ":")、allow_nan=False 编码，数组保序，不带多余空白或换行，拒绝重复键。五个顶层字段如下。

| 字段 | 内容 |
| --- | --- |
| locator | schema、card、mode、revision、parent、chapter、scene、branch、step、attempt |
| context | 下表的内部冻结信息和本次所有额外业务输入，新增字段仍逐项精确比较 |
| body | 将适配器实际生成的请求体字节严格按 UTF-8 解码为一个字符串。保留内部原字节顺序、空白、结构字段次序及原文换行。禁止先解析为对象再排序 |
| body_sha256 | 对 body 的原始 UTF-8 字节计算 SHA-256 小写十六进制摘要 |
| marks | 只能来自受信编译位置表。按先后给出 [标识标签，body 内零基码点起点] 的数组，位置对应最终序列化后的字符串。无可映射处给空数组 |

locator 的 schema 为整数 1。card、mode、revision 对应 T01 的卡号、回合和修订。parent 是父项逻辑路径，chapter 和 scene 是章、场位置或本任务的冻结范围，branch 是逻辑分支。step 为同一操作内从 1 起的轮次，attempt 为从 1 起的远端尝试。无关范围统一用预登记值。缺少或额外的定位字段都不允许。

| context 必填字段 | 冻结内容 |
| --- | --- |
| snapshot、materials | 实际快照组成、按展示顺序的材料、修订、区间及来源依据。引句用例在每段给出 alias、paragraph、text |
| permission、prerequisites | 逐项许可版本和实际前提，未知与否定分开 |
| budget、retry | 本次获准额度和重试状态 |
| purpose、receiver、viewpoint、cutoff、moment | 用途、接收模型及服务范围、视角、叙述截止及故事时点 |
| template、tools、contract | 模板及条件卡、实际动作清单和输出约束版本。模型参数、消息、协议原字同时在 body 核对 |

T05 必须先核原件及各级派生指纹、实际配置、执行权、余额和每项许可。需要 W01 时逐件核对真实审批。verified 只接受布尔真，表示这些检查已通过。fingerprint 为 SHA-256(frozen) 的小写十六进制。传输重新按本次原值计算。编号映射后的样例摘要永远不能替代实际批准、收据或幂等键。只把 body 的字节作为模型请求体，定位、权限、映射和凭据不进入该请求体。真实服务不会收到测试包。

返回 tuple[bytes, ...]。普通调用为一项完整响应体。流式调用依次给出 SSE 帧，保留终止原因、单独的 usage 块与结束标记。用量、服务编号和结束状态由 T04 正式适配器解析，T03 按该岗位的实际输出协议接收。模型故障回复不能变成传输错配的备选路径。回放用量为合成数据，不能用作真实账单。

## 样例登记和复核

`tests/fixtures/T09/two-questions.v1.json` 是手工定义的最小请求向量。其短指令只验证传输算法和 T03 的一组字段，完整审批、适配与所有岗位覆盖分别由 T05、T11、Y09 验。文件和基准请求的原始摘要在测试中独立锁定。不得从实收件反写预期。

- 根登记 schema、case、reviewed、dependencies、initial、assertions 与 events。登记者按规则、指令、字段、模型、材料分别固定 rules、prompts、protocol、models、materials 值和其他依赖。每次启动与实际依赖核对。依赖变化先标为待复核，确认兼容后在变更记录说明依据，再显式提交样例和新摘要。语义变化另建版本，保留旧版拒绝用例。
- 各事件用唯一 name，after 只指向先登记的前序名称。request 保存完整预期，sha256 是其规范字节的预登记摘要。frames 是有序响应原文，output_marks 按 [标识标签，零基帧号，帧内零基码点起点] 表示明确允许还原的位置。只标完整标识字段，禁止标普通正文和引句。
- bindings 以标签为键。key 依序给 U11 LogicalKey 六项，paths 是预期请求中登记的同一标识字段路径列表，首段为 context，数组下标从零起。实际标识只能通过已提交的 runtime.ids 双向查回。先核 body_sha256，再以绑定路径和 marks 恢复样例编号并校正变长位置，核对所有字段与完整样例摘要。未标的同字串即使出现在相邻原文中也不改。标识采用不需要 JSON 转义的文字或整数。
- evidence 为真时，按原样还原输出并核材料别号、段号和唯一原句。只在严格匹配后执行 fault。空值表示正常，同域换号用 from、to 指向两个已登记标签。故障只改输出标识，余下内容交正式接收器判断。
- 每个逻辑事件只消费一次。同一请求重复投递经复核返回同一组字节，另次尝试必须另登记。用 receipts() 保存有序的 Receipt 元组，含样例摘要、空间身份、事件名、原始请求指纹和每一帧的指纹。恢复先核 U11 控制规格及已存回执，重建原始编号，再以同一组装参数传回 receipts。重建时复算原请求与响应指纹。响应不能代替业务提交记录或真实费用结算。
- 结束必须调用 finish()，未消费事件、额外调用或任何错配都不能通过。ReplayMismatch 仅报差异类别、预登记路径或首处码点位置。按 §1.13 分别核基准、换号、重启和独立事件反序，不能用测试侧重放替代 U05 至 U07 的真实事务与恢复验收。

禁网定向验收使用 `.venv/bin/python -m ops.tasks.offline T09`。

T05 装配时核对 Replay.runtime 与当前执行服务的运行实例相同。另一运行实例即使使用同一配置也不能借用回放收据。
