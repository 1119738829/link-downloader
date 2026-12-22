; 链接解析下载器 安装包（Inno Setup 6）
; 由 tools/build_release.py 指定本次目录、版本和打包标记
; 先运行 PyInstaller 生成 dist\链接解析下载器，再打成安装包 dist\installer\LinkDownloader-x.y.z-windows-setup.exe
;
; 装在当前用户的 %LOCALAPPDATA%\Programs 下，不需要管理员权限。
; 设置、历史记录、登录信息、头像、日志在 %APPDATA%\VideoDownloader，卸载时保留（重装后还在）。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "链接解析下载器"
; exe 用英文名：exe 文件名是中文时，部分电脑一启动约 5 秒就闪退（GitHub #5、#21），改成英文就好。
; 快捷方式、开始菜单、卸载列表里显示的名字照旧是 AppName（中文）
#define AppExe "LinkDownloader.exe"
; 2.7.0 及以前的 exe 名
#define OldAppExe "链接解析下载器.exe"
; AI 助手：Codex、Claude Code 启动的是它
#define McpExe "LinkDownloaderMCP.exe"
#ifndef SrcDir
#define SrcDir "dist\链接解析下载器"
#endif
#define RuntimeDir "_internal-" + AppVersion
#ifndef InstalledExe
  #error 缺少本次安装版入口，请用 tools/build_release.py 构建
#endif
#ifndef InstalledMcp
  #error 缺少本次的 AI 助手入口
#endif
#ifndef Manifest
  #error 缺少安装文件清单
#endif
; 和软件里的 APP_ID（app\gui.py）一致：系统通知最上面显示软件名、任务栏把固定的图标和打开的窗口认成同一个，都靠它
#define AppUserModelID "VideoDownloader.App"

[Setup]
; AppId 不要改：升级安装靠它认出是同一个软件
AppId={{6F1E3C5A-8B2D-4C7E-9A41-2D5B7E0C9F13}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=MoyerZhang-Claude
AppPublisherURL=https://github.com/MoyerZhang-Claude/link-downloader
AppSupportURL=https://github.com/MoyerZhang-Claude/link-downloader/issues
AppUpdatesURL=https://github.com/MoyerZhang-Claude/link-downloader/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 装过的不再问位置（见 ShouldSkipPage）；原处装不了时，点「上一步」要有地方另选
DisableDirPage=no
PrivilegesRequired=lowest
OutputDir=dist\installer
OutputBaseFilename=LinkDownloader-{#AppVersion}-windows-setup
SetupIconFile=app\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; 由发起更新的程序自己保存任务、退出。不能按文件名终止其他副本或播放器。
CloseApplications=no
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
#ifdef BuildStamp
VersionInfoDescription={#AppName} {#BuildStamp}
#endif

[Languages]
Name: "chs"; MessagesFile: "installer\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "快捷方式："

[Files]
; 先在当前安装目录写入一套独立的运行库。全部校验成功后才替换入口。
Source: "{#Manifest}"; DestDir: "{app}\{#RuntimeDir}"; DestName: "installed-files.sha256"; Flags: ignoreversion
Source: "{#SrcDir}\_internal\*"; DestDir: "{app}\{#RuntimeDir}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SrcDir}\ffmpeg\*"; DestDir: "{app}\{#RuntimeDir}\ffmpeg"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#InstalledExe}"; DestDir: "{app}\{#RuntimeDir}"; DestName: "entry.new"; Flags: ignoreversion
Source: "{#InstalledMcp}"; DestDir: "{app}\{#RuntimeDir}"; DestName: "mcp.new"; Flags: ignoreversion

[UninstallDelete]
Type: files; Name: "{app}\{#AppExe}"
Type: files; Name: "{app}\{#McpExe}"
Type: files; Name: "{app}\{#RuntimeDir}\mcp.old"
Type: filesandordirs; Name: "{app}\{#RuntimeDir}.old"
Type: files; Name: "{app}\LinkDownloader.previous-{#AppVersion}.exe"

[Icons]
; 带上 AppUserModelID：系统通知最上面才显示「链接解析下载器」和图标（没有的话显示 VideoDownloader.App）
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "{#AppUserModelID}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "现在打开{#AppName}"; Flags: nowait postinstall skipifsilent; Check: CanStart
; 软件内更新是静默安装（/SILENT，只显示进度）：装完直接打开新版。
; 要写 postinstall：不写的话，Inno 在换好入口之前就来问要不要打开，永远打不开
Filename: "{app}\{#AppExe}"; Flags: nowait postinstall skipifnotsilent; Check: StartAfterUpdate

[UninstallRun]
; 卸载前先结束从安装文件夹里运行的程序（软件本身、网盘引擎、ffmpeg 等）。按路径找、不按进程名，
; 别处同名的程序（比如另一份解压版）不会被关掉。命令参数由 [Code] 里的 KillArgs 生成。
; RunOnceId 不要改：2.7.0 及以前在卸载记录里留了两条按进程名结束的命令（taskkill /im，会把别处同名的也关掉）。
; 卸载记录里同一个 RunOnceId 只执行最新的一条，所以用同样的两个 RunOnceId 把它们都盖掉（两条命令是一样的）。
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "{code:KillArgs}"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "{code:KillArgs}"; Flags: runhidden; RunOnceId: "KillEngine"

[Messages]
chs.WelcomeLabel2=将在你的电脑上安装 [name/ver]。%n%n一个输入框，解析视频和网盘分享链接。%n%n设置、历史记录和登录信息保存在你的用户数据文件夹里，以后升级或重装都不会丢。
; 文件写不进去时弹的窗口：先说怎么办（原来只有一句「MoveFile 失败；错误代码 5。拒绝访问」，用户只好点「跳过」，装完打不开）
chs.ErrorRenamingTemp=这个文件写不进去，多半是杀毒软件（360、火绒、电脑管家等）正在检查或者拦截它。%n%n请先点「重试」；还不行，就退出杀毒软件再点「重试」。%n不要点「跳过」：少了文件，软件会打不开。%n%n系统给的原因：
chs.ErrorCreatingTemp=这个文件写不进去，多半是杀毒软件（360、火绒、电脑管家等）正在检查或者拦截它。%n%n请先点「重试」；还不行，就退出杀毒软件再点「重试」。%n不要点「跳过」：少了文件，软件会打不开。%n%n系统给的原因：
chs.ErrorReplacingExistingFile=旧版的这个文件换不掉：杀毒软件正在检查它，或者有别的程序占着它。%n%n请等几秒再点「重试」；还不行，就退出杀毒软件、关掉正连着本软件的 AI 工具（Codex、Claude Code），或者重启电脑再安装。%n不要点「跳过」：新旧文件混在一起，软件会打不开。%n%n系统给的原因：

[Code]
// powershell.exe 的参数：结束从安装文件夹里运行的所有程序（软件本身、网盘引擎、ffmpeg 等，新旧 exe 名都算）。
// 只认路径在安装文件夹里的进程，不按进程名：别处的同名程序（另一份解压版、别的软件的 ffmpeg）不会被误杀。
// 跳过 unins*：卸载时卸载程序自己也在安装文件夹里。
// 仅供用户主动卸载。
function KillArgs(Param: String): String;
var
  Dir, Q: String;
begin
  Dir := ExpandConstant('{app}');
  Q := '''';
  StringChangeEx(Dir, Q, Q + Q, True);   // PowerShell 单引号字符串里的 ' 要写两遍
  // Escape：文件夹名里的 [ ] 不能当通配符
  Result := '-NoProfile -NonInteractive -Command "Get-Process | Where-Object Path -like ([WildcardPattern]::Escape(' +
            Q + Dir + Q + ') + ' + Q + '\*' + Q + ') | Where-Object Name -notlike ' + Q + 'unins*' + Q +
            ' | Stop-Process -Force -ErrorAction SilentlyContinue"';
end;

// 只等发起更新的那一个进程自行退出，不终止任何进程。静默升级不清目录。
function OpenProcess(Access: Cardinal; Inherit: Boolean; Pid: Cardinal): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(Handle: THandle; Millis: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function MoveFileEx(Existing, NewName: String; Flags: Cardinal): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';
function FileAttributes(Path: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';
function SetFileAttributes(Path: String; Attr: Cardinal): Boolean;
  external 'SetFileAttributesW@kernel32.dll stdcall';
function OpenPath(Path: String; Access, Share, Security, Creation, Flags, Template: Cardinal): THandle;
  external 'CreateFileW@kernel32.dll stdcall';
function CurrentProcessId(): Cardinal;
  external 'GetCurrentProcessId@kernel32.dll stdcall';
function DeviceIoControl(Device: THandle; Code, Give, GiveSize: Cardinal; Data: String; Size: Cardinal; var Got: Cardinal; Overlapped: Cardinal): Boolean;
  external 'DeviceIoControl@kernel32.dll stdcall';
function ProcessPath(Process: THandle; Flags: Cardinal; Path: String; var Size: Cardinal): Boolean;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';

const
  AppKey = '{6F1E3C5A-8B2D-4C7E-9A41-2D5B7E0C9F13}';
  NotInstalled = '这次没有安装，原来的版本没有动，还能用。';

type
  // 安装程序是 32 位的，每一项 4 个字节。大小对不上时系统不给，就当作查不到
  TProcessInfo = record
    ExitStatus, Peb, Affinity, Priority, Pid, Parent: Cardinal;
  end;

function QueryProcess(Process: THandle; Kind: Cardinal; var Info: TProcessInfo; Size: Cardinal; var Got: Cardinal): Cardinal;
  external 'NtQueryInformationProcess@ntdll.dll stdcall';

var
  UpdateDir, OldDigest, Backup, Pending, Leftover: String;
  ParentPid: Cardinal;
  Activated, CreatedBackup, McpComplete: Boolean;

function CanStart(): Boolean;
begin
  Result := Activated;
end;

function StartAfterUpdate(): Boolean;
begin
  Result := Activated and WizardSilent;
end;

function GetCustomSetupExitCode(): Integer;
begin
  if Activated then Result := 0 else Result := 8;
end;

function IsLink(const Path: String): Boolean;
var
  Attr: Cardinal;
begin
  Attr := FileAttributes(Path);
  Result := (Attr <> $FFFFFFFF) and ((Attr and $400) <> 0);
end;

// 这个文件夹里软件的入口，新旧名字都认。没有就是空的
function EntryIn(const Dir: String): String;
begin
  Result := AddBackslash(Dir) + '{#AppExe}';
  if not FileExists(Result) then Result := AddBackslash(Dir) + '{#OldAppExe}';
  if not FileExists(Result) or IsLink(Result) then Result := '';
end;

function KnownInstall(const Dir: String): Boolean;
var
  Rec: TFindRec;
  Data: AnsiString;
  FileName, Path: String;
begin
  Result := False;
  Path := AddBackslash(Dir);
  if EntryIn(Dir) = '' then Exit;
  if not FindFirst(Path + 'unins???.dat', Rec) then Exit;
  try
    repeat
      FileName := Path + Rec.Name;
      if (not IsLink(FileName)) and FileExists(ChangeFileExt(FileName, '.exe')) and
         (not IsLink(ChangeFileExt(FileName, '.exe'))) and LoadStringFromFile(FileName, Data) then
      begin
        Result := (Pos('Inno Setup Uninstall Log (b) 64-bit', String(Data)) = 1) and
                  (CompareText(String(Copy(Data, 65, 38)), AppKey) = 0);
        if Result then Exit;
      end;
    until not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

// Windows 不让安装程序顺着普通用户建的链接走（448）。是哪一层，没有就是空的。
// 共享文件夹（\\电脑\共享）走到顶还很长、不会再变短，也要停
function BlockedLink(Path: String): String;
var
  H: THandle;
begin
  Result := '';
  while (Length(Path) > 3) and (ExtractFileDir(Path) <> Path) do
  begin
    if IsLink(Path) then
    begin
      H := OpenPath(Path, 0, 7, 0, 3, $02000000, 0);
      if H <> $FFFFFFFF then CloseHandle(H)
      else if DLLGetLastError = 448 then Result := Path;
    end;
    Path := ExtractFileDir(Path);
  end;
end;

// 链接指向哪里：只读链接自己写的，不顺着走。看不懂就是空的
function LinkTarget(const Path: String): String;
var
  H: THandle;
  Data: String;
  Got: Cardinal;
begin
  Result := '';
  H := OpenPath(Path, 0, 7, 0, 3, $02200000, 0);
  if H = $FFFFFFFF then Exit;
  Data := StringOfChar(#0, 8192);
  // 每个字两个字节：1、2 是种类，5、6 是名字从哪开始、多长，正文从 9 开始（符号链接多一项，从 11 开始）
  if DeviceIoControl(H, $900A8, 0, 0, Data, 16384, Got, 0) and (Ord(Data[2]) = $A000) then
    case Ord(Data[1]) of
      $3: Result := Copy(Data, 9 + Ord(Data[5]) div 2, Ord(Data[6]) div 2);
      $C: Result := Copy(Data, 11 + Ord(Data[5]) div 2, Ord(Data[6]) div 2);
    end;
  CloseHandle(H);
  if Copy(Result, 1, 4) = '\??\' then Delete(Result, 1, 4);
  if Copy(Result, 2, 2) <> ':\' then Result := '';
end;

// 给 C 盘腾地方的工具会把文件夹搬走、原处留一个链接：换成真正的位置。换不了就原样
function RealDir(const Dir: String): String;
var
  Link, Target: String;
  I: Integer;
begin
  Result := RemoveBackslashUnlessRoot(Dir);
  for I := 1 to 8 do
  begin
    Link := BlockedLink(Result);
    if Link = '' then Exit;
    Target := LinkTarget(Link);
    if Target = '' then Exit;
    Result := RemoveBackslashUnlessRoot(AddBackslash(Target) + Copy(Result, Length(Link) + 2, MaxInt));
  end;
end;

// 系统里登记的安装位置。没装过是空的
function RegisteredDir(): String;
begin
  if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + AppKey + '_is1', 'InstallLocation', Result) and
     (Result <> '') then
    Result := RealDir(Result)
  else
    Result := '';
end;

// 这里放的是不是安装版。卸载程序会被杀毒软件、清理工具删掉，登记的就是这里也算：重装一遍正好补回来
function Installed(const Dir: String): Boolean;
begin
  Result := KnownInstall(Dir) or ((EntryIn(Dir) <> '') and (CompareText(RegisteredDir(), Dir) = 0));
end;

// 选中的、正在运行的这个文件，是不是一份安装版的入口
function IsEntry(const Path: String): Boolean;
begin
  Result := (Path <> '') and (CompareText(EntryIn(ExtractFileDir(Path)), Path) = 0) and Installed(ExtractFileDir(Path));
end;

// 是哪一份软件启动了安装程序：往上找两三层（中间隔着解压用的那一层）。它要是已经退出，就查不到
function Launcher(var Pid: Cardinal): String;
var
  H: THandle;
  Info: TProcessInfo;
  Size: Cardinal;
  I: Integer;
begin
  Pid := CurrentProcessId();
  for I := 1 to 4 do
  begin
    H := OpenProcess($1000, False, Pid);
    if H = 0 then Break;
    try
      Size := 2000;
      Result := StringOfChar(#0, Size);
      if ProcessPath(H, 0, Result, Size) then
      begin
        SetLength(Result, Size);
        if IsEntry(Result) then Exit;
      end;
      if QueryProcess(H, 0, Info, 24, Size) <> 0 then Break;
      Pid := Info.Parent;
    finally
      CloseHandle(H);
    end;
  end;
  Result := '';
  Pid := 0;
end;

// 选中的可能是桌面图标
function ShortcutTarget(const Path: String): String;
var
  Link: Variant;
begin
  Result := Path;
  try
    if CompareText(ExtractFileExt(Path), '.lnk') = 0 then
    begin
      Link := CreateOleObject('WScript.Shell');
      Link := Link.CreateShortcut(Path);
      Result := Link.TargetPath;
    end;
  except
    Log(GetExceptionMessage);
  end;
  if Result <> '' then Result := AddBackslash(RealDir(ExtractFileDir(Result))) + ExtractFileName(Result);
end;

// 2.9.2 及以前，在软件里点更新时没有告诉安装程序自己装在哪。更新的必须是正在用的那一份，不能猜、不能另装一份：
// 先看是谁启动的；它已经退出、查不到，就拿登记的位置问一声；登记的也不对，再请用户选。空的 = 不装了
function FindOldCopy(): String;
var
  Dir: String;
begin
  Result := Launcher(ParentPid);
  if Result <> '' then Exit;
  Dir := RegisteredDir();
  if (Dir <> '') and Installed(Dir) then
  begin
    case MsgBox('要更新的是这一份吗？' + #13#10#13#10 + EntryIn(Dir) + #13#10#13#10 +
                '点「是」就开始更新，装好后自动打开。不是这一份就点「否」，自己选。', mbConfirmation, MB_YESNOCANCEL) of
      IDYES: Result := EntryIn(Dir);
      IDCANCEL: Exit;
    end;
    if Result <> '' then Exit;
  end
  else
  begin
    Dir := ExpandConstant('{userdesktop}');
    if MsgBox('没有找到原来的软件装在哪里。' + #13#10#13#10 +
              '接下来请选出你平时打开的那一份：可以选桌面上的图标，也可以选安装文件夹里的 {#AppExe}。', mbInformation, MB_OKCANCEL) <> IDOK then Exit;
  end;
  repeat
    Result := '';
    if not GetOpenFileName('请选出你平时打开的那一份（桌面图标也行）', Result, Dir,
      '软件或者它的图标|{#AppExe};{#OldAppExe};*.lnk', 'exe') then
    begin
      Result := '';
      Exit;
    end;
    Result := ShortcutTarget(Result);
    if IsEntry(Result) then Exit;
    Dir := ExtractFileDir(Result);
  until MsgBox('这个不是用安装包装的那一份，没法更新它：' + #13#10#13#10 + Result + #13#10#13#10 + '要重新选吗？',
               mbError, MB_RETRYCANCEL) <> IDRETRY;
  Result := '';
end;

function InitializeSetup(): Boolean;
var
  Old: String;
  I: Integer;
begin
  Result := False;
  UpdateDir := ExpandConstant('{param:LDUPDATE|}');
  OldDigest := ExpandConstant('{param:LDEXE|}');
  ParentPid := StrToIntDef(ExpandConstant('{param:WAITPID|0}'), 0);
  if UpdateDir <> '' then
  begin
    if (ParentPid < 1) or (Length(OldDigest) <> 64) or
       (CompareText(UpdateDir, ExpandConstant('{param:DIR|}')) <> 0) then Exit;
  end
  else if (OldDigest <> '') or (ParentPid <> 0) then Exit
  else if WizardSilent and (ExpandConstant('{param:DIR|}') = '') then
  begin
    // 没有人看着的安装，问不了：没装过的装到默认位置，装过的装回原处，原处没有了就不装
    for I := 1 to ParamCount do
      if (CompareText(ParamStr(I), '/VERYSILENT') = 0) or
         (CompareText(ParamStr(I), '/SUPPRESSMSGBOXES') = 0) then
      begin
        Old := RegisteredDir();
        Result := (Old = '') or Installed(Old);
        Exit;
      end;
    Old := FindOldCopy();
    if Old = '' then
    begin
      MsgBox(NotInstalled, mbInformation, MB_OK);
      Exit;
    end;
    UpdateDir := ExtractFileDir(Old);
    try
      OldDigest := GetSHA256OfFile(Old);
    except
      MsgBox('读不了原来的程序，多半是杀毒软件正在检查它。过一会儿再更新。' + #13#10#13#10 + NotInstalled, mbError, MB_OK);
      Exit;
    end;
  end;
  Result := True;
end;

procedure InitializeWizard();
begin
  if UpdateDir <> '' then WizardForm.DirEdit.Text := UpdateDir
  else WizardForm.DirEdit.Text := RealDir(WizardDirValue);
end;

// 同一安装包修复或中断后重试。清单必须和包内完全相同，不能沿着链接写到别的目录。
function OwnRuntime(const Stage: String): Boolean;
var
  Names: TArrayOfString;
  Path, ManifestFile: String;
  I: Integer;
begin
  Result := False;
  ManifestFile := Stage + '\installed-files.sha256';
  if not FileExists(ManifestFile) or IsLink(ManifestFile) then Exit;
  if CompareText(GetSHA256OfFile(ManifestFile), '{#GetSHA256OfFile(Manifest)}') <> 0 then Exit;
  if not LoadStringsFromFile(ManifestFile, Names) or (GetArrayLength(Names) = 0) then Exit;
  for I := 0 to GetArrayLength(Names) - 1 do
  begin
    Path := Stage + '\' + Copy(Names[I], 66, MaxInt);
    while Length(Path) > Length(Stage) do
    begin
      if IsLink(Path) then Exit;
      Path := ExtractFileDir(Path);
    end;
  end;
  Result := True;
end;

// 软件还开着，它的 exe 就换不掉。刚退出时杀毒软件也可能还占着，先等几秒再说。用户不想等了返回 True
function StillOpen(const Exe: String): Boolean;
var
  H: THandle;
  I: Integer;
begin
  repeat
    for I := 1 to 12 do
    begin
      H := OpenPath(Exe, $40000000, 7, 0, 3, 0, 0);
      Result := (H = $FFFFFFFF) and (DLLGetLastError = 32);
      if H <> $FFFFFFFF then CloseHandle(H);
      if not Result then Exit;
      Sleep(250);
    end;
  until SuppressibleMsgBox('{#AppName} 还开着，要先退出才能装。' + #13#10#13#10 +
    '右键点屏幕右下角的托盘图标，选「退出」，再回来点「重试」。', mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY;
end;

// 更新的、装过的就装回原处，不再问。原处已经没有了（盘没插、搬走了）的要能另选
function ShouldSkipPage(PageID: Integer): Boolean;
var
  Dir: String;
begin
  Dir := RemoveBackslashUnlessRoot(WizardDirValue);
  Result := (PageID = wpSelectDir) and ((UpdateDir <> '') or (DirExists(Dir) and (CompareText(RegisteredDir(), Dir) = 0)));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Dir, Exe, Stage: String;
  H: THandle;
begin
  Dir := ExpandConstant('{app}');
  Result := BlockedLink(Dir);
  if Result <> '' then
  begin
    Result := '这个位置是一个链接，Windows 不让安装程序顺着它写文件：' + #13#10 + Result + #13#10#13#10 +
              '请点「上一步」，直接选文件夹真正所在的位置。';
    Exit;
  end;
  Exe := EntryIn(Dir);
  Stage := Dir + '\{#RuntimeDir}';
  Pending := Stage + '\entry.new';
  Result := '无法确认原安装位置，已停止。请在原目录修复安装。';
  if Dir = ExtractFileDrive(Dir) + '\' then Exit;
  if UpdateDir <> '' then
  begin
    if (CompareText(Dir, UpdateDir) <> 0) or not Installed(Dir) then Exit;
    if ParentPid > 0 then
    begin
      H := OpenProcess($100000, False, ParentPid);
      if H <> 0 then
      begin
        try
          if WaitForSingleObject(H, 30000) <> 0 then
          begin
            Result := '原程序还没退出。请等任务完成并退出后再试。';
            Exit;
          end;
        finally
          CloseHandle(H);
        end;
      end;
    end;
  end;
  if FileExists(Stage) or IsLink(Stage) or IsLink(Dir + '\{#AppExe}') or IsLink(Dir + '\{#OldAppExe}') then Exit;
  Backup := Dir + '\LinkDownloader.previous-{#AppVersion}.exe';
  if IsLink(Backup) then Exit;
  if Exe <> '' then
  begin
    Result := '这个文件夹里放的是免安装版，不能装在一起。请点「上一步」换一个文件夹。设置、历史记录和登录信息都会保留。';
    if not Installed(Dir) then Exit;
    Result := '{#AppName} 还开着。退出以后再装。';
    if StillOpen(Exe) then Exit;
    Result := '原来的程序刚才变了，已停止。请再更新一次。';
    if (OldDigest <> '') and (CompareText(GetSHA256OfFile(Exe), OldDigest) <> 0) then Exit;
  end;
  // 没有清单的，是上次没装完、撤回时有文件正被占着剩下的。先挪开，装好再删，没装成就放回去
  Leftover := Stage + '.old';
  if DirExists(Stage) and not FileExists(Stage + '\installed-files.sha256') then
  begin
    if DirExists(Leftover) then DelTree(Stage, True, True, True) else RenameFile(Stage, Leftover);
    Result := '上次没装完的文件还被别的程序占着。请重启电脑，再装一次。' + #13#10 + Stage;
    if DirExists(Stage) then Exit;
  end;
  if DirExists(Stage) then
  begin
    Result := '这里已经有一份 {#AppVersion}，内容和这个安装包不一样（以前装过测试包？）。' + #13#10 +
              '请先卸载软件，再装一次。设置、历史记录和登录信息都会保留。' + #13#10#13#10 + Stage;
    if not OwnRuntime(Stage) then Exit;
    // 同版本修复，保留原来的回退入口
    if (Exe <> '') and (CompareText(GetSHA256OfFile(Exe), '{#GetSHA256OfFile(InstalledExe)}') = 0) then Exe := '';
  end;
  if Exe <> '' then
  begin
    // 已经有的，和现在的程序一样就是上次更新断在半路留下的，接着用；不一样的不能盖掉
    Result := '旧版备份位置已被使用，未覆盖。请先移走这个文件：' + #13#10 + Backup;
    if not FileExists(Backup) then
    begin
      Result := '无法在原安装目录保存旧版。请检查剩余空间和写入权限，再重新更新。';
      if not FileCopy(Exe, Backup, True) then Exit;
      CreatedBackup := True;
    end;
    if GetSHA256OfFile(Backup) <> GetSHA256OfFile(Exe) then Exit;
    CreatedBackup := True;
  end;
  Result := '';
end;

procedure ActivateVersion();
var
  List: TArrayOfString;
  Base, Name, Exe: String;
  Complete: Boolean;
  I: Integer;
begin
  Base := ExpandConstant('{app}\{#RuntimeDir}\');
  if CompareText(GetSHA256OfFile(Base + 'installed-files.sha256'), '{#GetSHA256OfFile(Manifest)}') <> 0 then
    RaiseException('安装文件清单不完整。');
  if not LoadStringsFromFile(Base + 'installed-files.sha256', List) or (GetArrayLength(List) = 0) then
    RaiseException('没有读到安装文件清单。');
  for I := 0 to GetArrayLength(List) - 1 do
  begin
    Name := Copy(List[I], 66, MaxInt);
    Complete := FileExists(Base + Name) and (CompareText(GetSHA256OfFile(Base + Name), Copy(List[I], 1, 64)) = 0);
    if CompareText(Name, 'mcp.new') = 0 then
      McpComplete := Complete    // 少了它只是 AI 助手用不了，软件照常更新
    else if not Complete then
      RaiseException('这个文件刚装上就不见了或者不完整，多半是被杀毒软件删掉、拦下了：' + #13#10 + Base + Name + #13#10#13#10 +
                     '把安装文件夹加进杀毒软件的信任，再装一次。没有杀毒软件的话，看看磁盘是不是满了。');
  end;
  // 同一卷内原子替换入口。旧入口的副本和它原来的整套运行库仍在原目录。只读的换不掉，先去掉它的只读
  Exe := ExpandConstant('{app}\{#AppExe}');
  if FileExists(Exe) and ((FileAttributes(Exe) and 1) <> 0) then SetFileAttributes(Exe, FileAttributes(Exe) and not 1);
  if not MoveFileEx(Pending, Exe, $9) then
    RaiseException('新版的程序换不上去：' + SysErrorMessage(DLLGetLastError) + #13#10#13#10 + '请退出软件，再装一次。');
  Activated := True;
  // 旧名字的入口也要收走（副本已经留好了），不然任务栏上固定的图标打开的还是旧版
  Exe := ExpandConstant('{app}\{#OldAppExe}');
  if FileExists(Exe) and not IsLink(Exe) then
  begin
    if (FileAttributes(Exe) and 1) <> 0 then SetFileAttributes(Exe, FileAttributes(Exe) and not 1);
    DeleteFile(Exe);
  end;
end;

// AI 工具可能正连着旧的助手。运行中的 exe 不能覆盖，但可以改名：旧的照常用它自己那套运行库，下次连接就是新的。
// 换不了只影响 AI 助手，旧的还能用，所以不算更新失败。被杀毒软件删掉的，设置里的「AI 助手」会说。
procedure ActivateMcp();
var
  Target, Fresh, Aside: String;
begin
  Target := ExpandConstant('{app}\{#McpExe}');
  Fresh := ExpandConstant('{app}\{#RuntimeDir}\mcp.new');
  Aside := ExpandConstant('{app}\{#RuntimeDir}\mcp.old');
  if not McpComplete or IsLink(Target) or IsLink(Aside) then Exit;
  if MoveFileEx(Fresh, Target, $9) then Exit;
  if not MoveFileEx(Target, Aside, $9) then Exit;
  if not MoveFileEx(Fresh, Target, $9) then MoveFileEx(Aside, Target, $8);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Tail: String;
begin
  if CurStep <> ssPostInstall then Exit;
  try
    ActivateVersion();
    ActivateMcp();
  except
    // 这一步 Inno 已完成文件复制，单抛异常仍会报告成功。禁止启动，同时返回非零退出码。
    Log(GetExceptionMessage);
    // 2.7.0 及以前的程序是中文名，图标这时已经改成指向新名字：用旧程序补上，不然图标打不开
    if CreatedBackup and not FileExists(ExpandConstant('{app}\{#AppExe}')) then
      FileCopy(Backup, ExpandConstant('{app}\{#AppExe}'), True);
    if CreatedBackup then Tail := #13#10#13#10 + '原来的版本没有动，还能用。';
    SuppressibleMsgBox('没有装好。' + #13#10#13#10 + GetExceptionMessage + Tail, mbError, MB_OK, IDOK);
  end;
end;

// 最后一页 Inno 总是写「安装完成」
procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID <> wpFinished) or Activated then Exit;
  WizardForm.FinishedHeadingLabel.Caption := '没有装好';
  WizardForm.FinishedLabel.Caption := '请按刚才的提示处理，再装一次。';
  if CreatedBackup then WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + '原来的版本没有动，还能用。';
end;

procedure DeinitializeSetup();
var
  Exe: String;
begin
  if DirExists(Leftover) then
    if Activated then DelTree(Leftover, True, True, True)
    else RenameFile(Leftover, ChangeFileExt(Leftover, ''));
  if Activated or not CreatedBackup or not FileExists(Backup) then Exit;
  Exe := EntryIn(ExpandConstant('{app}'));
  if Exe <> '' then
    if GetSHA256OfFile(Backup) = GetSHA256OfFile(Exe) then
    begin
      SetFileAttributes(Backup, FileAttributes(Backup) and not 1);
      DeleteFile(Backup);
    end;
end;
