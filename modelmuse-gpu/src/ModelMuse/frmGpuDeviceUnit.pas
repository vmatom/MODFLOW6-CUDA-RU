unit frmGpuDeviceUnit;

interface

uses
  Winapi.Windows, System.Classes, System.SysUtils, Vcl.Controls, Vcl.Forms,
  Vcl.StdCtrls, Vcl.ExtCtrls;

type
  TfrmGpuDevice = class(TForm)
    lblChoice: TLabel;
    cboDevice: TComboBox;
    lblDetails: TLabel;
    lblInfo: TLabel;
    lblStatus: TLabel;
    btnRefresh: TButton;
    btnRun: TButton;
    btnCancel: TButton;
    timerScan: TTimer;
    procedure ScanClick(Sender: TObject);
    procedure PollScan(Sender: TObject);
    procedure DeviceChange(Sender: TObject);
    procedure FormDestroy(Sender: TObject);
  private
    FProcess, FRead: THandle;
    FStarted: UInt64;
    FReply: UTF8String;
    FIds: TStringList;
    FPrevious: string;
    procedure StopScan;
    procedure ReadReply;
    procedure ShowDevices;
  public
    class function Choose(AOwner: TForm; var LastId: string): Boolean; static;
  end;

implementation

uses
  System.JSON, System.UITypes, ModelMuseGpuUnit;

{$R *.dfm}

class function TfrmGpuDevice.Choose(AOwner: TForm; var LastId: string): Boolean;
var
  Picker: TfrmGpuDevice;
begin
  Picker := TfrmGpuDevice.Create(AOwner);
  try
    Picker.FIds := TStringList.Create;
    Picker.FPrevious := LastId;
    Result := Picker.ShowModal = mrOk;
    if Result then
      LastId := Picker.FIds[Picker.cboDevice.ItemIndex];
  finally
    Picker.Free;
  end;
end;

procedure TfrmGpuDevice.StopScan;
begin
  timerScan.Enabled := False;
  if FProcess <> 0 then
  begin
    // Only the inventory process belongs to this dialog. The launcher job
    // closes the associated discovery worker when the dialog is cancelled.
    if WaitForSingleObject(FProcess, 0) = WAIT_TIMEOUT then
      TerminateProcess(FProcess, 1);
    CloseHandle(FProcess);
    FProcess := 0;
  end;
  if FRead <> 0 then
  begin
    CloseHandle(FRead);
    FRead := 0;
  end;
  btnRefresh.Enabled := True;
end;

procedure TfrmGpuDevice.FormDestroy(Sender: TObject);
begin
  if Assigned(timerScan) and Assigned(btnRefresh) then StopScan;
  FIds.Free;
end;

procedure TfrmGpuDevice.ScanClick(Sender: TObject);
var
  Solver, Cmd, Dir: string;
  SA: TSecurityAttributes;
  SI: TStartupInfo;
  PI: TProcessInformation;
  WriteEnd, NullInput: THandle;
begin
  if timerScan.Enabled then Exit;
  btnRun.Enabled := False;
  cboDevice.Enabled := False;
  cboDevice.Clear;
  FIds.Clear;
  FReply := '';
  lblDetails.Caption := '';
  Solver := GpuSolverPath;
  if not FileExists(Solver) or not FileExists(GpuMonitorPath) then
  begin
    lblStatus.Caption := 'Missing GPU solver or ModelMonitor. Check the installation and click Refresh.';
    Exit;
  end;
  btnRefresh.Enabled := False;
  lblStatus.Caption := 'Looking for NVIDIA CUDA and AMD OpenCL FP64 devices...';
  try
    Dir := ExtractFileDir(Solver);
    Cmd := '"' + Solver + '" --list-devices';
    UniqueString(Cmd);
    SA := Default(TSecurityAttributes);
    SA.nLength := SizeOf(SA);
    SA.bInheritHandle := True;
    if not CreatePipe(FRead, WriteEnd, @SA, 0) then RaiseLastOSError;
    try
      if not SetHandleInformation(FRead, HANDLE_FLAG_INHERIT, 0) then RaiseLastOSError;
      NullInput := CreateFile('NUL', GENERIC_READ, FILE_SHARE_READ or FILE_SHARE_WRITE,
        @SA, OPEN_EXISTING, 0, 0);
      if NullInput = INVALID_HANDLE_VALUE then RaiseLastOSError;
      try
        SI := Default(TStartupInfo);
        SI.cb := SizeOf(SI);
        SI.dwFlags := STARTF_USESTDHANDLES;
        SI.hStdInput := NullInput;
        SI.hStdOutput := WriteEnd;
        SI.hStdError := WriteEnd;
        if not CreateProcessW(PWideChar(Solver), PWideChar(Cmd), nil, nil, True,
          CREATE_NO_WINDOW, nil, PWideChar(Dir), SI, PI) then RaiseLastOSError;
        FProcess := PI.hProcess;
        CloseHandle(PI.hThread);
      finally
        CloseHandle(NullInput);
      end;
    finally
      CloseHandle(WriteEnd);
    end;
    FStarted := GetTickCount64;
    timerScan.Enabled := True;
  except
    StopScan;
    lblStatus.Caption := 'Cannot start GPU discovery. Check the solver installation and click Refresh.';
  end;
end;

procedure TfrmGpuDevice.ReadReply;
var
  Available, Count: DWORD;
  Chunk: UTF8String;
begin
  // Read while the process is alive as well, so a full pipe cannot block it.
  while True do
  begin
    if not PeekNamedPipe(FRead, nil, 0, nil, @Available, nil) then
    begin
      if GetLastError = ERROR_BROKEN_PIPE then Exit;
      RaiseLastOSError;
    end;
    if Available = 0 then Exit;
    if Length(FReply) + Available > 1024 * 1024 then
      raise EReadError.Create('GPU inventory is too large.');
    SetLength(Chunk, Available);
    if not ReadFile(FRead, Chunk[1], Available, Count, nil) then RaiseLastOSError;
    if Count = 0 then Exit;
    SetLength(Chunk, Count);
    FReply := FReply + Chunk;
  end;
end;

procedure TfrmGpuDevice.PollScan(Sender: TObject);
var
  Code: DWORD;
begin
  try
    ReadReply;
    if WaitForSingleObject(FProcess, 0) = WAIT_TIMEOUT then
    begin
      if GetTickCount64 - FStarted > 20000 then
      begin
        StopScan;
        lblStatus.Caption := 'GPU discovery timed out. Check the drivers and click Refresh.';
      end;
      Exit;
    end;
    ReadReply;
    if not GetExitCodeProcess(FProcess, Code) then RaiseLastOSError;
    StopScan;
    if Code <> 0 then
      raise EReadError.Create('GPU discovery failed.');
    ShowDevices;
  except
    StopScan;
    cboDevice.Clear;
    cboDevice.Enabled := False;
    btnRun.Enabled := False;
    lblStatus.Caption := 'Could not read the GPU list. Check the solver and drivers, then click Refresh.';
  end;
end;

procedure TfrmGpuDevice.ShowDevices;
var
  Root, Item: TJSONValue;
  Cards, Warnings: TJSONArray;
  Card: TJSONObject;
  Id, Backend, Description, Bus, Status: string;
  Selected: Integer;
begin
  Root := TJSONObject.ParseJSONValue(string(FReply));
  try
    if not (Root is TJSONObject) then raise EReadError.Create('Invalid device list.');
    Cards := TJSONObject(Root).Values['devices'] as TJSONArray;
    if Cards = nil then raise EReadError.Create('No device list.');
    for Item in Cards do
    begin
      Card := Item as TJSONObject;
      Id := Card.GetValue<string>('id');
      Backend := Card.GetValue<string>('backend');
      Description := Card.GetValue<string>('name');
      Bus := Card.GetValue<string>('bus');
      if (Backend = 'cuda') and Id.StartsWith('cuda:') then
        Description := Description + '  |  CUDA'
      else if (Backend = 'opencl') and Id.StartsWith('opencl:') then
        Description := Description + '  |  OpenCL FP64 (experimental)'
      else
        Continue;
      if Bus <> '' then Description := Description + '  |  PCI ' + Bus;
      if FIds.IndexOf(Id) >= 0 then raise EReadError.Create('Ambiguous GPU ID.');
      FIds.Add(Id);
      cboDevice.Items.Add(Description);
    end;
    cboDevice.Enabled := FIds.Count > 0;
    if FIds.Count = 0 then
    begin
      lblStatus.Caption := 'No compatible GPU found. Check NVIDIA CUDA or AMD OpenCL FP64 support. Use the green Run button for CPU.';
      Exit;
    end;
    Selected := FIds.IndexOf(FPrevious);
    Status := '';
    if FPrevious = '' then Selected := 0
    else if Selected < 0 then Status := 'The previous GPU is unavailable. Select another graphics card.';
    Warnings := TJSONObject(Root).Values['warnings'] as TJSONArray;
    if Warnings <> nil then
      for Item in Warnings do Status := Trim(Status + ' ' + Item.Value);
    lblStatus.Caption := Status;
    cboDevice.ItemIndex := Selected;
    DeviceChange(cboDevice);
    if cboDevice.CanFocus then cboDevice.SetFocus;
  finally
    Root.Free;
  end;
end;

procedure TfrmGpuDevice.DeviceChange(Sender: TObject);
begin
  btnRun.Enabled := (cboDevice.ItemIndex >= 0) and not timerScan.Enabled;
  if btnRun.Enabled then
  begin
    FPrevious := FIds[cboDevice.ItemIndex];
    lblDetails.Caption := 'Device ID: ' + FPrevious;
  end
  else
    lblDetails.Caption := '';
end;

end.
