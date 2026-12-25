// Stremio (Jarvis).exe - starts Stremio with WebView2's local debugging port (127.0.0.1:9223)
// so Jarvis can control its player. Passes any arguments (e.g. stremio:// links) through.
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, LPWSTR cmd, int show) {
    wchar_t exe[MAX_PATH], line[4096], dir[MAX_PATH];
    if (!ExpandEnvironmentStringsW(L"%LOCALAPPDATA%\\Programs\\Stremio\\stremio-shell-ng.exe", exe, MAX_PATH) ||
        GetFileAttributesW(exe) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Couldn't find Stremio (stremio-shell-ng.exe).", L"Stremio (Jarvis)", MB_OK | MB_ICONWARNING);
        return 1;
    }
    SetEnvironmentVariableW(L"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                            L"--remote-debugging-port=9223 --remote-allow-origins=http://127.0.0.1:9223");
    wcscpy(dir, exe);
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;
    swprintf(line, 4096, L"\"%ls\" %ls", exe, cmd ? cmd : L"");
    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(exe, line, NULL, NULL, FALSE, 0, NULL, dir, &si, &pi)) {
        MessageBoxW(NULL, L"Couldn't start Stremio.", L"Stremio (Jarvis)", MB_OK | MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
