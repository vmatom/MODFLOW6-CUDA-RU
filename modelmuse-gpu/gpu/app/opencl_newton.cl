// Optional OpenCL FP64 DISV Newton solver. All Krylov vectors and all levels
// of a single solve stay on the AMD device. The host combines partial dots.
kernel void mg_residual(int n, global int *ia, global int *ja, global double *a,
                        global double *w, global double *b, global double *r) {
    if(ID>=n)return;
    double v=0.;
    for(int k=ia[ID];k<ia[ID+1];k++) {
        int j=ja[k];
        v+=a[k]*(w[j]*b[j]);
    }
    r[ID]=b[ID]-v;
}
kernel void mg_restrict(int n, global int *ptr, global int *child, global double *r,
                        global double *coarse) {
    if(ID>=n)return;
    double v=0.;
    for(int k=ptr[ID];k<ptr[ID+1];k++)v+=r[child[k]];
    coarse[ID]=v;
}
kernel void mg_coarsest(int n, global double *inv, global double *b, global double *x) {
    double v=0.;
    local double tmp[W];
    for(int j=T;j<n;j+=W)v+=inv[G*n+j]*b[j];
    v=reduce(v,tmp);
    if(!T)x[G]=v;
}
kernel void mg_prolong(int n, global int *ia, global int *ja, global double *a,
                       global double *w, global double *b, global int *parent,
                       global double *coarse, global double *x) {
    if(ID>=n)return;
    double v=0.;
    for(int k=ia[ID];k<ia[ID+1];k++) {
        int j=ja[k];
        v+=a[k]*(w[j]*b[j]+coarse[parent[j]]);
    }
    x[ID]=(w[ID]*b[ID]+coarse[parent[ID]])+w[ID]*(b[ID]-v);
}
void mg_sums(double ab,double aa,local double *buf,global double *partial) {
    ab=reduce(ab,buf);
    aa=reduce(aa,buf);
    if(!T){partial[2*G]=ab;partial[2*G+1]=aa;}
}
kernel void mg_start(int n,global int *ia,global int *ja,global double *a,
                     global double *b,global double *x,global double *r,
                     global double *shadow,global double *p,global double *partial,int first) {
    local double v[W]; double s=0.;
    if(ID<n) {
        if(first)x[ID]=0.;
        s=b[ID]-(first ? 0. : row(ID,ia,ja,a,x));
        r[ID]=s;shadow[ID]=s;p[ID]=s;
    }
    mg_sums(s*s,0.,v,partial);
}
kernel void mg_product(int n,global int *ia,global int *ja,global double *a,global double *p,
                       global double *y,global double *u,global double *partial) {
    local double v[W]; double t=0.,s=0.;
    if(ID<n) {
        t=row(ID,ia,ja,a,p);
        y[ID]=t;
        s=u[ID]*t;
    }
    mg_sums(s,t*t,v,partial);
}
kernel void mg_axpy(int n,double coeff,global double *x,global double *z,global double *r,
                    global double *v,global double *shadow,global double *partial) {
    local double buf[W]; double s=0.,t=0.;
    if(ID<n) {
        x[ID]+=coeff*z[ID];
        s=r[ID]-coeff*v[ID];
        r[ID]=s;
        t=s*shadow[ID];
    }
    mg_sums(t,s*s,buf,partial);
}
kernel void mg_dir(int n,double beta,double omega,global double *p,global double *v,global double *r) {
    if(ID<n)p[ID]=r[ID]+beta*(p[ID]-omega*v[ID]);
}
