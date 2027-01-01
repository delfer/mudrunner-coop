/* Included by CoopControls.h. The same code table, pad reader and JSON
 * decoder are used for setup and driving. Only the explicit setup mode
 * samples unassigned controls while the game window has focus. */
enum { EDIT_RELEASE = 1, EDIT_LISTEN, EDIT_CHORD };
typedef struct {
    unsigned stage, mode;
    ULONGLONG until;
    Binding proposed;
} RangeEdit;
static RangeEdit editing;
static const wchar_t *const range_labels[] = {L"Задняя", L"Пониженная", L"Повышенная", L"Авто", L"Нейтраль"};

static bool describe_binding(const Binding *b, bool pad, char text[192]) {
    unsigned count = pad ? 16 : b->count;
    size_t pos = 0;
    text[0] = 0;
    for (unsigned i = 0; i < count; ++i) {
        unsigned value = pad ? (1u << i) : b->keys[i];
        if (pad && !(b->buttons & value)) continue;
        const GameInputName *item = pad ? pad_names : keyboard_names;
        while (item->name && item->code != value) ++item;
        char raw[8];
        if (!item->name) {
            if (pad || value > 254) return false;
            snprintf(raw, sizeof raw, "0x%02X", value);
        }
        int n = snprintf(text + pos, 192 - pos, "%s%s", pos ? "+" : "", item->name ? item->name : raw);
        if (n < 0 || (size_t)n >= 192 - pos) return false;
        pos += (size_t)n;
    }
    return true;
}

enum { EDIT_DUPLICATE, EDIT_CHANGED, EDIT_SESSION, EDIT_SAVED };
static unsigned commit_binding(const Bindings *next) {
    char keys[RANGE_COUNT][192], pad[RANGE_COUNT][192], json[2048];
    for (unsigned i = 0; i < RANGE_COUNT; ++i)
        if (!describe_binding(&next->modes[i], false, keys[i]) ||
            !describe_binding(&next->modes[i], true, pad[i]))
            return EDIT_DUPLICATE;
    int n = snprintf(json, sizeof json,
        "{\r\n  \"GamepadPlayer\": %u,\r\n"
        "  \"Keyboard\": {\r\n    \"Low\": \"%s\",\r\n    \"High\": \"%s\",\r\n    \"Reverse\": \"%s\",\r\n    \"Auto\": \"%s\",\r\n    \"Neutral\": \"%s\"\r\n  },\r\n"
        "  \"Gamepad\": {\r\n    \"Low\": \"%s\",\r\n    \"High\": \"%s\",\r\n    \"Reverse\": \"%s\",\r\n    \"Auto\": \"%s\",\r\n    \"Neutral\": \"%s\"\r\n  }\r\n}\r\n",
        (unsigned)next->player + 1, keys[1], keys[2], keys[0], keys[3], keys[4], pad[1], pad[2], pad[0], pad[3], pad[4]);
    Bindings parsed, original;
    if (n <= 0 || n >= (int)sizeof json || !parse_ranges(json, &parsed) || memcmp(next, &parsed, sizeof parsed))
        return EDIT_DUPLICATE;
    /* A broken or concurrently edited configuration must never be replaced. */
    if (!read_ranges(&original)) return EDIT_SESSION;
    if (!file_ranges_valid || memcmp(&file_ranges, &original, sizeof original)) return EDIT_CHANGED;
    wchar_t path[1024], tmp[1100];
    if (!range_path(path) || swprintf(tmp, 1100, L"%ls.%lu.%llu.tmp", path, (unsigned long)GetCurrentProcessId(),
                                      (unsigned long long)GetTickCount64()) < 0)
        return EDIT_SESSION;
    HANDLE file = CreateFileW(tmp, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return EDIT_SESSION;
    DWORD written = 0;
    bool ok = WriteFile(file, json, (DWORD)n, &written, NULL) && written == (DWORD)n && FlushFileBuffers(file);
    CloseHandle(file);
    if (ok && MoveFileExW(tmp, path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        file_ranges = *next;
        return EDIT_SAVED;
    }
    DeleteFileW(tmp);
    return EDIT_SESSION;
}

static void begin_binding(unsigned mode) {
    editing = (RangeEdit){.stage = EDIT_RELEASE, .mode = mode, .until = GetTickCount64() + 20000};
    wchar_t message[160];
    swprintf(message, 160, L"%ls. Отпустите кнопки, затем нажмите нужное сочетание. Esc — отмена", range_labels[mode]);
    show_notice(message, 20000);
}

static void finish_binding(void) {
    Bindings next = ranges;
    Binding *b = &next.modes[editing.mode];
    bool pad = editing.proposed.buttons != 0;
    if (pad) {
        b->buttons = editing.proposed.buttons;
    } else {
        b->count = editing.proposed.count;
        memcpy(b->keys, editing.proposed.keys, sizeof b->keys);
    }
    unsigned result = commit_binding(&next);
    if (result == EDIT_DUPLICATE) {
        show_notice(L"Это сочетание уже назначено другой передаче", 3200);
    } else if (result == EDIT_CHANGED) {
        show_notice(L"Файл назначений изменился. Нажмите F6 и повторите выбор", 3600);
    } else {
        ranges = next;
        char chord[192];
        wchar_t label[192] = {0}, message[320];
        describe_binding(b, pad, chord);
        MultiByteToWideChar(CP_UTF8, 0, chord, -1, label, 192);
        swprintf(message, 320, L"%ls — %ls (%ls). %ls", range_labels[editing.mode], label,
                 pad ? L"геймпад" : L"клавиатура",
                 result == EDIT_SAVED ? L"Сохранено" : L"На эту сессию. Файл записать не удалось");
        show_notice(message, 4200);
    }
    editing = (RangeEdit){0};
}

/* Collect a complete chord, including modifiers, until all controls are
 * released. The selection shortcut itself can never become the new chord. */
static void edit_binding(bool reload) {
    if (reload || (GetAsyncKeyState(VK_ESCAPE) & 0x8000) || GetTickCount64() >= editing.until) {
        editing = (RangeEdit){0};
        show_notice(L"Назначение отменено", 2000);
        return;
    }
    uint16_t buttons = pad_buttons();
    bool any = buttons != 0;
    bool reserved = false, overflow = false;
    Binding *b = &editing.proposed;
    for (const GameInputName *item = keyboard_names; item->name; ++item) {
        uint8_t vk = (uint8_t)item->code;
        if (!(GetAsyncKeyState(vk) & 0x8000)) continue;
        any = true;
        if (editing.stage == EDIT_RELEASE) continue;
#ifdef COOP_PANEL
        if (vk >= VK_F5 && vk <= VK_F7) {
#else
        if (vk >= VK_F6 && vk <= VK_F7) {
#endif
            reserved = true;
            continue;
        }
        if (memchr(b->keys, vk, b->count)) continue;
        if (b->count == 4) {
            overflow = true;
            continue;
        }
        unsigned j = b->count++;
        while (j && b->keys[j - 1] > vk) {
            b->keys[j] = b->keys[j - 1];
            --j;
        }
        b->keys[j] = vk;
    }
    if (editing.stage == EDIT_RELEASE) {
        if (!any) editing.stage = EDIT_LISTEN;
        return;
    }
    b->buttons |= buttons;
    if (reserved || overflow || (b->buttons && b->count)) {
        editing = (RangeEdit){0};
        show_notice(reserved ? L"Клавиша занята управлением модом" :
            overflow ? L"Допустимо не более четырёх клавиш" : L"Выберите только клавиатуру или только геймпад", 3300);
    } else if (any) {
        editing.stage = EDIT_CHORD;
    } else if (editing.stage == EDIT_CHORD) {
        finish_binding();
    }
}
