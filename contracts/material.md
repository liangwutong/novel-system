# U03 · 消息、材料与引证契约 v1

导入 `novel.core.material`。本契约供 U04、U12、T01 等内部模块交接。对象身份、引用范围、实际发送许可分别核验。存储地址和内部消息都不得直接传给模型或外部学习服务。

## 请求及回执

`Request` 与 `Response` 使用 `to_bytes()` 和 `from_bytes(data)` 双向传递。v1 的所有顶层字段均出现在报文中，协议号为整数 1。拒绝缺字段、未知字段、重复键、非法 UTF-8 及非有限数字。字段名排序，数组保序，紧凑 JSON 按 UTF-8 编码。请求的 `fingerprint` 为这些字节的 SHA-256 小写十六进制摘要。该值只证明这份内部请求内容，网关仍须另算实际出站指纹。

- `Request(book_id, run_id, task_id, request_id, expected, payload, parent=None, branch=None, protocol=1)`。组装层绑定书号、运行号和请求号。任务号及父任务号为书内正整数，根任务的 parent 为空。候选分支带 branch。payload 接收 JSON 对象，构造时深复制并只读化。以 payload 根对象为第 1 层，嵌套对象和数组最多 64 层。超深或循环引用统一报 `payload_too_deep`。接收业务还须按本岗位契约验证负载。
- `Versions(book_id, snapshot_id, commission, last_chapter, memory, plan, instruction, permission, service)`。前两项为不可复用标识。后七项为委托修订、末章、记忆修订、计划修订、指令修订、许可修订、服务配置修订。计数非负，零章表示未开始。历史重放核完整向量。为新任务比较实际依赖时，`matches(actual, frozenset(...))` 只比较书号和明确列出的修订字段，空集和未知字段拒绝。该比较不授予执行权或许可。
- 发送方用 `Response.for_request(request, status, outputs=(), error=None, *, missing=(), actual=None)` 生成回执。`actual` 默认取请求快照。所有回执均须携带 `request_id` 与 `request_fingerprint`，包括空结果、拒绝、过期和非正文记录。接收方解码后先执行 `check_request(request)`，按原请求重算完整指纹，核书号、实际读取的向量及分支。换运行号、父项、任务号、分支、快照或负载都会使原回执失效。过期回执可带同书新向量，不能附业务结果。写入产生的新修订由收据指向，actual 记录消费的输入版本。
- outputs 是有序唯一引用。文本用 Source，其他业务记录用 `RecordRef(book_id, category, local_id, revision)`。同一来源内多处歧义分别引用已登记的提及或证据记录。读例结果先在本书侧登记阅读收据，传其 RecordRef。外书 Source 不能直接充当本书返回项。
- 字符串标识沿用书号字符集，限 1 至 96 个汉字、ASCII 字母数字、下划线或连字符，以字母数字或汉字起始。整数须小于 2 的 63 次方，布尔值不可当编号。系统时间用 UTC，故事中的相对先后与未知状态由业务负载单独表达。

| status | outputs | 附项与消费规则 |
| --- | --- | --- |
| ok | 至少一项 | 依序读取获准结果 |
| empty | 空 | 确实未命中 |
| ambiguous | 至少两项 | 只列允许展示的候选，暂缓选择 |
| pending | 空 | missing 列出待证字段名 |
| denied | 空 | 必含内部错误码，模型只接收 model_notice() 返回的“无可用依据” |
| stale | 空 | 必含错误码，交任务服务按新快照重建 |
| unavailable、timeout | 空 | 必含错误码，按服务失败、超时分别处理 |

未列附项保持空值，error 为空用 null，missing 或 outputs 为空用空数组。结构或引证校验失败抛 `MaterialError`，调用方只记录固定错误码与关联号，不写请求、原文、异常局部变量。

## 身份与读写

`Source(domain, owner_id, local_id, revision, branch=None)` 作为整份材料修订的身份。Domain 的 commission、candidate、final 对应委托、候选、定稿，owner_id 是书号。仅 candidate 必须指定候选分支，局部号从 1 起。external 的 owner_id 为外书版本身份，来源和许可独立登记，外书端只复用类型与算法。

`source.check_scope(book_id, branch=..., final_evidence=True)` 只接受同书定稿。一般读取不设 final_evidence，候选仍须匹配分支，外书始终拒绝。计划记录、未采用草稿、外书原段均不能证明本书正式事件。U04 将域、归属、局部号、修订和候选分支落实为数据库约束。发布时另建定稿身份和引用映射，不原位提升候选。

- `MaterialStore.put(source, kind, data)` 返回 `Stored(source, kind, address, sha256, size)`。Kind 的 original 保存原始字节，text 保存独立的 UTF-8 阅读文本。两者各有受控相对地址、字节指纹和字节数，同一发布修订明确绑定一对版本。即使仅改提取方式也新建材料修订，旧引证不随之迁移。
- `MaterialReader.read(ref)` 返回字节。`Stored.verify(data)` 复查长度及指纹。适配器由组装层注入，`novel.storage.material.LocalMaterialStore(root, owner_id, external=False)` 从本空间的受控根解析引用，主库不共用作品服务的根。先完成临时文件同步、同卷改名、父目录同步，再登记数据。登记失败留下完整孤件，依赖任务不得引用。
- `TextVersion.load(reader, original, text, locations=...)` 核对来源和种类，分别回读并核验两份字节。`from_stored(original, text, data, locations=...)` 用于已验原件，data 是完整阅读版字节。各段的 location 保存原件位置，传入的 locations 须与段序一一对应，可存页号、行列或单元格标识。未传时以阅读版段首码点位置为默认定位。来源库另存原件与阅读版的映射。
- U12 只接只读端口。回取、展示、主笔外发、核验端合读、留存逐项求许可交集并在发前复核。同文异权、跨版、材料断档、授权撤回时不得以缓存或同源版本填补。当前接口不推断卷章缺口和权限。

## 原文核回

分段以 CRLF、CR 或 LF 为界，段号从 1 起。中间空段保留，末尾单个换行不另造尾段。段内按 Unicode 码点从零计，含起不含止。每段保存绝对起止、来源位置和段文字指纹。跨段引句保留实际换行。检索副本的偏移必须先映射回本版原文。

1. 用 `excerpt(首段, 首段起点, 尾段, 尾段终点)` 或 `cite(tuple[Span, ...])` 回取连续范围。每个 Span 指定段号、段内起点与终点。首尾引用非空，内部空段使用 [0, 0)。拒绝跳段、逆序、越界。非连续证据分别引用。
2. `locate(起始段, 引句, before="", after="")` 逐字匹配，邻句必须紧邻。返回 Matches，缺失为 empty，重复为 ambiguous，唯一为 ok。仅唯一时可调用 unique()。例如“😀开场。取书。甲去。取书。乙留。”中“取书。”在 [4, 7) 与 [10, 13) 各出现一次。给前句“甲去。”才可定位第二处。
3. Citation 包含来源修订、两份指纹、有序区间、原句及其指纹。重新打开保存版后用 `verify(citation)` 核回原字。文件替换、书号、分支或版本变化均拒绝。
4. `AliasTable(call_id, ((短号, 已批准的连续引证), ...))` 只冻结本次可见区间。模型返回后按原调用号调用 `locate(call_id, 短号, version, 起始段, 引句, before=..., after=...)`。先核引证，再把原句与邻句同时限制在可见区间内。错误调用号、别号缺失或重复均拒绝。只可从原调用清单恢复表，禁止使用后来一次调用的同名别号。
