#pragma OPENCL EXTENSION cl_khr_fp64 : enable
#define W 128
#define ID ((int)get_global_id(0))
#define T ((int)get_local_id(0))
#define G ((int)get_group_id(0))
// Each work group emits one partial sum. Only lane zero consumes the result.
double reduce(double x, __local double *v) {
    v[T]=x;
    barrier(CLK_LOCAL_MEM_FENCE);
    for(int k=W/2;k;k/=2) {
        if(T<k)v[T]+=v[T+k];
        barrier(CLK_LOCAL_MEM_FENCE);
    }
    double total=v[0];
    barrier(CLK_LOCAL_MEM_FENCE);
    return total;
}
double row(int i,global const int *ptr,global const int *col,
           global const double *a,global const double *p) {
    double s=0.;
    for(int j=ptr[i];j<ptr[i+1];j++)s+=a[j]*p[col[j]];
    return s;
}
kernel void spmv(int n,global int *ptr,global int *col,global double *a,
                 global double *p,global double *q) {
    if(ID<n)q[ID]=row(ID,ptr,col,a,p);
}
// State holds rho, alpha, beta, iteration count and termination flag.
kernel void product(int n,global int *ptr,global int *col,global double *a,
                    global double *p,global double *q,global double *partial,global double *state) {
    if(state[4])return;
    local double v[W];
    double s=0.;
    if(ID<n) {
        double z=row(ID,ptr,col,a,p);
        q[ID]=z;
        s=p[ID]*z;
    }
    s=reduce(s,v);
    if(!T)partial[G]=s;
}
kernel void alpha(int groups,global double *partial,global double *state) {
    if(state[4])return;
    local double v[W];
    double s=0.;
    for(int i=T;i<groups;i+=W)s+=partial[i];
    s=reduce(s,v);
    if(!T) {
        if(!(s>0.) || !isfinite(s))state[4]=-1.;
        else state[1]=state[0]/s;
    }
}
kernel void correct(int n,global double *x,global double *r,global double *p,
                    global double *q,global double *inv,global double *partial,global double *state) {
    if(state[4])return;
    local double v[W];
    double rr=0.,rho=0.;
    if(ID<n) {
        x[ID]+=state[1]*p[ID];
        double z=r[ID]-state[1]*q[ID];
        r[ID]=z;
        rr=z*z;
        rho=rr*inv[ID];
    }
    rr=reduce(rr,v);
    rho=reduce(rho,v);
    if(!T) {
        partial[G]=rr;
        partial[G+get_num_groups(0)]=rho;
    }
}
kernel void beta(int groups,global double *partial,global double *state,double tol2) {
    if(state[4])return;
    local double v[W];
    double rr=0.,rho=0.;
    for(int i=T;i<groups;i+=W) {
        rr+=partial[i];
        rho+=partial[i+groups];
    }
    rr=reduce(rr,v);
    rho=reduce(rho,v);
    if(!T) {
        state[3]+=1.;
        if(!isfinite(rr)||!isfinite(rho))state[4]=-1.;
        else if(rr<=tol2)state[4]=1.;
        else if(!(rho>0.))state[4]=-1.;
        else {
            state[2]=rho/state[0];
            state[0]=rho;
        }
    }
}
kernel void direction(int n,global double *p,global double *r,global double *inv,global double *state) {
    if(ID<n && !state[4])p[ID]=r[ID]*inv[ID]+state[2]*p[ID];
}
