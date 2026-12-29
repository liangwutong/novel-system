# T02 · 消息编译 v1

`novel.prompts.compile.compile_prompt(request, key, blocks, *, receiver, purpose, cutoff, moment, external=None, addons=(), focus=None, tools=(), budget=None, approved=None, output_format="")` 返回只读 `Compiled`。一个调用只生成一条服务指令 `system` 和一条本次任务 `user`。编译允许预览已登记的工作回合，不调用模型，不改变 T01 的派发状态。

## 从冻结任务组装

1. 传 U03 的 Request、T01 的 RoundKey 和 U12 的 Receiver。receiver.role 为本卡号，provider 取路由登记名。purpose 为本次用途。cutoff 是叙述截止，moment 是故事时点，均取本次任务使用的非负顺序号。角色、端点、可见范围、问题、开关、动作和材料归属由可信组装层提供，禁止从模型回复或用户负载直接解包。
2. `blocks` 是有序的 Block 元组。每项用 `Block(slot, text, source)`。slot 按 T01 的 required 或 optional 命名。业务说明引用本书 RecordRef，原句使用按 U03 已核回、仅涵盖获批区间的 Citation，text 为连续原字。不同说话人分项，条件语随原句保留。调用方先处理证据冲突、确定修订和视角。本层核同书、委托版、分支、引句、可见时点及槽位，不猜测剧情。
3. 区块可指定 cutoff、moment 作为首次可见的两项下界，默认 0 仅用于起始即有效的材料。audience 为准读岗位元组，purpose 限定用途，未填时沿用本次任务授权。subjects 存对象或在场者，reason 补记选择依据，未填时采槽位职责。受限旁证不可改标为普通可见材料。先过滤再按岗位排序，必需槽一旦缺失即拒绝。在同一槽内沿用输入顺序。
4. addons 仅给 P05 选一张 S 卡，同时提供该卡全部必需槽。focus 由 T01 解析，L06 停读、对照的问题自动带入。tools 只传决策轮本次获准且有余额的动作名元组，不能重复。B03 的“操作”由编译器按清单生成，读权继承发起岗。其余轮不开放操作。
5. T03 将当前回合的输出格式交给 T02 计量。DeepSeek 用 JSON Object 和字段示例，Gemini 由 T04 写入原生响应约束。文字轮为空。未经完整约束重新计量及审批的结构轮仅可预览。

| scope | 来源和隔离 |
| --- | --- |
| visible | 已筛选的本书任务和原句。公开任务、主笔与题名不得收到私有解释 |
| private、proposal | 分别为私有依据和拟议走法。只发给有相应读权的规划、核验等岗位。独立乙案排除本轮拟案 |
| draft | 只接受当前分支候选引证。主笔只在 W04.continue 的接缝可读本支未完稿 |
| anonymous | L01、L02、L03、L05、L06 的非原文材料必须是脱敏后登记的 RecordRef，禁止附本书引句、计划或历史对话 |

## 外部阅读

使用 `External(reader, use, selections, question=None)`。Reader 为本书配置的 U12 服务，Use.project 绑定书号，接收端及用途与编译目标一致。按有序 Selection 元组重新核权、取原段。禁止以业务说明夹带原作。仅 EXAMPLE 可以附一个开放问题和 L08，必须同时具备 W01 的合读许可。主笔取一个完整区间，规划最多两组来源。选段完整性由选例岗确认。

L01 至 L03 的标注、L05 至 L06 的展示和 L07 的比对各走 U12 对应用途，均不附 L08。L01 的责任原文、L03 与 L06 的原文由读件直接注入。L05 可先按匿名目录搜索。L07 的本书侧材料与外书读件分列。拟发件送 W01 时，T11 必须使用接收端已冻结的整份消息，T05 核其 reading 与实际 reviewer 一致。不得以新 RecordRef 代替原读件绕过合读授权。

已撤权的 External 会被 U12 拒绝。允许无例的回合应去掉 external 后重新编译和复核。外书、问题、区名与 L08 同时撤下。P01 或 P03 独立乙案、P05 读例整合缺例即停。P07 整合至少保留本书原案和获准变化或阅读材料。不得将服务故障当作重新授权。

## 预算与交付

- `Budget(service_limit, effective_limit, counter)` 各项可省。窗口取岗位登记值与已知服务、实测上限中最小者。counter 接受目标 Route 和待计数字符串，返回本端正整数词元数。DeepSeek 由 deepseek_body 生成完整 messages 和参数。备用 Gemini 由 `novel.prompts.compile.render.cloud_body` 同时服务裁剪和出站。按原生紧凑 JSON 序列化 systemInstruction、contents、generationConfig。转义、动作说明和工具回执随实际位置计入，responseSchema 只入生成配置。离线以完整请求体 UTF-8 字节数为保守下限，传入更小的计数器值不能解除该约束。计入结构、操作与消息包装，预留思考及回答总额度和至少 5% 余量，W04 余量至少 3,000。
- trim 默认 keep。只有可选的本书原段、示例、语气依据和可比经历可明确标为 summary 或 old。先减重复摘要。W04 先省可选阅读问题，保留整段原文和 L08。G12 比较实装范围，整段放不下时再试获准的完整短单元。没有适用单元才减少次选来源、撤下可选整例，最后减非必要旧场。调用方从 compiled.selected_external 取实装范围和问题，撤例时清除相关使用声明。外部范围或问题变更后从最初已核可见的本书材料重新试装，每步重算。必需前提、对白及接缝保持 keep。仍超限抛 `CompileError("split_required")` 并附 usage，退上游按完整责任段、配对证据或自然换场拆分，禁止截半句话。
- manifest 为实发顺序的区块元组。自动问题和操作来源标记为 RoundKey，外书带真实 Citation。含同名标题的材料按 UTF-8 长度标界。usage.blocks 与清单逐项对应，tools 是其中的操作小计。input_tokens 等于 instructions、wrapper、format 和各块之和。这是输入上界。安全余量按最小窗口的 5% 向上取整，W04 再与 3,000 取大。以 65,536 窗口、16,384 输出为例，余量 3,277，输入最多 45,875。临界点再加一个 ASCII 字节，必须重新裁剪或报超限。出站另核冻结字节数。以此预占，结算只看实收用量。
- fingerprint 绑定请求快照、模板及路由、用途、双时点、接收端、工具、格式、实文与有序来源、读件许可。approved 只能传来自可信审批记录的同一摘要作比对。T05 仍须核 T01 派发资格、实际适配器参数、执行权、审批主体和用途，并在出站前、回写前调用 U12 的 recheck。编译与审批任一失败均不外发，日志只记错误码和关联号，不落材料清单或原文。

隔离验收运行 `.venv/bin/python -m ops.tasks.offline T02`。
