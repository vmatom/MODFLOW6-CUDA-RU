"""Regenerate the two synthetic 480k models in an unused local folder."""
from make480 import *
import flopy
from scipy.spatial import Voronoi

def generate(path, nx=180, ny=120, nz=6):
    rng = np.random.default_rng(3070)
    y, x = np.mgrid[:ny, :nx]
    points = np.column_stack((x.ravel(), y.ravel())) + rng.uniform(.13, .87, (x.size, 2))
    rng.shuffle(points)
    x, y = points.T
    cloud = np.vstack((points, np.c_[-x, y], np.c_[2*nx-x, y],
                       np.c_[x, -y], np.c_[x, 2*ny-y]))
    mesh = Voronoi(cloud)
    polygons = []
    used = {}
    for i, region in enumerate(mesh.point_region[:len(points)]):
        ids = mesh.regions[region]
        assert -1 not in ids
        u, v = (mesh.vertices[ids] - points[i]).T
        vertices = [used.setdefault(ids[k], len(used)) for k in np.argsort(-np.arctan2(v, u))]
        polygons.append([i, 25*x[i], 25*y[i], len(ids), *vertices])
    vertices = [[new, *(mesh.vertices[old]*25)] for old, new in used.items()]
    active = np.ones((nz, len(x)), dtype=np.int32)
    active[:, (x-.35*nx)**2+(y-.55*ny)**2 < (.07*ny)**2] = 0
    sim = flopy.mf6.MFSimulation(sim_name="irregular", sim_ws=path)
    flopy.mf6.ModflowTdis(sim, nper=2, perioddata=[(1.,1,1.), (30.,3,1.)])
    flopy.mf6.ModflowIms(sim, complexity="moderate", outer_dvclose=1e-7,
        inner_dvclose=1e-9, inner_maximum=2000, linear_acceleration="bicgstab")
    gwf = flopy.mf6.ModflowGwf(sim, modelname="flow")
    flopy.mf6.ModflowGwfdisv(gwf, nlay=nz, ncpl=len(x), nvert=len(vertices), top=60.,
        botm=list(50.-np.arange(nz)*10), vertices=vertices, cell2d=polygons, idomain=active)
    flopy.mf6.ModflowGwfic(gwf, strt=96.)
    k = np.array([np.exp(np.sin(x/17)+np.cos(y/12)-.13*j) for j in range(nz)])
    flopy.mf6.ModflowGwfnpf(gwf, icelltype=0, k=k, k33=k*.1)
    flopy.mf6.ModflowGwfsto(gwf, iconvert=0, ss=1e-5, steady_state={0:True}, transient={1:True})
    boundaries = [((l,int(i)), 100. if x[i]<1 else 92.) for l in range(nz)
                  for i in np.flatnonzero((x < 1) | (x > nx-1))]
    flopy.mf6.ModflowGwfchd(gwf, stress_period_data=boundaries)
    flopy.mf6.ModflowGwfrcha(gwf, recharge={0:1e-4, 1:2e-4})
    flopy.mf6.ModflowGwfoc(gwf, head_filerecord="flow.hds",
        saverecord=[("HEAD", "ALL")], printrecord=[("BUDGET","ALL")])
    sim.write_simulation(silent=True)
    return dict(cells=int(active.size), active=int(active.sum()),
                sides=sorted(set(row[3] for row in polygons)))



def relief(root,src):
    mesh=src/'flow.disv'
    text=mesh.read_text()
    xy=np.array([r.split()[1:3] for r in text.split('BEGIN cell2d')[1].split('END cell2d')[0].strip().splitlines()],float)
    x,y=xy.T
    interfaces=[]
    for j in range(9):
        z=60-10*j + 4*np.sin(x/830+j*.45)+2*np.cos(y/640-.5*j)+1.7*np.cos(x/570+y/400)
        interfaces.append(z)
        np.savetxt(src/f'z{j}.dat',z.reshape(-1,20),fmt='%.10f')
    h= -np.diff(interfaces,axis=0)
    assert h.min()>6
    newgrid='  top\n    OPEN/CLOSE z0.dat\n  botm LAYERED\n'+''.join(
        f'    OPEN/CLOSE z{j}.dat\n' for j in range(1,9))
    mesh.write_text(text[:text.index('  top')]+newgrid+text[text.index('  idomain'):])

    p=src
    n=113
    rainfall(p,n)
    (p/'flow.sto').write_text((p/'flow.sto').read_text().split('BEGIN period')[0]+'BEGIN PERIOD 1\n TRANSIENT\nEND PERIOD\n')
    (p/'flow.oc').write_text((p/'flow.oc').read_text().replace('  HEAD  FILEOUT','  BUDGETCSV FILEOUT water.csv\n  HEAD  FILEOUT'))
    (p/'irregular.tdis').write_text('BEGIN OPTIONS\n TIME_UNITS DAYS\nEND OPTIONS\nBEGIN DIMENSIONS\n'
        f' NPER {n}\nEND DIMENSIONS\nBEGIN PERIODDATA\n'+' 1 1 1.0\n'*n+'END PERIODDATA\n')
    (p/'flow.nam').write_text((p/'flow.nam').read_text().replace('END packages','  DRN6 flow.drn drn_0\nEND packages'))
    # Equivalent pressure-relief well heads in the top confined layer, not ground surface drains.
    plan=json.loads((root/'design.json').read_text())
    cells=[]
    for i,(key,indices) in enumerate(plan['groups'].items()):
        elevation=[94.5,95.5,96.5,97.5][i%4]
        cond=plan['params'][key]['truth']
        cells.extend(f' 1 {cell} {elevation} {cond}\n' for cell in indices)
    assert len(cells)==1200
    (p/'flow.drn').write_text('BEGIN OPTIONS\nEND OPTIONS\nBEGIN DIMENSIONS\n MAXBOUND 1200\nEND DIMENSIONS\n'
                             'BEGIN PERIOD 1\n'+''.join(cells)+'END PERIOD\n')
    # Same input for both solvers; ensure L2 residual drives the CPU inner stop.
    (p/'irregular.ims').write_text('''BEGIN OPTIONS
 COMPLEXITY MODERATE
END OPTIONS
BEGIN NONLINEAR
 OUTER_DVCLOSE 1e-7
 OUTER_MAXIMUM 100
END NONLINEAR
BEGIN LINEAR
 INNER_MAXIMUM 3000
 INNER_DVCLOSE 1e-20
 INNER_RCLOSE 1e-7 L2NORM_RCLOSE
 LINEAR_ACCELERATION CG
END LINEAR
''')
    # Explicit metre units on the geometry inherited from the original grid.
    mesh=p/'flow.disv'
    text=mesh.read_text()
    if 'LENGTH_UNITS' not in text.upper():
        mesh.write_text(text.replace('BEGIN options','BEGIN options\n LENGTH_UNITS METERS',1))
    assert 'LENGTH_UNITS METERS' in mesh.read_text().upper()


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    root=parser.parse_args().folder.resolve()
    root.mkdir(parents=True,exist_ok=False)
    src=root/'relief'
    mesh=generate(src,300,200,8)
    assert mesh['active']==475056
    build(root,src)
    relief(root,src)
    # The source control file and forward observations are synthetic CPU reference data.
    from pest480 import make_pst
    make_pst(root)
    print(root,mesh)
