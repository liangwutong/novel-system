# J01 · 执笔前的可见清单和逐件合审

入口在 `novel.writing.questions`。J01 冻结一次执行单元的可选问题，生成未发送的 W03 请求和 T11 审件。没有认可的决定，不派发补查和选读，不解除正文等待。J02 解析决定，J03 负责事务接纳、失效和派发；J04 接管实际取证、默认学习和章计划仍有可选问题时的调度。

## 接入位置

1. 接 D12 的核准章计划。按计划、章任务、分支和场次定位 `chapter_questions`。所有可选项须有对应的公开投影，已解决和无效项不进入新清单。章计划暂停在 pending_questions 时，须由已接入的决策调度器接手，不能直接从 D13 放行。P08 仍然不得读取待决原表。
2. 用 D13 的 `job()` 或修订侧对应接口，取得只含当前 W04 或 V04 的 W01 Job。此处只编译，不先发出。正文或修订任务须已登记为本次审核任务的依赖消费者。按审核任务号领取 U07 执行权。提交 `freeze(gateway, review_job, lease, inputs, budget=..., profile=...)`。预算是 T02 的决策窗口，profile 指 W03 档案；使用主笔账号及当前书内已经固定的模型。
3. 返回的 Batch 含 items、prefix、revision、decision、packet 和 writer_packet。decision 是 W03 Job，packet 是该件的实际冻结指纹。空清单没有决策任务和前缀，decision 为 None，packet 指向主笔件。调用 `batch.prepare(gateway, review_job, profile=...)` 重新编译，非空清单传 W01.combined 的档案。实际审件按 W03、W04 或 V04 排序。空清单只审原主笔件。W01 的限制、私有依据及已发历史仅送审核岗。
4. 经 T11 Review.run 发送，首次领取回调复用尚有效的同一审核租约，重接管按 U07 恢复。W01 批准只覆盖相应的完整请求。逐件用 Approvals.require 核原收据及当前权限。非空时原写作任务已标 writing_questions，W01 全准也不解除。即便另一件获准，否决件仍须回取材或重编。W03 不得带工具或向外书服务传递问题正文。

## 受信输入

`Inputs(scenes, turn, hard, learning, signals, reads, examples, revision, receipts)` 由书内调度器构造，禁止由模型、外部参数或大纲直接提供。scenes 为包含本次起始场的正序场号元组，turn 是生成或修订轮次，不随网络重试递增。revision 是同一执行单元的映射版，从 1 开始。reads、examples 为已核章内补查余量、同一决定点的选读余量。额度只参与筛选，不在本步骤预扣。

- hard 仅“已核”允许继续。依次核前态、结果、身份、时限、接缝与读权。必要证据不齐先补证，互斥退规划或修订裁定，不能作为可选项。learning 只接“无须学习”“已跳过”“已完成”，发起方保存跳过依据。修订和 A02 试写禁单方学例。receipts 只能放本轮获准、适用的“回执”区块，不能以检索命中冒充解决。
- 每条 Signal 的 source 为 D12 内部整数问题号或 `Event(kind, source, revision, ordinal)`。前者通过 binding 对应 P07 的本场关联号，不向模型显示；后者只收“前场变化”“称谓歧义”“修订接缝”及其事件号、版本、规则项序。未确定可选时置 optional 为假，交回上游。只能据已核回执标记 resolved。回执的 reason 必须匹配对应 Access.proof，不能以其他问题的回执结清。新设定确需复核才置 new_setting。
- scene、category 指场号与问题类别。evidence 是实际主笔 Job.blocks 的升序位置，从 1 开始。已被裁去或未获披露的区块不作证据。subject、focus、effect 分别为可见对象、疑点和会受影响的写作内容，逐一定位到这些区块的原文。没有可安全分离的表述就退回。程序只从公开片段和类别构造问题，禁止复制 P07 私有问题、理由或文件名。matter 只在有证据表明同一待决事项时填写同一标识。
- Access 是投影方逐项核过的视角、许可动作、依赖证明、用途和接收岗位。actions 应已交集本书读权与线索、外发许可与可变处、边界证据及必要的新设定条件。J01 再与时点、场次、岗位、额度、题类及修订或试写约束交集。W03 取材、W01 合读还要通过网关逐件查权。清单没有赋予查询或外发权限。

## 顺序、持久化和复用

先按范围争议、前情疑点、写法选择，再按公开场序、首条可见依据位置、对象、问题、影响、动作排序。相同显示键补充可见依据位置。全部一致且有同题证明才合并，否则无法分辨的各项均不展示。程序用实际 T02 编译含输出结构的完整前缀，保留能装入的最长前缀。首项装不下就记未采用，不跳到后面挑更短的题。只展示本次可用动作对应的余额。

`question_freeze` 以审核任务的租约和请求号提交。新来源复用 D12 的内部号分配范围，原样重投只登记一次。question_batches 存执行单元、快照、修订、原请求、材料与权限摘要、两个目标的指纹和独立任务号。question_entries 存来源与代表题对应、保留顺序、别号、动作或排除原因。批次随机前缀在同书查重，连续序号从 1 开始。重启按原输入重建，改变范围、现行权限或材料后必须重新核准。旧映射停用后才能建下一修订，不刷新额度。

J02 和 J03 调用 `lookup(c, decision.request, packet)`，必须提供当次实发原请求和完整冻结摘要。返回 unit、revision、writer、items；每项含 question_id、alias、scene、category、subject、focus、effect、evidence、actions。按原样别号精确匹配。通过原请求内的有序映射摘要复查内容，拒绝错支、过期版和串改。提交时仍要复验权限、证据、批准、租约与本轮有效性。协议类统一来自 questions.protocol.ANSWERS。
