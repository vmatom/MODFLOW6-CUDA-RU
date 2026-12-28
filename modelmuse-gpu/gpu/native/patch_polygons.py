"""Probe inline polygon blocks before allocating their variable-length lists."""
from pathlib import Path
import sys

p = Path(sys.argv[1])/'src/Utilities/Idm/mf6blockfile/LoadMf6File.f90'
s = p.read_text()
if 'register_polygon_probe' in s:
    sys.exit(0)
def replace(a,b):
    global s
    assert s.count(a)==1, a
    s=s.replace(a,b)

replace('only: c_int, c_double, c_f_procpointer, c_funptr','only: c_int, c_double, c_f_procpointer, c_funptr, c_char')
replace('    function read_mesh(','''    function probe_polygon(path,length,nv,nc) bind(c) result(total)
      import c_char, c_int
      character(kind=c_char) :: path(*)
      integer(c_int), value :: length,nv,nc
      integer(c_int) :: total
    end function
    function read_mesh(''')
replace('  procedure(read_mesh),','  procedure(probe_polygon), pointer :: probe => null()\n  procedure(read_mesh),')
replace('    character(len=LINELENGTH) :: filename !< name of ascii input file',
        '    logical :: polygon_loaded = .false.\n    character(len=LINELENGTH) :: filename !< name of ascii input file')
replace('  subroutine bulk_mesh(path)', '''  subroutine register_polygon_probe(ptr) bind(c,name="register_polygon_probe")
    type(c_funptr), value :: ptr
    call c_f_procpointer(ptr,probe)
  end subroutine

  subroutine bulk_mesh(path,filename,loaded)
    character(len=*), intent(in) :: filename
    logical, intent(out) :: loaded
    integer(I4B) :: total''')
replace("    call mem_allocate(iv,nv,'IV',path)", """    loaded = .false.
    if (associated(probe)) then
      total = probe(filename,len_trim(filename),nv,nc)
      if (total <= 0) return
    else
      total = 4*nc
    end if
    loaded = .true.
    call mem_allocate(iv,nv,'IV',path)""")
replace("call mem_allocate(cv,4*nc,", "call mem_allocate(cv,total,")
replace("""        call bulk_mesh(this%mf6_input%mempath)
        return
      case ('CELL2D')
        return""","""        call bulk_mesh(this%mf6_input%mempath,this%filename,this%polygon_loaded)
        if (this%polygon_loaded) return
      case ('CELL2D')
        if (this%polygon_loaded) return""")
p.write_text(s)
