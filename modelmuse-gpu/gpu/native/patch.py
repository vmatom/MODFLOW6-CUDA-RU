"""Inject a single-process, FP64 linear solver callback into MF6 6.8.2."""
from pathlib import Path
import sys
p=Path(sys.argv[1])/'src/Solution/LinearMethods/ImsLinear.f90'
s=p.read_text()
def add(marker,code):
    global s
    if s.count(marker)!=1:raise RuntimeError(marker)
    s=s.replace(marker,code+'\n'+marker)
add('  IMPLICIT NONE','  use iso_c_binding, only: c_int, c_double, c_funptr, c_f_procpointer')
add('  private','''  abstract interface
    function external_solve(n,nnz,ia,ja,a,b,x) bind(c) result(iter)
      import c_int,c_double
      integer(c_int), value :: n,nnz
      integer(c_int) :: ia(*),ja(*),iter
      real(c_double) :: a(*),b(*),x(*)
    end function
  end interface
  procedure(external_solve), pointer :: hook => null()''')
add('  SUBROUTINE imslinear_ap(','''  subroutine register_solver(ptr) bind(c,name="register_solver")
    type(c_funptr), value :: ptr
    call c_f_procpointer(ptr,hook)
  end subroutine
''')
add('    ! -- set epfact based on timestep','''    if (associated(hook)) then
      if (KITER == 1) summary%iter_cnt = 0
      IN_ITER = hook(this%NEQ,this%NJA,this%IA,this%JA,this%AMAT,this%RHS,this%X)
      if (IN_ITER < 0) error stop "external solver failed"
      ICNVG = 1
      return
    end if''')
p.write_text(s)
