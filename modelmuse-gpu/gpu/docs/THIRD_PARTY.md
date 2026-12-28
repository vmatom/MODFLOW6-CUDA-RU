# Third-party component review

PEST++ IES is optional. Tests used a separately installed pestpp-ies.exe 5.2.25. The installer does not download or distribute it. FloPy 3.9.5 is an optional dependency for the synthetic generators.

Reviewed 2026-12-23 for a **source-only** repository. This engineering inventory describes evidence and publication decisions. It is not a legal opinion or blanket clearance for a portable distribution. No executable, DLL, Python environment, compiler, vendor ZIP, external manual or user model is supplied. The [GPL-3.0-only license for original contributions](../LICENSING.md) preserves the separate terms of third-party components.

## MODFLOW 6 and native build

The primary evidence is the [official 6.8.2 release](https://github.com/MODFLOW-ORG/modflow6/releases/tag/6.8.2) and the unmodified source archive identified in [BUILD.md](BUILD.md). The native directory contains locally maintained modifications, upstream match strings and replacement fragments. The patch scripts target the solver callbacks, DISV assembly, grid connectivity, data reader and polygon handling. They do not modify the third-party library sources listed below. Patches are applied in a temporary build tree. No USGS approval or endorsement of the patched solver is claimed.

| Component | Evidence and terms | Packaging decision |
| --- | --- | --- |
| USGS MODFLOW 6 | [LICENSE.md](../licenses/MODFLOW6-LICENSE.md) describes US public-domain status and a worldwide CC0 dedication with exceptions. See [upstream disclaimer](../licenses/MODFLOW6-DISCLAIMER.md). | Keep attribution and distinguish the changes from the official release. Supply only the patch set and notices. |
| DAGLIB, Jacob Williams | BSD 3-clause, [full notice](../licenses/DAGLIB.txt) | Retain copyright, conditions, disclaimer and non-endorsement terms in source and binary distributions. |
| SPARSKIT version 2 subset, Regents of the University of Minnesota, 2005 | `src/Utilities/Libraries/sparskit2/ilut.f90` explicitly states LGPL 2.1 or later. [Included text](../licenses/LGPL-2.1.txt). | No compiled library in this repository. Check the applicable version, notices, corresponding source and relinking obligations before distribution. |
| RCM and BLAS1_D | `rcm/rcm.f90` and `blas/blas1_d.f90` in the same Libraries directory specify GNU LGPL. No version was identified in those headers. | Retain attributions. Verify applicable terms for the exact build. |
| Older sparsekit routines | Separate `sparsekit/sparsekit.f90` credits Youcef Saad. The inspected file lacks a distinct license statement. | Confirm provenance before bundling a binary. Do not infer a license from the similarly named directory. |
| MinGW-w64, GCC and GFortran | [MinGW-w64 terms](https://github.com/mingw-w64/mingw-w64/blob/master/COPYING), [GCC Runtime Library Exception](https://gcc.gnu.org/onlinedocs/libstdc++/manual/license.html) for eligible runtime components | Build tools stay external. Review static runtime components, exception eligibility and notices for any redistributed DLL. |
| Meson 1.13.0 and Ninja 1.13.2 | Apache-2.0 in the installed metadata. [Meson](https://pypi.org/project/meson/1.13.0/) and [Ninja](https://pypi.org/project/ninja/1.13.2/). | Local build tools only. |

The upstream Meson file names all five library sources. A DLL boundary at the Python level does not resolve licensing of routines statically linked **inside** the DLL. For a binary release, map the actual linked components, review the applicable [LGPL terms](https://spdx.org/licenses/LGPL-2.1-or-later.html), supply the required notices and source, and provide a compliant replacement or relinking mechanism where required. The four included upstream files were compared byte-for-byte with the reference ZIP. They are not a complete binary distribution compliance kit.

## PEST programs

Reference hashes are in [tools/reference-sha256.json](../tools/reference-sha256.json). They identify files tested locally. They convey no rights.

| Programs | Evidence | Decision |
| --- | --- | --- |
| PEST_HP manager and agent | The tested manager reports 18.46 in its record file. The [publisher's page](https://pesthomepage.org/programs) lists a separate HP suite and several builds, including MKL variants. | Install a matched pair separately. Redistribution terms for these exact binaries were not established. |
| PESTCHEK, PSTOPST, PARREP, TEMPCHEK | The reference files match the local PEST 18.8 archive. PEST User Manual Part I, 7th edition, October 2024 revision, PDF page 8 discusses the public-domain history of PEST. [Publisher downloads](https://pesthomepage.org/downloads). | This statement alone does not establish the full provenance of each compiled tool and its linked dependencies. Install separately. |
| PLPROC | Reference file matches the local PLPROC archive. Checked the supplied 2025 manual and the [program page](https://pesthomepage.org/plproc). | Redistribution authorization for this build was not confirmed. Obtain separately. |
| Model-specific utilities | A trusted workflow may call ZoneBudget, an observation extractor or other executables. | Outside this package. Check each program independently. |

If distributing a ready-to-run bundle, obtain explicit applicable terms or confirmation from the authors covering **the exact builds and redistribution channel**. Check linked runtimes, including Intel libraries if relevant. Permission for a different project such as PEST++ does not establish permission for PEST_HP.

## Python, CUDA and other runtime libraries

Inspected installed package metadata, license files and native library names in the reference Windows environment. All dependencies below are installed separately. For any repackaging, inspect the exact wheels and ship their required notices, including third-party and bundled native libraries.

| Component and tested version | Findings |
| --- | --- |
| CPython 3.11.9, Tk 8.6 | [Python licensing history and PSF terms](https://docs.python.org/3.11/license.html) and separate [Tcl/Tk terms](https://www.tcl-lang.org/software/tcltk/license.html). Retain required text and notices, including terms for bundled libraries. |
| PyTorch 2.5.1+cu121 | [BSD 3-clause base license](https://github.com/pytorch/pytorch/blob/v2.5.1/LICENSE). The wheel also includes a long LICENSE and NOTICE file for multiple components. Preserve both and assess the actual DLL inventory. |
| CUDA 12.1 and cuDNN | [CUDA 12.1 EULA](https://docs.nvidia.com/cuda/archive/12.1.0/eula/index.html) lists eligible redistributables subject to conditions. [cuDNN agreement](https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html) is separate. Verify terms for the exact shipped revision. The local wheel includes NVRTC, cuBLAS, cuDNN, cuSPARSE and other NVIDIA DLLs. Drivers are installed independently. |
| Intel OpenMP, Microsoft runtime DLLs | The reference environment contains libiomp5md, MSVCP and VCRUNTIME files. Check their own provenance and [Microsoft redistribution rules](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files). No right to repackage a runtime is inferred from the Python package license. |
| NumPy 2.4.6, SciPy 1.17.0 | BSD 3-clause base terms with additional components. NumPy metadata also lists 0BSD, MIT, Zlib and CC0. The SciPy wheel license covers OpenBLAS, LAPACK and GCC runtimes with separate conditions. Retain wheel notices. |
| pywin32 312 | The metadata label alone is insufficient. The installed win32 and COM notices include permissive redistribution conditions. Other subpackages carry different terms, including LGPL 2.1 for adodbapi and a separate Scintilla notice. |
| filelock 3.29.4, fsspec 2026.6.0, networkx 3.6.1 | MIT for filelock. BSD 3-clause for fsspec and NetworkX. |
| Jinja2 3.1.6, MarkupSafe 3.0.3, mpmath 1.3.0, SymPy 1.13.1 | BSD family. Preserve the exact notices and conditions per installed version. |
| packaging 26.0, typing_extensions 4.15.0 | Apache-2.0 OR BSD-2-Clause for packaging. PSF-2.0 for typing_extensions. |

The legacy PETSc branch is not selected by the supported Windows GUI. This review does not cover optional PETSc builds, third-party model commands, a new set of wheels or an independently assembled installer. Recheck those artifacts separately.


## Additional downloads for cu128

The source archive contains only download instructions for these dependencies. See the terms of [PyTorch 2.11.0](https://github.com/pytorch/pytorch/blob/v2.11.0/LICENSE), [CUDA 12.8](https://docs.nvidia.com/cuda/archive/12.8.1/eula/index.html), [SymPy 1.14](https://pypi.org/project/sympy/1.14.0/) and [setuptools 80.10.2](https://pypi.org/project/setuptools/80.10.2/).
