/* 托盘守护进程 —— 原生 Win32，常驻内存约 2~4 MB。
 *
 * 为什么单独做一个 exe：
 *   CPython 空进程的私有内存就有 13 MB，Tk 界面进程更是 30 MB 以上，
 *   想让「右下角常驻」控制在 10 MB 以内，托盘这一层只能用原生程序。
 *   界面仍由 Python 实现，用户点「显示主窗口」时按需启动，关掉界面进程即退出。
 *
 * 职责：
 *   - 一个托盘图标 + 右键菜单（显示主窗口 / 开机自动启动 / 退出）
 *   - 开机自动启动：写 HKCU\...\Run，首次运行默认写入
 *   - 拉起界面：桌面小工具.exe --window；界面已在跑时发事件叫它到前台
 *   - 从不弹窗
 */
#define UNICODE
#define _UNICODE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

#define WM_TRAY (WM_APP + 1)
#define CMD_SHOW 1
#define CMD_AUTOSTART 2
#define CMD_QUIT 3

#define TRAY_MUTEX L"Local\\DeskTool-Tray-v2"
#define WINDOW_MUTEX L"Local\\DeskTool-Window-v2"
#define SHOW_EVENT L"Local\\DeskTool-ShowRequest-v2"

#define RUN_KEY L"Software\\Microsoft\\Windows\\CurrentVersion\\Run"
#define VALUE_NAME L"\u684c\u9762\u5c0f\u5de5\u5177"
#define MARK_KEY L"Software\\DeskTool"
#define MARK_NAME L"AutostartConfigured"

#define GUI_EXE L"\u684c\u9762\u5c0f\u5de5\u5177.exe"

static HWND g_hwnd = NULL;
static HICON g_icon = NULL;
static NOTIFYICONDATAW g_nid;
static UINT g_taskbar_created = 0;
static wchar_t g_dir[MAX_PATH];
static wchar_t g_stub[MAX_PATH];
static wchar_t g_gui[MAX_PATH];
/* 带 --silent/--autostart 启动表示「只是来驻留的」，第二次启动也不能弹窗 */
static BOOL g_silent = FALSE;

/* ---------------------------------------------------------------- 路径 */
static void dir_of_self(void) {
    GetModuleFileNameW(NULL, g_stub, MAX_PATH);
    wcscpy(g_dir, g_stub);
    wchar_t *slash = wcsrchr(g_dir, L'\\');
    if (slash) *slash = 0;
    _snwprintf(g_gui, MAX_PATH, L"%s\\%s", g_dir, GUI_EXE);
}

/* ---------------------------------------------------------------- 开机自启 */
static BOOL autostart_enabled(void) {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, RUN_KEY, 0, KEY_QUERY_VALUE, &key) != ERROR_SUCCESS)
        return FALSE;
    DWORD type = 0, size = 0;
    LONG rc = RegQueryValueExW(key, VALUE_NAME, NULL, &type, NULL, &size);
    RegCloseKey(key);
    return rc == ERROR_SUCCESS;
}

static BOOL autostart_configured(void) {
    HKEY key;
    if (RegOpenKeyExW(HKEY_CURRENT_USER, MARK_KEY, 0, KEY_QUERY_VALUE, &key) != ERROR_SUCCESS)
        return FALSE;
    RegCloseKey(key);
    return TRUE;
}

static void mark_configured(void) {
    HKEY key;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, MARK_KEY, 0, NULL, 0, KEY_SET_VALUE, NULL,
                        &key, NULL) == ERROR_SUCCESS) {
        RegCloseKey(key);
    }
}

static void autostart_set(BOOL on) {
    HKEY key;
    if (RegCreateKeyExW(HKEY_CURRENT_USER, RUN_KEY, 0, NULL, 0, KEY_SET_VALUE, NULL,
                        &key, NULL) == ERROR_SUCCESS) {
        if (on) {
            wchar_t value[MAX_PATH + 16];
            _snwprintf(value, MAX_PATH + 16, L"\"%s\" --silent", g_stub);
            RegSetValueExW(key, VALUE_NAME, 0, REG_SZ, (const BYTE *)value,
                           (DWORD)((wcslen(value) + 1) * sizeof(wchar_t)));
        } else {
            RegDeleteValueW(key, VALUE_NAME);
        }
        RegCloseKey(key);
    }
    mark_configured();
}

/* ---------------------------------------------------------------- 界面进程 */
static BOOL gui_running(void) {
    HANDLE handle = OpenMutexW(SYNCHRONIZE, FALSE, WINDOW_MUTEX);
    if (!handle) return FALSE;
    CloseHandle(handle);
    return TRUE;
}

/* 界面已在跑：让它把窗口抬到前台 */
static void signal_show(void) {
    HANDLE event = OpenEventW(EVENT_MODIFY_STATE, FALSE, SHOW_EVENT);
    if (event) {
        SetEvent(event);
        CloseHandle(event);
    }
}

static void spawn_gui(void) {
    wchar_t cmdline[MAX_PATH * 2];
    _snwprintf(cmdline, MAX_PATH * 2, L"\"%s\" --window", g_gui);
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    if (CreateProcessW(g_gui, cmdline, NULL, NULL, FALSE, 0, NULL, g_dir, &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
}

static void show_window(void) {
    if (gui_running()) {
        signal_show();
        return;
    }
    spawn_gui();
}

/* ---------------------------------------------------------------- 托盘 */
static void add_icon(void) {
    if (!g_icon) {
        wchar_t ico[MAX_PATH];
        _snwprintf(ico, MAX_PATH, L"%s\\app.ico", g_dir);
        g_icon = (HICON)LoadImageW(NULL, ico, IMAGE_ICON, 0, 0,
                                   LR_LOADFROMFILE | LR_DEFAULTSIZE);
        if (!g_icon) {   /* 打包目录里图标在 assets 子目录 */
            _snwprintf(ico, MAX_PATH, L"%s\\assets\\app.ico", g_dir);
            g_icon = (HICON)LoadImageW(NULL, ico, IMAGE_ICON, 0, 0,
                                       LR_LOADFROMFILE | LR_DEFAULTSIZE);
        }
        if (!g_icon) g_icon = LoadIconW(NULL, IDI_APPLICATION);
    }
    ZeroMemory(&g_nid, sizeof(g_nid));
    g_nid.cbSize = sizeof(g_nid);
    g_nid.hWnd = g_hwnd;
    g_nid.uID = 1;
    g_nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    g_nid.uCallbackMessage = WM_TRAY;
    g_nid.hIcon = g_icon;
    _snwprintf(g_nid.szTip, 128, L"\u684c\u9762\u5c0f\u5de5\u5177 \u00b7 \u540e\u53f0\u8fd0\u884c");
    Shell_NotifyIconW(NIM_ADD, &g_nid);
}

static void remove_icon(void) {
    Shell_NotifyIconW(NIM_DELETE, &g_nid);
}

static void popup_menu(void) {
    POINT pt;
    GetCursorPos(&pt);
    HMENU menu = CreatePopupMenu();
    if (!menu) return;
    AppendMenuW(menu, MF_STRING, CMD_SHOW, L"\u663e\u793a\u4e3b\u7a97\u53e3");
    AppendMenuW(menu, MF_SEPARATOR, 0, NULL);
    AppendMenuW(menu, MF_STRING | (autostart_enabled() ? MF_CHECKED : 0), CMD_AUTOSTART,
                L"\u5f00\u673a\u81ea\u52a8\u542f\u52a8");
    AppendMenuW(menu, MF_SEPARATOR, 0, NULL);
    AppendMenuW(menu, MF_STRING, CMD_QUIT, L"\u9000\u51fa");

    SetForegroundWindow(g_hwnd);
    int cmd = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                             pt.x, pt.y, 0, g_hwnd, NULL);
    PostMessageW(g_hwnd, WM_NULL, 0, 0);
    DestroyMenu(menu);

    switch (cmd) {
        case CMD_SHOW: show_window(); break;
        case CMD_AUTOSTART: autostart_set(!autostart_enabled()); break;
        case CMD_QUIT: DestroyWindow(g_hwnd); break;
        default: break;
    }
}

/* ---------------------------------------------------------------- 窗口 */
static LRESULT CALLBACK wnd_proc(HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam) {
    if (msg == WM_TRAY) {
        UINT event = (UINT)(lparam & 0xFFFF);
        if (event == WM_LBUTTONUP || event == WM_LBUTTONDBLCLK) {
            show_window();
        } else if (event == WM_RBUTTONUP) {
            popup_menu();
        }
        return 0;
    }
    if (g_taskbar_created && msg == g_taskbar_created) {
        add_icon();          /* 资源管理器重启后图标会丢，重新贴一次 */
        return 0;
    }
    switch (msg) {
        case WM_CLOSE:
            DestroyWindow(hwnd);
            return 0;
        case WM_DESTROY:
            remove_icon();
            PostQuitMessage(0);
            return 0;
        default:
            break;
    }
    return DefWindowProcW(hwnd, msg, wparam, lparam);
}

static BOOL create_window(void) {
    HINSTANCE inst = GetModuleHandleW(NULL);
    WNDCLASSEXW wc;
    ZeroMemory(&wc, sizeof(wc));
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = inst;
    wc.lpszClassName = L"DeskToolTrayStub";
    if (!RegisterClassExW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return FALSE;
    g_hwnd = CreateWindowExW(0, wc.lpszClassName, L"DeskToolTray", 0, 0, 0, 0, 0,
                             NULL, NULL, inst, NULL);
    return g_hwnd != NULL;
}

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR cmdline, int show) {
    (void)inst; (void)prev; (void)cmdline; (void)show;

    const wchar_t *argv = GetCommandLineW();
    if (wcsstr(argv, L"--silent") || wcsstr(argv, L"--tray") ||
        wcsstr(argv, L"--autostart")) {
        g_silent = TRUE;
    }

    HANDLE mutex = CreateMutexW(NULL, TRUE, TRAY_MUTEX);
    if (mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
        /* 已有守护进程：用户双击时才把界面叫出来；静默启动直接退出，绝不弹窗 */
        if (!g_silent) show_window();
        CloseHandle(mutex);
        return 0;
    }

    dir_of_self();

    if (!create_window()) return 1;
    g_taskbar_created = RegisterWindowMessageW(L"TaskbarCreated");
    add_icon();

    /* 首次运行默认写入开机启动；用户取消过就不再自动加回来 */
    if (!autostart_configured() && !autostart_enabled()) autostart_set(TRUE);

    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (g_icon) DestroyIcon(g_icon);
    if (mutex) CloseHandle(mutex);
    return 0;
}
