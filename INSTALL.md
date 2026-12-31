# 安装与测试 MeetingAI

## Windows 免安装版

1. 下载 [MeetingAI-Mini-Windows-x64.zip（约 56.5 MB）](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/MeetingAI-Mini-Windows-x64.zip)。在 Windows 11 x64 上选择 **全部解压**，将整个 `MeetingAI` 文件夹保存在可写的本地目录。
2. 双击根目录的 `MeetingAI.exe`。主包内置 Python 和 FFmpeg，可以录音、录屏、保存和回放。主包不含模型和 llama.cpp，首次启动不会自动联网下载。
3. 需要逐字稿或本机摘要时，双击根目录的 `模型下载管理器.exe`，或从右上角的整理菜单打开 **模型下载管理器**。选中所需组件，点击 **下载并安装**。下载可以暂停后续传。点击 **校验已安装** 可检查已有文件。
4. 安装语音转写后，打开 **全部记录**，选择之前录好的会议并点击 **重新整理**。请保留整场会议目录和隐藏的 `会议数据` 子目录。

只需要录音或回放时，可以跳过第 3、4 步。若系统提示缺少 MSVCP140 等组件，请检查 [Microsoft Visual C++ x64 运行库](https://aka.ms/vc14/vc_redist.x64.exe)。内置阅读页需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

### 离线安装组件

在能联网的电脑上从 [v1.0.2 发布页](https://github.com/louisyuanbiu/MeetingAI/releases/tag/v1.0.2) 下载所需附件，按 `SHA256SUMS.txt` 核对 SHA-256。**主包要完整解压，组件 ZIP 保持原样**。将组件文件原名复制到 `MeetingAI.exe` 同一目录，再用管理器勾选组件并点击 **下载并安装**。管理器优先校验并安装本地文件。

| 组件 | 发布附件 | 大小 | 用途 |
| --- | --- | --- | --- |
| 语音转写 | [MeetingAI-ASR.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/MeetingAI-ASR.zip) | 约 240 MB | 生成逐字稿和摘录 |
| 发言人区分 | [MeetingAI-Speakers.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/MeetingAI-Speakers.zip) | 约 45 MB | 在转写基础上标注发言人 |
| 本地纪要引擎 | [MeetingAI-llama.zip](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/MeetingAI-llama.zip) | 约 15 MB | 运行本机纪要模型 |
| 本地纪要模型 | [Qwen3-1.7B-Q4_K_M.gguf](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/Qwen3-1.7B-Q4_K_M.gguf) | 约 1.11 GB | 提炼结论和行动项 |

语音转写是发言人区分和本机纪要的基础。勾选 **本地纪要模型** 时，管理器会自动勾选 **语音转写** 和 **本地纪要引擎**。完全离线时请备齐这三个文件。使用在线助手无需本机推理引擎和纪要模型，基于逐字稿的整理方式仍需语音转写。

## 从源码安装

下列步骤适用于 Windows 11 x64。将仓库克隆到当前用户可写的目录。录音、词库、模型和程序设置都保存在项目目录下，建议避开自动同步到公共网盘的文件夹。

## 1. 构建桌面程序

使用 PowerShell 7.4 或更高版本，在仓库根目录运行下列命令。

~~~powershell
.\build.ps1
~~~

构建使用 Windows 的 64 位 .NET Framework C# 编译器和 WinRT 元数据。脚本从 NuGet 获取 NAudio 2.2.1 和 WebView2 SDK 1.0.3405.78，核对包的 SHA-256，生成 `bin\MeetingAI.exe`、`bin\FrameWords.exe` 和 `bin\LexiconManager.exe`。内置阅读页还需要 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

首次构建会从 [通用词库](专业词库.example.tsv) 创建 `专业词库.tsv`。请把个人术语加到后者。后续构建会保留已有文件。

## 2. 安装转写环境

安装带 pip 和 `py` 启动器的 [Python 3.12 x64](https://www.python.org/downloads/release/python-31210/)，再运行以下命令。

~~~powershell
.\setup-runtime.ps1 -WithASR
~~~

如果没有 `py` 启动器，改用 `.\setup-runtime.ps1 -Python 'C:\Python312\python.exe' -WithASR`，将路径替换为本机 Python 3.12 x64 的实际位置。

- 脚本将 Python 3.12.10 嵌入式发行包解压到暂存目录，按 [requirements.txt](requirements.txt) 校验并安装 Windows x64 的依赖。导入检查通过后，环境移入 `runtime\`，FFmpeg 7.1 复制到 `bin\ffmpeg.exe`。这些软件包不会安装到系统 Python。
- `-WithASR` 下载 SenseVoice 和 Silero VAD，用于语音识别和人声检测。若只想看示例，可省略这个选项。再次加上它运行即可补齐模型。安装脚本会复用已有的 `runtime\`，不会自动升级旧环境。
- 在仓库根目录运行 `.\bin\MeetingAI.exe`。首次使用时可选择 **现场讨论 → 不录屏，仅录音 → 仅本机整理**。若没有安装下方的摘要模型，本机会保留逐字稿和摘录。

### 无需录音的预览

~~~powershell
.\runtime\python.exe -I -X utf8 tests\sample_report.py
~~~

打开命令输出的 HTML 路径，即可查看一场虚构讨论的结论、行动项和时间引用。此示例没有实际音频，也不会调用在线服务。

## 3. 按需添加功能

从源码构建并需要本机摘要时，请先解压 [llama.cpp b13710 Windows x64 CPU 版](https://github.com/ggml-org/llama.cpp/releases/download/b13710/llama-b13710-bin-win-cpu-x64.zip)，让 `llama\llama-completion.exe` 与配套 DLL 位于同一目录，再选择下表中的摘要模型。若同时放入两个模型，程序会优先使用 4B。

| 功能 | 下载和放置方式 |
| --- | --- |
| 本机摘要与行动项（1.7B） | 将 [Qwen3-1.7B Q4_K_M](https://github.com/louisyuanbiu/MeetingAI/releases/download/v1.0.2/Qwen3-1.7B-Q4_K_M.gguf) 保存为 `models\Qwen3-1.7B-Q4_K_M.gguf`。此模型来自 [Unsloth](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/tree/d7f544eead698dbd1f15126ef60b45a1e1933222)。行动项直接引用发言，点击时间可核对原音。 |
| 本机摘要与行动项（4B） | 将 [Qwen3-4B-Instruct-2507 Q4_K_M](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/blob/main/Qwen3-4B-Instruct-2507-Q4_K_M.gguf) 保存为 `models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf`。 |
| 第二次听写和术语复核 | 从 [Whisper Turbo](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-turbo/tree/main) 下载 `turbo-encoder.int8.onnx`、`turbo-decoder.int8.onnx` 和 `turbo-tokens.txt`，放入 `models\sherpa-onnx-whisper-turbo\`。 |
| 区分发言人 | 从 [sherpa-onnx 说话人示例](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html) 获取分割和声纹模型。检查 `models\sherpa-onnx-pyannote-segmentation-3-0\model.onnx` 和 `models\3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx` 是否存在。 |
| 在线整理 | 按需安装并登录 Codex Windows 桌面应用、WorkBuddy / CodeBuddy Code 或 Claude Code。先阅读[发送内容与范围](README.md#数据范围)，再选择相应模式。 |

## 网络受限时

可以在能联网的 Windows x64 电脑上完成前两步，再按原有相对路径复制 `bin\`、`runtime\`、`src\`、`models\` 以及所需的 `llama\`。词库使用示例模板，避免复制个人会议和设置。移动第三方组件时请保留各自的许可文件并遵循其使用条款。

若只是下载某个文件失败，可以从下表手动下载，放到对应位置后重跑脚本。脚本将核对校验值。遇到版本不一致时，请先确认文件来源和版本。

| 文件 | 目标路径 |
| --- | --- |
| [Python 3.12.10 嵌入式包](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip) | `packages\python-3.12.10-embed-amd64.zip` |
| [SenseVoice INT8](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/model.int8.onnx) | `models\model.int8.onnx` |
| [SenseVoice 词表](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/tokens.txt) | `models\tokens.txt` |
| [Silero VAD](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx) | `models\silero_vad.onnx` |

## 离线测试

完成构建和运行环境安装后，以下测试使用合成数据，不需要加入会议或登录在线服务。

~~~powershell
.\build.ps1 -Test
.\tests\ZoomMuteLabelTest.exe
.\tests\PlatformMuteTest.exe
.\bin\FeishuMicTest.exe
.\bin\PlatformTest.exe
.\tests\ZoomWindowTest.exe
.\runtime\python.exe -I -X utf8 tests\test_terminology.py
.\runtime\python.exe -I -X utf8 tests\test_report.py
.\runtime\python.exe -I -X utf8 tests\test_agent_pipeline.py
~~~

`tests\` 还包含需要额外模型、合成音视频、特定设备或本地测试目录的集成测试。仓库不附带录音、截图、测试结果或 `combined-fixture` 等本机数据。运行桌面、麦克风或真实会议环境测试前，请先检查脚本说明和采集范围。

## 维护者打包

在干净的 Git 工作区完成上述构建，准备发言人模型和原始 llama.cpp ZIP。使用 [FFmpeg 构建流程](.github/workflows/build-ffmpeg.yml) 或在 Ubuntu 24.04 运行 `bash tools/build-ffmpeg.sh`，得到 `ffmpeg.exe`、`FFmpeg-GPL.txt` 与 `FFmpeg-source.tar.xz`，放到 `out`。然后在 Windows 运行以下命令。

~~~powershell
.\tools\package-portable.ps1 -Output .\dist -MediaDir .\out -LlamaZip .\packages\llama.zip
~~~

脚本默认生成主包 `MeetingAI-Mini-Windows-x64.zip`、三个组件包 `MeetingAI-ASR.zip`、`MeetingAI-Speakers.zip`、`MeetingAI-llama.zip`，以及 `FFmpeg-source.tar.xz` 和 `SHA256SUMS.txt`。校验清单还包含单独发布的 `Qwen3-1.7B-Q4_K_M.gguf`。发布时将这七个附件放在同一个 Release 中。

需要在 GitHub Actions 组装模型组件时，可给打包命令追加 `-StageDir .\stage`，保留 `MeetingAI-ASR-base.zip` 和 `MeetingAI-Speakers-base.zip`。将两个小包上传到草稿 Release，运行[组件打包工作流](.github/workflows/assemble-portable.yml)，传入草稿 ID，以及本机完整 ASR 和 Speakers ZIP 的 SHA-256。工作流校验并上传完整组件和独立 GGUF。发布前移除两个中间包，核对所有附件与清单。

在独立目录完整解压主包，确认不含模型和 llama.cpp。先验证录制与回放，再通过管理器安装组件，验证逐字稿、发言人区分和本机纪要。分享时使用原始 ZIP，避免将测试录音或个人设置打包。
