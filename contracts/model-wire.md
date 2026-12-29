# 现行模型与调用边界

开发配置见 [DeepSeek 示例](../config/deepseek.example.toml)，备用配置见 [Gemini 示例](../config/gemini.example.toml)。两者均在 replay，预算为零。历史 Flash 记录与现行双型号不能互换。正式调用需要单独配置运行空间、有效授权、本地凭据和账本。

## 从任务到报文

1. 入口加载配置，以 cfg.activate() 包住该书的岗位注册、组装、冻结、回放和复开。作用域退出后还原。新建线程须显式进入同书作用域。model_plan 选择路由和指令，不授予传输权限。按书核对配置和冻结的模板，不允许第二本书覆盖第一本的批准、证明或预算。
2. [路由](../src/novel/prompts/routes.py) 按主卡、模式和修订选择模型。[默认提示词](../prompts/cards.v1.json)和[备用提示词](../prompts/cards.gemini.json)各自绑定摘要。运行 `python -m ops.prompts check` 核对提示词和岗位配置。工具调用权限按轮次核定。
3. Pro 承担 P01、P03、P07、P08、W04、V04、V01、L04 等岗位，Flash 承担 I01、L01、W01、V02 常规核验等。其余轮次以岗位路由为准。W04 主文、接写与 P07 整合均按最后装入的原文匹配模板。撤例必须重编。W01 接收待发指令、用户消息和审核依据，程序核批准、地址、模式、许可、配置与最后字节。有例不等于已学会。
4. T02、T04 共用 deepseek_body，调用路径固定为 [官方聊天接口](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/) 对应的 https://api.deepseek.com/chat/completions。请求字段见架构 §4.12。OFF 使用 disabled，LOW 和 HIGH 使用 enabled 与对应小写强度。仅 W04 与 V04 开流，主笔试验 HIGH 只限显式隔离的 W04.trial。正文无工具和对象提示。T03 对象在 system 末附约定、各自的格式示例，字段和业务证据继续本地核验。格式可修才给 B04 一次机会，重审重新计量。空白、拒绝和截断不能猜成合法决定。
5. 窗口取岗位、有效、服务上限的最小值。预留岗位输出上限和向上取整的 5% 余量，W04 余量至少 3,000。核对请求 ID、型号、终态、可见内容、计量与流末。思考只计量。型号回显无法证明实际后端版本。

## V4 长文容量与费用预占

- 从仓库根目录加载 `. scripts/env.sh`。将官方 V4 分词包原件放在 `.local/tokenizers/deepseek_v4_tokenizer.zip`，用 `wc -c < .local/tokenizers/deepseek_v4_tokenizer.zip` 和 `openssl dgst -sha256 .local/tokenizers/deepseek_v4_tokenizer.zip` 核对整包 1,911,504 字节、SHA-256 `e7310d1dafe0a86d8a5629fe78a7c763760f651db9b8682718a1781dcd6fe495`。[本机计数器](../ops/context_counter.py)只读包内 `deepseek_v4_tokenizer/tokenizer.json`，运行时核对 6,367,096 字节及 SHA-256 `89085f12ef79460ac5f66d1119325ddfc694b4ab209d80bbd81d35f081dc9614`。复用 `.local/c04/venv/bin/python` 和 `tokenizers==0.22.1`，禁网子进程不执行包内代码，不截断、不填充、不加特殊词元。本机自检用 `.venv/bin/python -B -c "from ops.context_counter import counts; print(counts(['渡口起雾了。']))"`，只应得到一个正整数的列表。
- [双型号会话](../ops/deepseek.py)用 `capacity()` 在本次编译和发送期间启用复计。现行 DeepSeek 默认先按完整紧凑 JSON 的 UTF-8 字节试装。仅在未另配计数函数且加上输出、余量超窗时，[编译器](../src/novel/prompts/compile/render.py)再分词，输入取整件计数加 128 与指令、格式及各段计数之和的较大者，工具段只计一次。复计仍超窗则按既有顺序撤可选材料，必需件放不下返回 `split_required`。未启用复计沿用保守估算，启用后资源错误或超时返回 `v4_counter_unavailable`。
- [传输适配](../src/novel/gateway/providers/__init__.py)用最终原生报文重算。费用输入上限 `Wire.input_bound` 始终取实际报文字节数与编译输入估值的较大者，另预占最大输出。上限超过可用输入空间时，最终报文必须复计且不超过编译输入估值，后者也必须能装入。此检查只影响能否保留长文，不能压低预占、继承旧批准或代替官方 usage。
- 在已部署并持有本地账本的环境下执行 `NOVEL_EXECUTION=live .venv/bin/python -B -m ops.context_usage`。[只读报告](../ops/context_usage.py)不发请求，按方案、型号、卡号、用途、思考强度及岗位限额分组核对已结算费用和未核销占用。仅在已结算且输出限额可唯一还原时，以预占词元减输出限额推得输入上限。检查 `bounds` 与 `underestimates`，岗位不明的字段保留空值。不能据此反推原文长度或判断某段是否被删。回归见[长文复计](../tests/test_context_recount.py)和[只读核账](../tests/test_context_usage.py)。

## 本机检索与生成接口的边界

- [本地语义模型](../ops/encoder/README.md)由组装层显式加载。BGE-M3 生成原文、事件、查询及比对向量，BGE-Reranker-v2-m3 给 G06 的候选引文排序。它们使用本机 CPU、固定权重和独立分词器，不占用生成岗位、远端模型额度或 DeepSeek 上下文。资源缺失时停止依赖该能力的步骤，不能静默改用其他算法或外部接口。
- C04 的词元数及 G06 的成对窗口计数只用于本机切分和核验。通过 G07 实际回读、L05 选取并交给模型的原段，仍按各自接收方和用途核权，随真实请求重新编译、计量及预占。复排器的得分、向量、内部定位信息不能直接进入创作请求。
- 本机检索换版按 [C04](library-index.md) 和 [G06](library-rank.md) 重新核对索引及选读记录。本机资源就绪仅说明向量计算或复排可用，传输权限与模型是否实读原文需分别验证。

## 按叙事风险分工

下表是现行 DeepSeek 路由的合并窗口与总输出上限，含思考消耗。由岗位、服务和实测有效范围共同限幅。不得仅按价格改变它们。调整后重新核实物理模式、模板和实发材料。旧书已冻结的请求不得换模板继续发送。

| 任务 | 型号与思考 | 窗口 / 输出 | 实际交接 |
|---|---|---|---|
| I01、L01 | Flash LOW | 32768 / 8192 | 保留局部引句、条件和未完动作。跨段解释交 I02 与 I03、L02 与 L03。耗尽输出或漏引时缩小责任段重读，不减少证据。 |
| L04 | Pro HIGH | 65536 / 12288 | 先判断缺本书事实还是有写法难处。只在需要范例时提出匿名四项，W01 未批准不得过界。 |
| P08 主写及试写 | Pro HIGH | 65536 / 12288 | 把位置、旧事、知情范围和必要结果交代清楚。保留可变处，内部推敲不加进写作指令。 |
| V01 整章、分场、合并 | Pro HIGH | 98304 / 24576 | 同样核实说法与事件、感知与误信、承诺与兑现。合并需回到原句，不按多数推断。V02 常规由 Flash HIGH 独立复核，争议另开 Pro 核查。 |
| W04、V04 正式正文 | Pro OFF | 65536 / 16384 | 保留叙述声音与场景接缝。OFF 是待实读的工作配置。只在另立的 W04.trial 中验证 HIGH，不改在写书稿的配置。 |

## 配置与发送复核

- P07.main 只取初拟段，system 用换行连接 B01、P07、对象约定及格式示例，user 按实际区名排列。请求取 deepseek-v4-pro、thinking.type=enabled、reasoning_effort=high、max_tokens=24576、stream=false 和 response_format.type=json_object。程序核对原生请求体、定位及上下文的冻结指纹，凡需审批的件发生变化均重新审批。
- W04.trial 默认 OFF。只有独立试写的明确选档可用 HIGH。观测记录包含该回合的 reasoning。恢复时从登记路由重建，只允许白名单内的选择并复核完整模板摘要、版本依据、流式标记及报文证据。旧记录缺选档时只按默认模板核对。两种试写不互认批准、能力和计量，主写、接写及返修不随试写切换。
- DeepSeek 实发前按[平台协议](https://cdn.deepseek.com/policies/zh-CN/deepseek-open-platform-terms-of-service.html)和账号实际约定核对接收方。自拟探测及回放中的无缓存或零留存值只描述测试条件，Grant.verify 拒绝这两类实发声明。未约定期限不可虚报上限。禁止缓存、期限不明且材料限期、或日志条件不符时不得发出。不能依靠请求参数推定关闭缓存。服务日志、其他留存和本地结果分开核对。
- 委托按用途、书稿按本书及引文约定、外部原段按实际范围逐项验权。获准标注不能推导出交给主笔或 W01 合读的许可。可选原文被撤销时重编无例件并重审。必读任务缺原段则停。

## 费率、身份与迁移

- 以 [官方价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 核费率。DeepSeekPolicy 分型号计算共账预占和结算。按物理尝试分别预占，入账单位为纳元。缓存命中和未中分列，completion_tokens 已含思考。时间不明、跨段或回包计量不全保留占用。历史 Flash 预算策略不得授权本组合。专业版和快速版没有分别独立的项目额度。
- 现有账号与服务通道串行放行。官方并发上限不构成本书的排程目标。优先排定下一章必需任务，非紧急批读可移至谷段。[硬盘缓存](https://api-docs.deepseek.com/zh-cn/guides/kv_cache/)默认开启。只有完整匹配已落盘前缀单元才可能命中，首次未命中仍可落盘。仅按 usage 回执核对实际命中。读例取完整过程，不能因成本压力裁掉决定性的回应。
- 复用快照、工作流、证据和保护机制，独立更换模板、材料布局、生成配置、端点适配和计价。接收方变化须复核缓存、留存和用途。核验实际模型、故障恢复、计量、连续写作和原文迁移之后才可在锁章处生效。没有自动转接服务或任意混合两套配置的入口。
- 备用 [Gemini 协议](gemini-wire.md) 仅在其独立配置下有效。恢复它需更新执行计划、任务资源与实发适配。转发服务另需确认实际执行端、地区、固定路由、计费和数据处理。没有对应实测时不签收。
