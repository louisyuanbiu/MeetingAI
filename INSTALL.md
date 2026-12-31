# 安装与测试 MeetingAI

## Windows 免安装版

1. 下载 [MeetingAI-Rust-Windows-x64.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/MeetingAI-Rust-Windows-x64.zip)。在 Windows 11 x64 上选择 **全部解压**，将整个 `MeetingAI` 文件夹保存在可写的本地目录。
2. 双击根目录的 `MeetingAI.exe`。主包内置 Rust 后端和 FFmpeg，无需安装 Python，可以录音、录屏、保存和回放。主包不含语音引擎、模型和 llama.cpp，首次启动不会自动联网下载。
3. 需要逐字稿或本机摘要时，双击根目录的 `模型下载管理器.exe`，或从右上角的整理菜单打开 **模型下载管理器**。选中所需组件，点击 **下载并安装**。下载可以暂停后续传。点击 **校验已安装** 可检查已有文件。
4. 安装语音转写后，打开 **全部记录**，选择之前录好的会议并点击 **重新整理**。请保留整场会议目录和隐藏的 `会议数据` 子目录。

只需要录音或回放时，可以跳过第 3、4 步。若系统提示缺少 MSVCP140 等组件，请检查 [Microsoft Visual C++ x64 运行库](https://aka.ms/vc14/vc_redist.x64.exe)。内置阅读页需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

### 离线安装组件

在能联网的电脑上从 [v1.1.0 发布页](https://github.com/louisyuanbiu/MeetingAI/releases/tag/v1.1.0) 下载所需附件，按 `SHA256SUMS.txt` 核对 SHA-256。**主包要完整解压，组件 ZIP 保持原样**。将组件文件原名复制到 `MeetingAI.exe` 同一目录，再用管理器勾选组件并点击 **下载并安装**。管理器优先校验并安装本地文件。

| 组件 | 发布附件 | 大小 | 用途 |
| --- | --- | --- | --- |
| 语音引擎 | [MeetingAI-Engine.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/MeetingAI-Engine.zip) | 约 7.3 MB | 运行语音转写与发言人区分模型 |
| 语音转写 | [MeetingAI-ASR.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/MeetingAI-ASR.zip) | 约 240 MB | 生成逐字稿和摘录 |
| 发言人区分 | [MeetingAI-Speakers.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/MeetingAI-Speakers.zip) | 约 45 MB | 在转写基础上标注发言人 |
| 本地纪要引擎 | [MeetingAI-llama.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/MeetingAI-llama.zip) | 约 15 MB | 运行本机纪要模型 |
| 本地纪要模型 | [Qwen3-1.7B-Q4_K_M.gguf](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.1.0/Qwen3-1.7B-Q4_K_M.gguf) | 约 1.11 GB | 提炼结论和行动项 |

只做转写时准备前两个文件。区分发言人时再加 `MeetingAI-Speakers.zip`。生成本机纪要时，在转写的基础上加 `MeetingAI-llama.zip` 和 `Qwen3-1.7B-Q4_K_M.gguf`，共四个文件。同时需要发言人区分和本机纪要时，请备齐五个附件。

管理器会自动勾选所需组件并优先安装语音引擎。离线安装前确认每一项所需组件都显示 **本地安装包** 或 **已安装**。缺少本地附件时，点击 **下载并安装** 会尝试联网。

如需手动核对，可在存放下载文件的目录中运行以下命令，将结果与同一 Release 的 `SHA256SUMS.txt` 比较。

~~~powershell
Get-ChildItem -File -Filter 'MeetingAI-*.zip' | Get-FileHash -Algorithm SHA256
Get-ChildItem -File -Filter 'Qwen3-1.7B-Q4_K_M.gguf' | Get-FileHash -Algorithm SHA256
~~~

## 从 v1.0.2 迁移

先结束录制，等后台整理完成，再退出旧版和模型下载管理器。备份旧目录，将新版完整解压到一个新目录。以下文件和文件夹可从旧版根目录复制到新版根目录，缺少的项目直接跳过。

| 要保留的内容 | 复制的项目 |
| --- | --- |
| 已装模型和本机推理引擎 | `models\`、`llama\` |
| 历史录音、录像和纪要 | 整个 `录音记录\`，包括隐藏的 `会议数据` 和其中的目录标记 |
| 术语与学习结果 | `专业词库.tsv`、`词库数据\`，个人词库可替换新版自带的示例 |
| 录制偏好和设备选择 | `options.txt`、`devices.txt`、`room-mic.txt` |

保留新版的 `bin\` 和根目录程序。旧版的 Python 环境、脚本及其 DLL 无需迁移。已装过转写组件的用户可单独下载 `MeetingAI-Engine.zip`，把它放在新版 `MeetingAI.exe` 旁边，打开管理器勾选 **语音引擎** 并安装。再点 **校验已安装**。校验通过的旧模型可以继续使用。若提示已有文件校验不符，请先备份并移出提示的文件，再安装同一版本的组件。

迁移后检查 **全部记录** 和麦克风选择。旧设置可能保留上次的在线整理方式。需要离线使用时，开始记录前请核对右上角显示 **仅本机整理**。

## 从源码构建

在 Windows 11 x64 上使用 PowerShell 7。安装 Rust stable 与适配所选目标的编译工具。使用默认 MSVC 目标时，安装 Visual Studio Build Tools 的 C++ 桌面开发工具和 Windows SDK。使用 GNU 目标时，准备 x64 MinGW-w64 工具链，并确认 `cargo`、`rustc` 和 `gcc` 可在当前终端调用。

~~~powershell
git clone https://github.com/louisyuanbiu/MeetingAI.git
Set-Location MeetingAI
.\build.ps1
~~~

脚本调用 Cargo 编译 `bin\meetingai-backend.exe`，并使用 Windows 的 64 位 .NET Framework C# 编译器和 WinRT 元数据构建桌面程序。首次构建会获取 Rust 依赖、NAudio 2.2.1 和 WebView2 SDK 1.0.3405.78。请将仓库放在可写的本地目录，避免把录音或个人设置自动同步到公共网盘。

脚本也会编译根目录的 `模型下载管理器.exe`。从同一版本的免安装主包中取出 `bin\ffmpeg.exe`，按原相对路径放到仓库中。此时项目的主要文件应如下所示。

~~~text
MeetingAI\
  bin\
    MeetingAI.exe
    meetingai-backend.exe
    FrameWords.exe
    LexiconManager.exe
    ffmpeg.exe
  模型下载管理器.exe
  专业词库.tsv
~~~

首次构建会从[通用词库](专业词库.example.tsv)创建 `专业词库.tsv`，请将个人术语加入后者。运行 `.\bin\MeetingAI.exe` 启动桌面程序，运行 `.\模型下载管理器.exe` 安装可选组件。源码目录中也可按[离线安装组件](#离线安装组件)的步骤操作，把附件放在管理器旁边。首次测试可选择 **现场讨论 → 不录屏，仅录音 → 仅本机整理**。

## 可选功能

本机摘要默认使用 [Qwen3-1.7B Q4_K_M](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/tree/d7f544eead698dbd1f15126ef60b45a1e1933222) 和 llama.cpp。若同时装有下表的 4B 模型，程序会优先使用 4B。只使用在线助手时可跳过本机纪要引擎和纪要模型，基于逐字稿的整理仍需语音引擎和转写模型。

| 功能 | 下载和放置方式 |
| --- | --- |
| 本机摘要与行动项（4B） | 将 [Qwen3-4B-Instruct-2507 Q4_K_M](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/blob/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf) 保存为 `models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf`。 |
| 第二次听写和术语复核 | 从 [Whisper Turbo](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-turbo/tree/main) 下载 `turbo-encoder.int8.onnx`、`turbo-decoder.int8.onnx` 和 `turbo-tokens.txt`，放入 `models\sherpa-onnx-whisper-turbo\`。 |
| 在线整理 | 按需安装并登录 Codex Windows 桌面应用、WorkBuddy / CodeBuddy Code 或 Claude Code。先阅读[发送内容与范围](README.md#数据范围)，再选择相应模式。 |

## 后端命令

在程序根目录的 PowerShell 中运行。一般使用可以直接在桌面程序中操作。

~~~powershell
.\bin\meetingai-backend.exe --version
.\bin\meetingai-backend.exe learning list
.\bin\meetingai-backend.exe index
~~~

- `learning list` 输出本机词库及状态，可能含项目名。其他操作有 `learning enable`、`learning disable` 以及带词条 ID 的 `learning approve`、`learning block`、`learning restore`。也可通过 `bin\LexiconManager.exe` 管理。
- `index` 从当前录音库重建总览，适合在手动复制历史数据后运行。
- `organize` 预览旧布局的整理计划。确认备份后，执行 `.\bin\meetingai-backend.exe organize --apply` 才会实际整理文件。

处理单场会议时，工作目录为该场次的 `会议数据` 文件夹。旧版没有此子目录时，使用按日期和时间命名的场次目录。下面是两条独立命令，请按需选择，替换为本机实际路径。

| 操作 | 命令 |
| --- | --- |
| 按这场会议保存的模式重新处理 | `.\bin\meetingai-backend.exe pipeline "D:\MeetingAI\录音记录\2026-12-01_09-00-00\会议数据"` |
| 有上一版备份时恢复纪要 | `.\bin\meetingai-backend.exe relisten "D:\MeetingAI\录音记录\2026-12-01_09-00-00\会议数据" --restore` |

`pipeline` 会重新生成文件。运行前请备份该场会议，确认没有正在进行的录制或整理任务，并检查该场次的 `summary-mode.txt`。在线模式可能向所选服务发送会议内容，具体见[数据范围](README.md#数据范围)。

## 离线测试

准备好构建依赖和 FFmpeg 后，可用以下命令运行 Rust 测试和桌面端的合成数据测试，无需登录在线助手。

~~~powershell
cargo test --manifest-path backend\Cargo.toml
.\build.ps1 -Test
.\tests\ZoomMuteLabelTest.exe
.\tests\PlatformMuteTest.exe
.\bin\FeishuMicTest.exe
.\bin\PlatformTest.exe
.\tests\ZoomWindowTest.exe
~~~

Cargo 依赖已缓存时可加 `--offline`。测试覆盖本机处理及部分助手接口的模拟输入。真实在线整理还取决于本机登录、网络、模型能力与账号权限。运行涉及桌面、麦克风或真实会议环境的其他测试前，请检查测试说明和采集范围。

在装有中文语音 Huihui 的 Windows 上，执行 `.\tests\TestPortable.ps1 -Zip .\dist\MeetingAI-Rust-Windows-x64.zip` 可在独立临时目录测试合成音视频、无模型处理和回放文件。传入的 ZIP 应来自自己的可信构建。测试不会读取现有会议或调用在线助手。旧版 Python 后端及配套测试可在 [v1.0.2 源码](https://github.com/louisyuanbiu/MeetingAI/tree/v1.0.2) 中查阅。

## 维护者打包

1. 在干净的 Windows x64 工作区完成 `.\build.ps1`。将[离线安装组件](#离线安装组件)表中的五个原始附件放入 `components\`，文件名、大小和 SHA-256 应与 [组件清单](tools/portable-components.txt) 一致。
2. 使用 [FFmpeg 构建流程](.github/workflows/build-ffmpeg.yml)，或在 Ubuntu 24.04 运行 `bash tools/build-ffmpeg.sh`。将配套的 `ffmpeg.exe`、`FFmpeg-GPL.txt` 与 `FFmpeg-source.tar.xz` 放入 `out\`。
3. 在 PowerShell 7.4 或更新版本中执行打包命令，选择新的输出目录。

~~~powershell
.\tools\package-portable.ps1 -Output .\dist -MediaDir .\out -ComponentDir .\components
~~~

发布时将 `MeetingAI-Rust-Windows-x64.zip`、五个独立组件附件、`FFmpeg-source.tar.xz` 和 `SHA256SUMS.txt` 放在同一个 Release 中。核对清单和 `licenses\` 中的第三方声明。将主包解压到独立目录，先验证基本录制和回放，再通过管理器安装组件，检查语音转写、发言人区分和本机纪要。分享时使用原始 ZIP，避免打包测试录音或个人设置。
