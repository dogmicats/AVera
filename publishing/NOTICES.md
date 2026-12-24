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

| 交付物 | 已知证据 | 正式分发前怎样收口 |
| --- | --- | --- |
| Windows 本机包 | 本机留存样本的 ZIP 校验和与交接一致。新打包流程已通过 `tools/release_files.py` 统一收入根许可、`YuNet-MIT.txt`、`tokenizers-Apache-2.0.txt` 与前端依赖许可。 | 最终正式包重新解包核对实际包含的 Python 运行时、第三方依赖与模型署名，不要覆盖旧包。 |
| 容器 | `deploy/Dockerfile` 已通过 `tools/release_files.py` 显式带入根 `LICENSE`、`YuNet-MIT.txt`、`tokenizers-Apache-2.0.txt`，并在镜像内自动写出 Python 包、系统包与 FFmpeg 构建信息清单。 | 正式发版前逐架构核对最终镜像里的清单与适用许可，并验证无登录匿名拉取。 |
| Windows / macOS 桌面客户端 | `.github/workflows/build-desktop.yml:65,83,92,115–131` 会从动态来源取库并检查安装包里有相应文件。 | 固定来自可追溯构建的库，保存版本、校验和、编译参数、依赖清单和许可。检查分发包、安装后文件与实际加载的副本。 |
| HarmonyOS / Flutter | 需按最终选入的播放库、原生依赖和字体复核。Flutter 声明见 `apps/mobile/pubspec.yaml:20–22`。 | 对真实签名包留档，逐个确认许可证、署名、适用的源码和再分发条件。不要把桌面包的核查结论用在移动包上。 |

[mpv 的许可说明](https://raw.githubusercontent.com/mpv-player/mpv/master/Copyright)和 [FFmpeg 的发布指引](https://ffmpeg.org/legal.html)都要求结合具体构建及所用依赖判断适用许可。动态库文件名不能证明其授权模式。遇到来源、授权或履约条件不明的包，先停在审核阶段。

分别核对两部产品影片、README 动图、联合筛选实拍、IPX-643 的原声试读和其他素材。范围包括演员照片、封面、剧照、原片取样、音乐与音效、字幕及译文、小说和展示这些内容的界面。参见[配图与片段来源](ART.md)。项目代码许可不授予这些素材的再分发权。

原生图标、词典、字体、示例数据、可选下载组件及插件分别列出作者、来源、版本、许可和是否随包分发。将每份实物清单与对应版本、架构、校验值一同留存。不得以本页代替各套件的完整声明。
