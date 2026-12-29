# T04 · Flash 请求与回复

> 历史记录。仅供查证原有接口、回放或阅读结论。正式岗位、权限和计量以 [模型接口契约](model-wire.md) 为准。本页不授予真实调用权限。

## 业务调用

T02 按当前回合的 Flash 路由编译，T04 沿用 [compile_request](providers.md) 和 [parse_response](response.md)。只接受官方地址 `https://api.deepseek.com/chat/completions` 与模型名 `deepseek-flash`。每轮只发当次核准的 system、user 两条消息。不得把回放信封、核验者意见以外的历史对话或内部推理发给下一岗。

| 岗位配置 | Chat Completions 实发 |
| --- | --- |
| off | thinking.type 为 disabled，省略 reasoning_effort。纯文字固定 temperature 为 1.0，取服务初始默认值 |
| low、high、max | thinking.type 为 enabled，按对应强度发 reasoning_effort，省略 temperature |
| text | 不发 response_format |
| json_object | T02 在系统指令末尾写明 json 和 T03 示例及字段。只发对象模式，收到后仍核 T03 结构和业务语义 |

按 [模型目录](https://api-docs.deepseek.com/zh-cn/api/list-models/) 与 [请求参数](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/) 核对，max_tokens 须在 1 至 393216，输入估算、留量及输出合计不得超过 1048576 和岗位有效窗口中较小者。初始均不传 top_p、频率或存在惩罚。[思考模式](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/) 会忽略温度与惩罚，Flash 非思考时 top_p 固定为 1。正文采样配置是试写起点。B03 由应用取回获准材料后重新编译，不向服务注册原生工具，不以此声称原生工具已实测。

## 回复与证据

流式省略 stream_options，按单个 choices 项拼接 delta.content。结束选择带本次 usage，随后必须收到 [DONE]。缺尾、长度截断、空白 JSON 和异常调用均不作成功。按 [缓存说明](https://api-docs.deepseek.com/zh-cn/guides/kv_cache/) 区分命中与未命中，计量沿用 T04，推理计数含在输出内。缺缓存分项交账本待核，不猜测折扣。

不保留 reasoning_content。若关闭思考却收到非空推理或正推理计数，返回 unexpected_reasoning，只保留可核用量与标识。Result.model 取实际回复模型名，Result.system_fingerprint 仅在 Flash 回包提供时记录。同次出现的指纹须一致，限 1 至 128 个 ASCII 字母、数字、点、下划线、冒号或连字符。它能辅助判断后端变化，不能证明某一不可变快照。别名与公开版本的对应关系见 [官方更新](https://api-docs.deepseek.com/zh-cn/news/news261214/)。

## Q 专用原生工具探针

`novel.gateway.providers.probe` 只编译固定自拟请求与核验两次回复。调用者先取得对应审批和费用授权，逐次冻结实发字节、登记请求和计量，再交网关发送。普通创作调用保持原有拒绝原生工具的处理。

1. `tool_body()` 生成非流式、非思考、输出上限 256 的首包。只允许查询自拟货架 7 的位置，不读任何书稿、文件或外部服务。
2. 用同路由按非流式解析首包。只有 Q 探针可将 unexpected_tool 状态的首个 Result 交给 `tool_body(first)`。校验单一 lookup_shelf、整数编号、唯一参数及调用标识。拒绝混合正文、旧式 function_call、额外动作和重复键。按原调用编号构造 assistant.tool_calls 与 tool 回复，固定回传“南窗”，并设 tool_choice 为 none。
3. 逐字核对第二包与重新编译结果。第二次物理请求的响应编号应与首个不同。`verify_tool(first, second)` 检查两次结果及用量，末答必须仅有“南窗”。协议不符抛出 ValueError。两次实发记录、审批、精确路由及费用由 Q 核对。
4. [原生思考工具调用](https://api-docs.deepseek.com/zh-cn/guides/tool_calls/) 涉及回传推理，当前不启用。固定向量只验证本地编解码，实际接口、同轮关联和账单仍须另验。
