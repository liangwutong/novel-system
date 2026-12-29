# T07　学习小样费用估算

## DeepSeek 双型号小样对账与外推

1. 在原运行空间使用同一项目双型号 meter。每个独立标注工作库构造一份 [ops.study_cost.Sample](../ops/study_cost.py)，传打开的 db 和从 1 开始连续、位置有序且不重叠的责任 batches。净字数只累加各 slice 的 end 减 start，邻文和扩读不重复计字。卷汇总 volumes、全书汇总 work、额外跨卷过程 crossings 按实际任务编号分组，同一任务只能归属一组。核准样本处理完成后才设置 complete，默认是假。
2. 调用 `ops.study_cost.measure_deepseek(meter, samples, writing_fen=创作预留分)` 只读核账。工作库必须同主体、独立且绑定现行 deepseek 方案。实发须有原双型号时间窗及两项已结算首测。回放无时间窗时 remaining、available 均未知。按物理请求及尝试号核工作库、回执与共账，核型号、费段、缓存拆分和用量重算金额。缺记录或对不上即停。T10 探测在 probes 单列，B03 归宿主，重读、重试和已付费但未采用的结果均保留。
3. total 为样本合计，roles、models、parts 是同一批费用的不同分组，不得相加。pending 非零时相应组的词元合计为空，held 仍占预算。balance 含项目其他书及未核销占用。writing_fen 传正整数分，reserved 按它与 meter.protected_fen 的较大值转为纳元。available 取项目剩余减此预留，最低零。金额均为纳元，十亿纳元合一元。
4. 只有样本范围已核完整、具有 scene_cover、L01 批次与任务吻合、三个岗位均有采用结果、所有业务任务完成、卷书汇总归组可核且无未决尝试时，报告才可能为 `complete=True`。暂停、缺批、只有 L01 或 L03、欠核销均不能外推。先看 [中断对账用例](../tests/test_active_study_cost.py)。回放和自拟样书只能核流程，不能据此声称商业原作成本。
5. 完整实测后另将已核的每次业务计费尝试整理成`DeepSeekAttempt(call_id, model, role, group, usage, retry)`。物理请求号唯一，按[宿主岗位](model-wire.md)和增量组归属，L01 只归 characters。重试单列，T04 用量中的输入已含缓存命中，输出已含思考。统一传入 `estimate_deepseek(attempts, sampled=样本量, target=目标量)`，不能直接传对账报告。characters、volumes、books、crossings 按各自目标量与样本量的比值放大，目标有量而样本缺该组则补测。T10 不随字数放大。比较 projected 的 off_peak、peak 和对应 no_cache，另列未来确需的固定探测开销。估算函数只算数，调用方须先核实完整性和代表性。结果不改变账本、授权或签收。

## 备用 Gemini 全球标准文本计价

先在代表性小样上分别统计 L01 切场、L03 核验、L02 情节过程与卷书汇总。自拟回放只能核对算法。正式预算须等到真实接入并取得对应项目的账单、调用明细和完整样本后重新估算。

`ops.study_cost.estimate_gemini` 是独立纯函数。传入以下数据。

- `attempts` 每个已核实的计费尝试一条 `GeminiAttempt`。用唯一的物理请求指纹 `call_id` 去重，重复即拒绝。按实际返回的模型名 `model`、宿主岗位 `role`、增量组 `group` 归属。L01 用 4A，L02、L03 用 4C。扩读、格式修复归宿主。重试单列 `retry=True`，已计费但未采用的回复也须计入。
- `usage` 采用 T04 标准化用量。缓存命中包含在输入内，思考包含在输出内。计量缺失、尚待核销、字段冲突或模型不符时停止外推。不得删掉未核销尝试以凑足样本。
- `sampled` 和 `target` 分别给样本及待处理量。正文净码点 `characters`、增量卷汇总 `volumes`、全书汇总 `books`、额外跨卷过程 `crossings` 不能重复计算。比如样本 500 码点、2 卷，目标 1000 码点、1 卷，正文组乘 2，卷组乘 1/2。目标中非零项须有实测数据。
- `cny_per_usd` 显式传正十进制汇率，按[同一费率与计量口径](gemini-wire.md)计算。`models` 和 `parts` 分列样本两种归属，不能相加。每个增量组按目标量与样本量的比值放大后求和，`projected` 各项向上取整。`cost` 按样本命中率，`no_cache` 按全价输入，金额均为十亿分之一元。

输出固定 `estimate_only=True`。函数不读写账本、不判断可用余额、不批准扩库或签收。正式派发另走预算预占、权限与独立验收。测试见 [Gemini 小样计量](../tests/test_gemini_cost.py)。

## 历史报告只读核账

`measure` 只核对已存档的旧服务工作库、尝试、选中结果和原账本。返回 `archive_only=True`。对应的 `estimate` 仅复现存档口径，历史峰谷、余额及 `fits` 均不可用于新模型的验收或调用。不得把旧用量改名后转成双模型记录，不转移旧预算，不重置原账本。
