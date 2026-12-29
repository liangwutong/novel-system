# E09 定稿时的要求履行与复核线索

仅由 Publisher.submit 在本书锁章写事务内调用 duties.write。入参使用本次 Preflight.fence 的 State、待发布快照和 evidence.write 刚重接到定稿的行。库内写入顺序为事件、实体、要求和复核线索、章锁。章锁外键延迟到同一事务提交时检查。任一步失败均回滚。重投由提交入口按请求号与指纹返回原收据。

## 从要求查定稿

按书号、全书章号、要求号查 chapter_duties。opening 对应全书计划采用的开书记忆修订，与 requirement 一起回到 memory_records。plan_version 指向全书采用案。只记录本章承担的事项。

- fulfilled 表示本章已有落实凭据。action_id 取全书求解输入 placements，result_no 取该要求落实表中的结果项。二者均从 1 计。按二者查 [E08 已证变化](preflight-events.md)，交接只取实际收件末证。承诺、准备、交出均不能替代收件。
- preparation 表示本章承担准备工作，原要求仍待实现。ban_checked 只说明本章已核适用禁令。两者均不消耗未来义务，也不填落实行动和结果号。

E08 给出更正后变化数组的从 1 起序号。先取该变化的批号、项号，再在本章 change 组定位正式事件号。缺支持或找不到同组位置即拒绝提交。通过 chapter_duty_events 按同书同章关联所有支持事件，读取定稿时用 evidence.read 复原原文位置。多个事件可以共同证明一项要求。不可直接用临时序号查全书事件，也不可用待辨或未完记录充抵。

对于已接收的物件，按该末证的事件号查 event_participants，仅取交出方、接收方与对象。按同书同章的提及号及原称连接 chapter_mentions，按实体号连接 chapter_entities。当章新建实体使用获准的拟议键，既有实体使用正式号。三个角色逐一与该次审定的身份核对。收件者重名而无法确定对应原文位置、角色失联或身份不符均整笔退回。无关的同名旁观者可以保留待辨。

## 从复核线索查核验结论

chapter_review_items 按书、章、来源和项号登记已通过核验中仍有下游用途的线索。V02 取逐项裁定的项号，遇阅读疑点或失效前提时登记一次。F04 取可留疑问的从 1 起序号。用 receipt_id 核对同书 chapter_locks 所关联 chapter_preflights 请求里的 review 或 terminal 收据与摘要，再读对应裁定。原句和判断只保留在来源。该登记不改变通过结论。V01 待辨、未完仍分别查 chapter_events 的 doubt、pending 两组。

验收使用 tests/test_publish_duties.py。检查收件证据落在定稿、同号重投无重复、缺少事件时章锁与许可一并回滚，并验证两种复核事项分别回到各自签收结果。
