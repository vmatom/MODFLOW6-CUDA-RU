// MODFLOW 6.8.2: default horizontal hcond and transient SsTerms/SyTerms.
// Picard saturation for STO (sQuadraticSaturation with satomega = 0).
__device__ double fraction(double h, double top, double bot) {
    if (h < bot) return 0.;
    if (h >= top) return 1.;
    return (h - bot) / (top - bot);
}

// One thread writes a complete CSR row. Evaluate each shared connection
// in upper-triangle order in BOTH rows, including the CL1/CL2 distances.
extern "C" __global__ void wet(
    int n, int m, double invdt, const int *ia, const int *ja, const int *jas,
    const double *cl1, const double *cl2, const double *width,
    const double *top, const double *bot, const double *area,
    const double *k, const double *ss, const double *sy,
    const double *sat, const double *old, const double *head,
    const int *ib, double *out) {
    int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    double thick = top[i] - bot[i];
    double ti = k[i] * (sat[i] * thick);
    double diag = 0., rhs = 0.;
    for (int pos=ia[i]+1; pos<ia[i+1]; ++pos) {
        int j = ja[pos], e = jas[pos];
        double tj = k[j] * (sat[j] * (top[j] - bot[j]));
        double t1 = i < j ? ti : tj;
        double t2 = i < j ? tj : ti;
        double c = t1*t2 > 0. ? width[e]*t1*t2 / (t1*cl2[e] + t2*cl1[e]) : 0.;
        out[pos] = c;
        diag -= c;
    }
    // Constant-head cells participate in NPF but not storage.
    if (ib[i] > 0) {
        double sn = fraction(head[i],top[i],bot[i]);
        double so = fraction(old[i],top[i],bot[i]);
        double rho1 = ss[i] * thick * area[i] * invdt;
        double rho2 = sy[i] * area[i] * invdt;
        double zo = bot[i] + 0.5 * thick * so;
        double zn = bot[i] + 0.5 * thick * sn;
        diag -= rho1 * sn;
        rhs = -rho1 * so * (old[i] - zo) - rho1 * sn * zn;
        if (sn >= 1.) {
            rhs += thick * (rho2 * sn - rho2 * so);
        } else if (sn > 0.) {
            diag -= rho2;
            rhs += -rho2 * thick * so - rho2 * bot[i];
        } else {
            rhs += thick * (0. - rho2 * so);
        }
    }
    out[ia[i]] = diag;
    out[m+i] = rhs;
}
