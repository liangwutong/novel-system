# C01 · 作品来源、许可与点名读取 v1

`novel.library.rights` 以独立 PostgreSQL 17 及 S3 兼容原件区承载外部资料。此处只接收已点名的来源、许可和区间。不得传入本书大纲、私有规划或未核准正文。业务端只获得查询服务，建库、批准和查询使用不同的数据库身份。数据库连接工厂每次新建独占的自动提交连接，退出上下文时关闭。任务时钟由可信调用方注入，使用带时区的 UTC 时间。

## 来源与授权

1. C02 把 U03 外书原件引用、UTF-8 阅读版引用以及确定的卷章段位置交给 U12 `Catalog.build`。目录限定作品号、来源号和版本，保留跨卷顺序及缺口。两份同文资料可有相同内容摘要，仍要分别编目。将目录与批号、同源组、授权方、撤回方式组成 `Edition(batch, group, holder, withdrawal, catalog)`。协议原件留在授权管理方，其 SHA-256 由 `Grant.evidence` 指向。
2. `Builder(connect).stage(edition)` 只向 `archive.staged` 追加待发布的目录与来源元数据，返回目录指纹。同一作品、来源和版本只能有一份确定记录。重复登记相同记录可复用，替换授权方、目录或其他元数据要另行核实。此时查询端不可见。
3. 维护者核实协议后调用 `Publisher(connect, s3, bucket, subject, project, now).approve(edition, grant, original, text)`。末两项为原件及阅读版字节。许可指向目录指纹，须按每个连续区间通过本地读、保管和解析检查。核对所属域、版本、整件指纹、段序及每段长度与指纹。其他用途按 [U12 许可契约](rights.md) 独立授权，未知关闭。模型或查询端无权签发许可。
4. 每个许可号的发布和撤回使用 PostgreSQL 独占咨询锁。先登记 `pending`，再以许可修订的完整指纹为前缀、内容 SHA-256 为对象名，条件新建、回读核实。上传不持有数据库写事务。相同内容仅在同一许可修订内复用，原件与阅读版字节相同时只存一份。等待、传输之后再核期限，核实全部原件后才转 `active`。超时或中断后使用完全相同的提案、许可和字节重试。不得用另一版补齐。失效的未完成许可也需撤回。

## 查询和复验

- 受信服务使用 `Library(connect, s3, bucket, subject, project, now)`。调用 `resolve(catalog, permit, revision, use, bounds)`，前三项为目录指纹、许可号和许可修订号。根据有效视图和 U12 规则返回 `SourceProof(edition, selection)`。许可修订、来源协议摘要与本次允许区间分别在 `selection.grant.revision`、`selection.grant.evidence` 和 `selection.bounds`。区间使用段号及段内 Unicode 码点半开位置。该凭据仅供系统内部使用，不把整份目录或许可交给模型。
- T02 及网关使用 `reader(use, selections)` 获得原生 U12 `Reader`。输入是同用途的有序 `Selection` 元组，允许重复核验或删减范例。单次读件中，同一目录只能绑定一份许可。不同授权须分开取件，不能合并范围。调用 `prepare(use, selections)` 或 `recheck(reading, expected, use)`，也可直接经 Library 同名方法执行。用 `Reading.fingerprint` 固定本次顺序和内容。对照模板只准 L07 合读的版本不可提供给主笔。展示给主笔时，必须同时获准 W01 核验端合读以及两端的实际外发和留存条件。
- 取件前、交付前各在短事务中按许可号顺序取得共享咨询锁，核对生效状态和时限。两次核验之间按原件及阅读版指纹取回，调用 `Catalog.extract` 核相邻段和引文。末次通过才在 `archive.receipts` 按许可指纹和阅读指纹去重登记。任一失败以 `RightsError` 停止，禁止使用历史缓存放行。
- 维护者调用 `revoke(grant)`，先持久化 `revoked` 禁读，再移除本修订下的对象。每件须通过 HEAD 确认不再可查，才进入 `clean` 并允许该许可号更高修订。清理未确认时保持禁用，重复调用重试。返回受影响的读件指纹元组，供后续追查未锁候选和其他派生副本。本服务的删除确认只覆盖其对象键，不证明外部缓存、历史备份或提供商副本已清除。

## 本机复验与恢复

先按 [服务说明](../ops/site/README.md) 备齐独立虚机并确认 `python -m ops.tasks check --site --full` 中「服」就绪。首次建立 C01 专用空间时，从仓库根运行以下命令。

```sh
. scripts/env.sh
.venv/bin/python -E -s -B -m ops.library.prepare
.venv/bin/python -B -m ops.tasks.offline C01
```

整备命令使用本机管理入口和 `ops/library/001.sql`。仅适用自拟材料的专属环境。它配置 `library_test` 库、pgvector 0.8 系列、`c01-library-originals` 桶与三套角色，和 U10 探针库、桶、身份分开。签收时只需最后一行。迁移摘要不符时保留现场并停止，不能用旧内容强行覆盖。重做整备会更换测试密码，应在无人使用时进行。临时身份文件只在 `.local/deploy/library`，目录 0700、文件 0600。不得打印或提交。查询端只读对象、只见有效视图，可以追加阅读收据。建库端没有对象凭据。维护端拥有本桶的受控写入和撤回权限。

样本见 `tests/fixtures/C01/books.json`。《水门》另做修订及同文异权版。《潮契》用相近题材写相反选择，《末班车》用异题材写相近行动。每部两卷各三章。来源指纹、版本、权限、拒绝和中断恢复使用真实本机服务核验，模型接收条件只作本地判定，未执行外发。

已初始化的自拟作品库应用后续迁移时，用 python -m ops.library.prepare --migrate。先核库内登记的脚本序号及 SHA-256 与本地脚本前缀逐项相同，每个新脚本与登记在同一事务内执行。此入口不重建账号或变更密码。初次建库仍用原准备流程。

`Library.reader` 默认精确匹配。只有已选定完整父区间、需要在其内分段回读的过程显式传 `subranges=True`。每一段须由该版单个已授权区间完整覆盖，禁止跨缺口拼接。读取与重放仍逐次检查当前许可、用途、接收方和原句。

## 正式资料的独立绑定

现有本机 PostgreSQL 与 Garage 可承载独立的正式空间。保留 `probe` 和 `library_test` 两个原有库、测试桶、角色及回执。正式空间与它们共用经核的回环服务、表结构和迁移顺序，数据库、访问身份、对象桶与许可各自独立。正式入口不会调用测试整备、重启服务或自动导入任何书。数据库部署不能代替 [C02 原件核验](study-txt.md) 及 [逐用途授权](rights.md)。

### 首次整备及恢复

1. 确认本机回环服务可用。使用部署表 `.local/flash/deployment.toml` 已绑定的 live 账户。受控文件 `.local/deploy/library-live.toml` 只设 `space = "live"` 和 `purposes = ["local_read", "annotate", "compare"]`。该配置没有模型端点、模型用途和费用额度，与网关配置、账本及既有签收指纹分离。仅查阅时可将用途缩至 `local_read`。标注和比对还须分别列入相应用途，资料许可逐件另核。
2. 加载项目环境后，首次部署显式执行 `NOVEL_EXECUTION=live .venv/bin/python -E -s -B -m ops.library.prepare --formal`。命令仅整备本次 UID 对应的新空间。已有正式目录或数据库时停止，不重置密码。维护时先核备份和本地版本，再执行同一命令并追加 `--migrate`，仅允许按已核前缀追加迁移。任一迁移摘要不符、部分整备中断或身份文件丢失时，保留已有状态，先由保管方按正式备份恢复对应库、桶、角色和凭据。禁止改用测试库继续或以重跑首次整备覆盖现场。
3. 库名由 U02 生成，形如 `novel_live_<UID>`。三套身份以库名加下划线及 stage、publish、query 后缀区分。凭据放在 `.local/deploy/<库名>/`，目录 0700、各文件 0600。对象桶为 `novel-live-<UID>-originals`。建库身份没有对象凭据，维护身份只在本桶有读写权限，查询身份只读本桶。迁移将既有 SQL 中的测试库名和角色前缀替换为正式绑定后，按实际执行字节登记摘要。不要将一个空间的迁移登记复制到另一个空间。

### 业务组装

正式工作进程显式设 `NOVEL_EXECUTION=live`，在专用进程启动时调用 `ops.site.access.clean_clients()` 清理继承的云端、代理与数据库设置。通过 [formal.config()](../ops/library/formal.py) 读取独立资料配置 cfg。只向适配器传入 cfg.library、实际许可绑定的 project 及返回 UTC 时刻的 now。U12 业务主体仍为 cfg.subject。所有操作须在上下文内完成。

- `publication(cfg.library, project, now)` 返回 `(store, database)`。向 [learning_path.publish](../ops/learning_path.py) 显式传入同次取得的 store 和 database。前者依次包含 C01 建库、批准、读取服务，后者按阶段取得同一正式库的数据库连接。G04 发布须同时具备三项部署用途，另按许可核原件、解析、编码、检索和比对范围。
- `query(cfg.library, project, now)` 返回 `(library, database)`。将 library、编码器、已审批查询访问映射及同次取得的 database 显式传给 `learning_path.retriever`。该上下文只加载查询凭据，索引、证据、批次及原件复核都使用同一查询角色。正式运行缺少连接工厂时停止。
- 每次开库前重核现行配置和角色。上下文结束即关闭对象客户端，遗留连接工厂不可继续使用。缺少配置、凭据或用途时不切到测试空间。上线前分别核三种角色实际权限、跨库拒绝、同版原件与许可、发布后逐段回读、撤回后不可读。使用合成配置和替身服务的 [离线测试](../tests/test_library_formal.py) 仅验证接口装配和隔离，现场权限与真实原文学习效果另验。

### 分别标注的多书联合检索

保留每本书或每个试建范围的原工作号和发布时的许可指纹。统一工作号的已有查询继续用 Source。涉及不同工作号时，匿名查询审批材料中为相应选择显式指定 ProjectSource 的 use，限定同一实际主体、同一用途及本地 SEARCH。当前版本、许可、工作号和授权范围均须对应，不得根据命中结果临时扩大查询身份。

将已批准的 Access 交给 `formal.queries(cfg.library, access, now)`。每个项目只开对应的只读入口。同一次返回的 library 和 database 传给 `learning_path.retriever`，访问映射仍按匿名请求摘要解析。召回和复排名次在同一请求内合并，版本复核、方向判别、扩读和历史恢复逐项回到原项目。遇到未授权项目、版本变化或一书撤权，当前结果不可沿用。查询凭证不提供 L05、W01、规划器或主笔的外发权。
