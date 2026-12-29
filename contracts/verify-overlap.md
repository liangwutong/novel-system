# E04 本书复现与跨作品重合

`novel.verify.overlap.Overlap(service, store, snapshot, parent, checks, sources, *, background, receipts=(), names=(), common=(), supplemental=None, effective=None, locked=())` 每次处理一个已选候选。service 为本书 U07 LeaseService。parent 为 [D14](draft-handoff.md) 准备根。checks、sources、background 分别取 [C08](library-checks.md) 检查服务、本次全部应查来源窗口与同题材背景。names 给需专项核对的专名，common 给明确套语。每个工作流执行者独占一个检查实例。

## 输入和判断

1. `scan(version, changes, history=...)` 可在 V02 前单独调用。传 [E01](verify-extract.md) 同稿 TextVersion 和 changes。history 为按章序的定稿版本与实际变化对。每条 Question 带 id、reason、citations、retained。把 retained 为假的全部疑点交 V02 逐项回读。被识别为明确引文、回顾或转述的段落保留依据。两者均不自动判作者用意。
2. `run()` 默认从 E01 完成收据取 Aggregate。接上 E03 后先用 scan 列问题，更正记录后按当前变化重扫。整体裁定完成后，由可信 effective(c, store, snapshot, parent) 返回同稿按更正记录重建的 Aggregate，digest 必须覆盖更正。锁章只接受 E03 已通过版本。不能将计划或试稿拼入变化。传 locked 时按 [E02](../src/novel/memory/transfer/view.py) Chapter 的章序、版本及变化取历史，与书内章节登记和 U03 原件逐章核对。当前 D14 仅开单场首章，历史通道另用同书定稿验证。
3. 以 C05 的折叠字符和文本指纹定位相同经过，向两边逐字扩展，回到原码点区间。相邻和不相邻段都检查，当前章与自身比对时剔除同一处和交叠区间。按事件结果、参与者、命题、实际接收者和知情层次追溯早先证据。时间跳转、多余章头、终局标识也只列疑点。措辞差异和代词歧义仍需 V02 连读原文。
4. receipts 列出本章应查的所有历史 Reading，包括关联计划、未知发送和实际用例。按 G13 登记另取同版比对读件时可用 [Ledger.compare](learning-receipts.md)。按任务号去重，逐一核父稿、补稿和返修稿实际采纳的各次写作许可。所有带阅读记录的调用均核登记、版本、区间与原句摘要，包含未完整返回的前件。缺收据、未覆盖、没有获准来源均不能通过。展示凭证不授予比对或合读权。
5. 依据变化结果所在段和码点顺序生成 C06 事件，知情另列披露顺序。没有状态变化时用本章实际段落作普通语义线索，仍查原句。交 C08 main 核书内正文、相邻定稿、必查来源及相近窗口。按 D07 依赖顺序给出决定编号，另列正文。模型合读只在 [C07](library-review.md) 独立许可下经 L07 运行。首轮要求补证时先落缺口，再按双方实际可读整段成对补一次。超出已批准范围保持待核。必要时 supplemental 按 C08 的疑点号与版次提供精确获准子区间。

## 处置与写前复核

- Report.candidate 是本次 D14 对象，extract 是有效变化摘要。internal 保存本书位置与判断原因，questions 是其中应交 V02 的子集。external 为 C08 Result，服务失联时可能为空。digest 绑定本次核验。candidate_overlaps 表登记覆盖、双方段位、版次、许可、批次、缺口、合读回执定位和复核目标，表内不复制原句。
- verify 表示只待本书疑点核清。调用 `resolve(report, verdicts)` 返回新报告。可信回调 verdicts(c, snapshot, parent, extract, questions) 必须核对同稿、同版变化、V02 已选项及全部问题，返回 candidate_review 的 U05 整数收据号和疑点号到判定的映射。程序核同书同一快照、无漏项及全项通过。V02 不能免除跨书核验。
- pending 保留候选，恢复同一材料后再 run。同实例仅补未完成的来源扫描。进程重启可重做只读检索，已完成 L07 经 C07 核原回执恢复，禁止重复发送。blocked 涉及已锁内容，禁止改动定稿。rewrite 与 replan 分别交限定返修与 P07 重新构思。actions 只给本书位置、目标与受控公开要求，撤下原例，复核同一疑点与来源。严禁向主笔转发合读材料。
- 准备 E05 返修时，先核 E03 的实际收据、同稿有效变化、已处理的疑点和明确返修条件。若 E03 裁定正文需改，回调只从该次有效裁定取 Aggregate。对 rewrite 或 verify，事务外调 `confirm_revision(report)`，事务内调 `fence_revision(c, report)`。前者经 C08 的 current 复核覆盖、版本与授权，后者核本书最新处置、执行状态及撤权。两者只确认 E04 的处置依据仍有效，不签发锁章批准。verify 本身不能触发改写。如 E03 要求补证、仍有争议或疑点尚未处理，先退核。
- Action.local 只含 L07 在初始疑点内核实的本书位置。纯字句命中保留该次完整命中范围，防止部分原句进入返修接缝。经过类用本书逐句证据的码点位置。补证不扩大准改范围。只有旁证、无法唯一定位责任处时保持待核。多个不连续位置分别安排，不能直接跨过中间原文替换。
- 仅 passed 完成 D14 的 comparison_task 并形成 candidate_overlap 收据。锁章前在写事务外调用 `confirm(report)`，事务内再调用 `fence(c, report)`。前者复核当前目录、背景、授权和最新判定，后者只读本书记录、原件、选定任务、G13 隔离与撤权集合。任何失败都不得锁章。换候选或更正后重新核验，既有收据不能改绑。
- 单项离线验收使用自拟材料、受控索引和编码答复，实际经过 D14、E01、C05–C08 和 L07 本机回放。其结论限于已查来源、指定窗口和现有证据。
