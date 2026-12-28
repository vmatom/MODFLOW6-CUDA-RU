"""Add separate pre- and post-boundary FP64 assembly callbacks to MF6 6.8.2."""
from pathlib import Path
import sys
from textwrap import indent

path = Path(sys.argv[1]) / "src/Model/GroundWaterFlow/gwf.f90"
src = path.read_text()

def replace(old, new):
    global src
    if src.count(old) != 1:
        raise ValueError(old)
    src = src.replace(old, new)

marker = "  procedure(wet_fill), pointer :: wet_hook => null()"
replace(marker, marker + """
  abstract interface
    function newton_fill(phase,n,m,ns,dt,ia,ja,jas,map,ihc,ict,cv,cs,top,bot,area, &
                         ss,sy,sat,old,x,a,b) bind(c) result(status)
      import c_int,c_double
      integer(c_int), value :: phase,n,m,ns
      real(c_double), value :: dt
      integer(c_int) :: ia(*),ja(*),jas(*),map(*),ihc(*),ict(*),cv(*),status
      real(c_double) :: cs(*),top(*),bot(*),area(*),ss(*),sy(*),sat(*),old(*),x(*),a(*),b(*)
    end function
  end interface
  procedure(newton_fill), pointer :: newton_hook => null()
  integer(c_int), bind(c,name="nwt_calls") :: nwt_calls(2) = 0
  integer(c_int), bind(c,name="nwt_checks") :: nwt_checks(2) = 0
  real(c_double), bind(c,name="nwt_max_a") :: nwt_max_a(2) = 0.d0
  real(c_double), bind(c,name="nwt_max_b") :: nwt_max_b(2) = 0.d0
  integer(c_int) :: nwt_stride = 512""")
marker = '  subroutine register_wet(ptr, audit) bind(c,name="register_wet")'
replace(marker, """  subroutine register_newton_assembly(ptr,stride) bind(c,name="register_newton_assembly")
    type(c_funptr), value :: ptr
    integer(c_int), value :: stride
    call c_f_procpointer(ptr,newton_hook)
    nwt_stride = max(1,stride)
    nwt_calls = 0
    nwt_checks = 0
    nwt_max_a = 0.d0
    nwt_max_b = 0.d0
  end subroutine

""" + marker)
marker = '    logical :: filled, storage_ok'
replace(marker, marker + """
    logical :: nwt_base,nwt_deriv,nwt_audit
    real(DP) :: nwt_da,nwt_db""")
replace('    filled = .false.\n    storage_ok = .false.', """    filled = .false.
    nwt_base = .false.
    nwt_deriv = .false.
    storage_ok = .false.""")

def phase(index, routine):
    # Snapshot exactly where the original packages would be called. In
    # particular, do not move any derivatives ahead of the boundary packages.
    return f"""
    nwt_audit = mod(nwt_calls({index}),nwt_stride) == 0
    if (nwt_audit) then
      orig_a = mat%amat
      orig_b = this%rhs
    end if
    status = newton_hook({index-1},mat%nrow,mat%nja,con%njas,delt,con%ia,con%ja,con%jas, &
                         this%idxglo,con%ihc,f%icelltype,sto%iconvert,f%condsat,grid%top, &
                         grid%bot,grid%area,sto%ss,sto%sy,f%sat,this%xold,this%x,mat%amat,this%rhs)
    if (status < 0) error stop "CUDA Newton assembly failed"
    if (status == 0) then
      nwt_calls({index}) = nwt_calls({index}) + 1
      if (nwt_audit) then
        gpu_a = mat%amat
        gpu_b = this%rhs
        mat%amat = orig_a
        this%rhs = orig_b
        call f%npf_{routine}(kiter,matrix_sln,this%idxglo,this%rhs,this%x)
        call sto%sto_{routine}(kiter,this%xold,this%x,matrix_sln,this%idxglo,this%rhs)
        nwt_da = maxval(abs(gpu_a-mat%amat))
        nwt_db = maxval(abs(gpu_b-this%rhs))
        nwt_checks({index}) = nwt_checks({index}) + 1
        nwt_max_a({index}) = max(nwt_max_a({index}),nwt_da)
        nwt_max_b({index}) = max(nwt_max_b({index}),nwt_db)
        if (.not. (all(abs(gpu_a-mat%amat) <= 1.d-9) .and. all(abs(gpu_b-this%rhs) <= 1.d-9))) then
          print *, "Newton audit mismatch phase, A, RHS", {index},nwt_da,nwt_db
          error stop "CUDA Newton assembly audit failed"
        end if
        mat%amat = gpu_a
        this%rhs = gpu_b
        deallocate(orig_a,orig_b,gpu_a,gpu_b)
      end if
    end if
"""

marker = """            end if
          end if
        end select
      end select
      if (.not. filled) then"""
replace(marker, """              if (.not. filled .and. associated(newton_hook) .and. this%insto > 0) then
                associate(f => this%npf, sto => this%sto, con => grid%con)
                  if (f%inewton == 1 .and. sto%inewton == 1 .and. f%ivarcv == 0 .and. &
                      f%iperched == 0 .and. f%ihighcellsat == 0 .and. f%intvk == 0 .and. &
                      f%satomega == 1.d-6 .and. sto%satomega == 1.d-6 .and. &
                      sto%intvs == 0 .and. sto%iss == 0 .and. sto%istor_coef == 1 .and. &
                      sto%integratechanges == 0 .and. sto%iorig_ss == 0 .and. &
                      sto%iconf_ss == 1 .and. sto%iusesy /= 0 .and. delt > DZERO .and. &
                      size(f%condsat) == con%njas .and. con%njas > 0 .and. &
                      associated(con%mask,con%ja) .and. all(this%ibound > 0) .and. &
                      all(f%iformulation == 0) .and. all(sto%iformulation == 0) .and. &
                      all(con%ihc == 0 .or. con%ihc == 1) .and. (inwt == 0 .eqv. inwtsto == 0)) then
""" + indent(phase(1, "fc"), ' ' * 16) + """
                    nwt_base = status == 0
                    filled = nwt_base
                    storage_ok = filled
                  end if
                end associate
              end if
""" + marker)
marker = '    !--Fill newton terms\n    if (this%innpf > 0) then'
replace(marker, """    !--Fill newton terms
    if (nwt_base .and. inwt /= 0 .and. inwtsto /= 0) then
      select type(grid => this%dis)
      class is (DisvType)
        select type(mat => matrix_sln)
        class is (SparseMatrixType)
          associate(f => this%npf, sto => this%sto, con => grid%con)
""" + indent(phase(2, "fn"), ' ' * 8) + """
            nwt_deriv = status == 0
          end associate
        end select
      end select
    end if
    if (this%innpf > 0 .and. .not. nwt_deriv) then""")
marker = '    ! -- Fill newton terms for storage\n    if (this%insto > 0) then'
replace(marker, marker.replace('this%insto > 0)', 'this%insto > 0 .and. .not. nwt_deriv)'))
path.write_text(src)
