# U08 · 委托文本与附件清单 v1

受理服务在预留书号前调用 `novel.book.intake.documents.read_submission(outline, attachments, output, *, target_chars, subject)`。前三项是 Path。主体和目标字数取启动配置。未指定字数保留空值。输出目录仅记为绝对位置，不创建目录或发布文件。

大纲和附件可为 UTF-8 纯文本、DOCX 或具备可用文字层的 PDF。附件清单为 UTF-8 JSON 字符串数组，例如 `["人物.txt","设定/地名.md"]`。没有附件时用 `[]`。按清单文件所在目录解析相对路径，逐项保序，不展开通配符。拒绝绝对路径、上级路径、越出目录的链接、非常规文件、空正文与不可解码的内容。只接收本机处理范围，绝不据此批准外发。

`Submission.files` 为一次冻结的 Document 元组。第一份是大纲，其后每项对应一份附件。原件保留全部字节，纯文本阅读版仅移除一次开头的 UTF-8 BOM，保留换行与空白。输入不可读或读取时发生替换，重新读取一次。失败抛出 InputError，code 为固定原因，index 为文件序号，清单与整体参数错误时为空。无完整材料不新建书库或启动分析。

`manifest` 是 UTF-8 紧凑 JSON 字节，键排序，数组保序。顶层字段为 schema、subject、target_chars、chapters、viewpoint、choices、output、scope 和 files。scope 为 local。每个文件记录从 1 起的 local_id、revision、role、name、extractor、original_sha256 和 text_sha256。大纲只记文件名，附件记相对名称。指纹 fingerprint 是清单字节的 SHA-256，不含请求号与书号。同一请求调换顺序、改名、修改原件任一字节或变更交付条件都须拒绝复用。仅改变 JSON 排版不改变身份。清单留在本书内部，日志不展示路径、文件名或内容。

预留成功后把本书的 U03 LocalMaterialStore 传给 `submission.store(store)`，只写已冻结字节，返回同序的原件和阅读版 Stored 对。身份固定为本书 commission 域、文件序号、修订 1。重试复用相同对象。调用方随后在 U05 受理事务中逐对调用 U04 register 并写入清单及首任务。存储失败不得交接半份清单。D01 接入复杂文档时必须登记真实提取方法和位置映射，不得将文档字节当作 utf8-v1。

复杂附件、缺件补交、明确选择和处理范围详见 [D01 委托冻结](book-intake.md)。
