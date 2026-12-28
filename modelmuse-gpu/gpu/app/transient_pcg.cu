// FP64 Jacobi-PCG on short rows, captured in CUDA graphs. Each row is
// diagonal-first in MF6 and stored by slot for coalesced reads during SpMV.
// N, WIDTH and BLOCK are NVRTC compile-time constants for this pattern.
enum { RHO, ALPHA, BETA, ITER, DONE, INVALID };
constexpr int BLOCKS = (N + BLOCK - 1) / BLOCK;

__device__ double sum_block(double v) {
    __shared__ double warp[BLOCK / 32];
    int t = threadIdx.x;
    #pragma unroll
    for (int offset=16; offset; offset>>=1)
        v += __shfl_down_sync(0xffffffffu, v, offset);
    if (!(t & 31)) warp[t / 32] = v;
    __syncthreads();
    v = t < BLOCK / 32 ? warp[t] : 0.;
    if (t < 32) {
        #pragma unroll
        for (int offset=BLOCK / 64; offset; offset>>=1)
            v += __shfl_down_sync(0xffffffffu, v, offset);
    }
    // No shared memory reuse until all warps have consumed the totals.
    __syncthreads();
    return v;
}

__device__ double sum_grid(const double *partial) {
    double v = 0.;
    for (int i=threadIdx.x; i<BLOCKS; i+=BLOCK) v += partial[i];
    return sum_block(v);
}

extern "C" __global__ void prepare(
    const int *ia, const int *ja, const int *reverse, const double *a,
    const double *rhs, double *values, double *inv, double *x, double *r,
    double *p, double *partial, double *state) {
    int i = blockIdx.x * BLOCK + threadIdx.x;
    double rho = 0.;
    if (i < N) {
        int start = ia[i];
        double diag = a[start], b = rhs[i];
        bool fixed = diag == -1.;
        bool ok = isfinite(diag) && isfinite(b) && (fixed ? b == 0. : diag > 0.);
        double sum = 0.;
        #pragma unroll
        for (int k=0; k<WIDTH; ++k) {
            int pos = start + k + 1;
            double v = 0.;
            if (pos < ia[i+1]) {
                v = a[pos];
                if (fixed) ok &= v == 0.;
                if (a[ia[ja[pos]]] == -1.) v = 0.;
                if (!fixed) ok &= isfinite(v) && v <= 0. && v == a[reverse[pos]];
                sum -= v;
            }
            values[(k+1)*N+i] = v;
        }
        // Strict dominance of the symmetric active submatrix guarantees SPD.
        if (fixed) diag = 1.;
        ok &= diag > sum;
        if (!ok) atomicExch((unsigned long long *)(state+INVALID), __double_as_longlong(1.));
        values[i] = diag;
        inv[i] = 1. / diag;
        x[i] = 0.;
        r[i] = b;
        p[i] = b * inv[i];
        rho = b * p[i];
    }
    rho = sum_block(rho);
    if (!threadIdx.x) partial[blockIdx.x] = rho;
}

extern "C" __global__ void init_rho(const double *partial, double *state) {
    double rho = sum_grid(partial);
    if (!threadIdx.x) {
        state[RHO] = rho;
        if (state[INVALID] || !(rho > 0.) || !isfinite(rho)) state[DONE] = -1.;
    }
}

extern "C" __global__ void product(
    const int *cols, const double *a, const double *p, double *q,
    double *partial, const double *state) {
    if (state[DONE]) return;
    int i = blockIdx.x * BLOCK + threadIdx.x;
    double curvature = 0.;
    if (i < N) {
        double v = a[i] * p[i];
        #pragma unroll
        for (int k=0; k<WIDTH; ++k)
            v += a[(k+1)*N+i] * p[cols[k*N+i]];
        q[i] = v;
        curvature = v * p[i];
    }
    curvature = sum_block(curvature);
    if (!threadIdx.x) partial[blockIdx.x] = curvature;
}

extern "C" __global__ void alpha(const double *partial, double *state) {
    if (state[DONE]) return;
    double curvature = sum_grid(partial);
    if (!threadIdx.x) {
        if (!(curvature > 0.) || !isfinite(curvature)) state[DONE] = -1.;
        else state[ALPHA] = state[RHO] / curvature;
    }
}

extern "C" __global__ void correct(
    const double *inv, const double *p, const double *q, double *x,
    double *r, double *partial, const double *state) {
    if (state[DONE]) return;
    int i = blockIdx.x * BLOCK + threadIdx.x;
    double rr = 0., rho = 0.;
    if (i < N) {
        x[i] += state[ALPHA] * p[i];
        double v = r[i] - state[ALPHA] * q[i];
        r[i] = v;
        rr = v * v;
        rho = rr * inv[i];
    }
    rho = sum_block(rho);
    rr = sum_block(rr);
    if (!threadIdx.x) {
        partial[blockIdx.x] = rho;
        partial[BLOCKS + blockIdx.x] = rr;
    }
}

extern "C" __global__ void beta(const double *partial, double *state, double tol2) {
    if (state[DONE]) return;
    double rho = sum_grid(partial);
    double norm2 = sum_grid(partial+BLOCKS);
    if (!threadIdx.x) {
        state[ITER] += 1.;
        if (!isfinite(norm2) || !isfinite(rho)) state[DONE] = -1.;
        else if (norm2 <= tol2) state[DONE] = 1.;
        else if (!(rho > 0.)) state[DONE] = -1.;
        else {
            state[BETA] = rho / state[RHO];
            state[RHO] = rho;
        }
    }
}

extern "C" __global__ void direction(
    const double *inv, const double *r, double *p, const double *state) {
    if (state[DONE]) return;
    int i = blockIdx.x * BLOCK + threadIdx.x;
    if (i < N) p[i] = inv[i] * r[i] + state[BETA] * p[i];
}
