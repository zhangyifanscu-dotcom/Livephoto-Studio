# LivePhoto Studio · 视频一键转实况图

LivePhoto Studio 提供 Windows、macOS 桌面版和独立的 [Android 原生应用](android/)。桌面版在这台电脑上完成视频处理，素材和成品均保存在本机。Android 版可直接在手机上使用，无需启动电脑。

- **桌面默认输出**为华为 / 荣耀动态照片 `.jpg`。小米、OPPO、vivo、三星、Pixel 或小红书用户可选择安卓 Motion Photo `.jpg`。
- **同时支持**：iOS 实况包 `.zip`（配对 `IMG_xxxx.JPG` + `IMG_xxxx.MOV`）与同结构的 `.livp`
- **桌面操作**：拖入本地视频 → 选取 0.5–6 秒片段 → 设置封面 → 生成成品 → 打开文件位置

---

## 一、快速开始

### macOS 安装与首次启动

1. 在苹果菜单的「关于本机」确认芯片。使用 Apple 芯片的 Mac 请从 [Releases](https://github.com/zhangyifanscu-dotcom/Livephoto-Studio/releases) 下载 `LivePhotoStudio-<版本>-macos-arm64.dmg`。应用声明的最低系统版本为 macOS 12.0。Intel Mac 需要 `x86_64` 包，可按下文在 Intel Mac 上自行构建。
2. 双击打开 `.dmg`，把 `LivePhotoStudio.app` 拖到 **Applications（应用程序）**，复制完成后在访达中推出磁盘映像。
3. 在「应用程序」中启动 LivePhoto Studio。它使用系统自带的 Cocoa / WebKit 和包内 FFmpeg，无需另装 Python、Homebrew 或 FFmpeg。
4. 生成后点击 **打开文件位置**，访达会选中成品。历史记录、原视频和成品默认保存在 `~/Library/Application Support/LivePhotoStudio/data/`。可在访达按 `⌘⇧G` 粘贴该路径。

**首次启动与 Gatekeeper**　本项目的自动构建未使用 Developer ID 签名，也未经过 Apple 公证。仅在确认来源可信、文件完整且提示仅涉及开发者身份或公证时，尝试右键点按应用并选择「打开」。若系统仍拦截，可在尝试启动后前往「系统设置 → 隐私与安全性」，找到该应用并选择「仍要打开」。若提示恶意软件或文件损坏，请停止并核实来源。详见 [Apple 的安全打开应用说明](https://support.apple.com/zh-cn/102445)。

### Windows 安装与启动

提供三种使用方式，任选其一：

| 方式 | 适合谁 | 启动文件 |
| --- | --- | --- |
| **安装版** | 日常使用，想要开始菜单快捷方式与标准卸载程序 | `dist\installer\LivePhotoStudio-Setup.exe` |
| **免安装绿色版** | 不想安装，或想放到 U 盘 / 其他目录直接运行 | `dist\LivePhotoStudio\LivePhotoStudio.exe` |
| **源码运行** | 开发、调试或修改代码 | `run.bat` |

三种方式启动后都是同一个本地服务 + 同一套界面：桌面端会打开原生窗口（Edge WebView2），源码方式则用默认浏览器打开。

### 方式 A：安装版（`LivePhotoStudio-Setup.exe`）

1. 双击运行 `dist\installer\LivePhotoStudio-Setup.exe`（约 47 MB，使用 Inno Setup 6 制作）；
2. 默认按当前用户安装到 `%LOCALAPPDATA%\Programs\LivePhoto Studio`，**不需要管理员权限、不会弹出 UAC**；管理员账户会在向导中选择「仅为我安装 / 为所有用户安装」，选择后者才会提权安装到 `Program Files`；
3. 安装完成后会创建开始菜单快捷方式 **LivePhoto Studio**（可选勾选创建桌面快捷方式），并在「设置 → 应用 → 已安装的应用」/ 控制面板「卸载程序」中注册标准卸载项 `LivePhoto Studio`；
4. 从开始菜单启动 **LivePhoto Studio**，稍等片刻即出现标题为 **「LivePhoto Studio — 视频转实况图」** 的原生桌面窗口（默认 1280×840，最小 960×680，带自定义同心环图标）；
5. 拖入本地视频开始制作。关闭窗口时，后台服务会自动停止。

> 静默安装 / 卸载（适合脚本或批量部署）：
>
> ```powershell
> .\LivePhotoStudio-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
> # 卸载（路径以实际安装目录为准）：
> & "$env:LOCALAPPDATA\Programs\LivePhoto Studio\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
> ```
>
> 安装向导语言：若 Inno Setup 安装目录的 `Languages\ChineseSimplified.isl` 存在则自动使用简体中文向导，否则回退为官方自带的英文 `Default.isl`（不会因缺少语言文件而编译失败）。

### 方式 B：免安装绿色版（`dist\LivePhotoStudio\`）

- 把整个 `dist\LivePhotoStudio\` 文件夹复制到任意位置，双击其中的 `LivePhotoStudio.exe` 即可；**不要只单独拷走 `.exe`**，它依赖同目录下的 `_internal\`（内含前端页面、图标与内置 FFmpeg）。
- 不需要安装 Python，也不依赖 `.venv` 或系统 FFmpeg / ffprobe；整个文件夹约 149 MB（其中内置 FFmpeg 约 100 MB）。
- 运行时数据默认保存在 `%LOCALAPPDATA%\LivePhotoStudio\data`（`uploads/`、`outputs/`、`tmp/`、`history.json`、`app.log`），所以即使放在 `Program Files` 等只读目录也能正常使用；可用环境变量 `LIVEPHOTO_DATA_DIR` 改到别处（相对路径以 exe 所在目录为基准）。
- 支持命令行参数：
  - `LivePhotoStudio.exe --port 8770`：指定首选端口（默认 `8765`，被占用时自动回退到后续 10 个端口）；
  - `LivePhotoStudio.exe --smoke-test`：无界面自检，详见下文「[十、桌面版构建与重新打包](#十桌面版构建与重新打包从源码)」。

### 桌面窗口与本机服务

- 桌面版由 **pywebview + Microsoft Edge WebView2** 承载界面（Windows 11 已自带 WebView2 Runtime；较旧的 Windows 10 如缺失请先安装 WebView2 Runtime）。
- Uvicorn 仅监听本机回环地址 `127.0.0.1`，无需配置入站防火墙规则。默认端口为 `8765`，如果已被占用，桌面版会依次尝试 `8766–8775`。
- 窗口关闭时 Uvicorn 会干净退出（无僵尸进程）；运行日志写入数据目录下的 `app.log`（滚动保留最近约 2 MB）。

### 方式 C：源码运行（`run.bat`，开发 / 调试）

双击项目目录下的 [`run.bat`](run.bat)。脚本会自动完成：

1. 在项目内创建 / 使用本地虚拟环境 `.venv`（Python 3.12）；
2. 首次运行或 `requirements.txt` 变化时自动安装依赖；
3. 在命令行打印本机地址，启动 Uvicorn 服务（默认监听 `127.0.0.1:8765`）。
4. 约 2 秒后自动用默认浏览器打开 `http://127.0.0.1:8765/`。

> 保持命令行窗口开启；按 `Ctrl+C` 或关闭窗口即可停止服务。调试时可用 `run.bat --no-browser` 跳过自动打开浏览器。源码模式下若 `8765` 被占用会直接提示（可设置环境变量 `LIVE_PHOTO_PORT` 换端口），不会自动回退；运行时数据保存在项目下的 `data/`。
>
> 也可以运行 `.venv\Scripts\python.exe desktop_app.py` 以原生窗口方式调试（同样支持 `--port` 与 `--smoke-test`）。

手动启动（只用浏览器，不开原生窗口）：

```powershell
# 在项目根目录 live-photo-studio 下执行
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 8765
```

如果 `.venv` 还不存在：

```powershell
& 'C:\Users\zhang\AppData\Local\Programs\Python\Python312\python.exe' -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 在 Android 手机上制作或查看实况图

- **视频在手机上**时，直接使用独立的 [Android 原生应用](android/)。Windows 安装包只包含电脑端。
- **成品在电脑上**时，点击「打开文件位置」，通过 USB 将生成的 `.jpg` 原文件复制到手机的 `DCIM/Camera/` 目录，再用系统相册打开。压缩或重新保存图片可能会丢失视频。

---

## 二、页面使用说明

### 1. 选择视频

- 点击「选择视频」或拖放多个视频。导入第二个视频后会显示「批量队列」。点击文件名即可单独调整剪辑范围、封面和导出设置。
- 「添加更多视频」和拖放会追加视频。「更换视频」会替换当前选中的一项。移出队列会保留已有成品。
- 「一键批量生成」按顺序处理待转换和失败的项目。单项失败时，队列会继续处理其他视频。修改已完成项目的设置后，可重新生成该项。
- 「打包下载全部 (.zip)」按队列顺序收集已完成的成品。双格式项目保留为一个独立的 ZIP。关闭窗口后队列会清空，成品仍可在转换记录中下载。
- 支持常见格式：`mp4`、`mov`、`m4v`、`mkv`、`webm`、`avi`、`3gp`、`ts`、`mts` 等（能否在网页中直接预览取决于浏览器是否支持该编码；即使不能预览，仍可设置时间并生成，封面预览由本机提取）；
- 上传时显示进度条，完成后自动读取时长、分辨率、帧率和是否有音轨。

### 2. 剪辑片段与封面

- 默认取前 **3.0 秒**。拖动时间轴两端调整起止时间，拖动紫色区域移动整个片段。片段时长限制为 **0.5–6.0 秒**。
- **循环预览片段**：开启后视频只在所选片段内播放，到达结束时间自动回到开始时间；
- **封面帧**：
  - 播放到想要的画面后点击「设为当前播放帧」；
  - 拖动「封面微调」滑块可实时预览。
  - 或点击「自定义封面图」选择本地图片（JPG / PNG / WebP / BMP / GIF，最大 30MB），系统会按当前画面比例居中裁切并转成 RGB JPEG；
  - 点击「清除自定义封面」可恢复使用视频帧。
  - 「封面滤镜」提供原图、鲜明通透、富士 NC、柯达金 200、银盐黑白和日落暖阳。选择拍立得、35mm 胶片或极简画廊后，可输入单行文字。拍立得留空时显示导出当天的日期。
  - 桌面版 2.1 默认将所选滤镜和相框写入动态画面。可分别关闭「滤镜作用于动态画面」或「相框作用于动态画面」，让对应效果只出现在静态封面上。批量队列为每个视频单独保存这两个开关。
  - 播放器预览原片段。导出后，滤镜只处理相框内的画面，相框和文字保留原色。自定义封面仅替换静态照片。
- 画面比例支持 `原始比例`、`3:4`、`1:1`、`4:5`、`9:16`。比例指相框内的居中裁切区域。相框在画面外围扩展，启用动态相框时，封面和视频共用相同的窗口位置和成品尺寸。「兼容优先」会为动态相框预留空间。

### 3. 导出设置

| 选项 | 说明 |
| --- | --- |
| 华为 / 荣耀动态照片（`.jpg`） | 桌面默认选项。将原文件复制到手机后使用华为图库播放 |
| 安卓 / 小红书实况图（`.jpg`） | 单文件 Motion Photo，视频数据直接附在 JPEG 末尾 |
| iOS 实况包（`.zip`） | 内含配对的 `IMG_xxxxxxxx.JPG` 与 `IMG_xxxxxxxx.MOV` |
| iOS 实况（`.livp`） | 与 `.zip` 完全相同的压缩包内容，仅扩展名为 `.livp` |
| 双格式同时导出 | 一次生成安卓 `.jpg` + iOS `.zip`，并额外提供打包 `.zip` 下载；历史记录中仍可分别下载 |

- **画质**：
  - `高质量`：CRF 18，H.264 High，AAC 160k；
  - `均衡`（默认）：CRF 22，H.264 Main，AAC 128k；
  - `兼容优先`：CRF 24，H.264 Baseline（Level 4.2），最长边限制 1920、帧率上限 30fps，AAC 128k。
- 所有视频均编码为 **H.264 `yuv420p`、偶数宽高、AAC-LC 48kHz 立体声（未静音且源有音轨时）**，MP4 / MOV 均启用 `faststart`，元数据已清理。
- 「动态特效」默认正常播放。倒放会同步反转画面和声音。往返循环先正放再倒放，双倍循环则正放两遍，两者的成品时长均为原片段的两倍，最长 12 秒。播放器预览原始片段。
- 「音频淡入淡出」默认关闭。开启后在成品首尾各渐变 0.35 秒，短片每端最多占成品时长的三分之一。静音或源视频无音轨时，此选项不可用。

### 4. 结果卡片与转换记录

- 生成后，结果卡片会显示封面预览、格式、尺寸、时长、文件大小、画质和比例。
- 点击下载按钮即可保存文件；「双格式同时导出」会提供打包下载与两个单独格式的下载按钮；
- **转换记录** 列出历史成品，支持一键下载、删除单条记录；
- 在结果卡片或转换记录里点击 **打开文件位置**，Windows 资源管理器或 macOS 访达会选中该文件。
- **清理临时上传**：删除 `data/uploads/` 中所有已上传的原始视频和 `data/tmp/` 临时文件，**已生成的转换记录与成品会保留**，仍可继续下载；清理后如需再次转换同一视频，需要重新上传；
- 若当前上传的视频被清理，页面会自动重置工作区并提示重新上传。

---

## 三、在手机上查看桌面版生成的动态照片

1. 通过 USB 将 `.jpg` 原文件复制到手机的 `DCIM/Camera/`。华为 / 荣耀用户请使用华为图库查看动态效果，Windows「照片」通常只显示封面。
2. 小米、OPPO、vivo、三星、Pixel 等系统相册通常会自动识别 Motion Photo 并显示「动态照片 / 实况」标识，点击或长按即可播放动态效果。
3. **小红书**：发布笔记时选择这张 `.jpg` 作为图片。部分版本会自动识别为实况图；如果未识别，请先用系统相册确认动态效果，再尝试从相册分享或更新小红书版本。
4. 请勿用修图软件重新保存该 `.jpg`，否则可能把文件末尾的视频数据裁掉，只剩静态图。
5. 通过微信、QQ 等发送时请选择「原文件 / 原图」，避免被压缩处理。
6. 不同品牌 / 系统版本对 Motion Photo 的解析存在差异；如果某台设备不识别，可尝试「兼容优先」画质并缩短片段（例如 2–3 秒）。

### 安卓 / 小红书 Motion Photo 文件结构

生成的 `.jpg` 由两段拼接而成：

```
[ JPEG 封面（含 XMP APP1 段，以 FF D9 结束） ][ 紧接着的 H.264 + AAC MP4 数据 ]
```

XMP 同时写入新旧两套 Google 字段，兼容较老的 MicroVideo 解析器和较新的 MotionPhoto 解析器：

- **v1**：`GCamera:MicroVideo="1"`、`GCamera:MicroVideoVersion="1"`、`GCamera:MicroVideoOffset="<mp4 长度>"`、`GCamera:MicroVideoPresentationTimestampUs="<微秒>"`
- **v2**：`GCamera:MotionPhoto="1"`、`GCamera:MotionPhotoVersion="1"`、`GCamera:MotionPhotoPresentationTimestampUs="<微秒>"`
- **Container**：`Container:Directory` 中包含两个条目
  - `Item:Mime="image/jpeg"`、`Item:Semantic="Primary"`、`Item:Length="0"`
  - `Item:Mime="video/mp4"`、`Item:Semantic="MotionPhoto"`、`Item:Length="<mp4 长度>"`
- `MicroVideoOffset` 与 `Item:Length` 均等于追加的 MP4 字节数；`PresentationTimestampUs` 为封面在成品中的微秒时间点，倒放时从所选片段的末尾计算。XMP 位于 JPEG 的标准 APP1 段中（位于 JFIF APP0 之后），随后才是完整的 MP4 字节。

---

## 四、iOS 实况包（`.zip` / `.livp`）使用建议

每个压缩包只包含两个文件：

```
IMG_xxxxxxxx.JPG   封面图（RGB JPEG，EXIF Make=Apple，Apple MakerNote tag 0x0011 = ContentIdentifier UUID）
IMG_xxxxxxxx.MOV    视频（H.264 + AAC，QuickTime 容器，顶层元数据 com.apple.quicktime.content.identifier = 同一 UUID）
```

- 两端 UUID 为同一个新生成的大写 UUID，文件名主体相同；
- `.livp` 与 `.zip` 内容完全一致，仅扩展名不同；
- MOV 元数据由 FFmpeg 写入 `com.apple.quicktime.content.identifier`（同时附带 `com.apple.quicktime.live-photo.auto` 等常见键）。

**如何导入：**

1. 在 Mac 上：解压 `.zip`，把同名的 `.JPG` 和 `.MOV` 一起拖入「照片」App，通常会合并显示为一张实况照片；
2. 在 iPhone / iPad 上：可尝试用「文件」或支持 `.livp` 的第三方工具打开 / 导入；不同 iOS 版本对自制 `.livp` 的支持不同；
3. Windows 桌面版无法直接把照片写入 iPhone 系统相册，iOS 端通常需要借助「照片」App、Mac 或第三方工具完成最后一步导入；
4. 自制实况图不包含 iPhone 原生拍摄的「长曝光 / 循环 / 来回播放」效果数据，导入后一般作为普通实况照片播放。

> 说明：自动化测试已验证 JPG 内 Apple MakerNote tag 17 与 MOV 内 `com.apple.quicktime.content.identifier` 完全一致，且 MOV 可被 FFmpeg 正常解码，封面比例正确；但**未在真实 iPhone / Mac「照片」上做导入实测**，实际识别情况会随系统版本和导入方式变化。

---

## 五、项目结构

```
live-photo-studio/
├─ android/              # 独立的 Android 原生应用
├─ backend/
│  ├─ __init__.py
│  ├─ app.py             # FastAPI 应用与全部 HTTP 接口（含本机专用的 /api/reveal）
│  ├─ runtime_paths.py   # 开发 / PyInstaller 冻结模式的只读资源与数据目录解析
│  ├─ ffmpeg_utils.py    # FFmpeg 定位、探测、抽帧
│  ├─ motion_photo.py    # Android / 小红书 Motion Photo 生成（XMP + JPEG + MP4）
│  ├─ ios_livephoto.py   # Apple MakerNote、MOV 元数据、.zip / .livp 打包
│  └─ storage.py         # data/uploads、data/outputs、data/tmp、history.json
├─ frontend/
│  ├─ index.html         # 桌面版中文界面
│  ├─ styles.css         # 样式（无外部字体、无 CDN）
│  ├─ app.js             # 交互逻辑（原生 JS，无构建）
│  └─ favicon.svg
├─ assets/
│  └─ app.ico            # 多尺寸应用图标（16/32/48/64/128/256，同心环 + 播放键）
├─ scripts/
│  ├─ generate_icon.py   # 生成 ICO、1024px PNG 和 macOS ICNS
│  ├─ build_macos.py     # 一键构建 macOS 应用、自检并制作 DMG
│  └─ build_windows.py   # 一键构建：图标 → PyInstaller → 自检 → Inno Setup 安装包
├─ installer/
│  └─ LivePhotoStudio.iss # Inno Setup 6 安装包脚本（输出 LivePhotoStudio-Setup.exe）
├─ tests/
│  └─ test_livephoto.py  # pytest 自动化测试
├─ requirements.txt      # 已固定版本的依赖清单
├─ requirements-build.txt # 构建依赖（pywebview、pyinstaller）
├─ LivePhotoStudio.spec  # PyInstaller 打包配置（onedir、windowed、内置 ffmpeg）
├─ LivePhotoStudio-mac.spec  # PyInstaller macOS 应用包配置
├─ .github/workflows/build-macos.yml  # 手动构建和标签发布
├─ desktop_app.py        # 桌面版入口：pywebview 原生窗口 + 后台 Uvicorn 线程 + --smoke-test
├─ pytest.ini
├─ run.bat               # Windows 一键启动（调用 launcher.py）
├─ launcher.py           # 源码模式：创建 .venv、安装依赖、打印地址、打开浏览器、启动 Uvicorn
├─ README.md
├─ dist/                 # 构建产物（不提交版本库）
│  ├─ LivePhotoStudio/   # 免安装绿色版：LivePhotoStudio.exe + _internal/
│  └─ installer/
│     └─ LivePhotoStudio-Setup.exe
└─ data/                 # 运行时自动创建：uploads / outputs / tmp / history.json
```

### 运行时数据

数据目录（下文的 `data/`）按以下顺序解析：

1. 环境变量 `LIVEPHOTO_DATA_DIR` 优先于旧名称 `LIVE_PHOTO_DATA_DIR`。相对路径在源码模式下以项目根目录为基准，在冻结版中以可执行文件所在目录为基准。macOS 建议使用应用包外的可写绝对路径。
2. 冻结版在 Windows 使用 `%LOCALAPPDATA%\LivePhotoStudio\data`，在 macOS 使用 `~/Library/Application Support/LivePhotoStudio/data`。
3. 源码模式：项目根目录下的 `data/`。

- `data/uploads/`：上传的原始视频（文件名由生成的 `video_id` 决定，不使用用户原始文件名）；
- `data/outputs/`：生成的成品与封面预览图；
- `data/tmp/`：转换过程中的临时文件，请求结束自动清理，服务启动时也会清空；
- `data/history.json`：上传记录、转换历史与元数据索引（原子写入）；
- `data/app.log`：桌面版运行日志（仅桌面窗口模式写入，滚动保留最近约 2 MB）；
- 冻结版从 PyInstaller 的 `sys._MEIPASS` 读取界面、图标和 FFmpeg。默认数据目录与应用包分开。
- 清理临时上传 / 删除记录均只删除数据目录中对应的文件，不会触碰程序目录或其他文件。

---

## 六、HTTP API 一览

服务仅监听本机回环地址，默认地址为 `http://127.0.0.1:8765`，交互式文档位于 `/api/docs`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/info` | 服务状态、版本、端口、本机地址 `local_url`、FFmpeg 路径 / 来源 / 版本、历史数量、支持的格式及运行环境 `runtime` |
| `POST` | `/api/upload` | `multipart/form-data`，字段名 `file`；返回 `video_id`、视频信息、预览地址 |
| `GET` `HEAD` | `/api/video/{video_id}` | 支持 HTTP Range（`206 Partial Content` / `416`）的视频流，供桌面版 `<video>` 拖动播放 |
| `GET` | `/api/frame/{video_id}?t=<秒>` | 预览指定时间的 JPEG，可传 `aspect_ratio`、`quality`、`cover_filter`、`cover_frame`、`frame_caption`、`apply_frame_to_video` |
| `POST` | `/api/cover-preview` | 表单传入 `video_id`、`cover_time` 和上述预览参数，可附加 `custom_cover` 文件 |
| `POST` | `/api/convert` | `multipart/form-data`：`video_id`、`start_time`、`end_time`、`cover_time`、`aspect_ratio`、`quality`、`mute`、`output_format`，可选 `cover_filter`、`cover_frame`、`frame_caption`、`motion_effect`、`audio_fade` 和文件 `custom_cover`。布尔参数 `apply_frame_to_video`、`apply_filter_to_video` 默认均为 `true`。 |
| `POST` | `/api/download-batch` | JSON 请求体 `{"item_ids":["id1","id2"]}`，按首次出现的顺序返回主文件 ZIP，记录或文件缺失时返回 404 |
| `GET` | `/api/history` | 转换历史列表（最新在前） |
| `GET` | `/api/download/{item_id}?kind=...` | 下载成品；单格式可省略 `kind`，`both` 默认返回打包 zip，`kind` 可为 `bundle` / `android_jpg` / `ios_zip` / `ios_livp` |
| `GET` | `/api/preview/{item_id}` | 返回成品封面 JPEG（所有格式均有，用于结果卡片与历史缩略图） |
| `POST` | `/api/reveal/{item_id}` | **仅限本机回环地址**（`127.0.0.1` / `::1`）。在 Windows 资源管理器或 macOS 访达中选中成品，其他平台尝试用 `xdg-open` 打开所在目录。可用 `?kind=` 指定格式。非回环请求返回 `403`，文件或记录不存在返回 `404`。返回 `{"revealed": true, "item_id", "kind", "filename", "path"}` |
| `DELETE` | `/api/history/{item_id}` | 删除单条记录及其对应成品、预览图 |
| `POST` | `/api/cleanup` | 清理临时上传、孤立输出与 `tmp/`；可选查询参数 `max_age_hours`；保留历史成品 |
| `GET` | `/api/health` | 健康检查 |

`output_format` 可选 `huawei_jpg`（桌面界面默认）、`android_jpg`（API 省略该参数时的默认值）、`ios_zip`、`ios_livp`、`both`。

`aspect_ratio` 取值：`original`（默认）、`3:4`、`1:1`、`4:5`、`9:16`。

`quality` 取值：`high`、`balanced`（默认）、`compat`。

以 1280×720 源视频为例，各比例输出尺寸为：原始 `1280×720`、`3:4 → 540×720`、`1:1 → 720×720`、`4:5 → 576×720`、`9:16 → 396×704`（始终为偶数且严格满足比例）。

---

## 七、FFmpeg 探测与依赖说明

- FFmpeg 解析顺序：
  1. **应用内置**　PyInstaller 从 `imageio-ffmpeg` 复制可执行文件到 Windows 的 `<BUNDLE_DIR>/bin/ffmpeg.exe` 或 macOS 的 `<BUNDLE_DIR>/bin/ffmpeg`。来源标记为 `bundled`，无需系统安装 ffmpeg 或 ffprobe。
  2. 系统 `PATH` 中的 `ffmpeg`（来源 `system`，源码模式常用）；
  3. `imageio-ffmpeg` 自带的 ffmpeg 可执行文件（来源 `imageio-ffmpeg`，源码模式回退）。
- 源码模式优先用 `ffprobe` 读取流信息。冻结版只内置 FFmpeg，跳过系统 `PATH` 里的 `ffprobe`，通过解析 `ffmpeg -i` 的输出获取时长、宽高、帧率、音轨与旋转信息。
- 页面顶部会显示「服务在线 · 系统 FFmpeg / 内置 FFmpeg」，`/api/info` 中也会给出具体路径与版本。

主要运行依赖（见 [`requirements.txt`](requirements.txt)）：`fastapi`、`uvicorn[standard]`、`python-multipart`、`Pillow`、`imageio-ffmpeg`、`piexif`、`pytest`、`httpx`。

构建依赖（见 [`requirements-build.txt`](requirements-build.txt)）：`pywebview==6.2.1`（Windows 下自动安装 `pythonnet` / `clr_loader`）、`pyinstaller==6.22.3`。

---

## 八、常见问题

**Q：为什么「设为当前播放帧」没反应或提示浏览器无法解码？**
部分视频编码（如 HEVC / 某些 MOV / MKV）在电脑浏览器中无法直接播放。此时仍可用「封面时间」滑块设置封面，封面由本机用 FFmpeg 提取；也可以上传自定义封面，转换不受影响。

**Q：自定义封面支持 HEIC 吗？**
不支持。浏览器端及 Pillow 默认不解析 HEIC；请使用 JPG / PNG / WebP / BMP / GIF 图片作为自定义封面。手机相册选择的封面若为 HEIC，可先截图或转换为 JPG 再上传。

**Q：片段时长为什么不能超过 6 秒，也不能短于 0.5 秒？**
这是实况图/动态照片的常见时长范围，过短没有动态效果，过长在部分相册中可能无法作为实况图播放，也会让文件变大。默认 3 秒在体积与兼容性之间最均衡。

**Q：转换后找不到成品文件？**
在结果卡片或「转换记录」中点击「打开文件位置」，即可在资源管理器中定位成品。桌面版默认将成品保存在 `%LOCALAPPDATA%\LivePhotoStudio\data\outputs\`。也可以点击下载按钮另存一份。

**Q：「清理临时上传」和删除一条记录有什么区别？**
「清理临时上传」只清理上传的原始视频和临时文件，已生成的成品和历史记录全部保留（仍可下载）；删除单条记录会同时删除该记录的成品和封面预览，不可恢复。

**Q：服务启动报端口被占用？**
桌面版（安装版 / 绿色版）默认首选 `8765`，被占用时会自动依次尝试 `8766–8775`，无需手动处理；也可以用 `LivePhotoStudio.exe --port 9000` 指定首选端口。源码模式（`run.bat`）不会自动回退，请关闭占用端口的程序，或设置环境变量 `LIVE_PHOTO_PORT`（例如 `set LIVE_PHOTO_PORT=9000`）后重新运行。

**Q：上传文件大小有限制吗？**
默认上限 2048MB，可通过环境变量 `LIVE_PHOTO_MAX_UPLOAD_MB` 调整。建议上传时长较短、分辨率适中的视频以加快处理速度。

**Q：数据会保存在哪里？会联网上传吗？**
源码模式写入项目下的 `data/`，桌面版写入 `%LOCALAPPDATA%\LivePhotoStudio\data`。可以通过环境变量 `LIVEPHOTO_DATA_DIR`（兼容旧名称 `LIVE_PHOTO_DATA_DIR`）更改保存目录。桌面界面只连接本机服务，视频和转换结果不会自动上传。

---

## 九、自动化测试

测试位于 [`tests/test_livephoto.py`](tests/test_livephoto.py)，使用 FFmpeg 现场合成 5 秒带正弦波音轨的测试 MP4，不依赖任何外部素材。覆盖内容：

- `/api/info` 仅返回本机访问地址、启动器只绑定回环地址、已移除的接口返回 `404`、前端静态页面无外部 CDN。
- 上传、安全文件名、损坏 / 不支持文件拒绝；
- `/api/video/{id}` 的 `Range` 请求（`200/206/416`、前后缀与开放区间、`HEAD`）；
- `/api/frame/{id}` 抽帧与时间钳制；
- 安卓 Motion Photo `.jpg`：Pillow 校验 JPEG 与精确比例尺寸、XMP 的 v1 + v2 字段与 `Container:Directory` / `Item:Length`、按 `MicroVideoOffset` 切出 MP4 并用 FFmpeg 完整解码验证（含音轨与静音、`faststart`、Baseline 兼容档）；
- 自定义封面替换、居中裁切、EXIF 方向纠正；
- iOS `.zip` / `.livp`：压缩包成员、JPG 内 Apple MakerNote tag 17 与 MOV 内 `com.apple.quicktime.content.identifier` 的 UUID 一致性、MOV 解码验证；
- 双格式同时导出与打包下载；
- 参数校验错误；
- 历史列表、下载、预览、删除、清理的完整生命周期；
- 冻结 / 自定义数据目录适配：`LIVEPHOTO_DATA_DIR` / `LIVE_PHOTO_DATA_DIR` 覆盖、源码模式默认 `data/`、模拟冻结模式（`sys.frozen` + `sys._MEIPASS` + `%LOCALAPPDATA%`）下的前端资源与数据目录解析、`/api/info` 的 `runtime` 字段；
- 冻结模式下 FFmpeg 解析优先使用 `BUNDLE_DIR/bin/ffmpeg(.exe)`（来源 `bundled`），不依赖系统 `ffmpeg` / `ffprobe`，缺失时回退 `imageio-ffmpeg`；
- 文件定位覆盖 Windows、macOS 和 Linux。非回环请求返回 `403`，记录或文件不存在返回 `404`。
- 模拟 macOS 验证 Application Support 目录、FFmpeg 执行权限、Cocoa 启动及不同架构的更新包选择。另检查构建脚本和工作流的语法。
- `desktop_app` 端口回退（`8765 → 8766…8775`）与 `--smoke-test` 无界面自检 CLI（`/api/info`、`/`、`/api/health`、FFmpeg 探测、服务干净退出）。

运行方式（项目根目录）：

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 十、桌面版构建与重新打包（从源码）

### macOS 自动构建与发布（GitHub Actions）

将项目目录的内容作为 GitHub 仓库根目录提交，确保 [build-macos.yml](.github/workflows/build-macos.yml) 位于仓库根目录的 `.github/workflows/`。如果仓库首页显示的是 `live-photo-studio/.github/workflows/`，GitHub 不会发现这个工作流。参见 [GitHub 工作流说明](https://docs.github.com/en/actions/concepts/workflows-and-actions/workflows)。

- **手动构建**　将工作流合入默认分支并启用 Actions。进入 **Actions → Build macOS DMG → Run workflow**，选择分支并运行。成功后，从该次运行的 **Artifacts** 下载 `LivePhotoStudio-macos-arm64`，解压得到 `.dmg`。手动运行不会发布 Release。
- **标签发布**　先确认提交中的 `backend/__init__.py` 版本号与要发布的版本一致。以尚未发布的 `2.2.0` 为例，在对应提交上执行 `git tag v2.2.0` 和 `git push origin v2.2.0`。推送 `v*` 标签时，工作流会将 DMG 附加到同名 Release。若 Release 尚不存在则自动创建，重跑会替换同名 DMG，保留其他附件。仓库须允许工作流的 `GITHUB_TOKEN` 写入仓库内容。
- 工作流使用 [macos-latest Apple Silicon 运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) 和 Python 3.12，安装依赖后先运行全套测试，再构建并自检应用。当前自动发布的是 `arm64` 包。

### macOS 本机构建

在 Mac 上安装 Python 3.12 和 Apple 命令行开发工具。在项目根目录打开终端，使用与目标架构一致的 Python 运行以下命令。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-build.txt
python -m pytest -q
python scripts/build_macos.py
```

源码调试可直接运行 `python desktop_app.py`。pywebview 会自动安装 Cocoa 和 WebKit 的 PyObjC 依赖。构建脚本调用 `iconutil` 生成 `assets/app.icns`，再用 PyInstaller 生成 `dist/LivePhotoStudio.app`。脚本在临时数据目录运行包内可执行文件的 `--smoke-test`，检查 `/api/info`、`/api/about`、首页、健康接口和内置 FFmpeg 的编码解码。通过后用系统的 `hdiutil` 创建并校验 `dist/installer/LivePhotoStudio-<版本>-macos-<架构>.dmg`。

### Windows 构建

### 1. 环境准备

- Windows 10 / 11 x64，Python 3.12（项目使用 `.venv`）；
- [Inno Setup 6](https://jrsoftware.org/isinfo.php)（仅打包安装包时需要；已安装时 `ISCC.exe` 位于 `%LOCALAPPDATA%\Programs\Inno Setup 6\` 或 `C:\Program Files (x86)\Inno Setup 6\`，找不到时 `build_windows.py` 会提示用 `winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements` 安装）；
- 运行安装包的目标电脑需要 Microsoft Edge WebView2 Runtime（Windows 11 自带）。

```powershell
# 在项目根目录 live-photo-studio 下执行
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build.txt
```

### 2. 一键构建（推荐）

```powershell
.\.venv\Scripts\python.exe scripts\build_windows.py
```

脚本按顺序完成：

1. **依赖检查**：确认 `.venv` 中已安装 `webview`、`PyInstaller` 等构建依赖，缺失时自动 `pip install -r requirements-build.txt`（`--install-deps` 可强制重装；`--skip-install` 跳过）；
2. **生成图标**（`--skip-icon` 跳过）：运行 [`scripts/generate_icon.py`](scripts/generate_icon.py)，用 Pillow 以 8 倍超采样分别绘制 16 / 32 / 48 / 64 / 128 / 256 六个尺寸，写入 [`assets/app.ico`](assets/app.ico)：
   ```powershell
   .\.venv\Scripts\python.exe scripts\generate_icon.py
   .\.venv\Scripts\python.exe scripts\generate_icon.py --preview .scratch\icon-preview.png   # 可选：输出浅色 / 深色背景对照图
   ```
3. **PyInstaller 打包**（`--skip-exe` 跳过，`--no-clean` 保留缓存）：按 [`LivePhotoStudio.spec`](LivePhotoStudio.spec) 构建 **onedir、windowed（`console=False`）** 的 `dist\LivePhotoStudio\LivePhotoStudio.exe`，其中：
   - 捆绑 `frontend\`、`assets\`、`_internal\bin\ffmpeg.exe`（从 `imageio-ffmpeg` 复制并重命名；`imageio_ffmpeg` Python 包本身被排除，避免重复携带第二份 100 MB 的 ffmpeg）；
   - 收集 `backend`、`uvicorn`、`fastapi`、`starlette`、`webview`（含 `webview\lib` 下的 WebView2 / WinForms 互操作 DLL）、`pythonnet` / `clr_loader`、`piexif`、`PIL` 及图像插件、`python_multipart` 等隐藏导入；
   - 写入 exe 图标（`assets/app.ico`）与版本资源（版本号自动读取 `backend/__init__.py`）。
4. **独立自检**（`--skip-smoke` 跳过）：以中性工作目录（`build\`）、清除 `PYTHONPATH` / `PYTHONHOME` / `.venv` 的 `PATH` 后运行 `dist\LivePhotoStudio\LivePhotoStudio.exe --smoke-test --smoke-report build\smoke-test-report.json`，要求退出码为 0 且报告 `"ok": true`；
5. **Inno Setup 打包**（`--skip-installer` 跳过）：查找 `ISCC.exe`（参数 `--iscc <路径>` 可显式指定），编译 [`installer/LivePhotoStudio.iss`](installer/LivePhotoStudio.iss)，生成 `dist\installer\LivePhotoStudio-Setup.exe`（约 47 MB）。若找不到 Inno Setup 会给出安装命令并以退出码 2 结束。

常用参数：

| 参数 | 作用 |
| --- | --- |
| `--installer-only` | 跳过图标 / PyInstaller / 自检，仅用现有 `dist\LivePhotoStudio\` 重新编译安装包 |
| `--skip-installer` | 只生成绿色版，不编译安装包 |
| `--skip-smoke` / `--skip-icon` / `--skip-exe` | 跳过对应步骤 |
| `--install-deps` / `--iscc <路径>` | 强制重装构建依赖 / 指定 `ISCC.exe` |

### 3. 手动执行等价步骤

```powershell
# 1) 图标
.\.venv\Scripts\python.exe scripts\generate_icon.py

# 2) 冻结（输出 dist\LivePhotoStudio\LivePhotoStudio.exe 与 _internal\）
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean LivePhotoStudio.spec

# 3) 自检（窗口化 exe 没有控制台输出时，结果会完整写入 --smoke-report 指定的 JSON）
.\dist\LivePhotoStudio\LivePhotoStudio.exe --smoke-test --smoke-report .\build\smoke-test-report.json

# 4) 安装包（ISCC 路径以本机实际安装位置为准）
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" .\installer\LivePhotoStudio.iss
```

### 4. 安装包（Inno Setup 6）说明

- **安装范围**：`PrivilegesRequired=lowest` + `PrivilegesRequiredOverridesAllowed=dialog`，普通用户默认装到 `%LOCALAPPDATA%\Programs\LivePhoto Studio`（不弹 UAC），管理员可在向导中选择为所有用户安装到 `Program Files`；
- **快捷方式**：开始菜单 `LivePhoto Studio` 文件夹内包含主程序与卸载快捷方式；桌面快捷方式为可选任务（默认不勾选）；
- **卸载**：写入标准 Add/Remove Programs（`HKCU` 或 `HKLM` 的 `...\Uninstall\{76787A1C-F986-4A5F-B527-96342E1FC5EF}_is1`）条目，卸载程序为 `unins000.exe`，`CloseApplications=yes` 会在升级 / 卸载时提示关闭正在运行的程序；卸载不会删除用户数据目录 `%LOCALAPPDATA%\LivePhotoStudio\`；
- **语言**：编译时由 ISPP 检测 `ISCC.exe` 同级的 `Languages\ChineseSimplified.isl` 是否存在——存在则使用简体中文向导，不存在则使用官方 `Default.isl`（英文），保证在任何 Inno Setup 6 安装上都能编译通过；
- **体积**：使用 `lzma2/max` 固实压缩，最终安装包约 47 MB。

### 5. 自检（`--smoke-test`）说明

`LivePhotoStudio.exe --smoke-test [--smoke-report <json路径>]` 不会打开窗口，而是：

1. 自动选择可用端口（首选 `--port` / `LIVE_PHOTO_PORT` / `8765`，占用时回退 `8766–8775`），启动后台 Uvicorn；
2. 轮询 `GET /api/info` 并校验 `status=ok`、报告端口与实际端口一致；
3. 校验 FFmpeg 可用且版本非空；冻结版还会强制要求 `source == "bundled"`（内置 `_internal\bin\ffmpeg.exe`）；
4. 请求 `GET /` 校验首页 HTML 正常返回，请求 `GET /api/health` 校验 `{"status": "ok"}`；
5. 用内置 FFmpeg 现场合成 0.6 秒 160×120 测试视频并 `probe_video` 探测，验证编码 / 探测链路完整可用；
6. 关闭 Uvicorn 并确认端口已释放，把结果写入 `--smoke-report`（默认 `<数据目录>\smoke-test.json`）与退出码：全部通过为 `0`，否则为 `1`。

> 由于绿色版是窗口化程序（无控制台），在资源管理器中直接双击运行时看不到自检输出；请从终端运行并通过 `--smoke-report` 查看 JSON 报告，报告中 `checks` 会列出 `api_info`、`ffmpeg_available`、`ffmpeg_bundled`（仅冻结版）、`index_page`、`health_endpoint`、`ffmpeg_probe`、`server_stopped` 等字段。
