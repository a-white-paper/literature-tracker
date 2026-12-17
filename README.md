# Literature Tracker

[在线文献库](https://a-white-paper.github.io/literature-tracker/) 按主题追踪有机合成及相关论文，支持中文检索、日期筛选、通讯作者和图文摘要。

## 数据流程

1. `scripts/fetch_papers.py` 读取历史库，按研究主题筛选 OpenAlex 结果。`scripts/discover_publisher_papers.py` 只追加符合条件的新记录，保留 RSS 摘要的来源。同名但 DOI 不同的冲突条目留待核对。
2. `validate_publication_dates.py` 依据来源校正未来期次日期。`enrich_bilingual_metadata.py`、`institution_names.py` 和 `normalize_affiliation_display.py` 处理通讯作者、中文标题和单位。
3. `publisher_toc.py` 解析期刊订阅和 ACS 当期条目。`fetch_toc.py` 以精确 DOI 关联图片，优先保留仍可用的历史地址，文章页须提供匹配 DOI。链接和来源保存在 `papers.json`，无需托管图片文件。
4. `archive_toc.py` 和 `pmc_open.py` 处理开放获取补录。每轮最多 60 篇，优先未查记录。使用 [PMC ID Converter](https://pmc.ncbi.nlm.nih.gov/tools/id-converter-api/) 每批最多 40 条，核对 [PMC 开放存储](https://pmc.ncbi.nlm.nih.gov/tools/pmcaws/) 当前版本的 DOI、开放状态、撤稿状态、JATS 标记和媒体清单。Europe PMC 附件须与清单校验和一致。服务故障时可退回 Europe PMC 的十条 DOI 批量查询与开放 XML。
5. `validate_toc.py` 检查类型和链接，`validate_papers.py` 检查数据结构、日期和重复项，`check_archive.py` 对比更新前后的 DOI、图片和关键字段。校验失败会阻止自动提交。
6. 根目录的 `index.html`、`app.js`、`style.css` 直接读取 JSON。缺图状态来自 `toc_status`，具体访问原因保存在 `toc_reason`。浏览器加载失败时仍保留论文入口。

## 如何判断 TOC

- 仅接收明确图文摘要标签或已验证的出版商专用位置。跳过封面、普通正文插图、社交图片、标识符冲突和多图歧义。ACS 的订阅卡片须满足官方来源与 CDN 路径 DOI 规则。
- `feed_history.py` 通过 [Feedly 公开订阅接口](https://docs.feedly.com/reference/streams-api) 查询已从 ACS 和 Wiley 当前目录滚出的文章。只发送期刊订阅地址和公开查询参数，按缺图的发表日期轮换取样，每个来源最多读取 50 条，不翻页。订阅按抓取时间排序，与论文发表日期可能相差数周。没有可用的近期发表日期时，上午（北京时间）轮换检查近 30 天内最早的一批和热门条目，晚间查看最新条目。ACS 卷期目录上午查看近 30 天内最早的一批，晚间优先按缺图论文在 Crossref 登记的正式出刊日期定位。缺少可信的完整日期、日期超出范围或仍在未来时，晚间回到最新一批。日期只用于选择目录，不能替代 DOI 和图片验证。正式卷期链接有时只包含卷号、期号、页码和文章编号。对这类链接，程序向 Crossref 批量核对正式文章地址（每轮最多 30 个公开 DOI，按天轮换），再要求期刊、卷期、图片目录内 DOI、订阅来源和唯一图片全部匹配。登记服务不可用时仍处理直接含 DOI 的目录记录。日志中的 `History range` 是实际收到的抓取日期范围。`Unresolved publisher DOI` 表示目录中有该论文，但尚未通过图文摘要校验。要求原始订阅地址、文章标识、原文链接与唯一图片路径都和目标 DOI 对应。Wiley 还须匹配文章类别和指定图文摘要位置。忽略正文引用和第三方缩略图，核验失败时保留原有数据。遇到授权限制或限流时停止该轮订阅历史查询。
- Springer 正文需要匹配的 citation_doi、摘要区内明确的 Graphical Abstract 小标题、紧邻的单张图以及图片路径中的相同 DOI。[Nano-Micro Letters 的另一种版式](https://link.springer.com/article/10.1007/s40820-026-02359-6) 将唯一未编号的摘要图直接放在 Abstract 段落末尾。仅该刊允许这种位置，要求期刊编号、年份、文章号、完整 DOI 和 `Figa_HTML.png` 均匹配，排除正文编号图和社交预览。
- Thieme 有时返回 HTTP 200 和访问等待页。遇到已核实的提示文字时记录 `PublisherChallenge` 和访问受限状态，按原有退避计划复查。
- Wiley 的 adsc、ejoc、celc、tcr、[cssc](https://onlinelibrary.wiley.com/feed/1864564X/most-recent)、[cbic](https://onlinelibrary.wiley.com/feed/14397633/most-recent) 和 [cmtd](https://onlinelibrary.wiley.com/feed/26289725/most-recent) 使用期刊目录中研究或综述条目的首图及短摘要，随后为独立论文摘要。要求来源、期刊域名、ISSN、文章编号和完整结构吻合。单独出现 `blkfxd` 不构成证据。`WILEY_RECOVERY` 仅提供图片候选，不新增文献。[EcoEnergy](https://onlinelibrary.wiley.com/feed/28359399/most-recent) 和 [Transformative Chemistry](https://onlinelibrary.wiley.com/feed/29982006/most-recent) 使用明确带有 `-toc-` 的目录图。新增期刊须验证真实 XML 结构和封面反例。
- [ACS 的 ASAP 与当期目录](https://pubs.acs.org/pages/rss)分别采集，额外 5 种期刊只补图。Wiley 的期刊专属订阅沿用同刊、同 ISSN 及相同图片位置要求。RSC 要求官方订阅、文章链接、期刊代码、CDN 目录 DOI 与专用 GA 文件名全部匹配。
- ACS 开放存档有时同时包含 `graphical` 和 `toc-graphic` 两个摘要。优先使用唯一的 `toc-graphic` 槽位和其中唯一的直接图片，拒绝同一槽位内的多图歧义。例子见 [PMC13822787 的公开 XML](https://pmc-oa-opendata.s3.amazonaws.com/PMC13822787.1/PMC13822787.1.xml)。
- MDPI 的 Molecules 和 Catalysts 仅检查支持的 DOI 格式。要求出版商 JATS 的文章类型、唯一 DOI 和唯一出版商文章编号相符，再验证该编号下的 `-ag.png` 图文摘要。拒绝重定向、普通正文图和无效响应。可选位置返回 404 或 410 时继续核查文章页。
- Wiley 主订阅和期刊专属订阅按 DOI 合并，重复条目保留主来源。遇到 401、403 或 429 时停止该订阅的后续请求。重见同一条目不会延长图片验证有效期。
- 主图链接过期、返回 404、410 或图片内容无效时，后台可直接复查已保存的备用图。验证成功后交换主备来源并保留旧链接。页面加载失败时也会独立尝试一次备用图。
- “本机图片实测”仅在点击时运行，最多同时检查三篇，主图失败时尝试备用图。单个地址等待 15 秒，可随时停止。结果可筛选和导出，刷新即清除，不改动文献库。浏览器失败无法直接确认服务器状态码。
- [TOC 覆盖情况](./toc-status.html) 可按失败环节和开放档案结果交叉筛选。旧记录没有环节证据时显示“未记录失败环节”。复查时间只表示开放档案最早可再次查询的时间，页面显示北京时间，CSV 保留原始时间及偏移量。
- Elsevier 只在 Crossref 返回的 DOI、唯一 PII（文章标识符）与出版社主链接中的 PII 完全一致时检查官方 CDN 的 `-ga1.jpg` 图文摘要。拒绝重定向，不尝试普通的 `-gr1` 正文插图。记录对应的 Crossref 数据来源。
- 验证完整响应的 MIME 和格式特征，限制为 8 MB。拒绝登录页和类型错配。403 记录拒绝或挑战提示，只有可证实过期时才记为过期。保留签名 URL，不尝试绕过访问控制。
- `toc_feed_cache.json` 长期保留按 DOI 归档的候选地址。常用索引只加载近 60 天的数据和本轮指定的缺图 DOI。过期的核验记录不能作为新证据，旧候选需要重新检查图片。已验证地址独立存于文献库，每 7 天复查。拒绝访问的同一链接通常等待 3 天，新签名或轮到开放补录时可提前检查。历史查无结果时，按 DOI 分散到 7 至 14 天内的 15 个半天批次，网络错误按 1、2、4、7 天退避。最多两个并发历史任务。完整参数见上述三个抓取模块。
- 当开放档案未命中且文章页请求失败时，独立安排文章页复查，无需等待 14 天。请求失败按 1、2、4、7 天退避，拒绝访问按 3、6、7 天退避。到期后按 DOI 前缀轮流取样，同一前缀优先检查等待时间最长的论文。每轮最多复查 10 篇，和历史补录合计最多 60 篇，优先处理历史补录。文章页返回 404 时记录页面请求失败，只有实际检查过图片链接才能判定图片不可达。旧记录沿用最近检查时间，无需重置缓存。

## Europe PMC 图片格式变更

从 Europe PMC 全文 XML 直接取得的链接每天到期复查，其他已验证图片保留原有周期。首次发现原图返回 404、410、500 或无效图片时，下一次完整更新将该文列入限量档案复查队列。重新按 DOI 查询当前版本和图文摘要清单，不猜测扩展名。新图验证通过后保留上一条链接和来源，未通过则继续保留原图并按正常间隔退避。权限拒绝不触发加速复查。

## 快速补录已匹配的图片

当 GitHub 已找到图片地址、访问时却受限，可以运行 `python scripts/local_toc.py --indexed-only` 仅预览。该模式只检查有可信候选且尚未保存图片的 DOI，不请求文章页。没有候选时不启动浏览器。选项 8 或加上 `--apply` 可将核验通过的条目写入本机文献库，保留已有图片。若要直接从干净主分支发起发布，请改用 `--indexed-only --publish`，仍走独立分支和 PR 流程。

## Wiley 图片与备用来源

- 完整更新后独立抽查最多 12 篇已有图且无备用来源的文献，优先未检查的 Wiley 论文。只保存通过 DOI、图文摘要标记和实际图片验证的 Europe PMC 链接。原有主图和补录排期不变。未命中按 7 至 14 天轮换，出错后等 3 天。
- 运行 `TOC-Assistant.cmd` 选 7 或 `python scripts/toc_pack.py`。在 Wiley 原图可访问时，临时无登录浏览器只读取库中已核验的公开资源。遇到 401、403 或 429 就停止该主机。仅保留明确允许 public 缓存且有剩余有效期的 PNG、JPEG、WebP。单次最多 32 MiB，单图编码后最多 2 MiB。输出位于本机 `.probe/Wiley-TOC-*.json`，不要上传、提交或转发。文件本身不会自动删除。
- 在网站的「TOC 覆盖情况」页选择自己生成的备用包。数据仅在当前浏览器 IndexedDB 中保存。导入核对 DOI、主图完整地址、SHA-256 和图片解码，过期、换址及未入库的记录不会被使用。校验和只能检测文件损坏，请勿导入他人制作的文件。主图和线上备用图加载失败时才显示本机备用图，最长可用 30 天或来源声明的剩余有效期，以较短者为准。可在同一页清除。页面实测和 CSV 把本机备用图单列为 `local`，不会将其算作新增的公开链接。
- 备用图只解决图片的可用性，网页和文献数据仍需网络。不同电脑、浏览器或隐私窗口不共享本机图片。

## TOC 补录与检查

- [覆盖情况](https://a-white-paper.github.io/literature-tracker/toc-status.html) 读取同一份 `papers.json`，可按缺图原因、期刊或 DOI 查找和导出清单。覆盖率按有图链接的论文计数，最近复查失败的旧图仍计入。主图加载失败时只尝试一次已核对的备用来源。两者都失败时仍可打开论文。手工核对过双向 DOI 关系的预印本可跳转正式版，两个版本的图片不会混用。
- 北京时间 08:00、20:00 运行完整更新。02:00、05:00、11:00、14:00、17:00、23:00 的 `Collect TOC index` 只运行 `python scripts/fetch_toc.py --index-only`，不写文献库。两个任务共用写入锁，实际启动时间取决于 GitHub 排队情况。可从 Actions 手动运行任一任务。
- 双击 Windows 根目录的 `TOC-Assistant.cmd`。选 1 预览缺图，选 2 重查并仅补入本地缺图，选 3 复查已有主图和备用图。选 4 是独立的发布流程，要求当前分支是已同步、无本地改动的 main，并有 Git 推送权限。它重新检查后只向新分支推送通过检查的新增图片，输出创建 PR 的链接。选 2 后已有本地修改时，需单独提交这些修改。
- 本地需要 Python 3.12、Node.js、Playwright 和 Chrome 或 Edge。若没有 Playwright，在仓库目录运行 `npm install --no-save --no-package-lock playwright`。也可用 `python scripts/local_toc.py --limit 10` 预览，或用 `--verify --doi 论文DOI` 检查一篇。浏览器使用临时会话，不读取个人登录信息，遇到拒绝或限流即停止访问该主机。报告写入本地 `.probe/toc-browser.json`，不提交到仓库。
- 不同网络的图片可访问性可能不同。仅在已知来源、DOI、图片类型、文件特征和实际解码均通过时补录。Angewandte 订阅中部分图片使用独立编号，须额外比对原始标题和图片替代文本，不能通过猜编号拼图。

### 本地 PDF 核对

将自己有权阅读的 PDF 拖到 `TOC-Assistant.cmd` 上即可离线检查。也可在菜单中选 6，通过 OpenAlex 查询缺图论文的公开 PDF 地址。在线模式仅向 OpenAlex 发送公开 DOI，再按白名单读取开放全文，不上传本地文档。遇到访问限制会暂停该主机，不重定向至登录页。浏览器检查与 PDF 报告分开，不互相覆盖。浏览器报告中的 `no_candidate` 表示尚无已审查的来源入口，`skipped_blocked_host` 表示此前被同一主机拒绝。

仅本地 PDF 工具需要额外依赖。可在同一 Python 环境运行以下命令。

```sh
python -m pip install pypdfium2 Pillow
python scripts/toc_pdf.py paper.pdf --show
python scripts/toc_pdf.py --open-access --limit 20 --resume --show
```

程序核对首页完整 DOI、版本号和规范化标题，检查独立的 Graphical Abstract 或 TOC Graphic 等图文摘要标记。仅在其下方存在唯一、边界清晰、没有正文图注的位图时提取本地预览。遇到矢量图、多图或复杂版面会标记页码供复核。拒绝大于 24 MB 或超过 60 页的文档。扫描结果保存在 `.probe/pdf-review/local/` 或 `.probe/pdf-review/open/` 下的 `index.html` 和 `report.json` 中。每个链接处理后保存进度，`--resume` 可复用本地上次成功读取的同 DOI、同地址结果。去掉该参数可重新核对。PDF 和候选图片不自动发布，核对报告不计入覆盖率。

## 运行与部署

使用 Python 3.12 标准库、Git 和 Node.js，在仓库根目录运行以下命令。

```sh
python -m unittest discover -s scripts -v
node --check app.js
node --check toc-status.js
node --check scripts/toc_browser.cjs
python scripts/validate_papers.py
python scripts/check_archive.py
python scripts/probe_toc_backfill.py
python scripts/discover_publisher_papers.py --preview
python -m http.server 8000 --bind 127.0.0.1
```

最后两个 Python 网络探测脚本只读。访问 [本机预览](http://127.0.0.1:8000/) 检查筛选、图片和不同屏宽。生产脚本会修改 JSON，应在独立分支运行并检查差异。

当 Actions 无法访问公开图片时，可以在能正常访问的环境运行 `python scripts/discover_publisher_papers.py --cache-verified`。此模式仅把已通过响应验证的新文献候选写入缓存，不改文献库。验证日期独立于最近出现日期，图片 URL 或来源变化会取消旧验证。若运行器随后被拒绝，网站保留已核实链接并标出最近检查失败。没有成功验证依据的地址不会升级为已验证。

GitHub Actions 中选择 **Update literature → Run workflow → main** 可手动刷新。计划触发时间为北京时间 08:00、20:00，实际启动可能延迟。`literature-update` 并发组串行写入。Pages 源设为 GitHub Actions，`pages.yml` 在 main 推送或更新成功后部署。核对部署日志，并比较线上 `papers.json` 与最新 main。

## 2026-12-13 接管验证

| 阶段 | 结果 |
| --- | --- |
| main 与 PR #7 | 382 篇，29 个图片地址，226 条缓存。原测试 18 项通过 |
| [原 Actions 探测](https://github.com/a-white-paper/literature-tracker/actions/runs/49091109123) | 已有缺图 9/17，新发现 0/24，分别统计 |
| 本地 Wiley 目录 | adsc 22/27，ejoc 74/77，celc 4/5。这里统计解析结果 |
| 本地历史补录 | 订阅源 26 张，开放存储清单核对 34 张，重叠 0 张。写入后 89/382 |
| 本地新增预览 | 40 篇中 38 张通过请求验证，未计入历史补录 |
| 本地图片复查 | Python 87/89，Beilstein 两张 TLS 验证失败。Chrome 解码 89/89。1440 与 390 像素宽度均通过检索和日期测试 |
| [首次集成测试](https://github.com/a-white-paper/literature-tracker/actions/runs/49102006634) | Actions 复查 54/89，其余 35 张收到 403 访问挑战。新候选 0/38 |
| 第二轮 | 4 篇 Springer 中 2 篇正文通过校验，历史库达到 91/382。另存 38 条本地已验证的新候选，缓存共 264 条 |

以上是一次快照。网络可访问性随运行环境变化，历史命中数和浏览器可见数须分别记录。

## Personal library and research tools

The static site now supports browser-local research management:

- Favorites and read/unread status.
- Private reading notes and user-defined categories.
- Multiple research-tag filters with any/all matching.
- Filters for records with TOC graphics and archive-entry date.
- Batch selection and RIS, BibTeX, CSV, or JSON export.
- Optional one-way submission of selected records to a Zotero user library.
- Similar-paper suggestions based on shared tags and title terms.
- Personal recommendations based on saved/read topic preferences.
- Monthly archive trends and an automatically refreshed Monday-to-Sunday weekly report.
- JSON backup and restore for personal annotations.

Personal data is stored in the current browser's localStorage; it is not uploaded to the public literature archive and is not automatically shared across browsers or devices. Use the personal backup/export and import controls to transfer it. Clearing browser site data can remove this information, so keep a backup.

Zotero submission requires a Zotero user library ID and an API key with write permission. The key is held in page memory for the current operation and is not saved by the site. If the browser blocks direct Zotero API access, export RIS and import it into Zotero manually. This is a one-way selected-item push, not bidirectional library synchronization. See the official Zotero Web API v3 documentation: https://www.zotero.org/support/dev/web_api/v3/start

New papers discovered after this feature is deployed receive an added_at field representing the first date they entered this archive. Existing legacy records are intentionally left without a fabricated intake date; enable the option to include older records with unknown entry dates only when you want them included in an intake-date query.

The weekly report covers Monday through Sunday and includes available AI notes. Trend and similar-paper tools continue to work without model downloads.

## 文献问答与推荐

- 在「文献问答」中选择全部、当前筛选结果或勾选的论文。可输入「本周有多少篇光催化论文？」「二氟甲基化有哪些创新点？」或完整 DOI 加「研究意义」。比较论文时请先勾选，再选择「勾选的论文」。
- 检索在浏览器内完成。问答支持中英文主题、关键词、日期和数量，最多显示五篇来源。多个已知主题默认取交集，用「或」取并集。本周指本地周一至今天。入库日期统计排除日期未知的历史记录。
- 这是基于文库的检索式问答。内容来自元数据、摘要摘录或明确标记的 AI 解读。未检索全文，不能凭此断言某项工作全球首创。
- 收藏或标记已读后，在 My library 中选择「Recommended for me」。本地 TF-IDF 模型用题名、摘要和标签建立文献向量，以收藏权重 3、已读权重 1 学习个人偏好，按余弦相似度排列未读且未收藏的论文。推荐理由展示贡献最大的共同特征。问题、阅读历史和笔记不会上传给模型。

## Chinese paper analyses

Scheduled and manually requested updates analyze up to five papers per run, using public metadata with a DOI and at least 200 abstract characters. Code pushes refresh the report without consuming another inference batch. The separate `ai_enrichment.json` holds summaries, potential contributions, significance and caveats. Notes marked Codex were prepared or revised against the archived abstracts. A SHA-256 fingerprint of title and abstract prevents repeated inference on unchanged sources. Checks reject known mistranslations and priority claims, but cannot verify all scientific statements. Confirm interpretations against the original papers.

With no OpenAI secret, the Ubuntu x64 runner verifies pinned [Qwen3-4B GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF) weights and [llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b13171) before local inference. The first download is about 2.5 GB. The workflow caches weights and bounds inference time. Failures leave earlier notes and archive ingestion intact. To reproduce on Ubuntu x64, run `bash scripts/run_local_ai.sh 1` from the root. This writes notes to the local checkout.

If an owner configures the repository secret `OPENAI_API_KEY`, the workflow uses the billable OpenAI Responses API instead. The optional repository variable `OPENAI_MODEL` overrides the default `gpt-5-mini`. Never put credentials in site files. Neither provider receives personal library state.

## Browser-side feature tests

Run the following commands from the repository root:

    node --check app.js
    node --check personal-library.js
    node --check research-tools.js
    node scripts/test_personal_library.cjs
    node scripts/test_literature_assistant.cjs
    python -m unittest discover -s scripts -v
    python scripts/validate_papers.py
    python scripts/check_archive.py

