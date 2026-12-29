# C08 · 计划采用、锁章和交付前的来源核验

`novel.library.checks.Checks(library, index, *, review=None)` 使用 C01 查询服务、C04 查询端和 C07 合读工厂。每个工作流执行者持一份实例。比对在书库写事务之外运行。模型只接收获准的 L07 合读件，不能自行查询资料库或决定发布。检查入口不写正文，不改计划，不签章。

## 组织一次检查

1. 由本书调度者冻结本次实际要采用的文本、相关原件、权限和来源目录。构造 `Request(mode, candidate, scope, local, steps, genre, query, context, independent, commission, editable, locked, receipts, previous, names, common, gaps)`。mode 取 plan、main 或 book。candidate 为候选 SHA-256，scope 为稳定的检查范围号，修订同一处不得换号逃避复核。local 是本书 U03 TextVersion，采用计划时用待采纳文字，锁章前用候选，整书验收用定稿。单件检查一条线或一个连续窗口，整书按冻结清单遍历各卷及跨卷过程。上游必须收齐所有窗口，不可凭一项通过签整书。
2. steps 是在本书原件上核过位置的 C06 事件，必须覆盖本次问题线。previous 仅传确认相邻的同书前章定稿，可用于跨章字句和行动序列。genre 绑定同题材校准样本，query 是已匿名的事件查询，不带本书大纲或私有计划。names 及 common 分别交 C05 补查专名、标识普通套语。context、independent、commission、editable 和 locked 按 [C07](library-review.md) 传入。
3. receipts 是与本候选相关的历史 U12 Reading，已用或可能已用的原文都要列。按原始目录版本和实际区间确定必查来源，外发超时按可能发送处理。旧展示回执只能定位历史用料。展示权单独撤销后，只能凭仍有效的独立 COMPARE 许可查原处，不得沿用展示许可以及擅自切到同文另一版。未覆盖、缺卷或依赖未能查清时传 gaps，格式见 [C06](library-alignment.md)。
4. 每个必查范围及获准相近库窗口提供 `Source(prepared, selection, ref, steps, readings, joined=())`。前三项为 C02 资料、当前本机比对区间及 C04 compare 代次。每个连续区间分别取件。传 C06 已核原作事件及其本机比对读件，按同题人物或问题包含前因、过渡和收束，joined 填实际获同源材料的本书场序。服务按来源逐版核对授权、原件、批次、词表与编码版本。查不到的收据来源不能用获准库内其他作品抵消。
5. 调用 `checks.check(request, sources, background=同题材背景, supplemental=补证映射)`。对每个传入窗口执行事件关键词和精确向量检索，核对召回锚点，再按 C05 比对原句、C06 对齐行动和披露。检索到的事件缺对应已核窗口时该来源挂起，由上游补取完整窗口再查。没有命中不会跳过同源连续供例。接缝按两侧实际来源分送。若事件证据完整包含同版字句命中的双方区间，一次合读并在 kind 中以 + 并列原因。未完整包含的另核。
6. `review(issue, windows)` 由可信组装层返回 C07 Review。windows 是按该版实际原句和本次补证排列的外书区间。另取 review 用途、L07 接收者的许可，按 windows 构造 C01 `library.reader(use, selections)` 供 T05 Authority 和 Review 共用。向 Review 另传 `local_reader=library`，复核 C06 的本机许可。每件绑定两份许可指纹。补证映射键为（疑点号，目录版本），值为 C07 Supplement。未装工厂、有疑点无许可、封包改变、超时或执行权失效时保持待核，不替换模型或绕过网关。

## 读取结果与恢复

Result 提供候选、范围、入口和核验摘要。checked 逐项列目录、批号、许可摘要、索引代次、本书和外书范围、前章范围、事件号和读件摘要。cases、clues、seams 保留成对证据、普通线索和接缝。outcomes 按 C07 分派。pending 给未决号，gaps 给未覆盖范围。没有来源、缺事件、缺收据、库失联或待核均不能放行。仅当已查范围齐全且全部合读结果为 clear 时 passed 才为真。待核材料只在有权的核验端查看，不能透传给主笔。

采用前执行 `checks.confirm(result, request, sources, background=当前背景)`。若省略 background 则核对本实例最近一次检查使用的背景。候选、前文、范围、事件、收据、比对窗口、校准背景、索引和授权绑定任一不符均不得沿用。手续完成后由提交服务在本地写事务再核本书快照和撤权栅栏。检查通过只覆盖所列范围。

同一请求在本实例保留逐版完成的定位和指纹，重新读原件、复查权限，再复用已经完成的检索与字句位置。失败项重做。跨重启本地定位重算，已发合读按 C07 持久任务和精确许可恢复，不能重发未知尝试。服务不可用时可独立起草，核验恢复前不能采用、锁章或宣告完整交付。

## 撤权与确认

维护者对精准许可调用 `revoke(publisher, grant, ledger, owner, db, book)`。ledger 是另行登记该许可的 U12 LocalLedger，owner 是受控 Cleaner。每个独享副本在持久写入前 track，使用 publish 与撤权串行。不得以原文相同为由共用副本键。

- 先停本地副本发布，书内按许可撤销待发、重放和在途执行资格，清掉相关合读回包文字。随后 C01 Publisher 在同一许可的互斥锁内持久禁用并清理对象。任一停止环节失败仍尝试其余独立停止环节，全程失败保持待处理。
- 资料库迁移 004 只在本次许可由 pending 或 active 变为 revoked 时，按目录和许可指纹删除该修订的证据、引证、依赖、索引代次、倒排与向量行及出场关系。许可记录、来源目录和读件摘要保留。不会回扫历史或扩大业务账号删除权。并发登记和建索引使用同一许可共享锁，在提交前复查有效性。
- 按 U12 清理清单逐项确认原件以外的派生物。返回 Withdrawal 的 readings、tasks、copies 分别追查受影响读件、书内任务、受控副本。清理未确认时保留 pending，用相同参数重试，不重建许可或重发。ManagedCopies 只处理登记的专用文件。共享整库备份、服务方副本、其他系统的恢复介质须由对应持有方清理并确认，单凭本机删除不能认定已处理这些副本。
- 按实际依赖撤回未锁候选，回到独立构想。已采用计划只重拟仍依赖禁用材料的待写项。锁章不改原字，已见未决疑点须继续追查，缺证不能交付。

项目根加载 `. scripts/env.sh` 后运行 `.venv/bin/python -m ops.tasks.offline C08`。仅使用本机许可的 PostgreSQL、对象区和离线编码器。样书及背景为自拟材料，L07 使用固定回复。撤权测试专门创建新许可，并核实撤权后同作品的其他许可仍独立有效。
