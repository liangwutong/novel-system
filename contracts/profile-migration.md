# T08　按最后锁章切换岗位

使用 novel.gateway.profiles.migration。模型停用或持续不可用须由受信运维入口确认。不得由用户题材、模型输出、正文内容、限流或一次超时触发切换。

## 选择与检查

1. decision(event) 对 rate_limited 返回 wait，对 timeout、temporary 或 unknown 返回 recover。先核原调用及费用。内容限制和权限问题停发。检测到漂移、参数变化、响应类型变化或连续两次独立漏接时，按 [岗位冻结契约](profiles.md) 调用 Registry.invalidate 或 miss。不得绕过拦截。
2. 开书、开卷、恢复、满日分别调用 Migration.retest 的 book、volume、resume、daily 事件。传入当前需复核的一组 probe 配置。先作废全部相关模式旧证，再逐项调用 send(profile) 返回 T05 的 Prepared 与 Delivery。仅由网关用固定合成短句探测。未核过的模式继续拒派，旧回执不能续期。
3. 正式方案使用 [DeepSeek 双型号](model-wire.md)，两者不互作备用。当前只在 replay 内演练同型号、同端点、同账户下缩短接收方的留存上限，其他 Profile 字段不动。候选配置只允许正的有限时长，原有上限若有限须严格缩短。每个业务槽重新核实岗位许可。此演练不能批准实发，不能跨方案、换型号、换地域或扩大材料用途。真实服务无法恢复时停在最后锁章，保留待处理请求。
4. review_plan 核可用路由及核验来源，必审缺席须停派。comparison 只判断服务组合。需要匿名比较时，向 comparison_ready 传两份候选与一份裁决的 Job 元组、三个由调度端分配的独立上下文标识。只接受同书、同轮运行、同快照的 P01 或 P03 主案与备案加 P09，或 P07.compare、A01、A02。各任务号、请求号、上下文均须独立，允许读同一份原始材料。不得用不同标识包装复用的对话。条件不成立关闭可选比较，仍执行普通规划及必审。比较资格不能代替材料隔离、匿名投影或核验结论。
5. resolve 只读本书该槽已核准的现行配置。找不到、许可失效或核验不能隔离时停止。解析不签发批准。

## 隔离验证与生效

- 组装 Migration(registry, permit=本地许可端口, exercise=独立验证端口)。permit(profile, authorization) 只读现场权限，必须明确返回 True，提交栅栏会再查。exercise(change, case, snapshot) 在事务外按指定场景复核新旧端，返回已通过记录的 64 位小写摘要，失败返回空值。端口必须受信，不能接收用户填报的测试结论。隔离验证不能提交候选、借用业务批准或把回放证据带入实测空间。
- 建立 migration 类型的 U06 任务，按 U07 取得租约。每个 Switch(before, after, authorization, source) 绑定同书同回合、替代配置、重新核实的岗位许可及核验任务来源。本书已登记的同卡业务槽必须一次切换到同一接收配置，包括 P07 的各回合和有例、无例两种模板。主笔、临场判断、修订、题名所有已冻结变体须成组切换，单换规划保持原主笔。调用 activate(request, lease, changes, reason=事件)，changes 为元组。仅接受 retired 和 persistent。
- 候选模式先用 Registry.freeze 登记合成探针，按 retest 独立取证，不提前登记业务绑定。新旧模式不能共享收据。迁移任务通过租约、快照、完整槽组与未知调用检查后，先让受影响的旧模式凭据失效，再验证新配置的许可与能力。未完成迁移时不自动启用旧模式。与该模式无关的岗位保持原资格。
- 接口依序检查 opening 开场、names 同名、volume 跨卷、tool_denied 工具拒绝、truncation 截断恢复、disclosure 披露前保密、citations 原文位置。规划另核 downstream，旧新规划各用同一委托送章计划及公开任务，比较称谓、时限、待查项和完整字段。已有定稿的主笔另核 last_two_paragraphs 末两段、continuation 续场、delayed_name 隔章称呼与 read_through 连读。固定回放只验流程。实际切换须由适用场景与阅读证据放行。
- U05 的 switch 事务核原快照、执行权、探测时限和当前许可。未知调用先对账。保留既有绑定，追加新绑定和 profile_switches 记录，从最后锁章的下一章生效。服务版本递增，撤未用 W01 许可，旧待写任务失效。消费 rebuild 效果时按新生效配置重新装配本书各岗位，按新快照重新取材、编译、走 W01。含读例的请求须按新接收者另核 U12 授权。旧调用、账目与定稿原样保留。相同请求返回同一回执。
- 验证或事务失败时不发布新绑定。原模式已失效时使用 resume 重新探测，通过 resolve 复核原许可才可恢复。持久停派不能靠常规重探解除。已完成切换后须回退时，重探原模式，以最新章界重新申请任务，调用 rollback(request, lease, 逆向变更元组)。仅接受有历史记录的上一配置及其仍有效的许可，重新执行隔离检查，按新服务版本生效，不回写旧章。

复验入口为 [现行迁移与恢复用例](../tests/test_active_migration.py)。固定自拟材料和隔离计量仅用于回放。
