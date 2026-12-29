# T04 请求响应与用量

> 历史记录。仅供查证原有接口、回放或阅读结论。正式岗位、权限和计量以 [模型接口契约](model-wire.md) 为准。本页不授予真实调用权限。

`novel.gateway.providers.response.parse_response(route, frames, *, stream, elapsed_ns)` 逐次接收一次物理尝试。传输层交付单个 UTF-8 JSON 字节对象或逐项完整 SSE 字节事件，负责测量耗时（单调时钟，纳秒）。路由取自该次请求冻结的配置。解析器不选客户端、不重试、不写账。

## 事件与交接

非流式读取唯一候选的 `message.content`。流式跳过注释心跳，逐事件核对同一响应 `id` 和目标 `model`，按序拼接单候选 `delta.content`，保留原空白。本期 Flash 在结束选择所在块取用量。仅离线兼容回放的 Kimi、千问接收结束选择后的独立空选择用量块。流须以 `[DONE]` 结束。思考通道不并入正文，也不保存。原始帧、回复及异常载荷禁止写日志。

返回 `Result(status, reply, request_id, model, usage, elapsed_ns)`。`request_id` 取响应体的 `id`，和本地尝试编号分开。仅 `ok` 把 `reply` 交给 [T03](schema.md) 检验。其余结果均不得执行工具、提交正文或凭失败推定请求未扣费。

| 状态 | 处理 |
| --- | --- |
| `missing_usage`、`invalid_usage` | 已结束但缺计量，或计数冲突、越界。用量未知，保留待核。 |
| `truncated`、`interrupted` | 长度截断，或迭代中断、缺流尾。若已核对身份，保留可见部分供受控恢复。 |
| `empty`、`missing_finish`、`unfinished`、`refusal` | 分别为空白结束、缺结束原因、其他未完成及拒绝。 |
| `mixed`、`unexpected_tool` | 正文夹带原生调用或仅有原生调用。 |
| `wrong_model`、`wrong_request`、`invalid_response`、`provider_error` | 模型错配、响应串流、帧协议错误、服务端错误。拒交回复。 |

## 计量

`Usage` 以非负整数记录 `prompt_tokens`、`completion_tokens`，两者之和须与服务端提供的 `total_tokens` 一致。`completion_tokens_details.reasoning_tokens` 已在输出中，只作分项。缺失或为空的可选计数记为 `None`。重叠字段须一致，只算一次。

- [Kimi](https://platform.kimi.com/docs/api/chat) 读取 `prompt_tokens_details.cached_tokens` 与 `cache_write_tokens`，命中兼容用量顶层 `cached_tokens`。
- [千问](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions/) 同取输入分项，写入兼容 [显式缓存](https://help.aliyun.com/zh/model-studio/explicit-cache-qwen4) 的 `cache_creation_input_tokens`。两端都在命中和写入均已知时，才从输入扣除两项得到 `uncached_tokens`。
- [DeepSeek](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/) 读取用量顶层 `prompt_cache_hit_tokens`、`prompt_cache_miss_tokens`，前者与输入分项命中并核，后者直接作未命中量。两项齐备时相加须等于输入。

离线回放验证格式与拒绝路径。真实端点的返回形态和账单另由对应实测任务核对。
