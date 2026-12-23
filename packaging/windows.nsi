Unicode true
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\@KEY@"
!define UI "tmux Image Paste.exe"
!define ENGINE "engine\tmux-image-paste-engine.exe"
Name "@NAME@"
OutFile "@OUTPUT@"
Icon "@ICON@"
UninstallIcon "@ICON@"
SetCompressor /SOLID lzma
InstallDir "$LOCALAPPDATA\Programs\@NAME@"
; NSIS strips the quotes and the file name. v0.2 wrote only this value.
InstallDirRegKey HKCU "${KEY}" "UninstallString"
RequestExecutionLevel user
ShowInstDetails nevershow
LoadLanguageFile "${NSISDIR}\Contrib\Language files\Korean.nlf"
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

!macro CheckUnlocked FILE
  ; A running program cannot be opened for writing.
  ${If} ${FileExists} "$INSTDIR\${FILE}"
    ClearErrors
    FileOpen $1 "$INSTDIR\${FILE}" a
    ${If} ${Errors}
      StrCpy $0 1
    ${Else}
      FileClose $1
    ${EndIf}
  ${EndIf}
!macroend

!include LogicLib.nsh
!macro StopApp UN
Function ${UN}StopApp
  ; $INSTDIR must not be the working directory of anything we start.
  SetOutPath "$TEMP"
  ${If} ${FileExists} "$INSTDIR\${ENGINE}"
    ExecWait '"$INSTDIR\${UI}" --quit'
    ExecWait '"$INSTDIR\${ENGINE}" --stop'
  ${ElseIf} ${FileExists} "$INSTDIR\${UI}"
    ExecWait '"$INSTDIR\${UI}" --stop'
  ${EndIf}
  StrCpy $2 0
  ${Do}
    StrCpy $0 0
    !insertmacro CheckUnlocked "${UI}"
    !insertmacro CheckUnlocked "${ENGINE}"
    ${If} $0 = 0
      Return
    ${EndIf}
    IntOp $2 $2 + 1
    Sleep 500
  ${LoopUntil} $2 >= 20
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "tmux Image Paste가 아직 실행 중입니다. 창과 tray에서 종료한 뒤 다시 시도하세요." /SD IDCANCEL IDRETRY retry
  SetErrorLevel 2
  Quit
  retry:
  Call ${UN}StopApp
FunctionEnd
!macroend
!insertmacro StopApp ""
!insertmacro StopApp "un."

!macro RemoveFiles
  ; Only what an installer created: the user may have chosen a folder with other files.
  RMDir /r "$INSTDIR\engine"
  RMDir /r "$INSTDIR\licenses"
  RMDir /r "$INSTDIR\manual"
  RMDir /r "$INSTDIR\_internal" ; v0.2
  Delete "$INSTDIR\${UI}"
!macroend

Section
  Call StopApp
  !insertmacro RemoveFiles
  SetOutPath "$INSTDIR"
  File /r "@SOURCE@\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "@NAME@"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "@VERSION@"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\${UI}"
  WriteRegStr HKCU "${KEY}" "Publisher" "@PUBLISHER@"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" @SIZE_KB@
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  CreateShortcut "$SMPROGRAMS\@NAME@.lnk" "$INSTDIR\${UI}"
  CreateShortcut "$SMPROGRAMS\@NAME@ 사용 설명서.lnk" "$INSTDIR\manual\index.html"
  ; An update must not bring back a desktop shortcut the user removed.
  ${IfNot} ${Silent}
    CreateShortcut "$DESKTOP\@NAME@.lnk" "$INSTDIR\${UI}"
  ${EndIf}
SectionEnd

; After a silent install the updater opens the app itself.
Function .onInstSuccess
  ${IfNot} ${Silent}
    Exec '"$INSTDIR\${UI}"'
  ${EndIf}
FunctionEnd

Section "Uninstall"
  Call un.StopApp
  !insertmacro RemoveFiles
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\@NAME@.lnk"
  Delete "$SMPROGRAMS\@NAME@ 사용 설명서.lnk"
  Delete "$DESKTOP\@NAME@.lnk"
  DeleteRegKey HKCU "${KEY}"
SectionEnd
