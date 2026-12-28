# dy收藏表情导出工具 v1.4.1

一个 Windows / macOS 桌面小工具：用本程序打开的浏览器扫码登录dy，自动进入**消息 → 聊天 → 表情图标 → 爱心收藏**并收集表情，先弹出带缩略图的勾选清单，由你决定导出哪几个；只把勾选的表情转换成适合在wx / QQ 中作为自定义表情发送的 GIF 或 PNG，并可按画质优先、体积优先或自定义策略适配单文件体积上限。

> 适合个人备份自己聊天表情里的爱心收藏。不是dy官方产品，不调用官方开放接口；页面结构变动时保留了手动兜底，可手动打开聊天与表情面板。

## 使用边界与风险提示

- **仅用于个人备份**：只导出你本账号已经收集到的爱心表情，供个人欣赏、学习或备份。不要公开传播、出售、出租导出文件，也不要批量收集或分发他人的表情作品；表情的著作权可能属于原作者或其他权利人，个人使用不当然等于可以公开传播。
- **非官方自动化工具**：本程序用自动化浏览器点击dy页面，不是dy官方产品。dy的用户协议等平台规则限制自动化程序、插件或抓取行为；使用本工具**可能违反平台规则并带来账号被限制等风险**，请自行判断是否使用。平台规则以官方最新文本为准。
- **不绕过限制**：本工具不绕过验证码、不收集密码、不上传 Cookie、不自动发送消息，也不会操作wx或QQ。请勿改造用于批量抓取、骚扰、绕过风控、商业转售或干扰平台运行。
- **非法律意见**：本说明只是风险提示，不构成法律意见；若用于商业用途或大规模分发，请先咨询专业律师。

## v1.4.1 改了什么

- 修正缩略图勾选清单中「导出所选（N 个）」按钮的配色：文字改为深色、底色改为白色；按钮形状、位置和功能不变。未勾选时的禁用态同样是白底灰色提示文字。

## v1.4.0 改了什么

- **重做压缩策略**：单文件大小上限现在只是上限，不是压缩目标。默认「**画质优先**」：小图不再为了接近上限而被强行放大或压坏；GIF 保留原图尺寸、帧数和最高 256 色，只有单个文件超过上限时才缩小画面，**不抽帧、不额外降色**。
- 新增「**体积优先**」：GIF 从 240 px 工作边长开始，若超过上限会自动缩小、抽帧、降低颜色数，尽量压进上限。新增「**自定义**」：可分别勾选是否允许缩小画面、抽帧、降低颜色数；只在文件超过上限时生效。三个策略都会保存。
- 若按当前策略尽力后仍超过上限，界面、`导出说明.txt` 和 `manifest.json` 都会如实显示数量与原因，不会为了凑上限继续把画质压到不可接受。默认单文件上限改为 **8 MB**（只是上限，不代表会主动压到 8 MB）。
- 新增**检查更新**：启动后会后台读取 GitHub 最新 Release；有更新时弹出询问，并只打开 GitHub Release 页面，不自动下载或安装。界面无更新时按钮仍为「检查更新」；检查失败不影响导出。
- 缩略图勾选清单中的类型提示文字改为黑色，按钮、背景和其他配色保持不变。
- 同步更新内置自检、单元测试、使用说明，并重新打包 Windows / macOS 产物。

## v1.3.0 改了什么

- 新增 **macOS 桌面版**，分别提供 Apple Silicon（`arm64`）与 Intel（`x64`）的 `DyEmojiExporter.app`；首次打开可能需要右键确认，详见下方系统要求。
- macOS 上自动选择系统自带的中文字体，点击「打开文件夹」使用 Finder，支持 `Command+Enter` 快捷键，并适配选择清单的触控板/滚轮滚动；登录数据保存到 macOS 标准应用数据目录。
- 浏览器启动逻辑自动区分系统：Windows 仍优先 Edge 再 Chrome；macOS 优先 Chrome 再 Edge，仍然使用本机已安装的浏览器，不捆绑浏览器内核。
- 新增 macOS 构建脚本（`tools/build_macos.sh`）、GitHub Actions 双架构构建流程（`.github/workflows/build-macos.yml`）与跨平台测试。Windows 版本仍是同一个工具，导出流程没有改变。

## v1.2.0 改了什么

- 说明里的「打开聊天、点击表情图标」不再需要手动：登录后程序会进入消息页，**自动点开消息列表里第一个可见聊天，再自动点击输入框旁的表情（笑脸）图标，最后自动切到爱心收藏标签**。如果消息页已经自动打开了某个聊天，就直接使用当前聊天。
- 自动操作只针对本程序自己打开的浏览器窗口，只点会话、笑脸图标、爱心标签并滚动列表；**不会点击发送按钮，不会输入或发送消息，不会操作wx / QQ 或其他程序**。
- 如果页面加载慢或dy改版，日志会提示手动方法；手动打开任意聊天和表情面板的兜底仍然可用。勾选清单、只导出所选、GIF/PNG 转换、取消清理和打包流程不变。
- 内置自检和新增的无头浏览器测试用模拟聊天页面验证：自动打开首个聊天 → 自动点笑脸 → 自动切爱心标签 → 收集，且发送按钮点击数为 0；已重新打包并更新说明。

## v1.1.0 改了什么

- 目标改为聊天会话里的 **爱心收藏表情**（不是个人主页的收藏列表）。
- 新增**缩略图勾选窗口**：默认不勾选，可逐个勾选、全选或清空选择；只有勾选的才会保存、转换和打包。
- 界面流程增加到 5 步：扫码登录 → 自动打开聊天表情 → 选择表情 → 转换格式 → 打包完成。
- 模板、界面自检、单元测试、使用说明同步更新，并重新打包 exe。

## 直接使用

1. 从 [GitHub Releases v1.4.1](https://github.com/beichen23/dy-chat-emoji-exporter/releases/tag/v1.4.1) 下载对应压缩包：
   - **Windows**：`dy_emoji_exporter_v1.4.1_windows_x64.zip`，解压后运行 `DyEmojiExporter.exe`。
   - **macOS Apple Silicon**：`dy_emoji_exporter_v1.4.1_macos_arm64.zip`，解压后打开 `DyEmojiExporter.app`。
   - **macOS Intel**：`dy_emoji_exporter_v1.4.1_macos_x64.zip`，解压后打开 `DyEmojiExporter.app`。
   也可以按下方「源码与重新构建」在本机构建。
2. 默认保存位置是 `图片\DyEmojiExporter`，可点「选择…」修改；单文件上限可选 1 / 2 / 4.5 / 8 MB，默认 `上限 8 MB（推荐）`，压缩策略默认「画质优先（推荐）」。
3. 点「一键开始导出」。程序会打开一个专用的 Microsoft Edge / Google Chrome 浏览器窗口（Windows 优先 Edge，macOS 优先 Chrome）。
4. 首次使用：在浏览器窗口里用dy App 扫码登录。登录状态会保存在本机，以后直接复用。
5. 登录后程序会进入dy消息页，并**自动打开消息列表里的第一个聊天，再点击输入框旁的表情（笑脸）图标，随后自动切到爱心收藏标签**。这一步不需要你手动点聊天或表情图标。若页面加载较慢或自动动作没有成功，日志会在几秒后提示；这时也可以自己点开任意聊天和表情图标，程序仍会继续自动切爱心标签、读取收藏。
6. 程序自动滚动读完整份爱心收藏，并生成缩略图清单。此时会弹出**「选择要导出的表情」**窗口：可以点左边的复选框、点图片，或用「全选」「清空选择」。确认后点**「导出所选（N 个）」**；没勾选的表情不会出现在导出结果里。关闭这个窗口或点「取消」，本次导出会取消并清理。
7. 程序转换已选表情、写入清单并打包 ZIP。界面会显示进度、成功 / 失败数量，完成后可点「打开本次发送用文件夹」。

运行期间请勿关闭弹出的浏览器窗口。程序不操控wx或 QQ，也不读取其他程序；转换好的文件需要你自己在wx / QQ 中发送或添加。

### 系统要求

- Windows 10 / 11（64 位）
- macOS Apple Silicon 或 Intel（已在 GitHub Actions 的 macOS 15 runner 构建与自检；更旧的 macOS 版本未实测）
- 本机装有 Microsoft Edge 或 Google Chrome（macOS 不支持 Safari；程序使用系统浏览器，不在应用内另装浏览器内核）
- 可访问dy的网络、一个可正常登录的dy账号

这是未做商业代码签名的构建。Windows 首次运行可能显示 SmartScreen 提示，确认文件来源可信后再选择「更多信息 → 仍要运行」。macOS 首次打开可能提示无法验证开发者：请在 Finder 中右键应用 →「打开」；若仍被拦截，可到「系统设置 → 隐私与安全性」点「仍要打开」。若提示应用已损坏，可先确认文件来自本仓库 Releases，再在终端执行 `xattr -dr com.apple.quarantine DyEmojiExporter.app`。本项目没有 Apple Developer ID 签名与公证。

## 勾选与导出规则

- 表情缩略图清单会在自动滚动读取完成后出现，**默认一个都不勾选**，避免误导出全部。
- 勾选后才可点「导出所选（N 个）」；「全选」用于明确选择全部。
- 未勾选的表情不会保存、转换或打包。为生成缩略图，程序会在内存里临时读取每张图；未勾选内容不会写入导出文件夹，并在清单关闭后被释放。
- 如果某个表情的缩略图生成失败，清单里会显示占位图和「预览失败 · 仍可勾选」；仍可勾选它，导出时会再次下载并尝试转换。
- 取消勾选窗口后不会生成导出文件夹。

## 导出结果

每次导出会在保存位置下新建 `dy收藏表情_yyyyMMdd_HHmmss` 文件夹（若重名会加序号），并同时生成同名 `.zip`。文件夹只包含你勾选的表情：

```
dy收藏表情_yyyyMMdd_HHmmss/
├─ 发送用/         已选表情转换后的 GIF（动态）或 PNG（静态），用于wx / QQ
├─ 原图备份/       已选表情下载到的原始文件，多为 WebP，原样保留，未做修改
├─ manifest.json   每个已选表情的来源、尺寸、帧数、体积、状态、备注，以及 found / selected / not_selected 数量
└─ 导出说明.txt    本次统计、转换方式与失败明细
```

- 只导出 `发送用/` 中文件即可作为表情使用；`原图备份/` 留作重新转换。
- `manifest.json` 的 `found` 是爱心收藏总数，`selected` 是你勾选的数量，`not_selected` 是未勾选数量；`items` 只记录已选表情的转换结果。
- 单个已选表情下载或转换失败不会中断整批，失败原因会写入 `导出说明.txt` 和 `manifest.json`。
- 如果 ZIP 打包失败，文件夹里的结果仍会保留，界面和清单中会给出提示。
- 导出过程中点「取消」：程序关闭专用浏览器，并清理本次尚未完成的文件夹和 ZIP。

## 转换规则

- **动态 WebP / GIF → GIF**：保留帧顺序、每帧时长、循环和透明背景。
- **静态图片 → PNG**：保留透明背景；原始尺寸过大时才会缩小。
- **画质优先（默认）**：上限只是上限。文件本来没超限就保留原尺寸、帧和颜色，不做无意义压缩；GIF 超过上限时只缩小画面，不抽帧、不额外降色（GIF 格式最多 256 色）。如果缩到允许的最低档仍超限，会保留较高画质并明确标记超限。
- **体积优先**：GIF 从最长边 240 px 起处理；超过上限时允许缩小画面、抽帧、降色，尽量压到上限以内。适合优先追求小体积的场景。
- **自定义**：可分别决定是否允许缩小画面、抽帧、降低颜色数；这些动作只在文件超过上限时触发。全部关闭时只转换格式，不为了体积额外牺牲画质。
- 转换后会读回文件并报告实际体积、尺寸、帧数、颜色数和调整说明。不同wx / QQ 版本、平台对大小、尺寸、帧数的限制不同；上限只是本工具的上限，不是发送成功的保证。想更小可改选 `上限 1 MB`，或切换到「体积优先」后重新导出。
- 支持 Pillow 能解码的常见图片；如果某个已选表情返回的是不支持的格式或非图片，会作为单项失败记录，其他项继续。

## 登录凭据与本机文件

- 登录 Cookie 保存在专用浏览器配置中：Windows 为 `%LOCALAPPDATA%\DyEmojiExporter\browser-profile`，macOS 为 `~/Library/Application Support/DyEmojiExporter/browser-profile`；界面设置保存在同目录的 `settings.json`。
- 工具不会在聊天、日志中输出 Cookie，也不会把 Cookie 上传到作者服务器；下载图片仅发送到dy的图片地址，转换和打包全部在本机完成。
- 在共用电脑上，导出结束后可关闭程序并删除上述 `browser-profile` 文件夹来退出登录状态，下次需重新扫码。
- 不需要提供dy密码，也不要把浏览器配置目录发给别人。

## 常见问题

**没有弹出浏览器 / 提示找不到浏览器**：请先安装 Microsoft Edge 或 Google Chrome 再重开程序；macOS 不支持 Safari。

**浏览器跳转到验证码页**：在浏览器窗口内按页面提示完成验证，验证通过后程序会继续检测登录状态。若登录过期，会要求重新扫码。

**没有检测到爱心收藏面板 / 没有自动打开聊天表情**：通常等几秒让页面加载即可；程序会自动点开第一个聊天和笑脸图标。若长时间没成功，请确认已登录dy，也可以手动在程序打开的浏览器中进入任意聊天，点击输入框旁的笑脸图标；程序会继续自动点爱心标签，若没切过去，手动点一下爱心图标。爱心收藏为空时，程序会提示先收藏几个再重试。

**找不到「选择要导出的表情」窗口**：它可能在主窗口后面或任务栏中，点击任务栏里的程序图标即可。若仍无窗口，查看界面日志是否提示浏览器窗口被关闭或网络错误。

**登录一直没成功**：确认是用dy App 扫码，而不是其他账号；可等待二维码刷新或重开程序。登录窗口最长等待约 20 分钟。

**转换后文件超过上限**：看 `manifest.json` 中该文件的 `ready.note`、`within_limit`，以及 `导出说明.txt`。默认「画质优先」不会为了达标而抽帧或额外降色，所以可能宁可超限也保留画质；如果更希望尽量不超过上限，可切换「体积优先」或在「自定义」中启用抽帧、降低颜色数，或改小上限后重新导出。

**wx / QQ 添加表情后不动或体积不符合要求**：先确认发送的是 `发送用/` 里对应的 GIF/PNG 文件，而不是原图 WebP。不同版本客户端对大小、尺寸和帧数限制不同，可改选较小上限重新导出。

## 源码与重新构建

在仓库根目录执行以下命令（`.venv`、下载的浏览器驱动和构建产物不会提交到 Git）：

- `main.py`：程序入口、DPI 设置、`--self-test` 自检入口。
- `exporter/paths.py`：Windows / macOS 默认保存位置、数据位置、资源路径，以及用系统文件管理器打开文件夹。
- `exporter/dy.py`：Playwright 启动系统 Chrome / Edge（按平台选择）、扫码登录等待、打开dy消息页、自动打开首个聊天并点击表情（笑脸）图标（失败时保留手动兜底）、自动切换到爱心收藏标签、自动滚动收集图片 URL。
- `exporter/converter.py`：WebP / GIF 解码、GIF 编码、透明通道处理、三种体积压缩策略。
- `exporter/updater.py`：只读读取 GitHub 最新 Release 并比较版本，不下载、不安装更新。
- `exporter/pipeline.py`：下载、预览缩略图、选择闸门（`SelectionGate`）、只转换已选、逐项记录、报告、ZIP 打包、取消清理。
- `exporter/gui.py`：Tkinter 界面、后台线程、状态显示、表情缩略图勾选窗口。
- `tests/test_mock_pipeline.py`：不联网的模拟流程测试（成功、单项失败、只转换选中子集、拒绝选择、取消清理、界面状态、勾选传值与压缩策略写入）。
- `tests/test_compression_policies.py`：用合成噪点图验证画质优先只缩尺寸、体积优先可抽帧降色、自定义开关、静态 PNG 与策略归一化。
- `tests/test_updater.py`：离线验证版本解析、更新判断、非法响应和网络失败处理。
- `tests/test_updater_gui.py`：验证压缩设置保存，以及发现更新时的提示和“只打开 Release 页面、不自动安装”。
- `tests/test_chat_ui_automation.py`：用模拟dy聊天界面的无头浏览器测试，验证自动打开首个聊天 → 点击笑脸 → 切换爱心标签，以及手动兜底和 JS 事件兜底；并确认发送按钮从未被点击。
- `tests/test_platform.py`：Windows / macOS 的数据目录、浏览器优先级与打开文件夹行为测试。
- `assets/app.ico`、`assets/app.icns`、`assets/app.png`：应用图标（`tools/make_icon.py` 生成）。
- `LICENSE`、`licenses/`、`THIRD_PARTY_NOTICES.txt`：本项目许可证原文和第三方组件许可声明。
- `tools/make_test_fixtures.py`：用 Pillow 自绘生成 `tests/fixtures/` 下的合成测试图（不含平台表情或第三方作品）。
- `tools/package_release.py`：按平台把构建产物、使用说明、许可证与第三方声明打包到 `release/dy_emoji_exporter_v<版本>_<平台>_<架构>.zip` 并生成校验值。
- `tools/build_macos.sh`：在 macOS 上安装/构建 `.app`、写入版本和图标、临时签名、验证架构并做应用内自检；`.github/workflows/build-macos.yml` 在 macOS 15 Apple Silicon 与 Intel runner 上运行它并上传产物。
- `tools/gui_preview.py`：开发时用 Pillow ImageGrab 保存窗口预览图（支持 ready / selection / done）。
- `tools/live_probe.py`：开发诊断脚本；用临时浏览器配置访问公开首页与登录弹窗，不扫码。

本机开发环境为项目内 `.venv`（不提交；Python 3.12.14，Pillow 12.3.0，Playwright 1.66.1，PyInstaller 6.22.3）。源码运行与测试：

```powershell
cd C:\path\to\dy-chat-emoji-exporter
.\.venv\Scripts\python.exe -X utf8 main.py
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 main.py --self-test "$env:TEMP\dy_selftest.json"
```

`--self-test` 会检查：脚本自绘的合成透明动图分别按「画质优先」和「体积优先」转 GIF、Tkinter 主窗口与勾选清单能否创建、打包后的 Playwright 能否启动本机无头 Chrome/Edge 并在模拟页面中自动打开首个聊天、点击笑脸图标、切换到爱心标签、收集 2 个表情。Windows 下打包单文件（需在项目根目录执行，`--add-data` 使用绝对路径）：

```powershell
$root = (Get-Location).Path
.\.venv\Scripts\python.exe -X utf8 -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name DyEmojiExporter --icon "$root\assets\app.ico" `
  --add-data "$root\assets;assets" --collect-all playwright --collect-all PIL `
  --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" "$root\main.py"
Start-Process -Wait -FilePath ".\dist\DyEmojiExporter.exe" -ArgumentList @('--self-test', "$env:TEMP\dy_selftest_exe.json")
```

构建环境与最终 exe 仅在本机生成，不需要管理员权限，也不会修改系统 Python。

macOS 上需要 Python 3.12、Xcode Command Line Tools 中的 `codesign`，以及本机安装的 Google Chrome 或 Microsoft Edge。安装依赖后执行构建脚本（默认按当前机器架构生成 arm64 或 x64）：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
bash tools/build_macos.sh
```

脚本会在 `dist/DyEmojiExporter.app` 生成应用，做 ad-hoc 签名并运行应用内自检，最终把 zip 放到 `release/`。推送本仓库后，可在 GitHub 的 **Actions → Build macOS app → Run workflow** 手动构建；`dy-macos-arm64` 与 `dy-macos-x64` 各会上传一个包含压缩包的 artifact。构建由 GitHub 提供，不需要 Mac 本机；仓库的 Actions 使用手册触发的 `workflow_dispatch`，不会自动发布 Release。

## 已验证范围与限制

- 仓库现在只附带 `tools/make_test_fixtures.py` 自绘的合成测试图。已用合成图和历史开发期本地样张验证动态 WebP 转 GIF、透明背景、静态 PNG、缩放 / 抽帧后体积满足上限；公开仓库不包含平台表情原图或真实收藏截图。
- 已对照dy当前聊天前端（IM 模块）确认：爱心收藏标签为 `Custom`，接口使用 `/aweme/v1/web/im/resource/list/aggregation/` 和 `scenes=CUSTOM_STICKER_PAGE`，图片位于 `.emojiEmojiItememojiItem` 卡片里，滚动容器为 `.componentsemojitabPanel`。
- 已用无登录的实时浏览器探测访问dy公开页面与登录弹窗；无登录状态无法取得任何人的聊天表情列表。
- 已用模拟聊天页面验证：聊天行按 `mousedown` 选择、`msg-input` 内笑脸图标点击、首个聊天自动打开、点击笑脸、自动切换爱心标签并滚动收集；离线单元测试覆盖选择子集、未选不导出、取消清理、GUI 勾选交接；对重新打包后的 exe 做内建自检（转换 + 窗口 + 打包后的 Playwright 浏览器）。
- v1.4.0 在 Windows 上通过新增压缩策略 / 更新检查 / GUI 测试、重新打包并做 exe 内建自检；macOS arm64 / x64 产物由 GitHub Actions 在真实的 macOS runner 上构建并完成应用内自检，不要求 Mac 本机。两平台均为临时签名，未做 Apple 公证。
- v1.4.1 修正「导出所选」按钮文字和底色，并修复慢速环境下对话 / 笑脸点击超时后可能重复点击的问题；通过 35 项测试、Windows 自检与 macOS 双架构 CI 重新构建发布。
- 更新检查仅请求 GitHub 公开 Release API 比较版本；头像、仓库或发布正文不会上传，也不会自动下载或安装任何文件。检查失败时静默忽略，不阻塞导出。提示中的“打开 GitHub Release 页面”由用户确认后才调用系统浏览器。
- **真实账号扫码登录、真实聊天爱心收藏列表的线上导出无法在无人值守的构建环境中代你完成**。聊天列表、会话行、消息输入框和笑脸图标的 DOM 结构来自当前dy线上前端包（IM build 1.0.0.1367）；如果登录后页面改版、自动打开聊天或表情失败，请按界面提示手动点开任意聊天和笑脸图标、手动点爱心标签。若仍异常，把界面日志里的错误信息发来再修。

## 许可证

本项目的源码、文档与自制图标采用 **PolyForm Noncommercial License 1.0.0**，版权归 **beichen23** 所有。你可以在遵守许可证的前提下将其用于个人学习、研究、实验、业余项目等非商业用途，也可以修改和分发；**不得用于商业用途或转售**。

- 完整条款、定义与免责声明以根目录 [`LICENSE`](LICENSE) 的英文原文为准：<https://polyformproject.org/licenses/noncommercial/1.0.0>。
- `Required Notice: Copyright (c) 2026 beichen23 (https://github.com/beichen23)`
- 这是“源码公开（source-available）”许可，不是 OSI 认可的开源许可证。
- 本许可证仅覆盖项目作者有权许可的代码、文档与自制图标；不改变dy、wx、QQ 服务条款，也不授予你对收藏表情原图或第三方商标的任何额外权利。本项目与dy、wx及其关联公司无隶属、合作或背书关系。
- `tests/fixtures/` 的 4 个示例图由 `tools/make_test_fixtures.py` 使用 Pillow 自绘生成（几何图形与简单表情），不含平台表情或第三方作品；它们属于本项目测试素材，按本项目的 PolyForm Noncommercial 1.0.0 许可提供。
- 程序依赖的第三方组件适用各自许可，详见 [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt) 与 `licenses/` 目录。
