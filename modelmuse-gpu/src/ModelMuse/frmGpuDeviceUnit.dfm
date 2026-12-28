object frmGpuDevice: TfrmGpuDevice
  Left = 0
  Top = 0
  BorderIcons = [biSystemMenu]
  BorderStyle = bsDialog
  Caption = 'Run MODFLOW 6 on GPU'
  ClientHeight = 305
  ClientWidth = 584
  Color = clBtnFace
  Font.Charset = DEFAULT_CHARSET
  Font.Color = clWindowText
  Font.Height = -13
  Font.Name = 'Segoe UI'
  Font.Style = []
  Position = poOwnerFormCenter
  OnShow = ScanClick
  OnDestroy = FormDestroy
  object lblChoice: TLabel
    Left = 16
    Top = 13
    Width = 552
    Height = 20
    AutoSize = False
    Caption = 'Choose a graphics card for one forward simulation.'
  end
  object cboDevice: TComboBox
    Left = 16
    Top = 44
    Width = 552
    Height = 25
    Style = csDropDownList
    DropDownCount = 12
    TabOrder = 0
    OnChange = DeviceChange
  end
  object lblDetails: TLabel
    Left = 16
    Top = 82
    Width = 552
    Height = 38
    AutoSize = False
    ShowAccelChar = False
    WordWrap = True
  end
  object lblInfo: TLabel
    Left = 16
    Top = 132
    Width = 552
    Height = 52
    AutoSize = False
    Caption = 'ModelMuse will export the current model, including unsaved edits. Choose a separate output folder to keep earlier results. This run skips custom batch commands, MODPATH and ZoneBudget.'
    WordWrap = True
  end
  object lblStatus: TLabel
    Left = 16
    Top = 192
    Width = 552
    Height = 58
    AutoSize = False
    ShowAccelChar = False
    WordWrap = True
  end
  object btnRefresh: TButton
    Left = 16
    Top = 258
    Width = 102
    Height = 31
    Caption = '&Refresh'
    TabOrder = 1
    OnClick = ScanClick
  end
  object btnRun: TButton
    Left = 333
    Top = 258
    Width = 128
    Height = 31
    Caption = '&Run GPU'
    Default = True
    Enabled = False
    ModalResult = 1
    TabOrder = 2
  end
  object btnCancel: TButton
    Left = 469
    Top = 258
    Width = 99
    Height = 31
    Cancel = True
    Caption = 'Cancel'
    ModalResult = 2
    TabOrder = 3
  end
  object timerScan: TTimer
    Enabled = False
    Interval = 100
    OnTimer = PollScan
    Left = 195
    Top = 256
  end
end
