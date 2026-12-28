ModelMuse GPU 5.5 preview 1 for Windows x64

Independent modification of USGS ModelMuse 5.5 by Vladislav Mitrokhin.
This software is not an official release or endorsement by USGS.
ModelMonitor and the supporting utilities are from the USGS Windows distribution.
Original materials remain subject to their respective terms.

Source and build instructions
https://github.com/vmatom/MODFLOW6-CUDA-EN/tree/main/modelmuse-gpu
https://github.com/vmatom/MODFLOW6-CUDA-RU/tree/main/modelmuse-gpu

Files in the GPU solver retain their original licenses. See gpu/LICENSE,
gpu/LICENSING.md and gpu/licenses for the project license and notices.
The DLL is built from MODFLOW 6.8.2 with the supplied source patches.
The source tree contains the build scripts for rebuilding and replacing it.
Upstream source for MODFLOW 6, including its numerical libraries
https://github.com/MODFLOW-ORG/modflow6/archive/refs/tags/6.8.2.zip
The sparse iterative routines credit Youcef Saad and the Regents of the
University of Minnesota. See the included LGPL 2.1 text and source notices
for SPARSKIT, RCM and BLAS1_D. Code compiled with MinGW-w64 and GFortran
uses the applicable GCC Runtime Library Exception.
https://www.gnu.org/licenses/gcc-exception-3.1.html

CPython's license is in gpu/runtime/LICENSE.txt. During setup the runtime
packages are fetched directly from PyPI and PyTorch. Each package retains
its license files under gpu/runtime/Lib/site-packages. NVIDIA CUDA and
cuDNN runtime libraries come from the official PyTorch CUDA wheel.
https://docs.nvidia.com/cuda/archive/12.1.0/eula/index.html

Delphi component sources, including the versions used for this release,
can be restored using tools/prepare_libraries.py from the source tree.
Abbrevia is copyright 1997-2002 TurboPower Software and contributors,
distributed under MPL 1.1. See the JCL license for the MPL text.
JEDI, JCL and JVCL are maintained by Project JEDI. Graphics32 is by
Alex A. Denisov and contributors. See the accompanying license files.
The original authors and license notices appear in the source headers.

jcl  https://github.com/project-jedi/jcl/tree/cf16d5d318d64b712e5afc3124dd2a2ea6c36ced
jvcl  https://github.com/project-jedi/jvcl/tree/b045b99e132c325a25b28769ae5db1b81b2234ef
jedi  https://github.com/project-jedi/jedi/tree/a09411655fb3aef7a095f8c2d10ab8535b277c95
vt  https://github.com/TurboPack/VirtualTreeView/tree/454197a29e488389affd253020c75b642a3ae90c
ab  https://github.com/TurboPack/Abbrevia/tree/06551ca545b47766e91e0c5434ab29e6e98d8f59
gr  https://github.com/graphics32/graphics32/tree/b154583e2859280fed665e6399f9a72ff8feadb4
gl  https://github.com/glscene/GLScene/tree/0d761dcb6cd48b90307cba20032f6ee8746c7a24
