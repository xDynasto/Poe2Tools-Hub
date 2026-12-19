// Poe2Tools Hub Starter: startet runtime\python.exe hub\hub.py aus dem eigenen Ordner.
#include <windows.h>
#include <stdio.h>
#include <wchar.h>
#include <shlobj.h>

static int has_python(const wchar_t *rt) {
    wchar_t p[MAX_PATH]; swprintf(p, MAX_PATH, L"%ls\\python.exe", rt);
    return GetFileAttributesW(p) != INVALID_FILE_ATTRIBUTES;
}

// Runtime suchen: eigener Ordner, runtime_pfad.txt, dann das Runeshape Overlay in Dokumente
static int find_runtime(const wchar_t *dir, wchar_t *rt) {
    swprintf(rt, MAX_PATH, L"%ls\\runtime", dir);
    if (has_python(rt)) return 1;
    wchar_t f[MAX_PATH]; swprintf(f, MAX_PATH, L"%ls\\runtime_pfad.txt", dir);
    FILE *fp = _wfopen(f, L"r, ccs=UTF-8");
    if (fp) {
        if (fgetws(rt, MAX_PATH, fp)) {
            size_t n = wcslen(rt);
            while (n && (rt[n-1] == L'\n' || rt[n-1] == L'\r' || rt[n-1] == L' ' || rt[n-1] == L'\\')) rt[--n] = 0;
            fclose(fp);
            if (has_python(rt)) return 1;
        } else fclose(fp);
    }
    PWSTR docs = NULL;
    if (SHGetKnownFolderPath(&FOLDERID_Documents, 0, NULL, &docs) == S_OK) {
        swprintf(rt, MAX_PATH, L"%ls\\RuneshapeOverlay\\RuneshapeOverlay\\runtime", docs);
        if (has_python(rt)) { CoTaskMemFree(docs); return 1; }
        swprintf(rt, MAX_PATH, L"%ls\\RuneshapeOverlay\\runtime", docs);
        CoTaskMemFree(docs);
        if (has_python(rt)) return 1;
    }
    return 0;
}

static void msg(const wchar_t *text) {
    MessageBoxW(NULL, text, L"Poe2Tools Hub", MB_OK | MB_ICONWARNING);
}

int WINAPI wWinMain(HINSTANCE hi, HINSTANCE hp, PWSTR cl, int show) {
    (void)hi; (void)hp; (void)cl; (void)show;
    wchar_t dir[MAX_PATH], rt[MAX_PATH], buf[8192], cmd[4096];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *s = wcsrchr(dir, L'\\'); if (s) *s = 0;

    // nur eine Instanz
    HANDLE mtx = CreateMutexW(NULL, TRUE, L"PoE2Hub_SingleInstance");
    if (mtx && GetLastError() == ERROR_ALREADY_EXISTS) {
        msg(L"Der Poe2Tools Hub läuft bereits.");
        return 0;
    }
    if (!find_runtime(dir, rt)) {
        msg(L"Python-Runtime nicht gefunden.\n\nErwartet in Dokumente\\RuneshapeOverlay\\RuneshapeOverlay\\runtime "
            L"oder Pfad in runtime_pfad.txt neben PoE2Hub.exe eintragen.");
        return 1;
    }

    DWORD n = GetEnvironmentVariableW(L"PATH", NULL, 0);
    wchar_t *old = (wchar_t*)calloc(n + 1, sizeof(wchar_t));
    if (n) GetEnvironmentVariableW(L"PATH", old, n);
    size_t len = wcslen(old) + 4 * MAX_PATH;
    wchar_t *path = (wchar_t*)calloc(len, sizeof(wchar_t));
    swprintf(path, len, L"%ls;%ls\\Library\\bin;%ls\\DLLs;%ls", rt, rt, rt, old);
    SetEnvironmentVariableW(L"PATH", path);
    SetEnvironmentVariableW(L"PYTHONHOME", rt);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"CONDA_DLL_SEARCH_MODIFICATION_ENABLE", L"1");
    swprintf(buf, 8192, L"%ls\\Library\\lib\\tcl8.6", rt); SetEnvironmentVariableW(L"TCL_LIBRARY", buf);
    swprintf(buf, 8192, L"%ls\\Library\\lib\\tk8.6", rt);  SetEnvironmentVariableW(L"TK_LIBRARY", buf);

    // pythonw.exe = ohne Konsolenfenster
    swprintf(cmd, 4096, L"\"%ls\\pythonw.exe\" \"%ls\\hub\\hub.py\"", rt, dir);
    STARTUPINFOW si = { sizeof(si) }; PROCESS_INFORMATION pi;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, dir, &si, &pi)) {
        swprintf(buf, 8192, L"Konnte Python nicht starten (Fehler %lu).\nRuntime: %ls", GetLastError(), rt);
        msg(buf);
        return 1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0; GetExitCodeProcess(pi.hProcess, &code);
    if (code != 0) {
        swprintf(buf, 8192, L"Der Hub wurde mit einem Fehler beendet (Code %lu).\n\n"
                 L"Details stehen in:\n%ls\\hub_log.txt\n\nBitte diese Datei schicken.", code, dir);
        msg(buf);
    }
    return (int)code;
}
