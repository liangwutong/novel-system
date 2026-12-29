# C03 · 分版叙事证据

服务为 `novel.library.evidence.Evidence(connect, library)`。沿用 [C01 的授权查询服务](library-rights.md) 和独占连接工厂，分别以 nls_stage 组装写端、nls_query 组装读端。数据库依次应用 `ops/library/001.sql`、`ops/library/002_evidence.sql`。查询和建库的调用者均不持有 nls_publish 身份。

## 写入

`write(use, selection, batch, *, prepared, responsibility=None)` 接受本地 PARSE 用途、U12 Selection、非空的 Record 元组和 [C02](library-ingest.md) 的 Prepared。受信维护端用 ingest 或 reopen 产生 Prepared，再向 C01 登记并批准。禁止由模型或外部请求构造 Prepared、分配正式编号或决定核验状态。

- 版号为 `prepared.version`，即 U12 目录 SHA-256。另用 `selection.grant.fingerprint` 固定这次授权。目录、协议摘要和生效许可须一致。按同一选择核查本地读、解析和保管，取得完整原段。选择范围需覆盖全部引句所在整段和可读邻段，不能跨缺口。只有正文可作证据。
- `Record(number, data, quotes, verified=False)` 中正整数号在本版、本许可和本类型内唯一，引用号在同一范围内解释。初始候选保持未核。已核项不可引用未核项。预标样例由维护者核定，正式标注在分场、指代和跨卷关系复核后接入。`quotes` 是按原文顺序排列的 `Quote(version, paragraph, text)` 元组。段号从 1 起。程序要求原字在指定段唯一出现，含重叠重句也须先扩引。定位结果为从 0 起的 Unicode 码点半开区间。不可用搜索归一化后的字串作引文。
- 同批可互引，也可引用该许可下已入库的同版号。写前按许可修订串行检查本批及有关旧项，持 C01 同一许可号的共享锁提交，提交前再次核准时效及保管权。任一失败整批回滚。返回有序的（类型，编号）元组。原样重试复用旧项。相同键不同内容拒绝覆盖。

## 数据与关联

`archive.evidence` 存类型、正整数号、结构字段、核验状态及引证的首尾位置。`archive.passages` 按序存各段号、偏移和引文 UTF-8 SHA-256。`archive.dependencies` 存角色及目标键。所有关联携带 catalog、stamp，后续编码产物按 `(catalog, stamp, kind, number)` 关联对应证据。各类型的严格字段定义在 `records.py`。

| data 类型 | 写入约束与读取方式 |
|---|---|
| Scene | 同批含场景时必须给 responsibility。各场的引文按段完整回拼责任区，不能有遗漏或交叠。readable 为可覆盖邻段的窗口，省略表示只读本场。speech、response 如有必须能在本场原句定位。 |
| Name、Event | 人物在本版的首次原称号作为 person。别称保留自身原称号和原句，确认同人后才指向同一个 person。事件的 actor 与可选 target_name 指向同场原称号。target、choice、result 分别记对象、选择与结果。未知结果填空值，另有目标、阻力、行动性质及时间字段。 |
| Process、Member | 过程保留起始问题。成员以 process 和从 1 起连续的 position 确定顺序，绑定场景、可选同场事件、原文及可选跳读区。相同段可分属不同过程。结果挂在披露该结果的成员上，避免在起点透露结局。 |
| Link、Relation | left、right 指向两个成员，按两端、关系和原段去重。已核 before、cause 边组成无环偏序，与成员叙述先后独立。echo、response、reinterpret 不推定为因果。Relation 按人物号分别写明由谁指向谁、范围及变化前后，不自动建反向边。 |
| Awareness、Disclosure | 前者仅登记该成员范围内确有获知证据的人物、命题、消息来源、转述层次、依据、获知时刻及态度。后者按原文披露位置登记读者当时可作的判断及适用范围。后解释以 previous 引用同过程较早的判断，保留原判断。 |
| Description | 关联本作品（本版内编号 1）、卷、场景、事件、过程或成员。保存检索文字、语言特征、制作修订和各段证据。 |

## 按用途和阅读时点取回

`read(use, selection, *, kind=None, number=None, paragraph=None, scene=None, event=None, process=None, person=None, name=None, member=None, verified=True)` 仅供本地 SEARCH、COMPARE 或 EMBED。先通过 C01 核对主体、项目、用途、许可、时效和整段可见范围，随后只查本版及本许可的生效视图。读者历史视图把 `selection.bounds` 终点设在当时读到的段内偏移。只收起止都在窗口内的证据。连线须同时看得到两边成员。越界的邻段、跳读坐标不返回。

- kind 是小写类型名，number 需要同时指定 kind。组合条件取交集。用 `kind="member"` 搭配 paragraph、scene 或 event 反查成员，再按 `data.process` 展开同一过程。用 `kind="link", member=号` 查该成员的入边和出边，按两端号分别回读成员。person 查人物原称和获知记录，name 查引用该原称号或人物号的记录。
- 返回按原文排序的 Result 元组。每项含 version、stamp、kind、number、data、verified 和 quotes。每条 Located 含段号、起止偏移、版本和原字。命中后通过 C01 复取本次用途允许的原件，逐句对照摘要，返回前再核许可。无命中返回空元组。断权、失效、篡改、跨版或后端故障抛 RightsError。`verified=False` 含待辨项，仅供排查，不能参与已核因果判断。
- 查询结果仅供当次本地用途。外发、合读或改作示例须重获对应读件。撤权即在查询端禁取。派生表的物理清理和迟到回执处置归 C08，不以视图不可见代替删除确认。

## 复验

加载 `. scripts/env.sh` 后执行 `.venv/bin/python -m ops.tasks.offline C03`。本地受限服务使用测试库与自拟材料。`tests/test_library_evidence.py` 的 `publish_sample(tmp_path, builder, publisher, index=0)` 走 C02、C01 后返回 prepared、selection 和原段列表 lines。默认样书的 `labeled(prepared.version, lines)` 可直接作 batch，责任区为 `Window(3, 0, 4, len(lines[3]))`。另测跨章、段内截止、获知区分、撤权和末次许可核对失败的事务回滚。
