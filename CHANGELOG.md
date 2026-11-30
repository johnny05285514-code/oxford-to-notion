# Changelog / 更新日志

## Unreleased

### v1.6.2

- 修复后台同步返回旧数据时，刚导入的词从「最近导入」消失的问题，适用于单词和批量导入。
- Keep newly imported words visible when a background sync returns stale history, for both single and batch imports.

### v1.6.1

- 合并 Notion 正文与管理块的写入请求。缓存有效且正文能一次写入时，新词从 4 次 Notion 请求减少到 2 次。
- Oxford 查词与 Notion 查重并行。数据库结构缓存可跨启动使用，最长保留 7 天，失效时自动刷新。
- 最近导入同步仅请求需要的字段。Oxford 请求的 User-Agent 使用当前应用版本。
- Write dictionary content together with its managed block. With a valid cache and a body that fits in one request, importing a new word takes two Notion requests instead of four.
- Run the Oxford lookup and Notion duplicate check in parallel. Reuse the local schema cache across restarts for up to seven days and refresh it when stale.
- Fetch only the fields needed for recent history. Use the current app version in the Oxford User-Agent.

### v1.6.0

- 单词导入失败后显示失败阶段，并支持重试原单词。
- 历史词条菜单同时提供 Oxford 和 Notion 打开入口。
- 新增每批最多 20 个词的逐个导入窗口，支持换行、逗号、分号分隔及失败项单独重试。
- Failed imports retain their word and show the failure stage with a retry action.
- History menus offer both Oxford and Notion destinations.
- Batch import processes up to 20 words sequentially, with per-word results and retries.

- 区分“已保存但旧内容清理失败”，提供仅重试清理的按钮；重试不重新查询 Oxford 或重写正文。
- 显示真实的查询、重试、检查和保存阶段；关闭窗口时等待导入及历史同步结束。
- 词典正文未变化时跳过正文替换，仍更新词条属性。
- 启动时清理较旧的完整安装包缓存，保留当前版本、最近一个旧安装包及未来版本。
- Distinguish successful saves with incomplete cleanup and offer cleanup-only retries.
- Show actual import stages and retry counts; wait for imports and history sync before closing.
- Skip unchanged dictionary body replacements while updating entry properties.
- Retain the current, latest older, and future update packages when pruning old cached installers.

### v1.5.7

- Windows 安装器先解压验证新版，再备份并替换程序文件；替换失败时尝试恢复旧文件，个人配置不参与替换。
- 后台线程复用连接，字段结构缓存五分钟；配置变化或请求失败后重新检查，手动测试连接始终读取最新结构。
- Recent 翻页补齐最多 100 条有效记录，最多读取 10 页并防止重复游标循环。
- Mac 使用系统字体和 PingFang 中文回退，Windows 字体保持不变。
- Windows setup stages and validates the new app, backs up old program files, and restores them if replacement fails.
- Worker-local connection reuse and a five-minute schema cache reduce repeated requests; configuration changes and failures invalidate cached checks.
- Recent reads additional pages to fill valid history, with a ten-page safety limit and repeated-cursor protection.
- macOS uses system fonts with PingFang fallback; Windows fonts remain unchanged.

### v1.5.6

- 历史词条右键菜单新增“重新导入此词”和中英文用途说明，保留原有点击跳转方式。
- 导入过程中禁止重复触发重新导入；复用现有的笔记保护与更新流程。
- History context menus now offer reimport and bilingual help while preserving normal click navigation.
- Reimport uses the existing note-preserving import flow and cannot be triggered while an import is running.

### v1.5.5

- 升级时自动沿用并锁定原安装目录，避免误装出两份软件。
- 安装器会显示旧版到新版的升级提示，并在软件仍运行或文件无法替换时明确中止。
- Existing installations now keep their registered folder, preventing accidental side-by-side copies during an update.
- Setup identifies the version being upgraded and stops clearly if the app is still running or replacement fails.

### v1.5.4

- 调整中文分区标题的字重与顶部留白，让“关于与更新”等标题显示更自然。
- Refined Chinese section headings with a lighter weight and extra top breathing room for cleaner rendering.

### v1.5.3

- 设置新增当前版本、手动检查更新、下载进度和校验后安装入口。
- Windows 和 Apple 芯片 Mac 使用同一版本源，并通过同一流程构建；两份安装包及校验文件齐全后才允许发布。
- 下载失败、校验失败或启动安装失败均提供中英文提示；不会自动下载或静默安装。
- Settings now shows the installed version, manual checks, download progress and verified installer actions.
- Windows and Apple silicon macOS share version metadata and a gated, joint release workflow.
- Downloads and installation remain user-controlled, with localized network, integrity and launch errors.


### 简体中文

- Windows 排查：修复配置文件被占用或不可写时的未处理错误；Notion Token 和数据库地址整组保存，失败时保留原文件，并显示中英文提示。
- 修复 Windows 安装包校验文件生成失败却报告构建成功的问题。

- 正式发布 macOS ARM64 版，支持 M1、M2、M3 和 M4 Mac，并已通过 M3 MacBook 实机测试。
- 修复旧 Recent 同步覆盖刚导入记录的问题；过时结果不再写入缓存，并补一次同步。
- `Added Date` 改为 UTC 精确时间；旧日期记录保持兼容。
- 缓存保存失败会明确提示并保留当前记录，不再假报同步成功。
- 修正 Mac 首次打开说明，说明临时签名、安全设置和真实设备验证限制。
- “最近导入”现在通过 Notion 在 Windows 和 Mac 之间同步，并在同步失败时保留本机缓存。
- 重复导入会刷新 `Added Date`，同时继续保留用户在管理区域外添加的个人笔记。

### English

- Windows audit: handle locked or unwritable settings files; save Notion credentials together atomically, preserve the previous file on failure, and show localized errors.
- Fix installer builds reporting success when checksum generation fails.

- Officially released the macOS ARM64 build for M1, M2, M3, and M4 Macs after real-device testing on an M3 MacBook.
- Discard stale Recent results before cache writes and schedule a follow-up sync after imports.
- Store precise UTC import timestamps while retaining compatibility with date-only records.
- Report cache write failures without discarding the currently displayed history.
- Clarify Mac first-launch security steps, ad-hoc signing, and real-device test limitations.
- Recent imports now sync through Notion across Windows and Mac, with a local cache when synchronization fails.
- Repeat imports refresh `Added Date` while continuing to preserve personal notes outside the managed section.

## v1.5.2 — 2026-09-08 (Windows and macOS)

### 简体中文

- 正式发布 Windows 安装包和 macOS Apple 芯片 DMG；Mac 版已通过 M3 实机测试。
- 最近导入支持搜索及通过 Notion 同步；丢弃过时同步结果，避免覆盖刚导入的单词。
- 新导入和重复导入记录精确 UTC 时间；旧日期记录保持兼容，但不能恢复过去未记录的时间。
- 本地历史保存失败会提示并保留当前显示的记录。
- 配置写入失败时保留原文件，Token 和数据库地址整组保存。
- 修复安装包校验生成失败却报告成功的问题。安装更新保留个人配置和历史。

### English

- Windows maintenance release plus the official macOS Apple silicon DMG, tested on an M3 MacBook.
- Search and Notion-backed Recent sync; discard stale responses instead of overwriting newly imported words.
- Store precise UTC timestamps for new and repeat imports; legacy date-only records remain readable.
- Report local history write failures while preserving currently displayed records.
- Preserve settings on write failure and save Notion credentials together.
- Fail installer builds correctly when checksum generation fails. Updates preserve personal settings and history.

## v1.5.1 — 2026-08-01

### 简体中文

- 修复最小窗口下设置页控件重叠，内容改为纵向滚动且不会横向裁切。
- 修复切换中英文或刷新历史时窗口自动变大的问题。
- 修复导入页英文长标题被裁切，标题和副标题现在会自动换行。
- 修复“最近导入”列表第一行缺少上边框的问题。

### English

- Fixed overlapping Settings controls at the minimum window size by adding vertical scrolling without horizontal clipping.
- Stopped language changes and history refreshes from automatically enlarging the window.
- Fixed clipped long English headings on the Import page by allowing titles and subtitles to wrap.
- Restored the missing top border on the first Recent item.

## v1.5.0 — 2026-07-31

### 简体中文

- 全新侧边栏布局：导入、最近导入和设置页面更清晰，点击左上角的应用名称可随时回到导入页。
- 导入页保留最近 5 个单词；“最近导入”页最多保存并滚动查看 100 个本机历史记录。
- 设置页重新分组，Notion 连接、使用偏好和帮助更容易找到。

### English

- New sidebar layout with clear Import, Recent, and Settings pages; click the app name to return to Import from anywhere.
- The Import page keeps five recent words, while the Recent page stores and scrolls through up to 100 local history items.
- Settings are now grouped into Notion connection, preferences, and help.

## v1.4.8 — 2026-07-31

### 简体中文

- 修复重复导入已有单词时，Notion 后续字段更新失败可能留下新的重复 Oxford 内容的问题；个人笔记仍会保留。
- 在“设置”中新增“显示导入性能详情”（默认关闭），可显示 Oxford 查询、Notion 检查、保存和总耗时。
- 修复关闭软件时后台版本检查偶尔产生的线程提示。

### English

- Fixed a rare repeat-import failure path that could leave a duplicate new Oxford section when a later Notion property update failed; personal notes remain preserved.
- Added an optional, off-by-default import performance display for Oxford lookup, Notion check, save, and total time.
- Fixed an occasional background update-check signal warning during application shutdown.

## v1.4.7 — 2026-07-28

### 简体中文

- 新导入的历史记录会保存 Oxford 实际解析到的最终词条地址。
- 点击“最近导入”并选择 Oxford 时，会直接打开最终词条页面，减少搜索跳转造成的临时错误。
- `emitted` 等词形变化会打开 Oxford 返回的实际原型词条，例如 `emit`。
- 旧历史记录保持兼容：没有最终地址时仍使用原来的 Oxford 搜索方式。

### English

- Newly imported history items now save Oxford's resolved entry URL.
- Recent imports set to Oxford open the final entry directly, avoiding the extra search redirect that can fail temporarily.
- Inflected forms such as `emitted` open the canonical entry returned by Oxford, such as `emit`.
- Existing history remains compatible and falls back to Oxford search when no resolved URL is available.

## v1.4.6 — 2026-07-21

### 简体中文

- 在“设置”中新增“最近导入打开方式”，可以选择 Notion 或 Oxford Learner's Dictionaries。
- 选择会立即应用到以前和以后导入的记录，无需迁移历史数据。
- 导入成功后的主按钮仍然打开刚创建或更新的 Notion 页面。
- 修复英文成功提示换行后，最近导入列表与底部说明发生重叠或裁切的问题。

### English

- Added a Settings preference for opening recent imports in Notion or Oxford Learner's Dictionaries.
- The choice applies immediately to both existing and future history items without migrating history data.
- The primary success action still opens the newly created or updated Notion page.
- Fixed recent-history and footer overlap caused by the English success message wrapping.

## v1.4.5 — 2026-07-17

### 简体中文

- 直接词条不存在时，使用 Oxford 官方搜索进行一次回退查询。
- 支持将 `emitted` 自动解析为 `emit`、将 `predisposed` 自动解析为 `predispose` 等 Oxford 能识别的词形变化。
- 原本可直接查询的词仍只请求一次；不存在的词仍会显示友好的未找到提示。
- 不在本地猜测或裁剪词尾，原形匹配结果完全由 Oxford 官方搜索决定。

### English

- Added a single Oxford search fallback when a direct dictionary entry does not exist.
- Inflected forms recognized by Oxford, such as `emitted` → `emit` and `predisposed` → `predispose`, now import their canonical entries.
- Direct entries still use one request, while genuinely missing words retain the friendly not-found message.
- The app does not guess stems locally; canonical matching is determined by Oxford's official search.

## v1.4.4 — 2026-07-16

### 简体中文

- 修复导入成功后，“在 Notion 中打开”按钮出现并再次压缩最近导入列表的问题。
- 默认及最小窗口高度调整为 600 像素，正常导入过程中窗口保持稳定，不会来回改变大小。
- 保留按内容自动增高作为极少数额外提示同时出现时的兜底，避免未来再次裁切。
- 新增成功状态下两行历史记录保持完整且窗口高度稳定的界面回归测试。

### English

- Fixed recent imports being compressed again when the Open in Notion button appears after a successful import.
- Set the default and minimum window height to 600 pixels so normal imports do not resize the window.
- Kept content-aware growth only as a fallback when multiple optional notices appear at once.
- Added a GUI regression test covering stable window height and two complete history rows in the success state.

## v1.4.3 — 2026-07-16

### 简体中文

- 为“最近导入”第二行增加明确的 8 像素底部安全留白，避免按钮边框被裁切。
- 将窗口默认高度和最小高度调整为 560 像素，以适应 Windows 实际字体与显示缩放。
- 新增界面回归测试，要求最小窗口下仍保留底部安全距离。

### English

- Added an explicit 8-pixel bottom safety margin below the second recent-import row so button borders are not clipped.
- Increased the default and minimum window height to 560 pixels for real Windows font and display scaling.
- Added a GUI regression test that requires bottom clearance at the minimum window size.

## v1.4.2 — 2026-07-16

### 简体中文

- 修复“最近导入”出现第二行时，最小窗口高度下按钮被底部裁切的问题。
- 隐藏“打开 Notion”和更新提醒时，其对应空白区域现在会一起隐藏，为历史记录保留完整空间。
- 窗口最小高度增加少量安全余量，以适应 Windows 字体和显示缩放差异。

### English

- Fixed the second row of recent imports being clipped at the minimum window height.
- Hidden Open Notion and update controls no longer leave unused spacing behind, preserving room for import history.
- Added a small minimum-height safety margin for Windows font and display-scaling differences.

## v1.4.1 — 2026-07-14

### 简体中文

- 修复重复导入时可能删除用户私人 Notion 笔记的问题。
- Oxford 正文现在位于 `Oxford content — managed by Oxford to Notion` 管理区域中；程序以后只更新这个区域。
- 旧版本页面第一次重新导入时保留全部旧正文，并新增安全管理区域。Oxford 内容可能暂时重复，但用户笔记不会被程序猜测或删除。
- 更新管理区域时先完整写入新内容，成功后才删除旧管理区域，降低网络中断造成内容丢失的风险。
- 修复配置测试期间修改 Token 或数据库后，旧测试结果仍可能显示成功的问题。
- 改进 Notion 断网、DNS、代理和非标准 HTTP 错误提示。
- 固定经过验证的 `notion-client 2.7.0` 依赖版本。

### English

- Fixed repeat imports potentially deleting personal notes in the Notion page body.
- Oxford content now lives inside an `Oxford content — managed by Oxford to Notion` section; future imports replace only that section.
- The first repeat import of a legacy page preserves every old body block and adds the safe managed section. Oxford content may temporarily appear twice, but the app never guesses which legacy blocks are personal notes.
- Managed content is fully written before an older managed section is removed, reducing data-loss risk during network failures.
- Fixed stale connection-test results being accepted after the Token or database value changed.
- Improved friendly handling for Notion connection, DNS, proxy, and non-standard HTTP failures.
- Pinned the verified `notion-client 2.7.0` dependency.
