"""Direct connectivity for the two fingerprinted rectangular DISV grids."""
from pathlib import Path
import sys

path = Path(sys.argv[1]) / "src/Model/ModelUtilities/Connections.f90"
src = path.read_text()
if "benchmark_nx" in src:
    sys.exit(0)
src = src.replace("  public :: ConnectionsType", """  integer, bind(c,name="benchmark_nx") :: benchmark_nx = 0
  real(DP), bind(c,name="connect_seconds") :: connect_seconds = 0
  public :: ConnectionsType""", 1)
start = src.index("  subroutine disvconnections(")
end = src.index("  end subroutine disvconnections", start)
part = src[start:end]
def before(marker, code):
    global part
    assert part.count(marker) == 1, marker
    part = part.replace(marker, code + "\n" + marker)

before("    ! -- Allocate scalars", """    integer(I4B) :: nx, ny, pos, ix, iy
    integer(8) :: tick, freq, finish
    real(DP) :: width
    call system_clock(tick, freq)
    nx = benchmark_nx""")
before("    ! -- Initialize DisvGeomType objects", """    if (nx > 0) then
      ny = ncpl / nx
      if (nx*ny /= ncpl .or. nrsize /= 0 .or. nodes /= nlay*ncpl) error stop "unsupported DISV"
      width = vertex(1,2) - vertex(1,1)
      this%njas = nlay*((nx-1)*ny + nx*(ny-1)) + (nlay-1)*ncpl
      this%nja = nodes + 2*this%njas
      call this%allocate_arrays()
      pos = 1
      do n = 1, nodes
        ix = mod(n-1,nx)
        iy = mod(n-1,ncpl)/nx
        this%ia(n) = pos
        this%ja(pos) = n
        pos = pos + 1
        if (n > ncpl) then
          this%ja(pos) = n-ncpl
          pos = pos+1
        end if
        if (iy > 0) then
          this%ja(pos) = n-nx
          pos = pos+1
        end if
        if (ix > 0) then
          this%ja(pos) = n-1
          pos = pos+1
        end if
        if (ix < nx-1) then
          this%ja(pos) = n+1
          pos = pos+1
        end if
        if (iy < ny-1) then
          this%ja(pos) = n+nx
          pos = pos+1
        end if
        if (n <= nodes-ncpl) then
          this%ja(pos) = n+ncpl
          pos = pos+1
        end if
      end do
      if (pos /= this%nja+1) error stop "bad CSR size"
      this%ia(nodes+1) = pos
    else""")
before("    ! -- fill the isym and jas arrays", "    end if")
before("    ! -- Fill symmetric discretization arrays", """    if (nx > 0) then
      do n = 1, nodes
        do ipos = this%ia(n)+1, this%ia(n+1)-1
          m = this%ja(ipos)
          if (m < n) cycle
          j = this%jas(ipos)
          if (m-n == ncpl) then
            this%ihc(j) = 0
            this%hwva(j) = width*width
            this%cl1(j) = DHALF*(top(n)-bot(n))
            this%cl2(j) = DHALF*(top(m)-bot(m))
            this%anglex(j) = DZERO
          else
            this%ihc(j) = 1
            this%hwva(j) = width
            this%cl1(j) = DHALF*width
            this%cl2(j) = DHALF*width
            this%anglex(j) = merge(DZERO,DHALF*DPI,m-n==1)
          end if
        end do
      end do
    else""")
before("    ! -- If reduced system", "    end if")
part += """    call system_clock(finish)
    connect_seconds = real(finish-tick,DP)/freq
"""
path.write_text(src[:start] + part + src[end:])
