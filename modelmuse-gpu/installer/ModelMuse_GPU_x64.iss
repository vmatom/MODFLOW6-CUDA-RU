[Setup]
AppId={{77D87B49-089C-4C80-84EF-058FA3287B8D}
AppName=ModelMuse GPU
SetupArchitecture=x64
ArchiveExtraction=full
ExtraDiskSpaceRequired=3200000000
VersionInfoVersion=5.5.0.1
AppPublisher=Vladislav Mitrokhin
DisableProgramGroupPage=yes
AllowNoIcons=yes
InfoBeforeFile=install.txt
AppVersion=5.5.0-gpu-preview.1
AppVerName=ModelMuse GPU 5.5 (unofficial preview)
DefaultDirName={localappdata}\Programs\ModelMuse GPU
DefaultGroupName=ModelMuse GPU
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
UninstallDisplayIcon={app}\bin\ModelMuse_GPU.exe
OutputDir=..\dist
OutputBaseFilename=ModelMuse_GPU_5.5_Setup_x64
Compression=lzma2/normal
SolidCompression=yes
DiskSpanning=no
WizardStyle=modern
ChangesAssociations=no

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts"

[Files]
Source: "..\bin\ModelMuse_GPU.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "..\bin\ModelMonitor.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "..\bin\*Extractor.exe"; DestDir: "{app}\bin"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\bin\MF2005_Importer.exe"; DestDir: "{app}\bin"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\bin\EnhancedTemplateProcessor.exe"; DestDir: "{app}\bin"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\bin\GetValuesFromArrayFiles.exe"; DestDir: "{app}\bin"; Flags: ignoreversion skipifsourcedoesntexist
Source: "..\bin\Help\ModelMuse.chm"; DestDir: "{app}\bin\Help"; Flags: ignoreversion recursesubdirs
Source: "..\gpu\solver\mf6.exe"; DestDir: "{app}\gpu\solver"; Flags: ignoreversion
Source: "..\gpu\solver\libmf6.dll"; DestDir: "{app}\gpu\solver"; Flags: ignoreversion
Source: "..\gpu\solver\src\*.py"; DestDir: "{app}\gpu\solver\src"; Flags: ignoreversion
Source: "..\gpu\app\*.py"; DestDir: "{app}\gpu\app"; Flags: ignoreversion
Source: "..\gpu\app\*.cu"; DestDir: "{app}\gpu\app"; Flags: ignoreversion
Source: "..\gpu\app\*.cl"; DestDir: "{app}\gpu\app"; Flags: ignoreversion
Source: "..\gpu\runtime\*"; Excludes: "site-packages,__pycache__,*.pyc,*.pdb,ensurepip,idlelib,turtledemo"; DestDir: "{app}\gpu\runtime"; Flags: ignoreversion recursesubdirs
Source: "..\gpu\licenses\*"; DestDir: "{app}\gpu\licenses"; Flags: ignoreversion recursesubdirs
Source: "..\gpu\LICENSE"; DestDir: "{app}\gpu"; Flags: ignoreversion
Source: "..\gpu\LICENSING.md"; DestDir: "{app}\gpu"; Flags: ignoreversion
Source: "..\LICENSE.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\DISCLAIMER.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion

Source: "notices\*"; DestDir: "{app}\notices"; Flags: ignoreversion recursesubdirs
Source: "install.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\gpu\downloads.json"; DestDir: "{app}\gpu"; Flags: ignoreversion
Source: "https://files.pythonhosted.org/packages/13/37/a065dc3bd6e49423a6532c642ca7378d3f467b1ef44c2800c937af7f9739/filelock-3.29.4-py3-none-any.whl"; DestName: "filelock-3.29.4-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "dac1648087d5115554850d113e7dd8c83ab2d38e3435dde2d4f163847e57b767"; ExternalSize: 42757; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/e5/22/4222d7ddf3da30f363edaa98e329c2bce6c65497c9cb2810931c8b2c0fbc/fsspec-2026.6.0-py3-none-any.whl"; DestName: "fsspec-2026.6.0-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "02e0b71817df9b2169dc30a16832045764def1191b43dcff5bb85bdee212d2a1"; ExternalSize: 203949; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/62/a1/3d680cbfd5f4b8f15abc1d571870c5fc3e594bb582bc3b64ea099db13e56/jinja2-3.1.6-py3-none-any.whl"; DestName: "jinja2-3.1.6-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "85ece4451f492d0c13c5dd7c13a64681a86afae63a5f347908daf103ce6d2f67"; ExternalSize: 134899; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/83/8a/4414c03d3f891739326e1783338e48fb49781cc915b2e0ee052aa490d586/markupsafe-3.0.3-cp311-cp311-win_amd64.whl"; DestName: "markupsafe-3.0.3-cp311-cp311-win_amd64.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "de8a88e63464af587c950061a5e6a67d3632e36df62b986892331d4620a35c01"; ExternalSize: 15077; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/43/e3/7d92a15f894aa0c9c4b49b8ee9ac9850d6e63b03c9c32c0367a13ae62209/mpmath-1.3.0-py3-none-any.whl"; DestName: "mpmath-1.3.0-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "a0b2b9fe80bbcd81a6647ff13108738cfb482d481d826cc0e02f5b35e5c88d2c"; ExternalSize: 536198; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/9e/c9/b2622292ea83fbb4ec318f5b9ab867d0a28ab43c5717bb85b0a5f6b3b0a4/networkx-3.6.1-py3-none-any.whl"; DestName: "networkx-3.6.1-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "d47fbf302e7d9cbbb9e2555a0d267983d2aa476bac30e90dfbe5669bd57f3762"; ExternalSize: 2068504; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/c5/31/7fc6239c12bce7e931463251cca4426c465e1876ba3cc785402ef4dd8f4e/numpy-2.4.6-cp311-cp311-win_amd64.whl"; DestName: "numpy-2.4.6-cp311-cp311-win_amd64.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "1e254a00cdf42b1e4d5b3d68d33af63268d41340d8885df2ab6470f2e1500147"; ExternalSize: 12608406; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/b7/b9/c538f279a4e237a006a2c98387d081e9eb060d203d8ed34467cc0f0b9b53/packaging-26.0-py3-none-any.whl"; DestName: "packaging-26.0-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "b36f1fef9334a5588b4166f8bcd26a14e521f2b55e6b9de3aaa80d3ff7a37529"; ExternalSize: 74366; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/35/c4/dcd2d62b5944b6d5db53413a5899016ccd57ffcb7278f3f81655d25d2027/pywin32-312-cp311-cp311-win_amd64.whl"; DestName: "pywin32-312-cp311-cp311-win_amd64.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "d11417d84412f859b722fad0841b3614459ed0047f7542d8362e77884f6b6e8a"; ExternalSize: 6928825; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/52/c8/08629657ac6c0da198487ce8cd3de78e02cfde42b7f34117d56a3fe249dc/scipy-1.17.0-cp311-cp311-win_amd64.whl"; DestName: "scipy-1.17.0-cp311-cp311-win_amd64.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "255c0da161bd7b32a6c898e7891509e8a9289f0b1c6c7d96142ee0d2b114c2ea"; ExternalSize: 36380284; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/b2/fe/81695a1aa331a842b582453b605175f419fe8540355886031328089d840a/sympy-1.13.1-py3-none-any.whl"; DestName: "sympy-1.13.1-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "db36cdc64bf61b9b24578b6f7bab1ecdd2452cf008f34faa33776680c26d66f8"; ExternalSize: 6189177; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://download-r2.pytorch.org/whl/cu121/torch-2.5.1%2Bcu121-cp311-cp311-win_amd64.whl"; DestName: "torch-2.5.1+cu121-cp311-cp311-win_amd64.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "4bcee18f00c43c815efad8efaa3bca584ffdc8d2cd35ef4c44c814f2739d9191"; ExternalSize: 2449385544; Flags: external download extractarchive recursesubdirs ignoreversion
Source: "https://files.pythonhosted.org/packages/18/67/36e9267722cc04a6b9f15c7f3441c2363321a3ea07da7ae0c0707beb2a9c/typing_extensions-4.15.0-py3-none-any.whl"; DestName: "typing_extensions-4.15.0-py3-none-any.zip"; DestDir: "{app}\gpu\runtime\Lib\site-packages"; Hash: "f0fa19c6845758ab08074a0cfa8b7aecb71c999ca73d62883bc25cc018c4e548"; ExternalSize: 44614; Flags: external download extractarchive recursesubdirs ignoreversion

[Icons]
Name: "{group}\ModelMuse GPU"; Filename: "{app}\bin\ModelMuse_GPU.exe"; WorkingDir: "{app}\bin"
Name: "{userdesktop}\ModelMuse GPU"; Filename: "{app}\bin\ModelMuse_GPU.exe"; WorkingDir: "{app}\bin"; Tasks: desktopicon

[Run]
Filename: "{app}\bin\ModelMuse_GPU.exe"; WorkingDir: "{app}\bin"; Description: "Launch ModelMuse GPU"; Flags: nowait postinstall skipifsilent
