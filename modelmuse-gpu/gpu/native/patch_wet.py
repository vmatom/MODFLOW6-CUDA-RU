"""Extend the patched 6.8.2 GWF callback, without changing its existing ABI."""
from pathlib import Path
import sys

p = Path(sys.argv[1])/'src/Model/GroundWaterFlow/gwf.f90'
s = p.read_text()
def replace(marker, text):
    global s
    if s.count(marker)!=1:
        raise RuntimeError(marker)
    s=s.replace(marker,text)

replace('  procedure(cuda_fill), pointer :: fill_hook => null()', '''  procedure(cuda_fill), pointer :: fill_hook => null()
  abstract interface
    function wet_fill(n,m,ns,dt,ia,ja,jas,map,ib,cl1,cl2,width,top,bot,area, &
                      hk,ss,sy,sat,old,x,a,b) bind(c) result(status)
      import c_int,c_double
      integer(c_int), value :: n,m,ns
      real(c_double), value :: dt
      integer(c_int) :: ia(*),ja(*),jas(*),map(*),ib(*),status
      real(c_double) :: cl1(*),cl2(*),width(*),top(*),bot(*),area(*),hk(*),ss(*),sy(*)
      real(c_double) :: sat(*),old(*),x(*),a(*),b(*)
    end function
  end interface
  procedure(wet_fill), pointer :: wet_hook => null()
  logical :: audit_wet = .false.
  integer(c_int), bind(c,name="wet_checks") :: wet_checks = 0
  real(c_double), bind(c,name="wet_a_error") :: wet_a_error = 0.d0
  real(c_double), bind(c,name="wet_b_error") :: wet_b_error = 0.d0''')
replace('  subroutine register_assembly(ptr)', '''  subroutine register_wet(ptr, audit) bind(c,name="register_wet")
    type(c_funptr), value :: ptr
    integer(c_int), value :: audit
    call c_f_procpointer(ptr,wet_hook)
    audit_wet = audit /= 0
  end subroutine

  subroutine register_assembly(ptr)''')
replace('    logical :: filled, storage_ok','''    logical :: filled, storage_ok
    real(DP), allocatable :: orig_a(:),orig_b(:),gpu_a(:),gpu_b(:)''')
replace('                reason = 5\n              end if','''                reason = 5
              else if (associated(wet_hook) .and. this%insto > 0) then
                ! Default transient Picard formulation, horizontal connections only.
                associate (f => this%npf, sto => this%sto, con => grid%con)
                  if (f%inewton == 0 .and. sto%inewton == 0 .and. f%icellavg == 0 .and. &
                      f%ihighcellsat == 0 .and. f%ik22 == 0 .and. f%intvk == 0 .and. &
                      sto%intvs == 0 .and. sto%iss == 0 .and. sto%istor_coef == 0 .and. &
                      sto%integratechanges == 0 .and. sto%iorig_ss == 0 .and. &
                      sto%iconf_ss == 0 .and. sto%satomega == DZERO .and. delt > DZERO .and. &
                      sto%iusesy /= 0 .and. con%njas > 0 .and. associated(con%mask,con%ja) .and. &
                      all(con%ihc == 1) .and. all(f%icelltype /= 0) .and. all(sto%iconvert /= 0) .and. &
                      all(f%iformulation == 0) .and. all(sto%iformulation == 0) .and. &
                      all(this%ibound /= 0)) then
                    if (audit_wet) then
                      orig_a = mat%amat
                      orig_b = this%rhs
                    end if
                    status = wet_hook(mat%nrow,mat%nja,con%njas,delt,con%ia,con%ja,con%jas, &
                                      this%idxglo,this%ibound,con%cl1,con%cl2,con%hwva, &
                                      grid%top,grid%bot,grid%area,f%k11,sto%ss,sto%sy,f%sat, &
                                      this%xold,this%x,mat%amat,this%rhs)
                    if (status < 0) error stop "Unconfined CUDA assembly failed"
                    filled = status == 0
                    storage_ok = filled
                    if (filled .and. audit_wet) then
                      gpu_a = mat%amat
                      gpu_b = this%rhs
                      mat%amat = orig_a
                      this%rhs = orig_b
                      call f%npf_fc(kiter,matrix_sln,this%idxglo,this%rhs,this%x)
                      call sto%sto_fc(kiter,this%xold,this%x,matrix_sln,this%idxglo,this%rhs)
                      wet_checks = wet_checks + 1
                      wet_a_error = max(wet_a_error,maxval(abs(gpu_a-mat%amat)))
                      wet_b_error = max(wet_b_error,maxval(abs(gpu_b-this%rhs)))
                      mat%amat = gpu_a
                      this%rhs = gpu_b
                    end if
                  end if
                end associate
              end if''')
p.write_text(s)
