# U04 · 书库来源与目录库 v1

迁移按各自目录从 001 顺序执行。打开连接时必须启用外键。每个书库只接受 storage_identity.book_id 标识的书。目录库的该字段为空串。所有 SQL 操作在写入者提供的事务中完成，端口不提交。遇错让写入者回滚整个业务步骤。

## 快照和水位

- book_snapshots 的主键为 (book_id, snapshot_id)。其后依序记录委托、已锁章号、记忆、计划、指令、许可、服务修订，列名和 U03 的 Versions 一致。快照只追加，初次提交前可以没有当前快照。
- book_head 每书一行，指向当前快照。U05 把业务结果、收据、后继及切换快照放入同一写事务，更新前先核原快照和执行权。不得将切换指针当成锁章。
- index_watermarks 以 (book_id, index_name) 定位已完成的索引快照。在索引生效后推进水位。没有水位或未到目标快照时，消费者按实际差额补查，不得按编号字符串大小推断先后。

## 来源登记和读取

从 novel.storage.sqlite.sources 导入 register 和 load。组装层注入本书的本地 MaterialReader。先在事务外用 U03 写好两份对象，再用 db.write 回调执行 `register(conn, reader, original, text, branch=...)`。调用方只传已获准的本书引用。数据库事务内不联网、不调用模型。

sources 的键为 (book_id, domain, local_id, revision, branch)。委托与定稿的 branch 存空串，接口传 None。候选须显式匹配分支。外部作品走独立作品库。原件与阅读版分别存地址、SHA-256 和字节数。当前 utf8-v1 将纯文本委托的开头 UTF-8 BOM 移除一次，其余字节保留。候选及定稿逐字节一致。换内容或换提取方式须使用新修订。相同登记重试返回同一版，拒绝替换。

source_paragraphs 在来源键上增加从 1 起的段号。位置按阅读文本 Unicode 码点计，包含起点、不含终点。location 为 offset 加段首码点位置，格式如 offset:4。保留空行与每段指纹，CRLF 占两个码点。末段号为空仅适用于空文本。数据库要求按序插段，延迟外键确保提交时末段存在。复杂附件用 document 参数传入 D01 已解析的委托文档。仅允许在委托域绑定 docx-v1 或 pdf-v1。登记前核对原件和阅读版。extractor 追加由解析方式、两个内容摘要与有序位置共同生成的映射摘要。回读时复核摘要和逐段位置，不在写事务内重复运行文档解析器。

读端使用 `load(conn, reader, source, branch=..., final_evidence=False)`，从登记中找到整对引用，核回字节与有序段映射，返回 U03 TextVersion。正式事件引证须设 final_evidence=True，且由 U05 在锁章事务中关联正式章和收据。来源登记不授予锁章、展示或外发权。U12 另核当次用途及撤权。

## 受理目录

U08 先在目录事务中以 (subject, request_id) 查 reservations。主体须与目录身份一致。已有相同 input_sha256 时复用 book_id，摘要不符拒绝。首次写入时绑定全目录唯一书号。再在书库按同一请求提交来源、首任务和受理收据。最后在目录的 confirmations 写回相同四项及 receipt_id。两表仅追加，重试先查后核。若预留后中断，恢复时核同书收据再决定继续受理或只补目录。跨库不假定原子性，目录确认本身不能证明书稿已发布。

## 数据库入口与恢复

在组装层通过 novel.bootstrap.database 的 catalog_database(config) 或 book_database(config, book_id) 打开数据库，每库复用同一 Database 上下文。只在 read(fn) 与 write(fn) 的短回调内执行 SQL。读端按只读 URI 打开，写入者串行执行 BEGIN IMMEDIATE。回调返回已取完的值，异常回滚。禁止在回调内等待外部服务、再次领取事务、改库身份、显式结束事务或向外传递游标。各连接启用外键，写端 FULL，数据库用 WAL。

两类迁移按 migrations/checksums.json 核对每份编号脚本。新增版本只追加 SQL 和对应摘要。启动核验版本、身份、完整性、实际结构及外键，主文件缺失且留有日志则停止并保留现场。升级前在数据库旁的 backups 保存一致副本，另在隔离目录恢复校验，核对期间有并发修改时拒绝迁移。默认保留至少 64 MiB 工作余量，升级另查副本和恢复空间。该下限不能替代真实长篇负载容量验收。

使用 db.backup(新路径) 导出已提交快照，拒绝覆盖、链接与恢复验证失败。故障恢复时停止对应写入，在独立目录核验备份、存储身份和来源对象，验证通过后再切目录。数据库备份单独不包含原文对象、运行凭据和外部作品库。
