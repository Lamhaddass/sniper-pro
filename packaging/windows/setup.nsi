Unicode true
Name "SNIPER PRO 0.12.0"
Caption "SNIPER PRO Setup"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\SNIPER PRO Desktop"
OutFile "${Output}"
SetCompressor zlib
ShowInstDetails show
ShowUninstDetails show
!define Key "Software\Microsoft\Windows\CurrentVersion\Uninstall\SniperProDesktop"

Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section
  ReadRegStr $0 HKCU "${Key}" "InstallLocation"
  StrCmp $0 "" verify_folder
  StrCmp $0 "$INSTDIR" verify_folder
    SetErrorLevel 4
    Abort "Reinstall to the registered SNIPER PRO Desktop folder."
  verify_folder:
  IfFileExists "$INSTDIR\sniper-pro-v012.install" verified
  IfFileExists "$INSTDIR\*.*" 0 verified
    SetErrorLevel 4
    Abort "Pick an empty folder or the existing SNIPER PRO Desktop install."
  verified:
  SetOutPath "$INSTDIR"
  FileOpen $0 "$INSTDIR\sniper-pro-v012.install" w
  FileWrite $0 "SNIPER PRO Desktop"
  FileClose $0
  !include "${Payload}\install-files.nsh"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  SetOutPath "$INSTDIR"
  CreateDirectory "$SMPROGRAMS\SNIPER PRO Desktop"
  CreateShortCut "$SMPROGRAMS\SNIPER PRO Desktop\Launch.lnk" "$INSTDIR\Launch.cmd"
  WriteRegStr HKCU "${Key}" "DisplayName" "SNIPER PRO Desktop"
  WriteRegStr HKCU "${Key}" "DisplayVersion" "0.12.0"
  WriteRegStr HKCU "${Key}" "Publisher" "Lamhaddass"
  WriteRegStr HKCU "${Key}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${Key}" "InstallLocation" "$INSTDIR"
SectionEnd

Section "Uninstall"
  IfFileExists "$INSTDIR\sniper-pro-v012.install" 0 invalid
  ReadRegStr $0 HKCU "${Key}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 invalid
  !include "${Payload}\uninstall-files.nsh"
  Delete "$SMPROGRAMS\SNIPER PRO Desktop\Launch.lnk"
  RMDir "$SMPROGRAMS\SNIPER PRO Desktop"
  DeleteRegKey HKCU "${Key}"
  Delete "$INSTDIR\sniper-pro-v012.install"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Goto done
  invalid:
    SetErrorLevel 4
    Abort "SNIPER PRO installation could not be verified."
  done:
SectionEnd
