# 备用配置 · Gemini 原生请求、回放与复验

以下要求只适用于独立 Gemini 回放与未来另行核准的接入。当前正式岗位见[模型契约](model-wire.md)。

## 运行边界

本版本可在 `replay` 完成岗位路由、权限与模板检查、请求编译、冻结、固定响应解析、临时账本计量和书内能力登记。入口配置见 [离线示例](../config/gemini.example.toml)。`novel-replay` 是虚拟项目，示例预算为零。测试中的汇率、余额、服务回执均为自拟数据。尚未接通 OAuth 传输、真实计费、真实渠道验真及真实材料外发。回放证据只能在其运行空间生效。

只接受 Google Cloud 的 `https://aiplatform.googleapis.com/v1/projects/{project-id}/locations/global/publishers/google/models`。区域写 `global`。路径后接 `/{model}:generateContent` 或 `/{model}:streamGenerateContent?alt=sse`。项目、账号指纹、空间、书号、接收条件、岗位、模板、模型、接口、输出合同、推理档、工具、流式开关共同绑定。运行中不得静默切换项目、地域、版本或模型。

[4A](https://docs.cloud.google.com/gemini/platform/models/gemini/4-argon) 使用 `gemini-4-argon`。[4C](https://docs.cloud.google.com/gemini/platform/models/gemini/4-carbon) 使用 `gemini-4-carbon`，需核实企业资质及地域可用性。[生命周期表](https://docs.cloud.google.com/gemini/platform/models/model-versions) 只能证明公开列名。两者均未按不可变快照登记。实际接入须核实项目对这两个原生模型的访问权、Cloud 账单主体和可区分的服务记录，排除别名替换。仅看到请求参数、代理回显、模型自述或相同单价，都不足以确认 4A。

## 从岗位到报文

1. `novel.prompts.routes.primary` 选定岗位、模式和修订对应的物理配置。岗位及档位以 [路由表](../src/novel/prompts/routes.py) 为唯一执行来源。合并用户材料前先核定接收者、用途、可见时点及缓存留存条件。原文只进获准的选读范围。W01、审校和主笔分别组装和留证。
2. T03 从业务模型投影 Cloud 的 [responseSchema](https://docs.cloud.google.com/gemini/platform/models/capabilities/control-generated-output)。保留字段顺序、必填、分支、可空、枚举及可表达的边界。无法交给接口强制的规定仍由本地严格类型、额外字段拒绝、引证和业务核验执行。模型输出结构缺陷走原有有限 B04 流程。权限、错模型、缺证据和内容拒绝均不得交给 B04 修补。
3. T04 的 `compile_request` 用原生 [generateContent](https://docs.cloud.google.com/gemini/platform/reference/models/inference) 格式，把编译结果逐字放进 `systemInstruction.parts[0].text` 和单条 `contents[0].parts[0].text`。后者角色为 `user`。正文用 `text/plain`，结构结果用 `application/json` 加 `responseSchema`。B03 工具由应用核验、执行、回填并重新编译，下轮只读允许的结果。没有服务端工具、后台自动续写或自动重试。
4. `generationConfig.thinkingConfig.thinkingLevel` 只传 LOW、MEDIUM 或 HIGH。省略采样参数和思考预算。[输出预留](https://docs.cloud.google.com/gemini/platform/models/capabilities/thinking) 含思考与可见文本。接口单次非流最多 32,768，流式最多 65,536，上下文总上限 1,048,576。岗位窗口和输出上限可以更低。T02 裁剪与 T04 编译共用 `cloud_body`。详见[材料预算](compile.md)。固定用 W04 各模式与 V04 流式，其他正式岗位非流式。角色建立和目标编译均以 `novel.prompts.routes.streaming` 为准，错配在传输前拒绝。独立试写可以变更经核定的思考档。不同模式的专项能力需独立探测，不能借用正式资格。
5. 由实际入窗的模板选择已注册配置。W04 执笔、接写与 P07 整合区分有例和无例。送审前冻结 URL、逐字请求体、模板、材料和权限。W01 按接收方、用途、时点、工具和累计披露审阅逐字系统指令与用户消息。程序将决定逐件绑定目标、配置、快照及权限修订，不把密钥或传输包装交给模型。撤换原段、改变指令、改动配置或需送审的格式修复均重编重审。G11 用 `matches_messages` 比较独立重编译结果，连同生成参数一起核对。发起回放前再次核对冻结指纹、配置、权限和租约。固定响应缺失或不匹配即失败。

## 收件和计量

非流收一个 JSON 文档。流式传输层按 SSE 边界交出独立的 `data:` 行，网关忽略空行和注释。当前离线协议要求每帧同一非空 `responseId`、精确匹配 `modelVersion`，只允许一个候选。版本缺失、4A 返回 4C、跨响应拼接、非预期工具等均不可投递。版本漂移使相关探测失效。真实服务若只在特定帧发送身份字段或返回带修订号的标识，先核实原始字段语义及绑定规则，再变更合同，禁止模糊前缀认领。

只合并模型可见文本。思考片段与签名不进入业务正文或留存。只有 STOP、非空可见文本、有效用量及业务检查均通过才可提交。拒答与安全限制停止本次请求。MAX_TOKENS 或流中断只能把合规的可见正文暂存为未完成片段，结构残片不得作为结果。接续前核对前缀、接缝和剩余任务，重走 W04 续写与审批。纯思考耗尽、无可用前缀或不支持的结束原因需要重新安排任务。v1 不用仅限 v1beta1 的 continuationToken。

按 [UsageMetadata](https://docs.cloud.google.com/gemini-enterprise-agent-platform/reference/rest/v1/GenerateContentResponse) 取最终计量，中间累计帧不相加。缓存命中是输入子集，思考单列且计入输出一次。无服务端工具，工具提示词计量必须为零。总数须等于输入、候选、思考三者之和。缺计量、矛盾计量、身份不明或未确认失败保留预占。重试作为独立物理尝试重新预占并留证。已经明确消耗的拒答也要结算。

[标准全球价格](https://cloud.google.com/model-garden/pricing) 按 2026 年 12 月 1 日起的美元标价估算。每百万词元的普通输入、缓存输入、输出含思考分别为 4、0.20、20 美元。模拟用 `novel.gateway.budget.gemini.global_price` 显式传入正十进制汇率，每词元费用向上取整至十亿分之一元。预占按全价输入加输出上限，结算以真实计量拆分。两模型仅用隐式缓存，最低 4096 词元，默认持久缓存。不得预设命中，不得把不传显式缓存字段理解为零留存。

## 接入前复验

- 本地重点用例见 [原生报文测试](../tests/test_gemini_wire.py)。T04 检查内容、结构、参数、SSE、中断、拒答、计量和错模型。T07 检查计价，T08 检查禁止替代，T10 使用临时书库、租约和费用库完整回放 W01、P07、W04，并核对补充岗位固定探针。
- 具备外部条件后，先核对服务项目、模型可用地域、OAuth 最小权限、配额、价格、数据处理和材料许可。凭据保留在独立安全存储，由正式网关取用。单独取得 Google 渠道、期间、人民币上限和材料授权，确认预算账本后才可实发。未满足条件时保留待接入状态。
- 首次采用自拟材料，按两个模型分别比对请求、返回模型与响应号、项目侧可辨识服务记录和账单。核对实际 SSE 边界、思考计量、缓存计量、限长、失败占用和结构输出。再按物理模式逐一取得书内探测证据。禁止把同提供商下另一模型的证据或其他书的能力登记当作本书已核验。

W04.trial 的 4A MEDIUM 仅作独立档位校准，使用 [完整回放](../tests/test_gemini_flow.py) 核两份报文只差思考档。正式 main 和 continue 固定 LOW。Q02 原生函数工具、小样实发、连续正文和真实工作书仍须接入后另验。
