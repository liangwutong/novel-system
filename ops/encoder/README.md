# 本机语义检索与复排

## 两个入口

正式业务从 `ops.encoder` 导入 `Encoder` 和 `Reranker`。前者以 BAAI/bge-m3 生成 1024 维单位向量，供 C04、H01、C06 与 C08 共用。后者以 BAAI/bge-reranker-v2-m3 对 G06 已召回的问题和引文成对打分。搜索保留词项、关系和证据定位等通道。`ops.encoder.lexical` 只用于显式对照，不会在权重缺失、超时或版次不符时自动顶替正式服务。

模型在本机以 CPU、FP32 和 ONNX Runtime 执行。两个角色各用独立子进程，主工程只通过标准输入输出管道传递有权在本机处理的文本与结果。没有远端推理端点、模型密钥或端口监听。启动前按任务核资料用途。原文、候选、问题和向量不得写入诊断日志。

## 在干净副本恢复

先依照[项目入口](../../README.md)复建主工程，从项目根执行下列命令。模型权重与独立解释器不随 Git 保存。保留在用目录，已有完整环境时先做下文的资源检查。新增下载、解包、安装缓存与并存索引按[空间预检](../site/README.md)分别估算，主工程的安装余量未包含两个模型。

### 1. 安装本地推理环境

在新副本中用项目锁定的 Python 另建一个推理环境。两个子进程都从这里启动。依赖见 [requirements.lock](requirements.lock)。离线恢复可从已核对的相同平台缓存或本地 wheel 目录安装，仍须校验锁内摘要。

```sh
. scripts/env.sh
mkdir -p .local/c04/home .local/c04/weights .local/g06/weights
uv venv --python .venv/bin/python .local/c04/venv
uv pip install --python .local/c04/venv/bin/python --require-hashes -r ops/encoder/requirements.lock
```

### 2. 放置固定版次的权重

只在独立资源准备阶段获取模型文件，也可从受信本地副本恢复。保持清单中的文件名与字节，不改写配置、分词文件或换行。权重路径不能经过符号链接。缺文件、摘要不同、只有 Git LFS 指针或依赖版本冲突时先修复相应资源，再重开进程。勿修改校验清单来接受未知版本。

| 目录 | 来源与核对方法 |
| --- | --- |
| `.local/c04/weights` | 按 [origin.json](origin.json) 的 `root` 逐一拼接 `files` 中的文件名，从该固定修订的 `onnx/` 目录恢复全部文件。核每项字节数与 [sha256.json](sha256.json) 的 SHA-256。主图、`model.onnx_data` 和 `Constant_7_attr__value` 必须同目录。该版清单标注 MIT。 |
| `.local/g06/weights` | 按 [pair.json](pair.json) 的 `revision` 从 [BAAI/bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3/tree/953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e) 根目录恢复 `weights` 中除 `model.onnx` 外的所有文件，包括原仓库的 `README.md` 和 `model.safetensors`。逐件核 SHA-256。该版清单标注 Apache-2.0。项目使用的 `model.onnx` 按下一步生成，或恢复与清单完全一致的已核图。 |

### 3. 重建复排图

仅在缺少已核图时需要转换工具。将 [export.lock](export.lock) 的附加依赖装到独立转换目录，其余依赖沿用推理环境。执行 [build_pair.py](build_pair.py) 复核结构和张量布局，生成单对、无填充、引用同目录原始权重的图。脚本按 `pair.json` 复核图摘要，对已存在但内容不同的图会报错。恢复后仍须保留 `model.safetensors`。

```sh
uv pip install --python .local/c04/venv/bin/python --target .local/g06/convert --no-deps --require-hashes -r ops/encoder/export.lock
.local/c04/venv/bin/python -I -B ops/encoder/build_pair.py
```

### 4. 检查环境

```sh
.venv/bin/python -B -m ops.tasks check --encoder --reranker --full
```

查看 `resources.向` 和 `resources.排` 的就绪状态与版本摘要。向量进程启动时核权重、依赖和特殊词元，并实算中文短句，检查 1024 维、有限性、单位范数以及归一化首词元向量与模型输出的一致性。复排进程核独立清单并实算“找回遗失的账册”与两段自拟候选，确认找到账册的段落排在浇水段落前。启动失败不会触发下载或切换服务。

## 运行与输入边界

- 在工作单元内用上下文管理器持有实例。相同父进程、模型类型与隔离身份共享只读会话，通过锁串行传输。关闭单个实例释放其引用。不要为每段正文重新启动模型。资源替换后关闭旧实例并在新进程核版。
- [本地客户端](semantic.py) 在项目离线执行器中继承系统隔离，其余入口通过 `ops.tasks.offline.isolation` 启动受限进程。不要用手工设置 `NOVEL_EXECUTION=offline` 代替系统隔离。子进程使用独立 HOME 与临时目录 `.local/c04/home`，不继承凭据环境。启动等待首个结果的上限为 90 秒。后续响应按传入文本条数设等待时间，超时关闭该进程，恢复资源后重试未完成工作。
- [工作进程](semantic_worker.py) 关闭分词器的自动截断与填充。`count(texts)` 统计带特殊词元的输入长度。`split(texts)` 对每个文本返回若干 `(start, end, tokens)`，位置为原始 Unicode 码点半开区间，空串无片。超限时参考分词偏移切分，再逐片重新分词，直至每片最多 1024 个词元。切片按序无缝覆盖原文。空白内容不应作为独立向量输入。
- 底层 `SemanticEncoder.encode` 先检查整批长度，超限报 `input_too_long`。业务 `Encoder.encode` 对不可分为多条记录的长查询、事件、披露等按上述规则分片。对各非空片的单位向量按 `max(1, tokens - 2)` 加权求和后再次归一化，一条输入对应一个向量。C04 和 H01 的正文另按原文窗口逐片编码并分别定位，保留局部命中。合并向量可能削弱少数关键动作，原句与方向仍须核查。
- `Reranker.score(question, choices)` 对每组描述和引文保留完整问题。每个窗口的成对输入含特殊词元，最多 1024 个词元。长引文采用可重叠窗口，得分取最大有限 logit，逐窗返回实际原文范围和计数。描述取舍、覆盖检查和反向证据见 [G06](../../contracts/library-rank.md)。两类本地词元数只用于资源控制，不进入生成模型调用账单。

## 版次与恢复

向量基础摘要绑定模型修订、文件摘要、ONNX Runtime、tokenizers、NumPy 版本、CPU、精度、池化、前缀、特殊词元、最大输入与截断策略。`Encoder.version` 对基础摘要字符串追加 `/unit-token-mean-v1` 后取 SHA-256。生产索引用这个版本，底层 `SemanticEncoder.version` 仅表示单窗算法。复排版本对 `pair.json`、`requirements.lock` 的文件字节和 `bge-pair-overlap64-max-v1` 标识顺序拼接取 SHA-256。切分、池化或评分算法改变时同步更新对应的版本标识。

- 编码器或词表换版后，以新批次重建受影响的检索、比对索引，按当前许可发布。C06 同步更新背景对和事件向量。H01 释放旧缓存。维数相同不能证明可混用。
- 单独更换复排器无须重新编码相同文本。G07 将编码器、词表、复排器版次绑定到本地读取账本。旧账缺少版次或版次不符时，停止沿用旧选择。按当前授权建立新的选读任务并重新核验，不清空旧记录或重置原任务额度。

## 验证范围

按项目隔离入口分别运行 `.venv/bin/python -m ops.tasks.offline --with-site C04`、`G06`、`G07` 和 `H01`，涉及 C01 时先核[专用作品服务](../site/README.md)。再以 G04、G05、C06、C08、G15 与 MG 验证发布、召回、比对和回读交接。检查异词同境、角色颠倒、否定、长引文尾段、空白输入、超限切片、授权边界、换版拒绝和同版恢复。

`.venv/bin/python -B -m ops.retrieval_trial` 在系统隔离下使用[自拟材料](../../tests/fixtures/G06/retrieval.json)对照多组召回和复排组合。它统计内存候选的去向、证据是否进入输入及延迟。子进程峰值只反映最大的单个已完成工作进程。实际 PostgreSQL 性能、两模型并存内存、正式材料选读及创作效果须分别验证。
