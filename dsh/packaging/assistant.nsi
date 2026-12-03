Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
RequestExecutionLevel user
Name "译禾小助手"
VIProductVersion "${PRODUCT_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "译禾小助手"
VIAddVersionKey /LANG=2052 "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=2052 "FileVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=2052 "FileDescription" "译禾小助手安装程序"
VIAddVersionKey /LANG=2052 "LegalCopyright" "译禾"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\YeeheAssistant"
InstallDirRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "InstallLocation"
Icon "${APP_ICON}"
UninstallIcon "${APP_ICON}"
!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
ShowInstDetails show
SetCompressor zlib
!define MUI_FINISHPAGE_RUN "$INSTDIR\译禾小助手.exe"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "此安装包需要 Windows x64。"
    Abort
  ${EndIf}
FunctionEnd

Section "安装译禾小助手"
  SetShellVarContext current
  IfFileExists "$INSTDIR\runtime\DeepSeek Harness.exe" check_runtime unpack
  check_runtime:
  ; Probe write access before extracting any files into an existing installation.
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\runtime\DeepSeek Harness.exe", i 0x40000000, i 1, p 0, i 3, i 0, p 0) p.r1'
  StrCmp $1 -1 busy
  System::Call 'kernel32::CloseHandle(p r1)'
  Goto unpack
  busy:
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "请从系统托盘退出译禾小助手，然后重试安装。" /SD IDCANCEL IDRETRY check_runtime
    SetErrorLevel 2
    Abort
  unpack:
  IfFileExists "$INSTDIR\.yeehe-update\lock" 0 unpack_files
  IfFileExists "$INSTDIR\app\update\assistant_patch.py" 0 unpack_files
  ExecWait '"$INSTDIR\runtime\resources\runtime\primary-runtime\dependencies\python\pythonw.exe" -I -X utf8 "$INSTDIR\app\update\assistant_patch.py" recover "$INSTDIR"' $0
  StrCmp $0 0 unpack_files
  MessageBox MB_OK|MB_ICONSTOP "更新文件正在使用。请退出译禾小助手后重试安装。" /SD IDOK
  SetErrorLevel 2
  Abort
  unpack_files:
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "${SEVENZIP}\7z.exe"
  File "${SEVENZIP}\7z.dll"
  SetCompress off
  File "/oname=desktop.7z" "${RUNTIME_ARCHIVE}"
  SetCompress auto
  DetailPrint "正在安装官方 DeepSeek Harness Desktop 运行时…"
  CreateDirectory "$INSTDIR\runtime"
  nsExec::ExecToLog '"$PLUGINSDIR\7z.exe" x "$PLUGINSDIR\desktop.7z" -y -bd -bso0 -bsp0 -o"$INSTDIR\runtime"'
  Pop $0
  StrCmp $0 0 extract_ok
    MessageBox MB_OK|MB_ICONSTOP "运行时解压失败。请退出已打开的译禾小助手，并检查磁盘空间后重试。" /SD IDOK
    SetErrorLevel 2
    Abort
  extract_ok:
  ; This distribution pins DSH to the version tested with its plugins.
  ; Upstream Desktop treats the absence of its feed file as updates disabled.
  Delete "$INSTDIR\runtime\resources\app-update.yml"
  SetOutPath "$INSTDIR\runtime\resources"
  File "/oname=app.asar" "${BRANDED_ASAR}"
  File "/oname=yeehe-icon.png" "${APP_LOGO}"
  File "/oname=yeehe-tray.ico" "${APP_ICON}"
  SetOutPath "$INSTDIR\app"
  File /r "${STAGE}\app\*"
  SetOutPath "$INSTDIR"
  File "/oname=译禾小助手.exe" "${LAUNCHER}"
  WriteUninstaller "$INSTDIR\卸载译禾小助手.exe"
  ; /PORTABLE is used for validation and leaves existing user's shortcuts untouched.
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  IfErrors 0 done
  CreateShortCut "$SMPROGRAMS\译禾小助手.lnk" "$INSTDIR\译禾小助手.exe" "" "$INSTDIR\runtime\resources\yeehe-tray.ico" 0
  CreateShortCut "$DESKTOP\译禾小助手.lnk" "$INSTDIR\译禾小助手.exe" "" "$INSTDIR\runtime\resources\yeehe-tray.ico" 0
  ; Record the actual shell folders, including redirected desktops.
  FileOpen $2 "$INSTDIR\runtime\resources\yeehe-shortcuts.txt" w
  FileWriteUTF16LE $2 "$SMPROGRAMS\译禾小助手.lnk$\r$\n$DESKTOP\译禾小助手.lnk"
  FileClose $2
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "DisplayName" "译禾小助手"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "DisplayIcon" "$INSTDIR\译禾小助手.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "UninstallString" '"$INSTDIR\卸载译禾小助手.exe"'
  done:
  ClearErrors
  ${GetOptions} $0 "/UPDATE" $1
  IfErrors +2
  Exec '"$INSTDIR\译禾小助手.exe"'
SectionEnd

Section "Uninstall"
  IfFileExists "$INSTDIR\app\dsh\package-build.json" 0 done
  SetShellVarContext current
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant" "DisplayIcon"
  StrCmp $0 "$INSTDIR\译禾小助手.exe" 0 files
  Delete "$SMPROGRAMS\译禾小助手.lnk"
  Delete "$DESKTOP\译禾小助手.lnk"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\YeeheAssistant"
  files:
  RMDir /r "$INSTDIR\runtime"
  RMDir /r "$INSTDIR\app"
  Delete "$INSTDIR\.yeehe-update\lock"
  RMDir "$INSTDIR\.yeehe-update"
  Delete "$INSTDIR\译禾小助手.exe"
  Delete "$INSTDIR\卸载译禾小助手.exe"
  RMDir "$INSTDIR"
  done:
SectionEnd
