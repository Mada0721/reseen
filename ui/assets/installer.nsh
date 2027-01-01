; Reseen closes its processes to other programs, which hides where they run from.
; The usual check looks for that place and would miss an open Reseen, so this one looks for the name.
!macro customCheckAppRunning
  !define OmniId ${__LINE__}
  StrCpy $R1 0
  omniCheck_${OmniId}:
    nsExec::Exec `"$SYSDIR\cmd.exe" /C tasklist /FI "IMAGENAME eq ${APP_EXECUTABLE_FILENAME}" /FO CSV /NH | "$SYSDIR\findstr.exe" /B /I /C:"\"${APP_EXECUTABLE_FILENAME}\""`
    Pop $R0
    StrCmp $R0 0 0 omniClosed_${OmniId}
    IntCmp $R1 0 0 omniStop_${OmniId} omniStop_${OmniId}
    ${ifNot} ${isUpdated}
      MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION "$(appRunning)" /SD IDOK IDOK omniStop_${OmniId}
      Quit
    ${endIf}
  omniStop_${OmniId}:
    IntOp $R1 $R1 + 1
    IntCmp $R1 5 0 omniKill_${OmniId} 0
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$(appCannotBeClosed)" /SD IDCANCEL IDRETRY omniKill_${OmniId}
    Quit
  omniKill_${OmniId}:
    DetailPrint "$(appClosing)"
    ; The background service leaves by itself as soon as the app is gone.
    nsExec::Exec `"$SYSDIR\taskkill.exe" /F /T /IM "${APP_EXECUTABLE_FILENAME}"`
    Pop $R0
    Sleep 1500
    Goto omniCheck_${OmniId}
  omniClosed_${OmniId}:
  !undef OmniId
!macroend
