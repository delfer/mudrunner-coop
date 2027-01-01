/* Compiled only for the in-process edition. Everything runs on the game's
 * update thread, including the native pad reader, permissions and HUD. */
#include <stdio.h>
#include <wchar.h>

typedef struct { const char *name; uint16_t code; } GameInputName;
typedef struct { uint16_t buttons; uint8_t count, mode, keys[4]; } Binding;
enum { RANGE_COUNT = 5 };
typedef struct { Binding modes[RANGE_COUNT]; uint32_t player; } Bindings;
_Static_assert(sizeof(Binding) == 8, "NativeGearRanges layout");
#include <CoopKeys.generated.h>
#ifdef COOP_PANEL
#include "Panel.h"
#define OPTION(flag) ((enabled & (flag)) != 0)
#else
#define OPTION(flag) true
#endif

static HWND hud, hud_parent;
static ULONGLONG hud_until;
static bool ranges_ready, reload_down, reload_pending, file_ranges_valid;
static Bindings ranges, file_ranges;
static bool permit_down, access_disabled;
static SteamId trusted[MAX_PEERS];
static size_t trusted_count;

static HWND active_window(void) {
    HWND h = GetForegroundWindow();
    DWORD pid = 0;
    if (!h || !GetWindowThreadProcessId(h, &pid) || pid != GetCurrentProcessId())
        return NULL;
    return h;
}

static void hide_notice(void) {
    if (hud && IsWindow(hud) && GetParent(hud) == hud_parent)
        DestroyWindow(hud);
    hud = hud_parent = NULL;
}

static void show_notice(const wchar_t *text, unsigned ms) {
    HWND parent = active_window();
    RECT r;
    if (!parent || !GetClientRect(parent, &r))
        return;
    if (parent != hud_parent || !IsWindow(hud))
        hide_notice();
    int width = r.right > 700 ? 660 : r.right - 20;
    if (width <= 0)
        return;
    POINT pos = {(r.right - width) / 2, r.bottom / 9};
    if (!ClientToScreen(parent, &pos))
        return;
    if (!hud) {
        hud = CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_LAYERED,
            L"STATIC", L"", WS_POPUP | WS_BORDER | SS_CENTER | SS_CENTERIMAGE | SS_NOPREFIX,
            pos.x, pos.y, width, 36, parent, NULL, GetModuleHandleW(NULL), NULL);
        if (!hud)
            return;
        hud_parent = parent;
        SetLayeredWindowAttributes(hud, 0, 235, LWA_ALPHA);
        SendMessageW(hud, WM_SETFONT, (WPARAM)GetStockObject(DEFAULT_GUI_FONT), 0);
    }
    hud_until = GetTickCount64() + ms;
    SetWindowTextW(hud, text);
    SetWindowPos(hud, HWND_TOP, pos.x, pos.y, width, 36, SWP_NOACTIVATE | SWP_SHOWWINDOW);
}

static bool edge(int key, bool *down) {
    bool pressed = (GetAsyncKeyState(key) & 0x8000) != 0;
    bool result = pressed && !*down;
    *down = pressed;
    return result;
}

static void skip_space(const char **p) {
    while (**p && strchr(" \r\n\t", **p))
        ++*p;
}

static bool consume(const char **p, char c) {
    skip_space(p);
    if (**p != c)
        return false;
    ++*p;
    return true;
}

/* The input vocabulary is ASCII and has no quotes or escape characters. */
static bool token(const char **p, char *out, size_t cap) {
    if (!consume(p, '"'))
        return false;
    size_t i = 0;
    while (**p != '"') {
        unsigned char c = (unsigned char)**p;
        if (c < 32 || c >= 127 || c == '\\' || i + 1 >= cap)
            return false;
        out[i++] = (char)c;
        ++*p;
    }
    ++*p;
    out[i] = 0;
    return true;
}

static int key_number(const char *text, bool pad) {
    const GameInputName *item = pad ? pad_names : keyboard_names;
    for (; item->name; ++item)
        if (!_stricmp(text, item->name))
            return item->code;
    if (!pad && strlen(text) == 4 && text[0] == '0' && (text[1] == 'x' || text[1] == 'X')) {
        char *end;
        long key = strtol(text + 2, &end, 16);
        if (!*end && key > 0 && key < 255)
            return (int)key;
    }
    return 0;
}

static bool bind_chord(char *s, bool pad, Binding *out) {
    while (*s == ' ') ++s;
    if (!*s) return true;
    for (;;) {
        char *next = strchr(s, '+');
        if (next) *next++ = 0;
        while (*s == ' ') ++s;
        char *end = s + strlen(s);
        while (end > s && end[-1] == ' ') *--end = 0;
        int key = key_number(s, pad);
        if (!key)
            return false;
        if (pad) {
            if (out->buttons & key) return false;
            out->buttons |= (uint16_t)key;
        } else {
            if (out->count >= 4 || memchr(out->keys, key, out->count))
                return false;
            unsigned i = out->count++;
            while (i && out->keys[i - 1] > key) {
                out->keys[i] = out->keys[i - 1];
                --i;
            }
            out->keys[i] = (uint8_t)key;
        }
        if (!next) return true;
        s = next;
    }
}

static bool read_modes(const char **p, Bindings *b, bool pad) {
    if (!consume(p, '{')) return false;
    if (consume(p, '}')) return true;
    unsigned seen = 0;
    do {
        char key[24], value[192];
        if (!token(p, key, sizeof key) || !consume(p, ':') || !token(p, value, sizeof value))
            return false;
        int mode = !strcmp(key, "Reverse") ? 0 : !strcmp(key, "Low") ? 1 : !strcmp(key, "High") ? 2 :
                   !strcmp(key, "Auto") ? 3 : !strcmp(key, "Neutral") ? 4 : -1;
        if (mode < 0 || (seen & (1u << mode)) || !bind_chord(value, pad, &b->modes[mode]))
            return false;
        seen |= 1u << mode;
    } while (consume(p, ','));
    return consume(p, '}');
}

static bool parse_ranges(const char *p, Bindings *out) {
    if (!strncmp(p, "\xef\xbb\xbf", 3)) p += 3;
    if (!consume(&p, '{')) return false;
    Bindings result = {0};
    unsigned seen = 0;
    do {
        char key[24];
        if (!token(&p, key, sizeof key) || !consume(&p, ':')) return false;
        unsigned bit = !strcmp(key, "Keyboard") ? 1 : !strcmp(key, "Gamepad") ? 2 :
                       !strcmp(key, "GamepadPlayer") ? 4 : 0;
        if (!bit || (seen & bit)) return false;
        seen |= bit;
        if (bit == 4) {
            skip_space(&p);
            if (*p < '1' || *p > '4') return false;
            result.player = (uint32_t)(*p++ - '1');
        } else if (!read_modes(&p, &result, bit == 2)) return false;
    } while (consume(&p, ','));
    if (!consume(&p, '}') || !(seen & 3)) return false;
    skip_space(&p);
    if (*p) return false;
    for (unsigned i = 0; i < RANGE_COUNT; ++i) {
        Binding *a = &result.modes[i];
        a->mode = (uint8_t)i;
        for (unsigned j = 0; j < i; ++j) {
            Binding *b = &result.modes[j];
            if ((a->buttons && a->buttons == b->buttons) ||
                (a->count && !memcmp(a->keys, b->keys, 4))) return false;
        }
    }
    *out = result;
    return true;
}

static bool range_path(wchar_t path[1024]) {
    DWORD n = GetModuleFileNameW(NULL, path, 1024);
    if (!n || n >= 1024) return false;
    wchar_t *slash = wcsrchr(path, L'\\');
#ifdef COOP_PANEL
    static const wchar_t suffix[] = L"MudRunnerCoop14\\RangeBindings.json";
#else
    static const wchar_t suffix[] = L"MudRunnerGearKeys\\RangeBindings.json";
#endif
    if (!slash || (size_t)(slash + 1 - path) + sizeof suffix / sizeof *suffix > 1024)
        return false;
    memcpy(slash + 1, suffix, sizeof suffix);
    return true;
}

static bool read_ranges(Bindings *destination) {
    wchar_t path[1024];
    if (!range_path(path)) return false;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return false;
    char data[4096];
    DWORD size = 0;
    bool ok = ReadFile(file, data, sizeof data, &size, NULL) && size && size < sizeof data;
    CloseHandle(file);
    if (!ok || memchr(data, 0, size)) return false;
    data[size] = 0;
    return parse_ranges(data, destination);
}

static bool reload_ranges(void) {
    if (!read_ranges(&file_ranges)) return false;
    ranges = file_ranges;
    file_ranges_valid = true;
    return true;
}

static uint16_t pad_buttons(void) {
    _Alignas(16) uint8_t state[64] = {0};
    uint16_t buttons = 0;
    if (!PROC(int (*)(uint32_t, void *), 0x814650)(ranges.player, state) && state[0x20])
        memcpy(&buttons, state, sizeof buttons);
    return buttons & 0xf3ffu;
}

#include "CoopRebind.h"

#if defined(COOP_PANEL) || defined(COOP_TAP_TEST)
#define WINDOW_TAPS
static void stop_taps(void);
#endif

static bool update_controls(void) {
#ifdef WINDOW_TAPS
    if (!OPTION(GEARS) || editing.stage || reload_down
#ifdef COOP_PANEL
        || showing || bind_request
#endif
    ) stop_taps();
#endif
    if (hud && (GetTickCount64() >= hud_until || active_window() != hud_parent))
        hide_notice();
    if (!ranges_ready) {
        ranges = default_ranges;
        ranges_ready = true;
        reload_ranges();
    }
    if (!OPTION(GEARS)) { editing=(RangeEdit){0}; reload_pending=false; return false; }
#ifdef COOP_PANEL
    if (!showing && active_window()) {
        LONG request=InterlockedExchange(&bind_request,0);
        static const unsigned modes[]={1,2,0,3,4};
        if(request>=1 && request<=5) { begin_binding(modes[request-1]); return true; }
    }
#endif
    bool reload = edge(VK_F6, &reload_down);
#ifdef WINDOW_TAPS
    if (reload) stop_taps();
#endif
    if (!active_window()) {
        editing = (RangeEdit){0};
        reload_pending = false;
        return false;
    }
    if (editing.stage) {
        edit_binding(reload);
        return true;
    }
    if (reload) reload_pending = true;
    if (reload_down && reload_pending) {
        unsigned mode = (GetAsyncKeyState('1') & 0x8000) ? 1 :
                        (GetAsyncKeyState('2') & 0x8000) ? 2 :
                        (GetAsyncKeyState('3') & 0x8000) ? 0 :
                        (GetAsyncKeyState('4') & 0x8000) ? 3 :
                        (GetAsyncKeyState('5') & 0x8000) ? 4 : RANGE_COUNT;
        if (mode < RANGE_COUNT) {
            reload_pending = false;
            begin_binding(mode);
        }
    } else if (reload_pending) {
        reload_pending = false;
        show_notice(reload_ranges() ? L"Настройки обновлены. F6 + 1–5 — назначить передачу" :
            L"Ошибка в RangeBindings.json. Сохранены предыдущие назначения.", 3500);
    }
    return reload_down;
}

/* A+LB must win over A even if A is reverse. Keep the shorter
 * binding suppressed until it opens, so releasing LB cannot shift. */
static unsigned suppressed_keys, suppressed_pad;

static bool shorter_chord(const Binding *a, const Binding *b, bool pad) {
    if (pad) return a->buttons && a->buttons != b->buttons &&
        (b->buttons & a->buttons) == a->buttons;
    if (!a->count || a->count >= b->count) return false;
    for (unsigned i=0; i<a->count; ++i)
        if (!memchr(b->keys,a->keys[i],b->count)) return false;
    return true;
}

static unsigned resolve_chords(unsigned held, bool pad, unsigned *suppressed) {
    *suppressed &= held;
    for (unsigned i=0; i<RANGE_COUNT; ++i) {
        if (!(held & (1u<<i))) continue;
        for (unsigned j=0; j<RANGE_COUNT; ++j)
            if ((held & (1u<<j)) && shorter_chord(&ranges.modes[i],&ranges.modes[j],pad))
                *suppressed |= 1u<<i;
    }
    return held & ~*suppressed;
}

static bool gear_setup(void) {
    return !OPTION(GEARS) || editing.stage || reload_down
#ifdef COOP_PANEL
        || showing || bind_request
#endif
    ;
}

#ifdef WINDOW_TAPS
/* Only subscribe on the game's own window thread. Use the queue's keyboard
 * state while subscribed: async state can be a whole key-up ahead of dispatch. */
#include <commctrl.h>
static struct {
    HWND window;
    void *vehicle;
    DWORD last_poll;
    unsigned pending;
    bool armed;
} taps;
enum { TAP_LIMIT_MS = 150 };
static BOOL (WINAPI *subscribe)(HWND,SUBCLASSPROC,UINT_PTR,DWORD_PTR);
static BOOL (WINAPI *unsubscribe)(HWND,SUBCLASSPROC,UINT_PTR);
static LRESULT (WINAPI *next_message)(HWND,UINT,WPARAM,LPARAM);

static void record_key(UINT key, LPARAM flags, bool down) {
    if (!taps.armed || (down && (flags & (1u<<30))) || gear_setup()) return;
    DWORD now = GetTickCount();
    if (now - taps.last_poll > TAP_LIMIT_MS ||
        now - (DWORD)GetMessageTime() > TAP_LIMIT_MS) return;
    UINT side = key;
    if (key == VK_SHIFT) side = MapVirtualKeyW((flags>>16)&255, MAPVK_VSC_TO_VK_EX);
    if (key == VK_CONTROL) side = (flags & (1u<<24)) ? VK_RCONTROL : VK_LCONTROL;
    if (key == VK_MENU) side = (flags & (1u<<24)) ? VK_RMENU : VK_LMENU;
    unsigned matched = 0, held = 0;
    for (unsigned m=0; m<RANGE_COUNT; ++m) {
        const Binding *b = &ranges.modes[m];
        if (memchr(b->keys,key,b->count) || memchr(b->keys,side,b->count))
            matched |= 1u<<m;
    }
    if (!matched) return;
    for (unsigned m=0; m<RANGE_COUNT; ++m) {
        const Binding *b = &ranges.modes[m];
        unsigned i=0;
        while (i<b->count && (GetKeyState(b->keys[i]) & 0x8000)) ++i;
        if (i && i==b->count) held |= 1u<<m;
    }
    unsigned edges = resolve_chords(held,false,&suppressed_keys) & matched;
    if (down && edges) taps.pending = edges; /* At most one shift per native update. */
}

static LRESULT CALLBACK gear_message(HWND w,UINT msg,WPARAM key,LPARAM flags,
                                     UINT_PTR id,DWORD_PTR data) {
    (void)id; (void)data;
    if (w == taps.window) {
        if (msg == WM_NCDESTROY) stop_taps();
        else if (msg == WM_KILLFOCUS || (msg == WM_ACTIVATEAPP && !key) ||
                 (msg == WM_ACTIVATE && LOWORD(key)==WA_INACTIVE)) {
            taps.armed=false;
            taps.pending=0;
        } else if ((msg==WM_KEYDOWN || msg==WM_SYSKEYDOWN ||
                    msg==WM_KEYUP || msg==WM_SYSKEYUP) &&
                   GetFocus()==w && GetForegroundWindow()==w) {
            record_key((UINT)key,flags,msg==WM_KEYDOWN || msg==WM_SYSKEYDOWN);
        }
    }
    return next_message(w,msg,key,flags);
}

static void stop_taps(void) {
    HWND w = taps.window;
    memset(&taps,0,sizeof taps);
    if (w) unsubscribe(w,gear_message,(UINT_PTR)&taps);
}

static bool start_taps(HWND w) {
    static bool tried;
    if (!tried) {
        tried=true;
        HMODULE lib=LoadLibraryExW(L"comctl32.dll",NULL,LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (lib) {
            subscribe=(void *)GetProcAddress(lib,"SetWindowSubclass");
            unsubscribe=(void *)GetProcAddress(lib,"RemoveWindowSubclass");
            next_message=(void *)GetProcAddress(lib,"DefSubclassProc");
        }
    }
    return subscribe && unsubscribe && next_message &&
        subscribe(w,gear_message,(UINT_PTR)&taps,0);
}

static unsigned poll_taps(HWND w,void *vehicle,bool ready) {
    if (taps.window && taps.window!=w) stop_taps();
    if (!w || GetWindowThreadProcessId(w,NULL)!=GetCurrentThreadId()) {
        stop_taps();
        return 0;
    }
    if (GetForegroundWindow()!=w || GetFocus()!=w) {
        stop_taps();
        suppressed_keys=suppressed_pad=(1u<<RANGE_COUNT)-1;
        return 0;
    }
    if (!taps.window) {
        if (!start_taps(w)) return 0;
        taps.window=w;
    }
    DWORD now = GetTickCount();
    if (!taps.armed || taps.vehicle!=vehicle || !ready)
        suppressed_keys=suppressed_pad=(1u<<RANGE_COUNT)-1;
    unsigned edges = ready && taps.armed && taps.vehicle==vehicle &&
        now-taps.last_poll<=TAP_LIMIT_MS ? taps.pending : 0;
    taps.vehicle=vehicle;
    taps.last_poll=now;
    taps.pending=0;
    taps.armed=true;
    return edges;
}

__declspec(dllexport) unsigned FleetPollRanges(HWND w,void *vehicle,bool ready) {
#else
__declspec(dllexport) unsigned FleetPollRanges(void) {
#endif
    if (!game) game = (uintptr_t)GetModuleHandleW(NULL);
    if (!ranges_ready) update_controls();
    if (gear_setup()) {
#ifdef WINDOW_TAPS
        stop_taps();
#endif
        /* Polling returns zero during setup. On resumption resolve_chords
         * retains only inputs still down, independently for each device.
         * This also covers a new mapping loaded while its key is held. */
        suppressed_keys = suppressed_pad = (1u << RANGE_COUNT) - 1;
        return 0;
    }
    unsigned keys = 0, pad = 0;
    unsigned edges = 0;
#ifdef WINDOW_TAPS
    edges = poll_taps(w,vehicle,ready);
#endif
    uint16_t buttons = 0;
    for (unsigned m = 0; m < RANGE_COUNT; ++m)
        if (ranges.modes[m].buttons) { buttons = pad_buttons(); break; }
    for (unsigned m = 0; m < RANGE_COUNT; ++m) {
        const Binding *binding = &ranges.modes[m];
        bool keyboard = binding->count != 0;
        for (unsigned i = 0; i < binding->count && keyboard; ++i) {
            int vk = binding->keys[i];
#ifdef WINDOW_TAPS
            if (taps.window) keyboard = (GetKeyState(vk) & 0x8000) != 0;
            else
#endif
            keyboard = (GetAsyncKeyState(vk) & 0x8000) != 0;
        }
        if (keyboard) keys |= 1u << m;
        if (binding->buttons && (buttons & binding->buttons) == binding->buttons)
            pad |= 1u << m;
    }
    return (edges<<16) | resolve_chords(keys,false,&suppressed_keys) | resolve_chords(pad,true,&suppressed_pad);
}

static void reset_access(void) {
    access_disabled = false;
    trusted_count = 0;
    memset(trusted, 0, sizeof trusted);
}

static size_t read_permits(SteamId lobby, SteamId peers[MAX_PEERS]) {
    if (!session.world || session.steam.lobby != lobby)
        return 0;
    memcpy(peers, trusted, trusted_count * sizeof *peers);
    return trusted_count;
}

__declspec(dllexport) unsigned FleetConsent(SteamId peer, unsigned action) {
    if (!game || !session.world || session.world != game_world() || (action != 1 && action != 2) ||
#ifdef COOP_PANEL
        access_disabled || !(enabled & (action==1 ? ROPE_YES : LOG_YES)) || peer==session.steam.self ||
        (peer>>32)!=UINT32_C(0x01100001) || !(uint32_t)peer ||
#else
        !parking_participant(peer) ||
#endif
        GLOBAL(uint8_t, 0xb7afbe))
        return 0;
    void *network = GLOBAL(void *, 0xbae098);
    if (!network || FIELD(SteamId, network, 0xf0) != session.steam.lobby ||
        GLOBAL(void *, 0xbb8228) != session.driver)
        return 0;
    SteamId members[MAX_MEMBERS];
    size_t count = lobby_members(&session.steam, members);
    return includes(members, count, peer);
}
