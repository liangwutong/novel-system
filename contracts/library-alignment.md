# C06 · 事件局部对齐与多来源接缝

调用 `novel.library.alignment.align(local, sources, *, encoder, genre, background, wording=(), gaps=())`，返回 `Report`。输入限一个本书分支、一条问题线和本次获准的候选窗口。只做本地取证，无数据库连接、外发和锁章权限。

## 取数和边界

1. 计划采用前从计划选择、前提和预期后果构造本书事件。锁章前用前章实绩、当前候选原句和已核变化，交付前沿跨卷同一过程复用。每个事件须有 U03 Citation，实际行动序号与读者披露序号分别递增，同一种次序不得重号。场序用于判断相邻与缺口，须沿本书目录连续编号，不能用章节内临时号冒充。
2. 调用方逐项查本线阅读收据，另以 C04 的 compare 索引按事件语义、专名或规则、人物组合补查获准库。每一版沿同题、同人物追到起因、过渡与结尾。先经 C01 或 U12 取同用途的当前读件，已有读件先用冻结摘要复核。每个有界窗口构造 `Source(ref, group, steps, readings, joined=())`。ref 为 C04 IndexRef，group 取目录同源组，steps 为已核事件，readings 按原段顺序含过渡与收束，joined 为实际收到该版材料的本书场序。不同来源、不同版、缺段或分散的独立窗口不得拼成一条外书时间线。
3. `event_step(encoder, event, names, evidence, *, action, reveal=None, disclosure=None, **details)` 复用 C04 的 event_text 和同版本本机编码器。event 和 names 为该场已核事件及称呼号到 Name 的映射，使用书内稳定人物号。外书按 C04 事件 Hit.number 取同一 C03 记录，evidence 传该 Hit，本书传已核引句。disclosure 为以书内代称表示的误读或改观，须与 reveal 同给。另段披露时给 reveal_evidence。超长或归属不明的事件退回核实，不截去限制和后果。
4. 已有事件向量可直接构造 `Step(scene, action, evidence, vector, actor, target=None, *, reveal, disclosure, reveal_evidence, rare, beneficiary, liable, common)`。可选的 disclosure 在此处传向量。rare 为查明的条件或例外规范键元组，beneficiary、liable 为受益与担责人物号，common 标记普通情节。不得靠字数推定稀有程度。
5. align 的 encoder 传版本摘要。向量统一用 `Vector(encoder, values)`，1024 维单位向量。传 `Background(genre, pairs)`，每项为同题材无关事件的两个向量。传空集、跨题材、错维或异版均拒绝。wording 接 C05 Hit 元组，须能按版本、许可指纹和范围定位本次 Source。
6. 未获准、未打开、缺失、仍须查证的来源与区间逐一传 `Gap(side, reason, first, last, version)`。side 取 local 或 external，首末场均含，外书区间必带目录版本。整项未知可省略首末场。已知缺口切断对齐，落在其中的输入拒收。缺权时只传缺口，不能凭历史回执使用已撤下的材料。当前实现不推断上游未列出的来源，也不把原段号视为场序。

## 结果交接

行动、披露分开排列，逐窗口计算余弦减背景中位数。每格取零、左上加本对差值、左或上减 0.1 的最大值。局部高点回溯至零，双方区间皆重叠时合并。正增益的斜向配对提议角色对应，跳过的中间事件保留原句。矩阵空间随两段事件数的乘积增长，不直接对整本书两两建矩阵。

- `cases` 给合读项。两次及以上非常见配对、共享稀有条件、非套语字句命中，以及同源连场供例均送审。连续供例即使无相近事件也把该窗口读件连同过渡与结尾送审。其余孤立或普通线索进 `clues`。规则键一致可独立召回，未归一的同义规则仍可能漏掉。
- `Case.kind` 取 action、disclosure、rule、continuity 或 C05 原 kind。按 kind、同源组 group 和有序本书引句 local 合并。各版 Variant 分别保留 ref、外书引句 external、原 readings。双方均沿每条引句的 spans 回到段号及码点半开区间。pairs 是本次行动或披露序号对，roles 是角色方向、本书号、外书号三元组。changes 标注本书一人对应外书多人 split 或本书多人对应外书一人 merge。rare 列共同规则，不据此确认身份。
- `seams` 记录本书相邻两场各自最接近的非常见或稀有匹配换了同源组。left_scene、right_scene 对应 first、second 两个独立 Case，分别查动机、说话和权限变化。相似差相同保留首项，输入按目录顺序固定。来源之间不互相补证。
- `gaps` 保留调用方缺口，并标明无来源、来源缺事件或供例收据缺本书场景。C07 需核实际覆盖与未决疑点。扩读、留存及交 L07 前另核相应用途、接收者和当前许可。报告含受限引句，只在获准范围流转，无自动通过、退稿或文学评分。

项目根加载 `. scripts/env.sh`，运行 `.venv/bin/python -m ops.tasks.offline C06`。用例使用自拟文本、真实本地读件和可控向量几何，覆盖换名、跨章、跳步、角色拆并、反序披露、同源多版、接缝和缺口。结果只说明对齐与交接行为，真实语义召回效果另验。
