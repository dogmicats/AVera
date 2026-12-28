# Third-Party Notices and Licenses

AVera's own source code is licensed under the [PolyForm Noncommercial License 1.0.0](LICENSE) (free for personal and noncommercial use; commercial use and resale prohibited).

The project license applies only to AVera code. Redistributed software, codecs, fonts, models and tables retain their respective licenses. Preserve their notices, source and relinking rights. AVera imposes no additional restriction on modifying or reverse engineering library components for debugging those modifications. See [component checks](publishing/NOTICES.md).

**AVera 1.0.0** | The companion file `AVera-1.0.0-third-party.zip` contains a folder for each distributed platform. Choose the folder that matches your download. It includes the original notices, source archives, source locations and instructions for replacing the media libraries. Preserve these materials with the matching packages when redistributing them.

---

## 1. Bundled Models & Offline Tables

| Component | Path in Repository | License | Attribution / Upstream |
| --- | --- | --- | --- |
| **YuNet Face Detection ONNX** (`face_detection_yunet_2023mar.onnx`) | `server/scraper/models/face_detection_yunet_2023mar.onnx` | MIT | OpenCV Zoo (`opencv/opencv_zoo`), notice preserved at `publishing/licenses/YuNet-MIT.txt` |
| **OpenCC Conversion Tables** (`t2s.tsv`, `jp2s.tsv`) | `server/search_tables/` | Apache-2.0 | OpenCC, license & notice preserved at `server/search_tables/OpenCC-LICENSE.txt` and `OpenCC-NOTICE.txt` |
| **pypinyin Data Tables** (`pinyin.tsv`) | `server/search_tables/` | MIT | `mozillazg/python-pinyin`, license preserved at `server/search_tables/pypinyin-LICENSE.txt` |
| **Hugging Face `tokenizers` Notice** | `deploy/licenses/tokenizers-Apache-2.0.txt` | Apache-2.0 | Hugging Face `tokenizers`, preserved for on-demand SigLIP 2 text tokenization |

> **On-demand models (not bundled in Git or installers)**: SigLIP 2 ONNX visual/text models (`onnx-community/siglip2-base-patch16-224-ONNX`) are downloaded only when the user explicitly enables local semantic image search.

---

## 2. Server Runtime Dependencies (Python)

Consult the installed package metadata and license files for each build. In particular, certifi and portions of tqdm carry MPL-2.0 terms. The Windows source companion includes the corresponding upstream source for those components.

- **Core**: `fastapi` (MIT), `uvicorn` (BSD-3-Clause), `starlette` (BSD-3-Clause), `pydantic` / `pydantic-core` (MIT), `httpx` / `httpcore` (BSD-3-Clause), `cryptography` (Apache-2.0 OR BSD-3-Clause), `pillow` (MIT-CMU), `python-multipart` (Apache-2.0).
- **Optional vision**: OpenCV, NumPy, Tokenizers and ONNX Runtime each carry their own notices. The Windows server package excludes the optional OpenCV video I/O FFmpeg DLL. See the [OpenCV packaging notes](https://github.com/opencv/opencv/blob/5.1.0/3rdparty/ffmpeg/readme.txt).
- **Optional LAN Discovery**: `zeroconf` (LGPL-2.1, optional runtime import only; AVera ships a pure-Python RFC 6762 fallback when `zeroconf` is absent).

---

## 3. Web Frontend Dependencies (`apps/web`)

The server release payload includes the following frontend license files under server/notices. Refer to each original file for attribution and terms, including bundled icon notices.

- `react`, `react-dom`, `scheduler` (MIT)
- `react-router`, `react-router-dom`, `cookie`, `set-cookie-parser` (MIT)
- `@tanstack/react-query`, `@tanstack/query-core`, `@tanstack/react-virtual`, `@tanstack/virtual-core` (MIT)
- `lucide-react` (ISC)
- `qrcode.react` (ISC)

---

## 4. Desktop Client Dependencies (`apps/desktop`)

- **Rust / Tauri**: the Windows client companion includes upstream license files and the corresponding source for MPL-2.0 crates cssparser, cssparser-macros, dtoa-short, option-ext and selectors. Build dependencies can appear in the inventory even if their code does not ship.
- **Windows media libraries**: the companion also includes [Subrandr](https://github.com/afishhh/subrandr/tree/76ac4d3) (MPL-2.0), uchardet, FriBidi, libplacebo, libbluray, libudfread, libiconv, libssh, SoX Resampler, [LAME](https://lame.sourceforge.io/) and the Public Suffix List data used by libpsl. Refer to the individual sources for the applicable terms. The specific mpv and FFmpeg versions are listed below.

---

## 5. Mobile & HarmonyOS Client Dependencies

- **Flutter**: see assets/flutter_assets/NOTICES.Z and META-INF in the APK. The Windows, Android and HarmonyOS native media libraries are separately versioned.
- **HarmonyOS**: the [mpv-arkts 1.0.0](https://github.com/mpv-ohos/mpv-arkts/tree/1.0.0) binding is MIT licensed. Its license does not replace that of the bundled native libraries.

---

## 6. External Process & Dynamic-Link Boundaries (FFmpeg / libmpv)

AVera uses external FFmpeg and FFprobe tools for server tasks. Container builds must also account for the actual FFmpeg package supplied by the Linux distribution. Independently, the native clients use shared libmpv builds that can contain FFmpeg and other libraries.

The Windows, Android and HarmonyOS clients use libraries from [FFmpeg](https://ffmpeg.org/) and [mpv](https://mpv.io/) under the GNU Lesser General Public License. See the platform folders for the LGPL and accompanying GPL texts, upstream changes and corresponding source. AVera uses the listed prebuilt media libraries without modifying their code.

- **Windows x64**: [mpv-winbuild 2026-12-10](https://github.com/zhongfly/mpv-winbuild/releases/tag/2026-12-10-afd386480c), mpv-dev-lgpl-x86_64, mpv afd386480c and FFmpeg 3166f4523. The standard and v3 variants are not interchangeable with this build.
- **Android**: [media-kit v1.1.7](https://github.com/media-kit/libmpv-android-video-build/tree/v1.1.7), default variant with mpv 78d43740 and FFmpeg n6.0. **HarmonyOS**: [libmpv-ohos-build 20260715](https://github.com/mpv-ohos/libmpv-ohos-build/tree/20260715), FFmpeg n8.0 and the OHOS port of mpv.
Keep the appropriate source companion with the corresponding binary. It contains license texts, source snapshots, build recipes and version information. For LGPL components recipients may replace the library with a compatible modified build. Keep the original file names and target architecture. Mobile clients must be rebuilt or repackaged and signed with a key controlled by the recipient. See the [mpv copyright file](https://github.com/mpv-player/mpv/blob/afd386480c/Copyright) and [FFmpeg license guidance](https://ffmpeg.org/legal.html).
