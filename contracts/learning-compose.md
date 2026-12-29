# G12 · 将获准的原文单元编入接收岗位消息

## 两侧的受信入口

1. 学习侧根据 [G08](question.md) 核准的匿名请求摘要重新取得 [G10](library-reading.md) 的有效 Outcome 元组。用 novel.learning.compose.receipts(outcomes, compact=短单元表) 生成 Link 元组。每组只带匿名候选 Ref、阅读收据摘要、展示许可摘要、复读坐标、是否完整短场及可选短单元。短单元表由已核实的完整往返构成，以 Ref 取 Window，未核实就省略。局部结果只能取重读范围与实际覆盖的交集，撤例不交付。学习侧不接收书号、人物和原案。
2. 本书侧使用 Composer(authority, resolve=本书绑定, learned=按摘要取有效链接)。authority 是 [T05](dispatch-rights.md) 绑定本书 U12 Reader 和材料核验口的 Authority。learned 仅接收摘要，须重验当前阅读权限并返回上述链接。两个函数都由受信服务组装，不接受模型提交的 Link、坐标、许可或正文。
3. resolve(request, key) 按当前任务、接收端、问题和时点交 Target(job, identity, offers, original=原案记录, prohibited=不可用词句, focus=点读类别)。job 仅带本书获准材料和 W01 审查端，identity 为匿名请求摘要。每个 Offer(ref, grant) 使用本书用途、岗位和接收端现行许可，逐段覆盖读取、展示、外发、W01 合读外发以及适用的留存和缓存。匿名展示许可不能代用。prohibited 由本书侧提供已确认仅属原作的专名和禁入片段，按规范化文本排除明显误带，不能据此判断语义原创性。

## 岗位与模板

`standard_roles` 分别登记 W04.main、W04.continue、P07.merge 的基础与读例模板。未绑定原始任务通过 `Story.bind` 按许可、实际预算和装配结果唯一匹配。已经明确传入的错误配置拒绝使用。由学习工作流接手基础任务时，Composer 在封装前按实际材料重选模板，其他配置不变。网关仍要求对应配置已登记且摘要与实发模板相符。撤掉第二来源或变更读段，即使模板不变，材料和批准也须重核。撤销许可即停止原请求，沿已核本书材料另建无例任务。不得把外书读件写作本书事实。

## 组装和撤例

Composer.prepare(request, key) 依照 [T02](compile.md) 和原岗位输出协议组装。P01、P03 乙案仅保存原案关联，消息不得含甲案。P05、P07 整合的本案区必须与 original 同一记录。规划按批准顺序最多对读两组不同来源，逐组保留原文和跳读标记。W04 仅收一组完整往返，可用停顿、对白、动作、叙述距离之一选择一句开放问题，末尾回到本书原段及接缝。评分、取舍分析、弃案和学习侧自拟问题不进入消息。L08 随实际原文装入，不单独派发。

超窗先去可选问题，再尝试已确认的完整短单元，随后减少来源或撤例。保留跳过完整段落的标记，段内断点无法标记时只取独立完整单元。权限异常中止当前编译，不能把故障当撤例。确认撤例后传 withdraw=True 仅用本书材料重编，删除原文、问题、标题和 L08。必需原文的回合及缺独立获准变化的 P07 整合抛 KeepOriginal，保留本书原案，禁止借旧稿继续。

## 交接和复查

Package 保存实际 job、compiled、启用的 links、原案关联和逐块权限摘要。实际入窗范围以 compiled.reading.selections 为准。recheck(package) 从现行绑定重新组装并比对 package.fingerprint，变动后旧批准失效。以返回的新包校验 package.verify(gateway.prepare(package.job))，逐项核对消息、许可、路由与流式设置。正式配置须通过 T10 对应有例或无例模板校验。组装摘要不授予派发权。实际消息指纹以 T05 冻结件为准，执笔须经 [W01](approval.md) 放行并由 [T12](writing-receive.md) 接收。实际采用及落点另由 G13 关联，不能把组装记成已发送。

加载 . scripts/env.sh 后执行 .venv/bin/python -m ops.tasks.offline G12。用自拟原文、实际许可和本地固定回包核五类清单、跨段跳读、体积裁剪、越界拒绝、撤权和 W01 放行。未验证真实接口或文学效果。
