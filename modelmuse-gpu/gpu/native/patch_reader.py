"""Allow bulk reading of the final two numeric DISV blocks for known grids."""
from pathlib import Path
import sys

path = Path(sys.argv[1]) / 'src/Utilities/Idm/mf6blockfile/LoadMf6File.f90'
src = path.read_text()
if 'register_disv_reader' in src:
    sys.exit(0)
assert src.count('\ncontains\n') == 1
src = src.replace('  implicit none\n  private', '''  use iso_c_binding, only: c_int, c_double, c_f_procpointer, c_funptr
  implicit none
  private
  abstract interface
    function read_mesh(nv,nc,iv,xv,yv,ic,xc,yc,ncv,cv) bind(c) result(status)
      import c_int, c_double
      integer(c_int), value :: nv,nc
      integer(c_int) :: iv(*),ic(*),ncv(*),cv(*),status
      real(c_double) :: xv(*),yv(*),xc(*),yc(*)
    end function
  end interface
  procedure(read_mesh), pointer :: mesh_hook => null()''', 1)
src = src.replace('\ncontains\n', '''
contains
  subroutine register_disv_reader(ptr) bind(c,name="register_disv_reader")
    type(c_funptr), value :: ptr
    call c_f_procpointer(ptr,mesh_hook)
  end subroutine

  subroutine bulk_mesh(path)
    character(len=*), intent(in) :: path
    integer(I4B), pointer :: nv, nc
    integer(I4B), contiguous, pointer :: iv(:), ic(:), ncv(:), cv(:)
    real(DP), contiguous, pointer :: xv(:), yv(:), xc(:), yc(:)
    call mem_setptr(nv,'NVERT',path)
    call mem_setptr(nc,'NCPL',path)
    call mem_allocate(iv,nv,'IV',path)
    call mem_allocate(xv,nv,'XV',path)
    call mem_allocate(yv,nv,'YV',path)
    call mem_allocate(ic,nc,'ICELL2D',path)
    call mem_allocate(xc,nc,'XC',path)
    call mem_allocate(yc,nc,'YC',path)
    call mem_allocate(ncv,nc,'NCVERT',path)
    call mem_allocate(cv,4*nc,'ICVERT',path)
    if (mesh_hook(nv,nc,iv,xv,yv,ic,xc,yc,ncv,cv) /= 0) error stop "invalid rectangular grid"
  end subroutine
''')
marker = '    ! disu vertices/cell2d blocks are contingent'
assert src.count(marker) == 1
src = src.replace(marker, '''    if (associated(mesh_hook) .and. this%mf6_input%pkgtype == 'DISV6') then
      select case (this%mf6_input%block_dfns(iblk)%blockname)
      case ('VERTICES')
        call bulk_mesh(this%mf6_input%mempath)
        return
      case ('CELL2D')
        return
      end select
    end if
''' + marker)
path.write_text(src)
