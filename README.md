<div align="center">

<img src="qrcode.png" alt="ClipTranslate 项目二维码" width="180">

📱 微信扫一扫，打开项目主页 · 分享给朋友更方便

<sub>划词即译 · 离线词库秒开 · 零依赖单文件 —— 选中英文，词典卡片即刻呈现</sub>

</div>

# ClipTranslate — 划词翻译词典卡片

一个纯 Python（仅标准库、零第三方依赖）的 Windows 小工具：选中英文文字，弹出一张词典卡片；支持一键复制、离线词库缓存。默认零配置纯离线，模型翻译按需可选；卡片顶部标注结果来源与 token 消耗。

## 两个版本

| 版本 | 说明 | 适合 |
|---|---|---|
| **Lite** | 不含词库缓存，首次查词走网络，之后逐条积累 | 想自己从头养词库、包体小 |
| **Full** | 内置约 3.3 万条预热词库（含计算机/云原生/安全术语、CVE 编号、云厂商服务名），开箱即秒开、离线可用 | 想装好就有完整离线词典（推荐） |

两个版本功能完全相同，区别只在是否附带 `dict_cache.db`。词库可随时用 `warm_dict.py` 继续扩充。**无需任何配置即可使用**：命中词库直接出卡片；没配置模型时未收录的词会明确提示"未收录"，不会报错。

## 与同类项目对比

GitHub 上成熟的划词/剪贴板翻译工具不少，本项目的定位是**极简、单文件、专注英汉词典**：

| 项目 | 语言 | 星标 | 特点 |
|---|---|---|---|
| [CopyTranslator](https://github.com/CopyTranslator/CopyTranslator) | TypeScript | 18k | 复制翻译、多平台、多引擎 |
| [pot-desktop](https://github.com/pot-app/pot-desktop) | Tauri/JS | 19k | 跨平台划词+OCR，功能全 |
| [STranslate](https://github.com/STranslate/STranslate) | C# | 8.9k | Windows 翻译+OCR，插件化 |
| [Easydict](https://github.com/tisfeng/Easydict) | Swift | 15k | macOS 优雅词典 App |
| **ClipTranslate（本项目）** | **Python 标准库** | — | **单文件、零依赖、仅 Windows、英译中词典卡片、永久离线词库** |

**差异化**：不追求多语言/多平台/OCR，而是把"英译中词典卡片 + 越用越快的本地缓存"做到极致——无需安装任何第三方库，一个 `.py` 文件 + Python 即可运行，词库命中时完全离线、0 token。

## 功能

- **两种触发方式**：
  1. 鼠标拖选一段英文，松开后选区旁出现橙色「复制并翻译」小按钮 → 点击即复制原文并弹出词典卡片。
  2. 直接 `Ctrl+C` 复制英文，自动弹出词典卡片。
- **词典卡片**：单词、英美音标、中文释义、词性、搭配、例句；右上角「复制」按钮复制整条内容，「×」关闭；正文点击不会误关；60 秒自动消失。
- **来源与 token 透明**：卡片顶部有一行徽标，明确告诉你这次结果的来源和 token 计数——`● 本地词库 · N token`（绿色，N 为该词条生成时消耗的 token）、`● 云端模型 · N token`（橙色，本次请求消耗）、`● 本地模型 · N token`、`● 未收录 · 未配置模型`。本地词库命中本身不再消耗 token，徽标显示的是这条词条的生成成本，与云端信息来源对齐。
- **离线词库（运行时只读）**：词库存于本地 SQLite（`dict_cache.db`），命中即秒开、0 token。日常翻译**不会**把你复制的内容写入词库——词库只由 `warm_dict.py` 预热脚本批量生成，杜绝隐私/密钥入库。
- **模型可选**：默认零配置、纯离线、无需 API Key。只有当你主动配置后，未命中词库的词才会走模型（云端优先，失败回落本地），且**结果不写回词库**；不配置就只用词库，未收录时给明确提示。要不要联网、用哪家模型，完全由你决定。
- **隐私防护**：含中文、密钥、令牌、凭据、高熵串的内容一律不翻译、不缓存、不写入日志；日志只记录长度和哈希摘要，绝不回显原文。
- **中文不误触**：含中文的内容不会触发翻译，避免浪费额度。

## 目录结构

```
ClipTranslate/
├─ clip_translate.py          主程序（常驻，监听剪贴板/鼠标）
├─ warm_dict.py               词库预热脚本（批量把词写进缓存）
├─ build_wordlist.py          词表合并清洗脚本（可选）
├─ words_v2.txt               扩充词表（约 3.2 万词）
├─ words_tech.txt             计算机术语补充词表（约 900 词）
├─ words_cloud_sec.txt        云原生/安全术语补充词表（约 300 词）
├─ words_cve_cloud.txt        CVE 编号 / 云厂商服务名词表（约 200 词）
├─ llm_config.example.json    配置模板（复制为 llm_config.json）
├─ llm_config.json            你的实际配置（含密钥，切勿外传）
├─ dict_cache.db              本地词库缓存（自动生成/增长）
├─ 一键安装.bat               安装 + 注册开机自启 + 启动
├─ 卸载.bat                   移除自启 + 结束进程
└─ 启动.vbs                   静默启动脚本（安装时生成）
```

## 安装（新电脑）

1. 安装 **Python 3.8+**（官网 python.org，勾选 “Add Python to PATH”）。
2. 把整个文件夹拷到目标电脑，例如 `C:\ClipTranslate\`。
3. 双击 `一键安装.bat`：注册开机自启并启动。**到这里就能用了**——Full 版自带词库，命中即出卡片，不需要任何 Key。
4. （可选）想让没收录的词也能联网翻译：把 `llm_config.example.json` 复制为 `llm_config.json`，填入 `api_key` 和 `model`；不填则纯离线。

> 若不想开机自启，跳过第 3 步，手动双击 `启动.vbs` 即可。

## 配置说明（llm_config.json，可选）

**不配置也能用**：没有 `llm_config.json` 时，工具只用本地词库，未收录的词显示"未收录"，不联网、不报错、零依赖。想联网翻译再建这个文件。

| 字段 | 含义 |
|---|---|
| `api_key` | 云端密钥；留空则不启用云端 |
| `model` | 云端模型名；与 `api_key` 同时填写才生效 |
| `url` | 云端 OpenAI 兼容接口地址（Chat Completions） |
| `timeout` | 云端超时秒数 |
| `prefer_local` | `false`=未命中走云端；`true`=只用本地模型 |
| `local_url` | 本地 llama-server/Ollama 等兼容接口地址 |
| `local_model` | 本地模型名或路径；留空则不启用本地模型 |
| `local_timeout` | 本地超时秒数 |

任何 OpenAI 兼容服务都能用（OpenAI、DeepSeek、通义、天翼云等），改 `url`/`model`/`api_key` 即可。云端和本地都不填 = 纯离线词库模式。

## 词库预热（可选）

把整份词表预先翻好写入缓存，之后查这些词全部秒开、不花 token：

```
python warm_dict.py words_v2.txt
```

- 支持断点续跑：已缓存的词自动跳过，中断后重跑继续。
- 每批 8 词一次请求，失败自动拆单重试。
- 进度写入 `warm_progress_v2.log`。
- 不带参数运行 `python warm_dict.py` 则用默认 `words_clean.txt`。

## 词库维护

- 缓存文件 `dict_cache.db` 可整体备份/迁移，拷贝到另一台电脑即可继承全部词条。
- 想更新某条：删掉该行，下次查词会重新生成。
- 想清空：`python -c "import sqlite3;sqlite3.connect('dict_cache.db').execute('delete from entries').commit()"`（注意括号）。

## 常见问题

- **没反应**：确认任务栏有 pythonw 进程；重启 `启动.vbs`；看 `clip_translate.log`。
- **复制中文没弹卡**：这是设计如此，只做英译中。
- **卡片显示"未收录"**：该词不在本地词库，且未配置模型。想翻译它可按上文配置 `api_key`（联网）或 `local_model`（本地）。
- **云端报错**：检查 api_key 是否有效、接口是否带 `User-Agent`；失败会自动回落本地模型（若已配置）。
- **进程被安全软件拦截**：把 `启动.vbs` 和 pythonw 加入白名单。

## 许可

MIT License，可自由修改与分享。请勿在公开仓库提交含真实 `api_key` 的 `llm_config.json`。
