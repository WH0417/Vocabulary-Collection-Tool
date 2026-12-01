# 英语拾词阅读版

双击 **英语拾词.exe**，在窗口中点 **打开文档**，选择 PDF、DOC 或 DOCX。左键双击收藏单词。拖选短语后，按住 **Ctrl** 双击左键收藏整段选区，也可以按 **Ctrl+Enter**。Windows 普通版启动时会自动创建「英语拾词」桌面快捷方式。

从 GitHub 下载源码后，可按文末步骤运行或构建。更新程序后，原有默认资料库中的词卡可以直接读取。

## 管理词卡

在左侧点 **我的词卡**。单击选一张，按住 **Ctrl** 点选不连续的卡片，按住 **Shift** 连选。列表有焦点时，**Ctrl+A** 选中当前筛选结果。

- 点 **删除所选**，或在列表中按 **Delete**。
- 点 **撤销删除**，或在词卡页按 **Ctrl+Z**，可恢复本次运行期间删除的上一批。
- 同一词形或短语只显示一条，并累计收藏次数，英文字母大小写归为同一条。切换考试筛选时，次数按当前筛选统计。
- 删除一条词卡会移除当前筛选内该词的收藏记录，撤销后恢复计数和阅读标记。

词卡保存在 `%LOCALAPPDATA%\英语拾词\study.db`。阅读版沿用已有资料库。只有具有可核验阅读位置的词卡可跳回原文。

## 导出词卡和换电脑

- 在「我的词卡」点 **导出词卡**，选择当前选中、当前筛选或全部词卡，再选 **CSV、Markdown、PDF 或 Word**。每种格式都只有 **词形**和**释义**两列，按列表顺序导出。
- **CSV** 可用 Excel 打开，**Markdown** 可贴到支持表格的笔记里，**Word（.docx）** 可继续编辑，**PDF** 可直接打印。PDF 和 Word 都采用 A4 双列表，分页时重复表头。
- 在打包后的程序里点 **便携副本**，选择保存位置。生成的文件夹中有 `英语拾词.exe` 和 `英语拾词数据`。换电脑时复制整个文件夹，在新电脑双击其中的 exe，就会打开随附的词卡和复习进度。
- 便携副本是当时资料库的一份独立副本。请自行带走需要继续阅读的原始 PDF 或 Word，换了保存路径后，旧词卡的原文跳转和标记不会自动重新定位。免费翻译可直接使用，高级服务的账号配置可在新电脑重新填写。

## 免费查词和翻译

- **离线查词**：收藏时优先使用内置英汉词典。
- **网页查词**：点词卡上方的 **网页查词**，在默认浏览器打开有道词典，搜索当前词形。
- **免费联网翻译**：词卡没有释义时可点 **免费联网翻译** 补充，也可以拖选一条短句再点 **翻译选区**。阅读 Word 时可用 **翻译当前处** 翻译当前短段。阅读 PDF 时在同一段内选中短句即可。
- 新资料库默认使用 **免费在线（免密钥）**，已有翻译设置继续可用。切换时进入 **设置 → 翻译服务**。免费在线使用 MyMemory，无需注册，单次最多 500 个 UTF-8 字节，匿名用量每天 5,000 字符。点击翻译会向该服务发送对应文字。 [MyMemory 接口](https://mymemory.translated.net/doc/spec.php) · [用量说明](https://mymemory.translated.net/doc/usagelimits.php) · [服务条款](https://mymemory.translated.net/terms-and-conditions)
- 遇到较长选区或等待翻译时，可点译文面板里的 **在右侧用有道翻译**。英语拾词会自动填入原文并触发有道网页翻译，在右栏内显示第一份译文。这里通过 Windows 上的 Microsoft Edge WebView2 加载有道网页，单次长度按网页上限。

## 高级翻译服务

需要使用已有 API 或本机 Ollama 时，在 **设置 → 翻译服务** 选 **高级服务**，填写对应字段后可测试连接并保存。

| 服务 | 需要填写 |
| --- | --- |
| 本机 Ollama | 填已安装的模型名，可使用 `ollama list` 查看。 [Ollama Windows 文档](https://docs.ollama.com/windows) |
| 百度通用翻译 | 填开通通用文本翻译的 APP ID 和密钥。标准版每月提供 5 万免费字符，超出按百度规则计费。 [百度开放平台定价](https://fanyi-api.baidu.com/product/112) |
| 有道智云 | 填绑定文本翻译服务的应用 ID 和应用密钥。有道提供新用户体验额度，账户的实际用量和费用以平台为准。 [有道文本翻译](https://ai.youdao.com/consoleApi/page/fanyitext) |
| 微软 Azure 翻译 | 填翻译资源的密钥和区域，例如 `eastasia`。 [微软翻译文档](https://learn.microsoft.com/en-us/azure/ai-services/translator/text-translation/reference/v3/translate) |
| OpenAI 兼容 API | 填服务商提供的 Base URL、模型名和密钥。支持完整的 `/chat/completions` URL。免密的本机接口可留空密钥。 [Chat Completions 接口](https://developers.openai.com/api/reference/resources/chat) |

连接测试发送固定的英文示例句。百度与有道按服务的单次长度限制，优先在完整句子间拆分。当前运行期间，同一服务重复翻译相同内容会复用成功的译文。在线翻译仅在点击按钮时发送对应文字。本机 Ollama 可在设置里开启自动翻译。API 密钥在当前 Windows 用户下加密保存，词卡导出和便携副本都不会携带密钥。

## 阅读和复习

- 窗口顶部的 **隐藏侧栏** 可以折叠左侧菜单，再点 **显示侧栏** 恢复。
- 鼠标放在正文上，按住 **Ctrl** 向上滚动可放大，向下滚动可缩小。PDF 原页放大后，可用底部滚动条左右查看。
- PDF 取词依赖文件的文字层。遇到缺失空格的英文，阅读器根据字距和内置词典恢复可判定的词界。Word 正文按段落展示。
- 常用词的中译使用内置英汉词典。句段翻译使用在设置中选定的服务。
- 可按高考、四级、六级、考研筛选词卡，按原句挖空进行复习。

## 构建与检查

在 Windows 上，从本目录运行 `python -m pip install -r requirements.txt` 安装阅读依赖，再运行 `python app.py` 启动。生成可执行文件时，运行 `python -m pip install pyinstaller`，然后运行 `./build.ps1`。构建需要 Windows .NET Framework 的 C# 编译器，会从官方 NuGet 下载并校验固定版本的 WebView2 SDK。运行阅读器测试前可用 `python -m pip install pillow` 安装图片检查依赖。

- 文档提取和原页定位可用 `python -B checks/check_reader.py` 验证。
- 页面取词与删除可用 `python -B checks/check_app.py` 验证。
- 导出、配置及便携资料可用 `python -B checks/check_export_gui.py`、`python -B checks/check_portable.py` 和 `python -B checks/check_translation_settings.py` 验证。免密钥服务可用 `python -B checks/check_keyless_translation.py` 验证。
- 百度翻译的签名和用量限制可用 `python -B checks/check_baidu_translation.py` 验证。
- 已生成的 exe 可在交互式 Windows 桌面运行 `python -B checks/check_reader_bundle.py` 验证导入、删除和重启。
- 可在交互式 Windows 桌面运行 `python -B checks/check_portable_bundle.py` 验证 exe 的四种格式保存与便携词库启动。
- 词卡事务与回滚可用 `python -B checks/check_study.py` 和 `python -B checks/check_background_study.py` 验证。

离线词典源自 ECDICT，MIT 许可在 `data/ECDICT-LICENSE.txt`。PDF 读取使用 PyMuPDF，旧版 Word 读取使用 legacy-doc。 [ECDICT](https://github.com/skywind3000/ECDICT) · [PyMuPDF](https://github.com/pymupdf/PyMuPDF) · [legacy-doc](https://github.com/lcorrigan704/legacy-doc)
