/* Win64 console entry point for ModelMuse and ModelMonitor. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

static int failure(const wchar_t *operation) {
    DWORD code = GetLastError();
    fwprintf(stderr, L"ERROR REPORT:\n  MF6 GPU: %ls (Windows error %lu).\n", operation, code);
    return 1;
}

int wmain(void) {
    static wchar_t home[32768], cmd[32768];
    DWORD len = GetModuleFileNameW(NULL, home, ARRAYSIZE(home));
    if (!len || len >= ARRAYSIZE(home)) return failure(L"Cannot locate launcher");
    *wcsrchr(home, L'\\') = 0;

    /* Keep the original argument quoting. No cmd.exe or PATH lookup. */
    const wchar_t *args = GetCommandLineW();
    int quoted = 0;
    while (*args && (quoted || (*args != ' ' && *args != '\t'))) {
        if (*args == '"') quoted = !quoted;
        args++;
    }
    if (_snwprintf_s(cmd, ARRAYSIZE(cmd), _TRUNCATE,
        L"\"%ls\\..\\runtime\\python.exe\" -I -B -u -X utf8 \"%ls\\src\\launch.py\"%ls",
        home, home, args) < 0) {
        fputs("ERROR REPORT:\n  MF6 GPU: command line too long.\n", stderr);
        return 2;
    }

    /* Cancelling the monitored EXE must also stop the controller and GPU solver. */
    HANDLE job = CreateJobObjectW(NULL, NULL);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                         &limits, sizeof limits))
        return failure(L"Cannot create process job");
    STARTUPINFOW si = {0};
    PROCESS_INFORMATION pi = {0};
    si.cb = sizeof si;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, CREATE_SUSPENDED, NULL, NULL, &si, &pi))
        return failure(L"Cannot start Python runtime. Repair the ModelMuse GPU installation");
    if (!AssignProcessToJobObject(job, pi.hProcess) || ResumeThread(pi.hThread) == (DWORD)-1) {
        int rc = failure(L"Cannot start supervised controller");
        TerminateProcess(pi.hProcess, 1);
        return rc;
    }
    CloseHandle(pi.hThread);
    DWORD result = 1;
    if (WaitForSingleObject(pi.hProcess, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(pi.hProcess, &result)) return failure(L"Cannot wait for controller");
    CloseHandle(pi.hProcess);
    CloseHandle(job);
    return (int)result;
}
