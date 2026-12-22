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
Type: files; Name: "{app}\LinkDownloader.previous-{#AppVersion}.exe"

[Icons]
; 带上 AppUserModelID：系统通知最上面才显示「链接解析下载器」和图标（没有的话显示 VideoDownloader.App）
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "{#AppUserModelID}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "现在打开{#AppName}"; Flags: nowait postinstall skipifsilent; Check: CanStart
; 软件内更新是静默安装（/SILENT，只显示进度）：装完直接打开新版
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: StartAfterUpdate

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

// 这里只等发起更新的那一个进程自行退出。静默升级不清目录、不改属性、不终止进程。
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

var
  UpdateDir, OldDigest, Backup, Pending: String;
  ParentPid: Integer;
  Activated, CreatedBackup: Boolean;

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

function KnownInstall(const Dir: String): Boolean;
var
  Rec: TFindRec;
  Data: AnsiString;
  FileName, Path: String;
begin
  Result := False;
  Path := AddBackslash(Dir);
  if not FileExists(Path + '{#AppExe}') or IsLink(Path + '{#AppExe}') then Exit;
  if not FindFirst(Path + 'unins???.dat', Rec) then Exit;
  try
    repeat
      FileName := Path + Rec.Name;
      if (not IsLink(FileName)) and FileExists(ChangeFileExt(FileName, '.exe')) and
         (not IsLink(ChangeFileExt(FileName, '.exe'))) and LoadStringFromFile(FileName, Data) then
      begin
        Result := (Pos('Inno Setup Uninstall Log (b) 64-bit', String(Data)) = 1) and
                  (CompareText(String(Copy(Data, 65, 38)), '{6F1E3C5A-8B2D-4C7E-9A41-2D5B7E0C9F13}') = 0);
        if Result then Exit;
      end;
    until not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

function InitializeSetup(): Boolean;
var
  Chosen: String;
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
    // 老版只传 /SILENT，没有传当前目录。无人值守时直接停，不能猜注册表里的位置。
    for I := 1 to ParamCount do
      if (CompareText(ParamStr(I), '/VERYSILENT') = 0) or
         (CompareText(ParamStr(I), '/SUPPRESSMSGBOXES') = 0) then Exit;
    Chosen := '';
    if not GetOpenFileName('旧版没有提供安装位置，请选中刚才打开的那一份 {#AppExe}',
      Chosen, '', '{#AppExe}|{#AppExe}', 'exe') then Exit;
    UpdateDir := ExtractFileDir(Chosen);
    if (CompareText(ExtractFileName(Chosen), '{#AppExe}') <> 0) or not KnownInstall(UpdateDir) then
    begin
      MsgBox('无法确认这份安装，请选中原安装目录里的 {#AppExe}。本次未安装。', mbError, MB_OK);
      Exit;
    end;
    OldDigest := GetSHA256OfFile(Chosen);
  end;
  Result := True;
end;

procedure InitializeWizard();
begin
  if UpdateDir <> '' then WizardForm.DirEdit.Text := UpdateDir;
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

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Dir, Parent, Exe, Stage: String;
  H: THandle;
begin
  Dir := ExpandConstant('{app}');
  Exe := Dir + '\{#AppExe}';
  Stage := Dir + '\{#RuntimeDir}';
  Pending := Stage + '\entry.new';
  Result := '无法确认原安装位置，已停止。请在原目录修复安装。';
  if Dir = ExtractFileDrive(Dir) + '\' then Exit;
  Parent := Dir;
  while Length(Parent) > 3 do
  begin
    if IsLink(Parent) then Exit;
    if ExtractFileDir(Parent) = Parent then Break;
    Parent := ExtractFileDir(Parent);
  end;
  if UpdateDir <> '' then
  begin
    if (CompareText(Dir, UpdateDir) <> 0) or not KnownInstall(Dir) then Exit;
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
    if CompareText(GetSHA256OfFile(Exe), OldDigest) <> 0 then Exit;
  end;
  if FileExists(Stage) or IsLink(Stage) or IsLink(Exe) then Exit;
  Backup := Dir + '\LinkDownloader.previous-{#AppVersion}.exe';
  if IsLink(Backup) then Exit;
  if DirExists(Stage) then
  begin
    Result := '无法确认这个目录里的文件属于本次安装，已停止。请检查安装位置。' + #13#10 + Stage;
    if not KnownInstall(Dir) or not OwnRuntime(Stage) then Exit;
    if CompareText(GetSHA256OfFile(Exe), '{#GetSHA256OfFile(InstalledExe)}') = 0 then
    begin
      // 同版本修复，保留原来的回退入口。
      Result := '';
      Exit;
    end;
    // 上次写库时中断，原程序和上次留下的备份都未变化。
    if FileExists(Backup) and (GetSHA256OfFile(Backup) = GetSHA256OfFile(Exe)) then
    begin
      Result := '';
      Exit;
    end;
  end;
  if FileExists(Backup) then
  begin
    Result := '旧版备份位置已被使用，未覆盖。请先移走这个文件：' + #13#10 + Backup;
    Exit;
  end;
  if FileExists(Exe) then
  begin
    if not KnownInstall(Dir) then Exit;
    Result := '无法在原安装目录保存旧版。请检查剩余空间和写入权限，再重新更新。';
    if not FileCopy(Exe, Backup, True) then Exit;
    CreatedBackup := True;
    if GetSHA256OfFile(Backup) <> GetSHA256OfFile(Exe) then Exit;
  end;
  Result := '';
end;

procedure ActivateVersion();
var
  List: TArrayOfString;
  Base, Path: String;
  I: Integer;
begin
  Base := ExpandConstant('{app}\{#RuntimeDir}\');
  if CompareText(GetSHA256OfFile(Base + 'installed-files.sha256'), '{#GetSHA256OfFile(Manifest)}') <> 0 then
    RaiseException('安装文件清单不完整，保留原版本。');
  if not LoadStringsFromFile(Base + 'installed-files.sha256', List) or (GetArrayLength(List) = 0) then
    RaiseException('没有读到安装文件清单，保留原版本。');
  for I := 0 to GetArrayLength(List) - 1 do
  begin
    Path := Base + Copy(List[I], 66, MaxInt);
    if not FileExists(Path) or (CompareText(GetSHA256OfFile(Path), Copy(List[I], 1, 64)) <> 0) then
      RaiseException('新文件不完整，保留原版本。请检查磁盘空间和写入权限。');
  end;
  // 同一卷内原子替换入口。旧入口的副本和它原来的整套运行库仍在原目录。
  if not MoveFileEx(Pending, ExpandConstant('{app}\{#AppExe}'), $9) then
    RaiseException('切换版本失败。请退出原程序并确认有写入权限后再试。');
  Activated := True;
end;

// AI 工具可能正连着旧的助手。运行中的 exe 不能覆盖，但可以改名：旧的照常用它自己那套运行库，下次连接就是新的。
// 换不了只影响 AI 助手，旧的还能用，所以不算更新失败。
procedure ActivateMcp();
var
  Target, Fresh, Aside: String;
begin
  Target := ExpandConstant('{app}\{#McpExe}');
  Fresh := ExpandConstant('{app}\{#RuntimeDir}\mcp.new');
  Aside := ExpandConstant('{app}\{#RuntimeDir}\mcp.old');
  if IsLink(Target) or IsLink(Aside) then Exit;
  if MoveFileEx(Fresh, Target, $9) then Exit;
  if not MoveFileEx(Target, Aside, $9) then Exit;
  if not MoveFileEx(Fresh, Target, $9) then MoveFileEx(Aside, Target, $8);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep <> ssPostInstall then Exit;
  try
    ActivateVersion();
    ActivateMcp();
  except
    // 这一步 Inno 已完成文件复制，单抛异常仍会报告成功。禁止启动，同时返回非零退出码。
    Log(GetExceptionMessage);
    SuppressibleMsgBox('更新没有完成。' + #13#10 + GetExceptionMessage, mbError, MB_OK, IDOK);
  end;
end;

procedure DeinitializeSetup();
begin
  if not Activated and CreatedBackup and FileExists(Backup) and FileExists(ExpandConstant('{app}\{#AppExe}')) then
    if GetSHA256OfFile(Backup) = GetSHA256OfFile(ExpandConstant('{app}\{#AppExe}')) then
      DeleteFile(Backup);
end;
