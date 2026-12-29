# G13 · 阅读、发送、采用和实写的书内关联

## 组装

书库启用 035_learning_receipts.sql。由本书工作流构造 novel.learning.receipts.Ledger(gateway, composer, context=当前依据, comparison_reader=独立比对读端, selection=选案查询, landing=定稿查询, reader=本书原件读取端, clearance=复查查询)。仅 context 必填。未接通的选案、定稿和疑点解除分支拒绝确认。gateway 和 [G12](learning-compose.md) 共用同一 Authority。比较读端可传 C01 Library。仅在两种用途均由同一本机权限库核发且均能按版回读时使用默认读端。

context(fresh) 由受信组装层每次重新查定，返回 Context(topic, permit, revision, subject, sources)。topic、permit 对应 [G08](question.md) 已核准、已释放的决定与当前有效的同一用途凭证。revision 是决定修订，subject 为本书对象号。按本轮实际读例顺序逐项给 Provenance(ref, family, index, search, comparison, prefix)。ref 和同源组来自 G07。index 为现行索引批次摘要，search 为检索许可指纹，comparison 是本书独立获准的 COMPARE 凭证。无停读时 prefix 留空，否则给 G11 实读前缀 Window 与当时实见材料摘要。提供方先确认匿名请求、现行索引、检索权限与停读记录，G12 的 learned 复核展示授权和阅读收据。禁止直接把模型输出或旧缓存作为这些端口的返回值。

重开后仅做本地比对时，用 `reopen_comparison(gateway, packet, grant, comparison_reader)`。以本书库身份及已发包查对应版本、凭证指纹、原窗口和逐段摘要，由 COMPARE 端按现状重读，读取前后均核停用记录。无需重建原选读会话。若另外配有 EXAMPLE 端，主体与书号也须一致。本地比对不授予再次展示或外发的权利。

## 发送与恢复

1. 只对含实际原文的 Package 调用 stage(package)。复编接收端及合读端消息，逐版用独立许可核原句摘要。比对读取在书库事务外完成。书内校验 G08 父任务、问题、匿名报文摘要、时点、原案、快照和当时的 W01 提交收据。用 T05 冻结件指纹 packet 登记阅读范围、跳读边界、实际入窗位置和许可摘要。学习侧不接收本书对象、计划、采用或锁章信息。
2. 按 [T11](approval.md) 对完整拟发件逐件审批。临发调用 ready(package)，必须返回同一 packet，再由原岗位经 T05 提交。有例编译、问题、来源版次、用途、权限、前缀、批次或实际窗口变化均不沿用旧件。重新立题、重选、重编并重审。撤例按 G12 退回本书原案。新决定以当前定稿和旧决定相关原句重新查题，不能直接继承旧选择。
3. trace(packet) 用任务、尝试与完整指纹连 U07，transport 为空表示拟发，unknown 表示可能已发，rejected 表示未受理。fragment 与 complete 只确认发生过发送。未知时停止重发，按 T05 原尝试对账并将范围列入必查。状态从书库恢复，无需在返回后再写一次发送标志。manifest、sources 指向匿名问题、原案、接收者、读件及各版实读与入窗范围。顺序相邻的非连续窗口之间为跳读。拟发清单不能当实发证明。
4. 采用后调用 choose(packet)。selection(c, packet) 从本书发布记录返回 Adoption(candidate, plan, basis, dependencies)。前三项为同书候选、获选计划和选择依据的 RecordRef。dependencies 中每项为实际依赖的来源版次摘要和待写项 RecordRef。仅实际回包被 T05 采纳、U05 输出含该候选且许可未停时建立关联。试稿不可转正。没有采纳就不调用。
5. 锁章后调用 land(packet, chapter)。landing(c, packet, chapter) 从锁章映射取 Landing(plan, window, sha256, change) 或同章多个落点的元组。逐项核对获选计划、变化引用和 U05 真实锁章的 U03 引文。重试只接受同一组映射。lines(packet, chapter) 由获准的本书读取端按定稿坐标重取原句。find 可按 decision、subject、plan、chapter、version 交叉查 packet。已选和已写各有独立证据，不据此推断具体措辞来自范例。

## 撤权和交付

先按 U12 和 [C08](library-checks.md) 停止对应权限、清理责任副本。书内同时通知 stop(version, credential, purpose)，传目录版次和准确凭据摘要。display 对应检索、学习展示或接收端供例，compare 对应独立比对，index 对应索引批次。按实际命中返回受影响 packet，撤销对应 W01 可发送记录，拒绝排队、复用及在途采纳。重复通知安全。仅索引变化不撤现成正文。与活动依赖无关的同文版本不受影响。

- 处理 [T12](writing-receive.md) 正式候选时，在业务提交事务内对每个实际采用的写作任务调用 guard_candidate(c, book, writer)。无例返回空，有例核对来源与投递指纹，未登记或失效的候选拒绝使用。按 trace.quarantine 隔离受影响的未锁稿，回本书独立构想。已采用计划只复查 trace.review 中仍有效、确实依赖该版的待写项，需重拟时重新验计划及来源。不得重写锁章。
- compare(packet, grant) 按另行获准的同版区间复取并核对原句摘要，返回本地比对 Reading。展示单独撤回不影响仍有效的独立比对。比对失败或缺证交 C08 待核，不能用于主笔展示。
- 确认存在实质疑点时 flag(packet, issue)。issue 是同书疑点记录。resolve(packet, issue) 使用 clearance(c, packet, issue) 取得独立核清记录后才解除。delivery() 预查，正式交付事务内再调用 delivery(c)。未解决的实质疑点阻断交付。本项不代替整书的来源核验。

在项目环境运行 .venv/bin/python -m ops.tasks.offline G13。用自拟材料和本地固定回包打通 G08、G12、W01、W04 及 U05 锁章。学习来源摘要、计划选择、落点映射与复查结论使用受信端口样例。验证收据、授权、复用及恢复，未验证真实服务或文学效果。
