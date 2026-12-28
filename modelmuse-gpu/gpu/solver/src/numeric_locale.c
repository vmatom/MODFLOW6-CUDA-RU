/* GCC 16 MinGW libgfortran stores the LC_NUMERIC query result across a
   second setlocale() call. UCRT can invalidate it on that call. Keep a
   stable copy of the query for the serial MODFLOW library. Linked only
   into this DLL, with --wrap=__imp_setlocale. */
#include <locale.h>
#include <string.h>

typedef char *(__cdecl *locale_function)(int, const char *);
extern locale_function __real___imp_setlocale;

static char *stable_locale(int category, const char *name) {
    static _Thread_local char numeric[512];
    char *value = __real___imp_setlocale(category, name);
    if (category != LC_NUMERIC || name || !value) return value;
    size_t len = strlen(value);
    if (len >= sizeof numeric) return NULL;
    memcpy(numeric, value, len + 1);
    return numeric;
}

locale_function __wrap___imp_setlocale = stable_locale;
