#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#pragma OPENCL FP_CONTRACT OFF
// One OpenCL work item follows one particle through rectangular cells (FP64).
// x increases east, y north and z up. Each axis has two normal velocities.
kernel void follow(global const double* geom,global const int* nb,global const int* sink,
        global const double* seed,global double* events,global int* count,int n,int cap) {
    const int i=get_global_id(0);
    if(i>=n)return;
    global const double* r=seed+5*i;
    double p[3]={r[0],r[1],r[2]}, t=r[3];
    int cell=(int)r[4];
    global double* out=events+((long)i)*cap*6;
    count[i]=-1;
    for(int k=0;k<cap;k++){
        global double* e=out+k*6;
        e[0]=p[0];e[1]=p[1];e[2]=p[2];e[3]=t;e[4]=cell;
        if(k==0){e[5]=0;continue;}
        if(sink[cell]){e[5]=5;count[i]=k+1;return;}
        global const double* g=geom+12*cell;
        double vel[3],slope[3],times[3];
        double best=1.e300;
        int face=-1;
        for(int a=0;a<3;a++){
            int j=2*a;
            const double low=g[j],hi=g[j+1],v0=g[6+j],v1=g[7+j];
            const double b=(v1-v0)/(hi-low);
            const double v=v0+b*(p[a]-low);
            slope[a]=b;vel[a]=v;
            times[a]=1.e300;
            if(v==0.0 || (v>0.0?v1<=0.0:v0>=0.0))continue;
            const double delta=(v>0.0?hi:low)-p[a];
            const double tau=delta/v;
            // Integrate dx/dt = v_start + b*(x-x_start), including b=0.
            double dt=b==0.0?tau:log1p(b*tau)/b;
            if(!(dt>0.0) || !isfinite(dt)){count[i]=-2;return;}
            times[a]=dt;
            if(dt<best){best=dt;face=j+(v>0.0);}
        }
        if(face<0){count[i]=-3;return;}
        if(!(t+best>t) || !isfinite(t+best)){count[i]=-4;return;}
        t+=best;
        for(int a=0;a<3;a++){
            if(a==face/2)p[a]=g[face];
            else{
                if(fabs(times[a]-best)<=1.e-11*best){count[i]=-5;return;}
                const double b=slope[a];
                p[a]+=vel[a]*(b==0.0?best:expm1(b*best)/b);
                if(!isfinite(p[a]) || p[a]<g[2*a] || p[a]>g[2*a+1]){count[i]=-6;return;}
            }
            e[a]=p[a];
        }
        e[3]=t;e[5]=1;
        cell=nb[6*cell+face];
        if(cell<0){count[i]=-7;return;}
    }
}
