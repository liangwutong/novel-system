# U11 · 运行时 v1

组装层先读 U02 的 RuntimeConfig，再调用 novel.bootstrap.runtime.build_runtime(config)。按运行批次共用一个 Runtime，业务模块只导入 novel.core.runtime 的端口。系统空间用 UTC 时钟、系统单调计时器、secrets 随机源与无阻塞检查点。仅 replay 空间必须显式传入测试入口创建的 ReplayPorts，其他空间一律拒绝。正式包不导入测试实现。组装直接使用 U02 绑定的空间、主体与配置指纹，核对回放端口的作用域是否与本次运行一致。回放不分配供应商凭据，不允许外发。

## 与写入者、调度器和租约服务交接

- U05 在收据中存 runtime.scope 的 space、subject、config_fingerprint。复用同一配置的执行记录前调用 runtime.require_scope(saved)，不一致就停用并核换版依据。书号、授权、输入摘要、事务唯一键与执行权仍由对应服务核验。
- LogicalKey(domain, origin, parent, operation, branch, item) 依次记录编号域、业务起点、父项逻辑路径、操作、分支和从一开始的项序。根项和无分支也使用登记的固定标识。域要能区分书和局部编号类型。键不含线程序号、物理自增号或正文。
- U05 使用数据库真实分配器。同一事务写逻辑键与原号双向唯一约束，提交成功后才把已生效映射交给 runtime.ids.bind(key, actual)。actual 为无损字符串。resolve(key) 查原号，key_for(domain, actual) 反查。仅相同映射可重复绑定。恢复按已提交记录重建，回滚的分配不进入内存。ids.records() 为排序后的不可变快照。
- U06 和 U07 在工作流边界调用 runtime.hit(Phase, key, attempt)。attempt 从一开始，原样重复投递先查收据。新尝试才递增，不能换执行者就从头编号。领取、发送、收齐分别使用 BEFORE_CLAIM / AFTER_CLAIM、BEFORE_SEND / AFTER_SEND、BEFORE_RECEIVE / AFTER_RECEIVE。U05 写结果后用 AFTER_WRITE，提交前与提交成功但未应答时分别用 BEFORE_COMMIT、AFTER_COMMIT。事务内仅做故障定位，不执行网络操作。
- 租约、恢复期限和退避均读 runtime.clock。utc_now() 返回带时区的 UTC datetime，monotonic_ns() 只供当前进程计时。持久化绝对到期时刻，重启用 wake_at_ns(clock, until) 重建单调唤醒位置。remaining_ns(clock, until) 返回非负整数纳秒，等于截止时刻即为零。写入者在事务中重核 UTC 时间与递增权号，不能凭唤醒计时认定持有执行权。

## 随机决定与恢复

choices.draw(key, purpose, limit) 取零至 limit 之前的整数。choices.order(key, purpose, items) 按 Fisher–Yates 返回匿名次序。items 是输入顺序冻结的唯一逻辑标签元组。按标签映射本次真实编号，禁止把标识发给模型。相同键和用途只生成一次，输入、上下限或决定类型变化均报 RuntimeViolation。每次需要新抖动的退避用途附尝试序号，原样重试沿用展示用途。

choices.records() 按键和用途导出 Choice，含算法、候选原序、抽取值、上界和展示映射。单值抽样的候选和展示为空，排列的 limit 为 0。发送或消费前先将需要的决定与输入、作用域一起持久化。恢复从已核收据按 choices.restore(record) 装回，不接受未核外部记录。正式端核算法、范围和映射，回放端另按种子重算每一抽。运行时不替代存储、预算账或许可服务。

## 回放入口与验收

tests/runtime/controls.py 中 Case 固定用例、UTC 初态、预算分数、32 字节种子、九项输入摘要和 Step 脚本。Controller(config, case, expected_digest, inputs) 比对已登记的规格指纹和实际输入字节。输入包括初始记录、对象、索引、许可、依赖锁、分词器、模型、提示词和协议。大对象传入已核的有序清单。规格指纹由登记者保留，禁止以待验文件自行更新。U11 用自拟数据和本机依赖锁，未启用的环节有明确占位。回放用 HMAC-SHA256 按用例、逻辑键、用途、抽取序号和上界独立派生，拒绝不能整除上界的尾部区间。

工作线程调用控制器的 runtime.hit。测试驱动先 wait_for(event) 核到达，再按冻结次序 release(event)。每一步指明必需前序、推进的微秒数及 pass、disconnect 或 stop。到达顺序可不同，禁止越过前序和提前放行。trace 保留实际轨迹，finish() 拒绝遗漏。条件等待的超时只用于发现卡死。stop 在测试进程抛出 InjectedStop，仅专项子进程试验显式中止。

安全停点由 checkpoint(Progress) 输出规范 JSON 字节。另存可信 SHA-256。所有暂停点均已处理后取样，停止并行写入。Controller.resume(config, case, expected_digest, data, expected_state, inputs) 核作用域、版本、已消费轨迹、时间和决定，恢复绝对时间，重置单调原点。Progress 中的剩余预算、租约截止和尝试数只用于 U11 合成演练。接入实际业务后由 U05 至 U07 按原库收据和未决账恢复，不用测试快照覆盖业务状态。

在仓库根执行 . scripts/env.sh 后运行 .venv/bin/python -m pytest -m offline -q tests/runtime。验收覆盖两项独立操作、一次断流重试、真实 SQLite 换号、反转放行、子进程中止、到期边界和错误输入。实际领取、接管与真实业务回放分别在 U06、U07、Y09 验收。
