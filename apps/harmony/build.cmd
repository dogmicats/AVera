@echo off
rem Build AVera HarmonyOS HAP from CLI (no DevEco GUI required)
rem Output: entry\build\default\outputs\default\entry-default-unsigned.hap
setlocal

if not defined DEVECO_HOME (
  if exist "C:\Program Files\Huawei\DevEco Studio\tools\hvigor\bin\hvigorw.bat" (
    set "DEVECO_HOME=C:\Program Files\Huawei\DevEco Studio"
  ) else if exist "F:\softwares\DevEco Studio\tools\hvigor\bin\hvigorw.bat" (
    set "DEVECO_HOME=F:\softwares\DevEco Studio"
  )
)

if not defined DEVECO_HOME (
  echo [AVera] DEVECO_HOME not found. Set DEVECO_HOME to your DevEco Studio directory.
  exit /b 1
)

set "DEVECO_SDK_HOME=%DEVECO_HOME%\sdk"
set "PATH=%DEVECO_HOME%\jbr\bin;%DEVECO_HOME%\tools\node;%PATH%"

cd /d "%~dp0"
python tools\fix_mpv_har.py --check
if errorlevel 1 (
  echo [AVera] Patching @mpv-ohos/mpv-arkts main entry...
  python tools\fix_mpv_har.py
)

"%DEVECO_HOME%\tools\hvigor\bin\hvigorw.bat" --mode module -p product=default assembleHap --no-daemon %*
