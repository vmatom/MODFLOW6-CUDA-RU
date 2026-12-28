unit ModelMuseGpuUnit;

// One forward run. No model settings or process-wide environment changes.
interface

uses
  Vcl.Buttons;

procedure SetGpuGlyph(Button: TSpeedButton);
function GpuSolverPath: string;
function GpuMonitorPath: string;
procedure StartGpuRun(const ModelDirectory, DeviceId: string);

implementation

uses
  Winapi.Windows, System.Types, System.SysUtils, System.Classes, System.IOUtils,
  Vcl.Graphics, Vcl.Forms;

procedure SetGpuGlyph(Button: TSpeedButton);
var
  B: TBitmap;
  C: TCanvas;
  W, H: Integer;
begin
  W := Button.Width - 4;
  H := Button.Height - 4;
  B := TBitmap.Create;
  try
    B.SetSize(W, H);
    C := B.Canvas;
    C.Brush.Color := clFuchsia;
    C.FillRect(Rect(0, 0, W, H));
    C.Brush.Color := RGB(190, 245, 154);
    C.Pen.Color := RGB(115, 180, 78);
    C.RoundRect(0, 0, W, H, 7, 7);
    C.Font.Name := 'Segoe UI';
    C.Font.Style := [fsBold];
    C.Font.Color := clBlack;
    C.Font.Height := -MulDiv(H, 12, 19);
    C.Brush.Style := bsClear;
    C.TextOut((W - C.TextWidth('GPU')) div 2,
      (H - C.TextHeight('GPU')) div 2, 'GPU');
    B.TransparentColor := clFuchsia;
    B.Transparent := True;
    Button.Glyph.Assign(B);
  finally
    B.Free;
  end;
end;

function GpuSolverPath: string;
begin
  Result := ExpandFileName(ExtractFilePath(Application.ExeName) + '..\gpu\solver\mf6.exe');
end;

function GpuMonitorPath: string;
begin
  Result := ExtractFilePath(Application.ExeName) + 'ModelMonitor.exe';
end;

function DeviceEnvironment(const DeviceId: string): string;
const
  Prefix = 'MODELMUSE_GPU_DEVICE=';
var
  Env, P: PWideChar;
  Entry: string;
  Lines: TStringList;
begin
  // ModelMonitor passes its environment to MF6. Include the hidden drive
  // entries (=C:=...) and replace any inherited selection only in this child.
  if (DeviceId = '') or (Pos(#0, DeviceId) <> 0) then
    raise Exception.Create('Select a GPU before running the model.');
  Lines := TStringList.Create;
  try
    Env := GetEnvironmentStringsW;
    if Env = nil then
      RaiseLastOSError;
    try
      P := Env;
      while P^ <> #0 do
      begin
        Entry := P;
        if not SameText(Copy(Entry, 1, Length(Prefix)), Prefix) then
          Lines.Add(Entry);
        Inc(P, Length(Entry) + 1);
      end;
    finally
      FreeEnvironmentStringsW(Env);
    end;
    Lines.Add(Prefix + DeviceId);
    Lines.Sort;
    // The implicit NUL terminator of a Delphi UnicodeString adds the second NUL.
    Result := string.Join(#0, Lines.ToStringArray) + #0;
  finally
    Lines.Free;
  end;
end;

procedure StartGpuRun(const ModelDirectory, DeviceId: string);
var
  Monitor, Solver, Cmd, Env: string;
  SI: TStartupInfo;
  PI: TProcessInformation;
begin
  Monitor := GpuMonitorPath;
  Solver := GpuSolverPath;
  if not FileExists(Monitor) then
    raise Exception.Create('ModelMonitor.exe is missing from the ModelMuse GPU bin folder.');
  if not FileExists(Solver) then
    raise Exception.Create('The MODFLOW 6 GPU solver is missing. Check the installation.');
  if not FileExists(TPath.Combine(ModelDirectory, 'mfsim.nam')) then
    raise Exception.Create('The current export did not produce mfsim.nam.');
  Env := DeviceEnvironment(DeviceId);
  Cmd := '"' + Monitor + '" -m "' + Solver + '" -n mfsim.nam -mv 6';
  UniqueString(Cmd);
  SI := Default(TStartupInfo);
  SI.cb := SizeOf(SI);
  if not CreateProcessW(PWideChar(Monitor), PWideChar(Cmd), nil, nil, False,
    CREATE_UNICODE_ENVIRONMENT, PWideChar(Env), PWideChar(ModelDirectory), SI, PI) then
    raise Exception.CreateFmt('Cannot start ModelMonitor (Windows error %d).', [GetLastError]);
  CloseHandle(PI.hThread);
  CloseHandle(PI.hProcess);
end;

end.
