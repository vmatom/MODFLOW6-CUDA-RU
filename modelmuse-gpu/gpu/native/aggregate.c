// Connected aggregates in a symmetric conductance graph (zero-based CSR).
// Negative off-diagonals are transmissive links. Ignore zeros and fixed heads.
#include <stdint.h>
#include <stdlib.h>

__declspec(dllexport) int aggregate(int n, const int *ptr, const int *col,
        const double *a, const uint8_t *fixed, int *parent) {
    int count = 0;
    uint8_t *size = calloc(n, 1);
    if (!size) return -1;
    for (int i=0; i<n; ++i) parent[i] = -1;
    // Grow a star of up to eight cells along the strongest available edges.
    for (int i=0; i<n; ++i) {
        if (fixed[i] || parent[i]>=0) continue;
        int top[7], used=0;
        for (int k=ptr[i]; k<ptr[i+1]; ++k) {
            int j=col[k];
            if (j==i || fixed[j] || parent[j]>=0 || a[k]>=0) continue;
            int t=used;
            while (t>0 && a[k]<a[top[t-1]]) {
                if (t<7) top[t]=top[t-1];
                --t;
            }
            if (t<7) top[t]=k;
            if (used<7) ++used;
        }
        if (!used) continue;
        parent[i]=count;
        for (int t=0; t<used; ++t) parent[col[top[t]]]=count;
        size[count++]=used+1;
    }
    // Attach leftovers through a real edge, never across disconnected regions.
    for (int i=0; i<n; ++i) {
        if (fixed[i] || parent[i]>=0) continue;
        int best=-1;
        double weight=0;
        for (int k=ptr[i]; k<ptr[i+1]; ++k) {
            int group=parent[col[k]];
            if (group>=0 && size[group]<8 && a[k]<weight) {
                best=group;
                weight=a[k];
            }
        }
        if (best<0) best=count++;
        parent[i]=best;
        ++size[best];
    }
    free(size);
    return count;
}
