"""Write the synthetic DISV benchmark into a new directory (FloPy 3.9.5)."""
import argparse
from pathlib import Path
import numpy as np
import flopy.mf6 as mf


def build(ws, n):
    ws.mkdir(parents=True, exist_ok=False)
    f = 10
    N=20*f
    dx=100/f
    sim=mf.MFSimulation(sim_name='mine',sim_ws=ws,verbosity_level=0)
    mf.ModflowTdis(sim,time_units='DAYS',nper=n,perioddata=[(1.,1,1.)]*n)
    mf.ModflowIms(sim,outer_dvclose=1e-4,inner_dvclose=1e-10,rcloserecord=1e-8,
                  outer_maximum=100,inner_maximum=300,linear_acceleration='CG')
    g=mf.ModflowGwf(sim,modelname='mine')
    vertices=[((N+1)*j+i,dx*i,2000-dx*j) for j in range(N+1) for i in range(N+1)]
    cells=[]
    for j in range(N):
        for i in range(N):
            a=j*(N+1)+i
            cells.append((N*j+i,dx*(i+.5),2000-dx*(j+.5),4,a,a+1,a+N+2,a+N+1))
    mf.ModflowGwfdisv(g,nlay=1,ncpl=N*N,nvert=len(vertices),vertices=vertices,cell2d=cells,
                      length_units='METERS',top=50.,botm=0.)
    mf.ModflowGwfic(g,strt=30.)
    k=np.full((N,N),2.)
    k[:,6*f:7*f]=.02
    k[9*f:11*f,7*f:]=20.
    mf.ModflowGwfnpf(g,icelltype=1,k=k.ravel())
    mf.ModflowGwfsto(g,iconvert=1,ss=1e-5,sy=.18,transient={0:True})
    mf.ModflowGwfchd(g,stress_period_data=[((0,j*N+i),h) for j in range(N) for i,h in [(0,31.),(N-1,29.)]])
    mf.ModflowGwfdrn(g,stress_period_data=[((0,j*N+i),26. if i<11*f else 29.8,100./f**2)
                     for j in range(9*f,11*f) for i in range(10*f,12*f)])
    mf.ModflowGwfrcha(g,recharge=.001)
    mf.ModflowGwfoc(g,head_filerecord='mine.hds',budgetcsv_filerecord='water.csv',saverecord=[('HEAD','ALL')])
    sim.write_simulation()
    rng=np.random.default_rng(61224)
    r=(.0001+.0008*rng.random(n)**2)*(1+.65*np.sin(2*np.pi*np.arange(n)/365.25))
    values=[f'{v:.12f}' for v in r]
    assert len(set(values))==n
    with (ws/'mine.rcha').open('w') as stream:
        stream.write('BEGIN OPTIONS\n READASARRAYS\nEND OPTIONS\n')
        for i,v in enumerate(values,1):
            stream.write(f'BEGIN PERIOD {i}\n RECHARGE\n CONSTANT {v}\nEND PERIOD\n')

    # Keep a full daily water balance and save 101 head snapshots.
    if n==10000:
        oc=ws/'mine.oc'
        hdr=oc.read_text().split('BEGIN period')[0]
        blocks=[]
        for day in range(1,n+1):
            if day==1 or day%100==0 or day%100==1 or day==2:
                record=' SAVE HEAD ALL\n' if day==1 or day%100==0 else ''
                blocks.append(f'BEGIN PERIOD {day}\n{record}END PERIOD\n')
        oc.write_text(hdr+''.join(blocks))
    return ws


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder",type=Path)
    cli.add_argument("--steps",type=int,choices=(60,10000),default=60)
    args=cli.parse_args()
    print(build(args.folder,args.steps))
