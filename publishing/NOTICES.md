# 第三方组件与分发核对

**AVera 自有代码遵循 [PolyForm Noncommercial 1.0.0](../LICENSE)。随附的第三方组件各自保留原许可。** 全平台依赖、模型与动态链接边界总览见仓库根级 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)；本页列出逐包核对记录与正式包仍需补齐的清单。各平台最终清单须按实际分发文件生成。

## YuNet 人脸检测模型

- 随仓文件为 `server/scraper/models/face_detection_yunet_2023mar.onnx`，大小 232,589 字节。与 [OpenCV Zoo 的文件指针](https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx) 中列出的 SHA-256 一致。
- 模型 SHA-256 为 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`。
- [上游说明](https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/README.md#license)将此目录标为 MIT。已原样保留[署名与许可原文](licenses/YuNet-MIT.txt)，对应[上游许可](https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/LICENSE)。许可文件的 Git 对象为 `4cdf89a445b7e84d2352700309440f8428be5f71`。
- 首次发布该模型的每种包，须将署名和许可一起交给使用者。只把说明放在仓库外层不保证成品包含它。

## SigLIP 2 本地语义找图

- 当前工作区在 `server/ai/siglip_models.py` 列出按需下载的[模型版本与文件](https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/tree/dedd1e35000301332db9d8d769b3c0f9d5af72ad)。本机复核了分词器、图像模型和文本模型，三份文件合计 412,354,647 字节，大小和 SHA-256 均与清单相符。展示站不包含这些文件。
- 正式包分别核对下载入口、上游模型和分词器的许可、来源与署名，按实际平台清点 ONNX Runtime、Tokenizers 及其依赖。若改为随包分发或提供下载镜像，应重新核对涉及的文件和分发条件。

## 发布人逐包检查

AVera 1.0.0 的 Windows 服务端、Windows 桌面、Android 和鸿蒙候选共用一份 `AVera-1.0.0-third-party.zip`。随软件在同一下载页提供此附件，并保留安装包到对应平台目录的指引。只分发其中一个平台时，可改为随附该平台的完整目录。换过二进制文件后，先核对目录中的校验值与对应源码。构建工具本身没有再分发许可的，保留固定版本的上游获取方式。

| 交付物 | 已知证据 | 正式分发前怎样收口 |
| --- | --- | --- |
| Windows 本机包 | 运行时保留 Python 许可和依赖原文，另附 certifi、tqdm 对应源码。使用 OpenCV 的图像处理能力，打包时排除可选的视频读写插件。 | 解包确认 cv2 图像解码与 YuNet 仍能使用，核对版本、原文和源码附件。 |
| 容器 | `deploy/Dockerfile` 已通过 `tools/release_files.py` 显式带入根 `LICENSE`、`YuNet-MIT.txt`、`tokenizers-Apache-2.0.txt`，并在镜像内自动写出 Python 包、系统包与 FFmpeg 构建信息清单。 | [Docker 组件、许可及源码清单](https://github.com/dogmicats/AVera/releases/download/v1.0.0/AVera-1.0.0-docker-notices.zip)覆盖 amd64 和 arm64。 |
| Windows / macOS 桌面客户端 | Windows 固定 mpv-winbuild 的 LGPL x64 版本，构建时验证上游压缩包与 DLL。macOS 依赖本机安装的库。 | 每次核实实装库、对应源码、编译参数及随附许可。macOS 必须单独核对，不能照搬 Windows 的结论。 |
| HarmonyOS / Flutter | 需按最终选入的播放库、原生依赖和字体复核。Flutter 声明见 `apps/mobile/pubspec.yaml:20–22`。 | 对真实签名包留档，逐个确认许可证、署名、适用的源码和再分发条件。不要把桌面包的核查结论用在移动包上。 |

[mpv 的许可说明](https://raw.githubusercontent.com/mpv-player/mpv/master/Copyright)和 [FFmpeg 的发布指引](https://ffmpeg.org/legal.html)都要求结合具体构建及所用依赖判断适用许可。动态库文件名不能证明其授权模式。遇到来源、授权或履约条件不明的包，先停在审核阶段。

分别核对两部产品影片、README 动图、联合筛选实拍、IPX-643 的原声试读和其他素材。范围包括演员照片、封面、剧照、原片取样、音乐与音效、字幕及译文、小说和展示这些内容的界面。参见[配图与片段来源](ART.md)。项目代码许可不授予这些素材的再分发权。

原生图标、词典、字体、示例数据、可选下载组件及插件分别列出作者、来源、版本、许可和是否随包分发。将每份实物清单与对应版本、架构、校验值一同留存。不得以本页代替各套件的完整声明。
