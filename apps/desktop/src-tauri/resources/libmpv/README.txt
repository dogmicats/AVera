Place platform-native libmpv dynamic library here before bundling:
- Windows x64: libmpv-2.dll (LGPL dynamic library, e.g. from shinchiro/mpv-winbuild-cmake mpv-dev-x86_64)
- macOS Universal/arm64/x64: libmpv.2.dylib (e.g. from Homebrew mpv or stolendata/mpv)
CI (.github/workflows/build-desktop.yml) automatically fetches and bundles the library into the installer and verifies its presence.
