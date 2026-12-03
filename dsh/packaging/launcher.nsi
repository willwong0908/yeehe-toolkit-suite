Unicode true
!include "FileFunc.nsh"
RequestExecutionLevel user
SilentInstall silent
AutoCloseWindow true
Name "译禾小助手"
VIProductVersion "${PRODUCT_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "译禾小助手"
VIAddVersionKey /LANG=2052 "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=2052 "FileVersion" "${PRODUCT_VERSION}"
VIAddVersionKey /LANG=2052 "FileDescription" "译禾小助手桌面启动器"
VIAddVersionKey /LANG=2052 "LegalCopyright" "译禾"
OutFile "${LAUNCHER}"
Icon "${APP_ICON}"
Section
  SetOutPath "$EXEDIR"
  ClearErrors
  ${GetParameters} $0
  ${GetOptions} $0 "--reset-plugin-repairs" $1
  IfErrors normal
  Exec '"$EXEDIR\runtime\resources\runtime\primary-runtime\dependencies\python\pythonw.exe" -I -X utf8 "$EXEDIR\app\dsh\launch.py" --reset-plugin-repairs'
  Goto launched
normal:
  ClearErrors
  Exec '"$EXEDIR\runtime\resources\runtime\primary-runtime\dependencies\python\pythonw.exe" -I -X utf8 "$EXEDIR\app\dsh\launch.py"'
launched:
  IfErrors 0 done
  MessageBox MB_OK|MB_ICONSTOP "桌面运行时不完整，请重新运行译禾小助手安装包。"
  SetErrorLevel 1
  done:
SectionEnd
