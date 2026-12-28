# Building ModelMuse GPU 5.5 on Windows x64

This folder contains the additions to the ModelMuse GUI, the integration patch, the code for the private MODFLOW 6 solver and the setup project. The release also includes a ZIP with the patched Delphi sources and the prepared component sources.

## 1. Restore the Delphi project

Use a short working path on Windows. Use 64-bit Python 3.11 or later, Git, curl and Delphi 13 with Windows 64-bit VCL support. Run the following commands in this directory when checking out the Git repository.

```cmd
python -B tools\prepare_sources.py --usgs-bin "C:\path\to\official\ModelMuse\bin"
python -B tools\prepare_libraries.py
```

Use the 64-bit [USGS ModelMuse 5.5 distribution](https://www.usgs.gov/software/modelmuse-a-graphical-user-interface-groundwater-models) for ModelMonitor, the utilities and help. The first script checks the ModelMonitor hash. It restores the USGS 5.5 sources and missing USGS 5.4 components, checks the downloaded archives and applies [the patch](modelmuse-5.5.patch). Keep the three new files in src/ModelMuse when preparing from Git. The complete release source ZIP already includes the Delphi tree and libraries. For that ZIP run just the first command to stage the USGS binaries.

The second script verifies [pinned revisions](doc/dependencies-win64.json) of JEDI, JCL, JVCL, VirtualTreeView, Graphics32 1.9.1 Fixes, GLScene 1.9 and Abbrevia. The source directories are on the project search path. The optional madExcept reporter is omitted. The installer includes [third-party notices](installer/notices/README.txt).

## 2. Build the GUI

Launch Delphi first, then open **src\\ModelMuse\\ModelMuse_GPU.dproj** from the running IDE. Choose **Release** and **Windows 64-bit**, then press **Ctrl+F9**. If the designer displays **Error Reading Form** because components are compiled locally, choose **Cancel**, dismiss the notification and compile in the source editor. Do not save forms with missing controls. For visual editing install the relevant design packages described in [the original notes](doc/readme.txt).

Delphi 13 Community Edition was used interactively. Build-Win64.cmd requires an edition with command-line compiler support. The output is **bin\\ModelMuse_GPU.exe**.

## 3. Build the private solver

```cmd
python -B tools\build_gpu.py --profile cu121
python -B tools\check_win64.py
```

The build fetches [pinned downloads](gpu/downloads.json) and compiles the launcher and a modified MODFLOW 6.8.2 library. See [the build script](gpu/native/build.py) for how to rebuild and replace the library, including the numerical routines and the locale wrapper. The preview used a prepared CPython 3.11.9 x64 runtime with the versions listed in the installer, supplied via the optional --portable-python argument. The default source build downloads its own pinned CPython 3.11 runtime. For details see [the solver license](gpu/LICENSING.md) and [notices](gpu/licenses).

## 4. Build the online installer

```cmd
Build-Installer.cmd "C:\path\to\Inno Setup 7\ISCC.exe"
```

The preview used Inno Setup 7.1.1 x64. The installer includes the application, solver, supporting tools, help and private Python interpreter. It downloads the specified cu121 wheels from PyPI and PyTorch during installation and checks each SHA-256 digest. A change of CUDA profile requires changing the installer manifest as well. The output is **dist\\ModelMuse_GPU_5.5_Setup_x64.exe**. The preview is unsigned.

Use `python -B tests/test_selection.py` to check device selection without hardware. For a numerical check use a copy of a model, a separate export directory and an independent CPU reference. Original ModelMuse and MODFLOW materials, third-party libraries and the project's GPL-3.0-only contributions retain their respective terms.
