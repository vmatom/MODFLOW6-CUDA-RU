"""Optional NPF/STO callback for the bundled confined, single-model benchmarks."""
from pathlib import Path
import sys

path = Path(sys.argv[1]) / 'src/Model/GroundWaterFlow/gwf.f90'
source = path.read_text()
if 'subroutine register_assembly' in source:
    sys.exit(0)

def insert(marker, code):
    global source
    if source.count(marker) != 1:
        raise ValueError(marker)
    source = source.replace(marker, code + '\n' + marker)

insert('  implicit none\n\n  private', '''  use iso_c_binding, only: c_int, c_double, c_funptr, c_f_procpointer
  use SparseMatrixModule, only: SparseMatrixType''')
insert('  private\n', '''  abstract interface
    function cuda_fill(n,m,ns,iss,dt,ia,jas,map,ib,cs,ss,area,top,bot,old,a,b) bind(c) result(status)
      import c_int,c_double
      integer(c_int), value :: n,m,ns,iss
      real(c_double), value :: dt
      integer(c_int) :: ia(*),jas(*),map(*),ib(*),status
      real(c_double) :: cs(*),ss(*),area(*),top(*),bot(*),old(*),a(*),b(*)
    end function
  end interface
  procedure(cuda_fill), pointer :: fill_hook => null()''')
insert('\ncontains\n', '')
source = source.replace('\ncontains\n', '''
contains
  subroutine register_assembly(ptr) bind(c,name="register_assembly")
    type(c_funptr), value :: ptr
    call c_f_procpointer(ptr,fill_hook)
  end subroutine
''')
marker = '  subroutine gwf_fc(this, kiter, matrix_sln, inwtflag)'
source = source.replace(marker, marker + '\n    use TdisModule, only: delt')
insert('    ! -- Fill standard conductance terms', '''    if (associated(fill_hook)) then
      if (this%insto <= 0 .or. this%innpf <= 0) error stop "missing STO or NPF"
      select type (mat => matrix_sln)
      class is (SparseMatrixType)
        if (mat%nrow /= this%dis%nodes .or. mat%nja /= size(this%idxglo)) error stop "unexpected grid"
        if (fill_hook(mat%nrow,mat%nja,size(this%npf%condsat),this%sto%iss,delt, &
                      this%dis%con%ia,this%dis%con%jas,this%idxglo,this%ibound, &
                      this%npf%condsat,this%sto%ss,this%dis%area,this%dis%top,this%dis%bot, &
                      this%xold,mat%amat,this%rhs) /= 0) error stop "CUDA assembly failed"
      class default
        error stop "expected serial CSR"
      end select
    else''')
insert('    ! -- skeletal storage, compaction, and land subsidence\n    if (this%incsub > 0) then\n      call this%csub%csub_fc', '    end if')
path.write_text(source)
