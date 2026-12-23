"""Upgrade the original GWF callback, leaving native assembly available per call."""
from pathlib import Path
import sys

p = Path(sys.argv[1])/'src/Model/GroundWaterFlow/gwf.f90'
s = p.read_text()
if 'cuda_native_calls' in s:
    sys.exit(0)
marker = '  procedure(cuda_fill), pointer :: fill_hook => null()'
assert s.count(marker)==1
s=s.replace(marker,marker+'''
  integer(c_int), bind(c,name="cuda_native_calls") :: native_calls = 0
  integer(c_int), bind(c,name="cuda_native_reason") :: native_reason = 0
  integer(c_int), bind(c,name="cuda_sto_native") :: native_sto = 0''')
i=s.index('  subroutine gwf_fc(')
j=s.index('  end subroutine gwf_fc',i)
part=s[i:j].replace('    use TdisModule, only: delt','''    use TdisModule, only: delt
    use DisvModule, only: DisvType''')
part=part.replace('    ! -- newton flags','''    logical :: filled, storage_ok
    integer(I4B) :: reason, status, storage_mode
    real(DP), pointer, contiguous :: ss_values(:)
    ! -- newton flags''')
lo=part.index('    if (associated(fill_hook)) then')
hi=part.index('    ! -- Fill standard conductance terms')
part=part[:lo]+'''    filled = .false.
    storage_ok = .false.
    if (associated(fill_hook)) then
      reason = 1
      select type (grid => this%dis)
      class is (DisvType)
        reason = 2
        select type (mat => matrix_sln)
        class is (SparseMatrixType)
          ! Only a complete single-model CSR may be filled by this callback.
          if (mat%nrow == grid%nodes .and. mat%nja == grid%con%nja .and. &
              mat%nja == size(this%idxglo) .and. this%innpf > 0) then
            reason = 3
            if (this%npf%ixt3d == 0 .and. this%inbuy <= 0 .and. this%invsc <= 0 .and. &
                this%inhfb <= 0 .and. this%ingnc <= 0 .and. this%incsub <= 0) then
              reason = 4
              if (all(this%npf%icelltype == 0) .and. all(this%ibound /= 0) .and. &
                  all(this%npf%iformulation == 0) .and. associated(grid%con%mask,grid%con%ja) .and. &
                  size(this%npf%condsat) == grid%con%njas .and. grid%con%njas > 0) then
                ! 1 = no storage, 0 = specific storage, -1 = storage coefficient.
                storage_mode = 1
                ss_values => grid%area
                if (this%insto > 0) then
                  storage_ok = this%sto%iss /= 0
                  if (.not. storage_ok) then
                    storage_ok = this%sto%iusesy == 0 .and. this%sto%integratechanges == 0 .and. &
                                 all(this%sto%iformulation == 0) .and. delt > DZERO
                    if (storage_ok) then
                      storage_mode = -this%sto%istor_coef
                      ss_values => this%sto%ss
                    end if
                  end if
                end if
                status = fill_hook(mat%nrow,mat%nja,size(this%npf%condsat),storage_mode,delt, &
                          grid%con%ia,grid%con%jas,this%idxglo,this%ibound, &
                          this%npf%condsat,ss_values,grid%area,grid%top,grid%bot, &
                          this%xold,mat%amat,this%rhs)
                if (status < 0) error stop "CUDA assembly failed"
                filled = status == 0
                reason = 5
              end if
            end if
          end if
        end select
      end select
      if (.not. filled) then
        native_calls = native_calls + 1
        native_reason = reason
      else if (this%insto > 0 .and. .not. storage_ok) then
        native_sto = native_sto + 1
      end if
    end if
    if (.not. filled) then
'''+part[hi:]
part=part.replace('    ! -- storage\n    if (this%insto > 0) then','''    end if
    ! -- storage
    if (this%insto > 0 .and. .not. (filled .and. storage_ok)) then''')
part=part.replace('    end if\n    end if\n    ! -- skeletal storage','    end if\n    ! -- skeletal storage')
p.write_text(s[:i]+part+s[j:])
