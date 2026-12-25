// Jarvis.exe - starts Jarvis (the Python voice assistant next to this file), no console window.
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, LPWSTR cmd, int show) {
    // Already running? (Jarvis holds this mutex while it runs)
    HANDLE m = OpenMutexW(SYNCHRONIZE, FALSE, L"Local\\JarvisVoiceAssistant");
    if (m) {
        CloseHandle(m);
        MessageBoxW(NULL, L"Jarvis is already running.\n\nLook for his icon by the clock (click the ^ arrow if it's hidden).",
                    L"Jarvis", MB_OK | MB_ICONINFORMATION);
        return 0;
    }
    wchar_t dir[MAX_PATH], py[MAX_PATH], script[MAX_PATH], line[3 * MAX_PATH];
    GetModuleFileNameW(NULL, dir, MAX_PATH);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(py, MAX_PATH, L"%ls\\.venv\\Scripts\\pythonw.exe", dir);
    swprintf(script, MAX_PATH, L"%ls\\jarvis.py", dir);
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES || GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Jarvis.exe must stay in the Jarvis folder (next to jarvis.py and .venv).\n"
                          L"To start Jarvis from elsewhere, use a shortcut to Jarvis.exe instead of moving it.",
                    L"Jarvis", MB_OK | MB_ICONWARNING);
        return 1;
    }
    swprintf(line, 3 * MAX_PATH, L"\"%ls\" \"%ls\"", py, script);
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(py, line, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, L"Couldn't start Jarvis.", L"Jarvis", MB_OK | MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
