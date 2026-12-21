[Setup]
AppId=RAG-PDF
AppName=RAG-PDF
AppVersion=1.1.0
LicenseFile=..\LICENSE
VersionInfoVersion=1.1.0.0
VersionInfoDescription=RAG-PDF payload {#PortableSHA}
DefaultDirName={autopf}\RAG-PDF
DefaultGroupName=RAG-PDF
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.19041
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\frontend\public\favicon.ico
UninstallDisplayIcon={app}\RAG-PDF.exe
DisableProgramGroupPage=yes
CloseApplications=yes
RestartApplications=no
UsedUserAreasWarning=no

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\RAG-PDF"; Filename: "{app}\RAG-PDF.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\RAG-PDF"; Filename: "{app}\RAG-PDF.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Code]
function HasWebView(Root: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root,
    'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version)
    and (Version <> '') and (Version <> '0.0.0.0');
end;

function InitializeSetup(): Boolean;
var
  Release: Cardinal;
begin
  Result := False;
  if not RegQueryDWordValue(HKLM32, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Release)
     or (Release < 528040) then begin
    MsgBox('Install Microsoft .NET Framework 4.8 or later and run setup again.', mbError, MB_OK);
    Exit;
  end;
  if not HasWebView(HKLM32) and (IsAdminInstallMode or not HasWebView(HKCU)) then begin
    MsgBox('Install the Microsoft Edge WebView2 Evergreen Runtime for the selected users and run setup again.', mbError, MB_OK);
    Exit;
  end;
  Result := True;
end;
