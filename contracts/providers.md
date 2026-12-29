# T04 · 固定路由请求

> 历史记录。仅供查证原有接口、回放或阅读结论。正式岗位、权限和计量以 [模型接口契约](model-wire.md) 为准。本页不授予真实调用权限。

唯一编译入口为 novel.gateway.providers.compile_request(config.gateway, compiled, stream=布尔值)。本期真实请求只能用 [Flash 接线](flash-wire.md) 的官方地址、岗位参数与流式协议。其他适配器仅用于离线兼容检查。未登记、岗位与接收端不符、缺输出约束时拒绝。Wire 保留不可变路由、卡片回合修订、地址、流式标识、输入估算及已序列化请求体。此步骤不读取凭据、不创建客户端、不发请求、不重试。

请求体按 model、messages、下表参数、stream、流式选项、结构约束顺序编码。两条消息分别为 T02 的服务指令和任务消息。UTF-8 紧凑 JSON，保留字段顺序与原文换行，不注册原生工具，不传未约定的可选参数。T02 已计算消息与格式开销，Wire.input_bound 另计模型及参数的紧凑字节上界，保留输出和余量，不足时交回拆分。

| 路由 | 思考 | 输出限额 | 流式用量 | 结构轮 |
| --- | --- | --- | --- | --- |
| deepseek-flash | off 禁用，纯文字传 temperature 1.0。其余模式开启并传核准强度 | max_tokens | 不传 stream_options，在结束选择块取用量 | json_object |

文字轮不发 response_format。工作与决策轮以 T03 生成的输出定义为准。对象模式的示例由 T02 拼入服务指令。

Wire.freeze(locator, context, marks) 生成 [T09 内部信封](replay.md)。T05 从受信来源构造各字段，绑定真实地址、配置和权限，按实际岗位和材料复核。Wire.verify_body 对照本地新编字节核发件。仅模型请求体可交服务。严禁把回放包、签发依据或内部记录直接发出。接收与计量见 [响应协议](response.md)。三端回放仅证明本地协议行为，实测能力须另验。
