Package only the reviewed libmpv build for the target architecture.

Windows x64 uses mpv-dev-lgpl-x86_64-20261210-git-afd386480c from
https://github.com/zhongfly/mpv-winbuild/releases/tag/2026-12-10-afd386480c
Archive SHA-256  cbc707c66e3d8f16abca355a2c36b4fcc8feb0f7a7fbe9c75e11419e5dfa9f75
libmpv-2.dll SHA-256  e20608e3c00a2d4d6329cff1164864cfccbd21ea482832dbbe7fce9989f046d1
Keep the LGPL license, FFmpeg and mpv notices, corresponding sources and build
scripts with the release. The build checksums apply to the distributor copy.
Users can replace the DLL with a compatible modified build.

macOS requires an independent check of libmpv.2.dylib and its linked libraries.
