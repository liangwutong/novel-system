# U12 · 点名回读与用途授权 v1

`novel.core.rights` 负责按来源和操作核权，`novel.storage.rights` 提供小型只读包、当前许可登记和清理回执。只接受已指定的原文区间。没有搜索、自动选例、查重、网络传输或模型调用能力。

## 准备只读包

1. 资料维护方先核本地保管、解析和取用权。用 U03 分别保存原件和 UTF-8 阅读版，按 `TextVersion.load` 核对字节。一个包以一份小型连续阅读版为单位，允许跨卷。外书采用独立版本号和存储根。
2. 由可靠的卷章目录调用 `Catalog.build(work_id, source_id, revision, version, positions, gaps=())`。每段依次给出卷序、全书章序、章内段序，均从 1 起。卷界全未知时卷序统一为空。给出缺口后首段的包内段号作为 gaps。缺口处可跳号，不可错序或跨缺口拼接。目录按版本保存来源、原件与阅读版的引用、段长和指纹。
3. 以同一归属、域和分支下独立的局部号，把 `catalog.to_bytes()` 通过 U03 用 Kind.ORIGINAL 保存。返回的 Stored 是目录定位凭据，其 sha256 等于 catalog.fingerprint。组装层只把可信的定位凭据元组传给 `LocalPackage(root, pins)`。目录和原文都由 U03 只读回取。核对整版字节、目标段及紧邻两段的摘要，不把相邻原文扩入结果。
4. 此包只适用保管方获准在本机处理的材料。回读会完整核验原件和阅读版，业务侧只接收授权区间。资料库服务另行实现 Package.read(catalog, bounds)，承担同样的来源、版本、连续性和上下段校验。

## 把许可绑定到具体用途

- `Window(first, start, last, end)` 使用包内段号与段内 Unicode 码点半开区间。每个动作须有一条规则完整覆盖请求区间。多处分别请求，不能把两张独立许可拼成同一区间的读权。
- `Grant(name, revision, catalog, subject, project, purpose, start, until, evidence, rules)` 绑定许可号、递增修订、目录指纹、主体、项目、用途、UTC 起止时间、协议凭据 SHA-256 及规则元组。生效含起点、不含终点。凭据所涉授权方、撤回方式与协议原件由资料维护方保管。不得根据文本相同或同源关系换用另一份凭据。
- `Rule(action, bounds, receiver=None)` 每条指定动作、范围和接收者。本机动作不填接收者。远端以 `Receiver(role, provider, region, retention_seconds, cache, logs)` 精确匹配岗位、部署服务标识、地域、留存秒数、缓存和日志条件。上层须提供已核实的条件，未知时禁用，不能擅填零留存。不可把原件许可沿用到另发的摘要。
- `Use(subject, project, purpose, mode, receiver=None, reviewer=None)` 由可信业务入口生成，禁止由模型指定。下表为 `authorize(grant, use, bounds, now)` 的唯一判定规则。全部用法先核本机 READ。每一个远端都要另有 SEND，存在留存、缓存或日志时还须 RETAIN，留存不得超过剩余期限。

| mode | 还须具备的规则 |
| --- | --- |
| READ | 只在本机回取 |
| RETAIN、PARSE、EMBED、SEARCH | 本机须获准对应动作 |
| DISPLAY | 本机展示核 DISPLAY。学习服务选例 L05、伴读 L06 按各自接收端核 DISPLAY，另核外发及留存条件。W01 审匿名问题，无需为此向它发送候选原文 |
| EXAMPLE | 仅限 P01、P03 乙案，P05、P07 整合与 W04 正文。目标岗位须有 DISPLAY，W01 核验端须有 JOINT。两端分别核外发条件，T01、T02 另核具体回合 |
| COMPARE | 本机比对核 COMPARE。远程合读针对 L07 同时核 COMPARE 与 JOINT |
| ANNOTATE | 为 L01、L02 或 L03 对应接收端核 ANNOTATE |

EXAMPLE 是组合用途。SEND 和 JOINT 只能作为规则，调用方不能跳过具体用途直接申请。独立管理展示与比对时分别发证，撤回前者不影响独立有效的比对证。

## 取回、复验与撤权

1. 由授权管理方在独立私有目录构造 `LocalLedger(root)`，仅在核实正式协议后调用 issue(grant)。许可登记只存指纹、修订、撤权状态、读件摘要及依赖清理清单。禁止启动时凭包或缓存自动发证。登记缺失或损坏须暂停，先核权威凭据和撤权记录再恢复，不能用旧备份放行。
2. 组装层创建 `Reader(package, authority, subject, project, runtime.clock.utc_now)`。主体取已核身份，权限端口只允许 require_active。维护接口、原始存储适配器和文件路径不交给业务调用方。T02 通过 `prepare(use, (Selection(grant, bounds), ...))` 先核全批，再按传入顺序读取，交付前复核当前许可并登记读件指纹。
3. Reading.selections 中保留许可号、修订及范围，citations 为 U03 原句、位置和双方版本指纹。fingerprint 绑定同一次用途、收件端与有序材料。只把获准原文放入业务消息。读件登记不证明已发送，不赋予调用权。
4. T05 发送前和回写前使用 `recheck(reading, expected, use)`。expected 从已冻结清单读取，use 按实际岗位与端点重建。重新核验全批和实文，任一项过期、撤权、换序、换版、缺段都不能沿用。W01 内容审批与执行权由网关另核。失败抛 RightsError，仅记录错误码，不记录引句或凭据。
5. 持久留存前先核留存权，调用 `track(grant, item)` 登记清理依赖。`item` 为 Artifact(kind, key, sha256)。key 为该许可下的专用摘要键，不得共享或复用。登记本身不允许写入。对本机副本调用 `publish(selection, item, use=本机留存用途, now=runtime.clock.utc_now, commit=提交动作)`，与撤权共用短锁。锁内核当前许可、登记项、RETAIN 和实际来源区间后同步提交。提交动作仅在本地发布对应副本，禁止异步写入、调用远端或重入许可登记。中断后登记项仍可追查。
6. 先 `revoke(grant)` 持久禁用，再按返回的 readings 追查缓存、在途任务和未锁候选，隔离迟回。期限届满同样停用，维护方执行撤权清理。已锁稿不经此处改动。
7. `clean(grant, owner)` 逐项交持有方清理，核实不存在才记入 confirmed。可用 `receipt(grant)` 重取 pending 和 confirmed，故障恢复只重试待清理项。`ManagedCopies(root)` 只处理独立目录内以 kind-key 命名的 cache、derived、index、backup 单链接普通文件，核摘要后移除。只读包原件 original、服务侧副本 remote 交各自持有方实现 Cleaner，并按实际清理回执确认。对 remote 项，只有远端核准了清理、确认不会再有在途副本落地后，`remove` 才能返回 True。随后仍须以 `absent` 核对。暂时查不到或缺证均保持待清理。同号发新修订须完成旧版撤权和清理。

离线复验使用 `.venv/bin/python -m pytest -m offline -q tests/test_rights.py`。所有材料为自拟样文，所有端点仅作授权匹配。

接收端未约定留存上限时，保留 [G16 固定样书](dispatch-rights.md) 的窄范围核验。除此以外，只有使用条件明确涵盖该接收方式，才可为实际版本、区域、用途、原段和每一名接收方登记 PROVIDER_RETENTION。它只记录该条件，不能代替读取、发送、留存、合读和其他必要许可。禁止依据提供 TXT、本地有副本或系统 API 额度推定同意。
