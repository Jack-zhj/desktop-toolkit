; ---------------------------------------------------------------
; 桌面小工具 安装程序（NSIS 3.x）
; 用法：makensis /INPUTCHARSET UTF8 installer\desktop_tool.nsi
;      或 python tools/make_dist.py（自动编译 + 出 zip + 校验值）
;
; 打包的是 dist\桌面小工具（onedir）而不是单文件：
; onedir 的主程序不依赖 exe 尾部的自解压数据，跨机器传输被安全软件
; 改写头部/截断尾部时照样能启动；单文件 exe 一旦尾部 cookie 丢失，
; 就会报 "Could not load PyInstaller's embedded PKG archive"。
; ---------------------------------------------------------------
Unicode true

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

!define APP_NAME    "桌面小工具"
!define APP_VER     "2.0.0"
!define APP_PUB     "兰志杰编程小工具"
!define APP_EXE     "桌面小工具.exe"
!define STUB_EXE    "桌面小工具_托盘.exe"
!define SRC         "..\dist\桌面小工具"
!define ICON        "..\assets\app.ico"
!define OUT         "..\dist\${APP_NAME}_安装包_v${APP_VER}.exe"
!define UNINST_KEY  "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP_NAME}"
!define RUN_KEY     "Software\Microsoft\Windows\CurrentVersion\Run"

Name "${APP_NAME} ${APP_VER}"
OutFile "${OUT}"
; 装到用户目录：不需要 UAC，也不会踩 WOW64 对 Program Files 的重定向
InstallDir "$LOCALAPPDATA\Programs\${APP_NAME}"
InstallDirRegKey HKCU "Software\${APP_NAME}" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText "${APP_NAME} ${APP_VER} · ${APP_PUB}"

VIProductVersion "2.0.0.0"
VIAddVersionKey "ProductName"     "${APP_NAME}"
VIAddVersionKey "CompanyName"     "${APP_PUB}"
VIAddVersionKey "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey "FileVersion"     "${APP_VER}"
VIAddVersionKey "ProductVersion"  "${APP_VER}"
VIAddVersionKey "LegalCopyright"  "免费使用，风险自负"

!define MUI_ICON   "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 ${APP_NAME} ${APP_VER}"
!define MUI_WELCOMEPAGE_TEXT "整理 · 清理 · 排查一体化的小工具。$\r$\n$\r$\n本向导会把它装到你的电脑上，并创建桌面与开始菜单快捷方式。$\r$\n$\r$\n托盘图标由独立的原生小程序负责（常驻约 2 MB），关掉主窗口后仍可从托盘唤回。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行 ${APP_NAME}"
!define MUI_FINISHPAGE_SHOWREADME ""
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

; --------------------------------------------------------------- 安装
Function .onInit
  ; 覆盖安装前先结束正在运行的界面/托盘，否则文件被占用，会报 WinError 32
  nsExec::ExecToLog 'taskkill /F /IM "${APP_EXE}"'
  nsExec::ExecToLog 'taskkill /F /IM "${STUB_EXE}"'
  Sleep 400
  ; 已在运行的话给个提示，避免用户以为卡住
FunctionEnd

Section "主程序" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r /x "_selftest.txt" "${SRC}\*.*"

  ; 卸载程序
  WriteUninstaller "$INSTDIR\uninstall.exe"

  ; 快捷方式
  CreateShortCut "$DESKTOP\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "${ICON}" 0
  CreateDirectory "$SMPROGRAMS\${APP_NAME}"
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}" "" "${ICON}" 0
  CreateShortCut "$SMPROGRAMS\${APP_NAME}\卸载 ${APP_NAME}.lnk" "$INSTDIR\uninstall.exe"

  ; 安装位置（供下次升级时沿用同一目录）
  WriteRegStr HKCU "Software\${APP_NAME}" "InstallDir" "$INSTDIR"

  ; 控制面板「程序和功能」里的条目
  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayName"     "${APP_NAME}"
  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayVersion"  "${APP_VER}"
  WriteRegStr   HKCU "${UNINST_KEY}" "Publisher"       "${APP_PUB}"
  WriteRegStr   HKCU "${UNINST_KEY}" "DisplayIcon"     "$INSTDIR\${APP_EXE}"
  WriteRegStr   HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr   HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr   HKCU "${UNINST_KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNINST_KEY}" "EstimatedSize" "$0"
SectionEnd

; --------------------------------------------------------------- 卸载
Section "Uninstall"
  nsExec::ExecToLog 'taskkill /F /IM "${APP_EXE}"'
  nsExec::ExecToLog 'taskkill /F /IM "${STUB_EXE}"'
  Sleep 400

  DeleteRegValue HKCU "${RUN_KEY}" "${APP_NAME}"
  DeleteRegValue HKCU "Software\DeskTool" "AutostartConfigured"

  Delete "$DESKTOP\${APP_NAME}.lnk"
  RMDir /r "$SMPROGRAMS\${APP_NAME}"

  Delete "$INSTDIR\uninstall.exe"
  RMDir /r "$INSTDIR"

  DeleteRegKey HKCU "${UNINST_KEY}"
  DeleteRegKey HKCU "Software\${APP_NAME}"

  ; 数据目录里放着加密索引与救援密钥，默认保留，必须用户明确同意才删
  IfSilent keep_data
  MessageBox MB_YESNO|MB_ICONEXCLAMATION \
    "是否同时删除配置、日志与加密索引？$\r$\n位置：$LOCALAPPDATA\DeskTool$\r$\n$\r$\n\
     ！删掉之后「忘记密码 · 免密救援」会失效，被隐藏的原文件需要手动恢复显示。" \
    /SD IDNO IDYES del_data
  Goto keep_data
del_data:
  RMDir /r "$LOCALAPPDATA\DeskTool"
keep_data:
SectionEnd
