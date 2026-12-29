# U02 · 启动配置 v1

组装层调用 `novel.bootstrap.config.load_config(path=None, *, base=None, environ=None, run_dir=None, budget_fen=None, target_chars=None, book_id=None)`。文件及目录参数用 Path。返回冻结的 RuntimeConfig，启动时不建目录、不开库、不取密钥、不发请求。业务模块从各自端口接收所需字段，不导入组装层。

`load_config` 是公开构造入口。它核对来源、空间与账户，解析用途和端点。RuntimeConfig 依此一次性绑定空间、主体、工作区、网关与资料库，这些字段不能通过 `dataclasses.replace` 单独替换。变更部署身份须重新加载配置。下游直接使用绑定结果，访问文件、取得许可和复用收据时再核对现场条件。

## 覆盖次序

1. 可选基础 TOML（base，命令行 --base-config）独占 root、accounts、qwen_host。root 只接受相对字面值 workspace，省略时同值。按解释器 sys.prefix 定位项目 .venv，检查 pyvenv.cfg、pyproject.toml、uv.lock，以 .venv 的父目录为项目根。配置文件位置和启动时的工作目录不改变资源根。
2. 环境 TOML（path，命令行 --config）必须写 space。省略整个文件默认 development。两文件共享 model_plan、run_dir、catalog_db、target_chars、budget_fen、purposes、endpoints，环境文件按顶层键替换，数组和端点表整体替换。未知字段拒收。只读来源可在项目外。文件须为本机有效 UID 所有的单链接普通文件，组员和其他人不可写。通过目录描述符逐级拒绝软链接，macOS 标准 /tmp、/var 前缀映射到 /private 下的对应目录。打开前后及读取后核设备、文件号、大小和时间戳，变化即拒收。
3. 只读 NOVEL_RUN_DIR、NOVEL_TARGET_CHARS、NOVEL_BUDGET_FEN，后两项仅接受十进制数字。显式传 environ 映射时完全替代进程环境。环境不能切换空间、凭据或服务。
4. 在子命令前用 --run-dir、--budget-fen 覆盖运行目录和本次预算，预算只可下调或保持。submit 的 --target-chars 覆盖篇幅。篇幅按字计，取正整数。预算按分计，取非负整数。两项均小于 2 的 63 次方，缺省分别为未指定和零。委托路径另交受理层。book_id 仅校验，不参与启动指纹。

## 双型号部署

[离线示例](../config/deepseek.example.toml) 只用于回放。现行部署使用本机的 `config/deepseek.live.toml` 和 `.local/flash/deployment.toml`，按上述顺序分别传给 path 与 base，传入空 environ，避免继承命令行外的运行参数。部署表仍须把 live 映射到当前有效 UID。两份文件均不保存密钥。

环境文件显式指定 `space = "live"`、`model_plan = "deepseek"`，在 endpoints 表中只登记 `deepseek = "https://api.deepseek.com"`。purposes 仅列出已获准用途。budget_fen 以本机累计授权额为限，环境或命令行只能下调，零额度或无网关用途不会打开出站开关。该部署固定使用 workspace/live/db/catalog.sqlite3，不能按型号、书号或日期另建总账。

加载上述配置只声明运行意图。实发进程另须设置 `NOVEL_EXECUTION=live`，由正式网关核对当前配置、运行身份、有效授权及资料范围。每个岗位按实际模型选择唯一匹配的计价策略，Flash 和 Pro 共用同一账本和授权时间窗，保留既有费用及未核销占用。未能核对的请求停止派发。旧回放和备用方案不能转入实发。

## 身份和路径

space 取 development、replay、live、production。主体为「空间:uid:有效 UID」。部署的 [accounts] 表须列出四个空间。启用的空间各绑定不同的整数 UID，当前空间须与进程匹配。未部署的空间显式填 false，该配置不得用于启动这些空间。单独部署 live 时其他三项均禁用。只有开发及回放的纯离线自检允许省略整表。只有 replay 的 gateway.replay 为真。配置不授予真实调用权。

RuntimeConfig.workspace 为项目 workspace 下以空间命名的目录，例如 workspace/replay。catalog_db 默认为 db/catalog.sqlite3，仅接受本空间 db 直属的 .sqlite3 文件。run_dir 限本空间 runs 及其子目录。两者相对 workspace 解析。book_dir(book_id) 返回 books 下由原书号 UTF-8 的 SHA-256 命名的目录，书号限 1 至 96 个汉字（U+4E00 至 U+9FFF）、ASCII 字母数字、下划线或连字符，须以汉字或字母数字起始。

检查目录所有者、组和其他人的写权限、路径越界、软链接、目录库硬链接。启动检查只覆盖当前路径状态。存储层创建节点、打开文件时仍须从可信父目录逐级拒绝链接，重新核验目录与主体，按受理收据核书号归属。

## 下游边界

- 仅向资料服务传 library，含独立主体、作品库名、对象前缀及 local_read、annotate、compare 中已声明的用途。仅向网关传 gateway，含独立主体、回放标志、端点、外发开关及 probe、writer、review、planning、summary 中已声明的用途。purposes 默认空，不得重复。U12 仍须逐件取许可交集。
- [endpoints] 由 model_plan 选定。[默认示例](../config/deepseek.example.toml) 使用 deepseek 和官方地址。[备用示例](../config/gemini.example.toml) 使用 google 和示例项目资源根。装配时在 cfg.activate() 内使用对应方案。两者均无实发权限。
- 仅 live、production 的已配端点含 novel/空间/gateway/提供方 的凭据引用。真实密钥只由网关按系统凭据库索引读取。outbound 只表示本机配置是否为上述双型号部署启用了出站。T05、T10 仍须核能力、批准、用途和预算。

## 报告和拒绝

显式 live 双型号配置的指纹包含 model_plan。未显式选择方案的旧部署保持原指纹与禁发状态。startup_report() 仅含 space、subject、outbound、correlation_id、config_fingerprint。指纹对有效配置及 schema=1 排序键、紧凑 JSON、UTF-8、SHA-256，路径取绝对字符串，排除每次启动随机生成的关联号。普通日志仅记关联号与固定状态码。命令参数有误仅返回 invalid_arguments 和固定提示，配置加载失败返回 invalid_config、固定提示、reason 与关联号。两类错误均只写标准错误流，退出值为 2。ConfigError 只携带 reason 和 correlation_id，禁止打印配置、原因链或局部变量。无效来源、身份、限额、工作区、服务与后续书号路径分别对应 invalid_source、invalid_identity、invalid_limits、invalid_workspace、invalid_services、invalid_book_path。
