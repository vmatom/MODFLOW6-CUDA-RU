// FP64, MF6 6.8.2. NPF default Newton flow, fixed vertical conductances.
// STO STORAGECOEFFICIENT + SS_CONFINED_ONLY, no changes to capacities.
// Keep the sequence of additions in GWF FC and FN. Compile with --fmad=false.
__device__ __forceinline__ double relative(double h, double top, double bot) {
    if (h < bot) return 0.;
    if (h > top) return 1.;
    return (h - bot) / (top - bot);
}
__device__ __forceinline__ double saturation(double r) {
    const double eps = 1.e-6, a = 1. / (1. - eps);
    if (r < eps) return (a * .5 * (r * r)) / eps;
    if (r < 1. - eps) return a * r + .5 * (1. - a);
    double s = 1. - r;
    return r < 1. ? 1. - (a * .5 * (s * s)) / eps : 1.;
}
__device__ __forceinline__ double derivative(double r, double thick) {
    const double eps = 1.e-6, a = 1. / (1. - eps);
    double d = 0.;
    if (r < eps) d = a * r / eps;
    else if (r < 1. - eps) d = a;
    else if (r < 1.) d = a * (1. - r) / eps;
    return d / thick;
}

// Each thread owns one complete row. The ordered CSR slots follow the
// native loop over upper triangular edges. Equal heads select the larger ID.
extern "C" __global__ void newton_assemble(
    int n, int phase, double invdt,
    const int *ia, const int *ja, const int *edge, const int *slot,
    const int *ihc, const int *ict, const int *cv, const double *cs,
    const double *top, const double *bot, const double *area,
    const double *ss, const double *sy, const double *sat,
    const double *old, const double *head, double *a, double *b) {
    const int i = blockIdx.x * blockDim.x + threadIdx.x;
    if (i >= n) return;
    const int diag = slot[ia[i]];
    const double h = head[i], tp = top[i], bt = bot[i], thick = tp - bt;
    double d = a[diag], rhs = b[i];
    for (int pos = ia[i] + 1; pos < ia[i+1]; ++pos) {
        const int j = ja[pos], e = edge[pos], dest = slot[pos];
        const bool self_up = h > head[j] || (h == head[j] && i > j);
        const int up = self_up ? i : j;
        if (!phase) {
            double c = cs[e];
            if (ihc[e] && (ict[i] || ict[j])) c *= sat[up];
            a[dest] += c;
            d -= c;
        } else if (ihc[e] && ict[up]) {
            const double hu = head[up], hd = self_up ? head[j] : h;
            const double dr = derivative(relative(hu,top[up],bot[up]),top[up]-bot[up]);
            const double term = (-cs[e] * (hu - hd)) * dr;
            if (self_up) {
                d += term;
                rhs += term * hu;
            } else {
                a[dest] -= term;
                rhs -= term * hu;
            }
        }
    }
    const double r = relative(h,tp,bt);
    const double sn = cv[i] ? saturation(r) : 1.;
    const double rho2 = sy[i] * area[i] * invdt;
    if (!phase) {
        const double rho1 = ss[i] * area[i] * invdt;
        if (!cv[i]) {
            d -= rho1;
            rhs -= rho1 * old[i];
        } else {
            const double so = saturation(relative(old[i],tp,bt));
            double ssrhs = 0.;
            if (so == 1.) ssrhs -= rho1 * (old[i]-tp);
            if (sn == 1.) {
                d -= rho1 * sn;
                ssrhs -= rho1 * tp;
            }
            rhs += ssrhs;
            if (sn >= 1.) rhs += thick * (rho2 * sn - rho2 * so);
            else if (sn > 0.) {
                d -= rho2;
                rhs += -rho2 * thick * so - rho2 * bt;
            } else rhs += thick * (0. - rho2 * so);
        }
    } else if (cv[i] && sn < 1. && sn > 0.) {
        const double rt = -rho2 * thick * sn;
        const double dt = -rho2 * thick * derivative(r,thick);
        d += dt + rho2;
        rhs = rhs - rt + dt * h + rho2 * bt;
    }
    a[diag] = d;
    b[i] = rhs;
}
