"""Bindings and input hook for the stock MudRunner range selector."""

import json
import re
import struct
from pathlib import Path


RANGE_NAMES = ("Reverse", "Low", "High", "Auto", "Neutral")
KEYS_PER_RANGE = 4
RECORD_SIZE = 8
STATE_SIZE = 16
KEY_CODES = {
    "back": 0x08, "tab": 0x09, "enter": 0x0D, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E, "multiply": 0x6A, "add": 0x6B,
    "subtract": 0x6D, "decimal": 0x6E, "divide": 0x6F,
    "lshiftkey": 0xA0, "rshiftkey": 0xA1, "lcontrolkey": 0xA2, "rcontrolkey": 0xA3,
    "lmenu": 0xA4, "rmenu": 0xA5,
    **{chr(65 + n).lower(): 65 + n for n in range(26)},
    **{f"d{n}": 0x30 + n for n in range(10)},
    **{f"numpad{n}": 0x60 + n for n in range(10)},
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}
PAD_CODES = {
    "dpadup": 0x0001, "dpaddown": 0x0002, "dpadleft": 0x0004, "dpadright": 0x0008,
    "start": 0x0010, "back": 0x0020, "leftthumb": 0x0040, "rightthumb": 0x0080,
    "lb": 0x0100, "rb": 0x0200, "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000,
}


def key_code(token):
    if re.fullmatch(r"0x[0-9a-f]{2}", token) and 1 <= int(token, 16) <= 254:
        return int(token, 16)
    return KEY_CODES[token]


def read_chords(section, bindings, code):
    if not isinstance(bindings, dict) or set(bindings) - set(RANGE_NAMES):
        raise ValueError(f"{section} must contain only Reverse, Low, High, Auto and Neutral bindings.")
    chords = {}
    seen = set()
    for mode in RANGE_NAMES:
        value = bindings.get(mode, "")
        if not isinstance(value, str):
            raise ValueError(f"{section}.{mode} must be a string.")
        if not value.strip():
            chords[mode] = ()
            continue
        try:
            parts = tuple(code(token.strip().casefold()) for token in value.split("+"))
        except KeyError:
            raise ValueError(f"Unknown input in {section}.{mode}: {value!r}.") from None
        chord = frozenset(parts)
        if len(chord) != len(parts) or chord in seen:
            raise ValueError(f"Repeated input or binding in {section}.{mode}: {value!r}.")
        seen.add(chord)
        chords[mode] = parts
    return chords


def read_config(path: Path):
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or set(config) - {"GamepadPlayer", "Keyboard", "Gamepad"}:
        raise ValueError("Invalid range bindings configuration.")
    player = config.get("GamepadPlayer", 1)
    if type(player) is not int or not 1 <= player <= 4:
        raise ValueError("GamepadPlayer must be 1 through 4.")
    keyboard = read_chords("Keyboard", config.get("Keyboard", {}), key_code)
    pads = read_chords("Gamepad", config.get("Gamepad", {}), PAD_CODES.__getitem__)
    data = bytearray()
    for mode, name in enumerate(RANGE_NAMES):
        keys = keyboard[name]
        if len(keys) > KEYS_PER_RANGE:
            raise ValueError(f"Keyboard.{name} supports up to {KEYS_PER_RANGE} keys in a chord.")
        data.extend(struct.pack("<HBB4s", sum(pads[name]), len(keys), mode, bytes(keys)))
    return bytes(data), player - 1, any(pads.values())


# Closed lever only. All mouse/R3 paths, including the native commit, rejoin
# at 0x7ba5c6 and bypass this hook. Keep the timer and XMM15 initialization
# in the original frame. The game's own code selects the actual gear.
LEVER_SITE = 0x7BA5AB
LEVER_BYTES = bytes.fromhex("38580f740c488d97e0020000e814820b00450f57ff891da6e23f00")
LEVER_COMMIT = 0x7B9C2B
LEVER_GATE = """
call {gear_update:#x}
xorps xmm15, xmm15
mov dword ptr [rip + @lever_timer], ebx
test eax, eax
jnz {commit:#x}
"""

# Node 5 is the central neutral detent. Auto uses the stock motion-aware
# branch. Reproduce the 0.9f factor loaded at 0x7b9bba before that branch.
GEAR_UPDATE = """
sub rsp, 0x38
cmp byte ptr [rax + 0xf], bl
je check_shortcut
lea rdx, [rdi + 0x2e0]
call 0x8727d0
check_shortcut:
mov rax, qword ptr [rip + @driver]
test rax, rax
jz lose_focus
cmp qword ptr [rax + 0x10], r15
jne resume_ui
cmp byte ptr [rdi + 0x4ac], 0
jne lose_focus
mov rax, qword ptr [rip + @game_input]
test rax, rax
jz lose_focus
cmp dword ptr [rax + 0x1f4], 0
jne lose_focus
cmp byte ptr [rax + 0x1e2], 0
je resolve_foreground
cmp byte ptr [rax + 0x1e4], 0
jne lose_focus

resolve_foreground:
mov rax, qword ptr [rip + @gear_foreground]
test rax, rax
jnz check_window
lea rcx, [rip + @gear_user_module]
call qword ptr [rip + @get_module_handle]
test rax, rax
jz lose_focus
mov rcx, rax
lea rdx, [rip + @gear_foreground_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz lose_focus
mov qword ptr [rip + @gear_foreground], rax
check_window:
call 0x811240
test rax, rax
jz lose_focus
mov rax, qword ptr [rax + 0x168]
test rax, rax
jz lose_focus
mov qword ptr [rsp + 0x20], rax
call qword ptr [rip + @gear_foreground]
cmp rax, qword ptr [rsp + 0x20]
jne lose_focus

call {poll_ranges:#x}
mov ecx, dword ptr [rip + @gear_pressed]
mov dword ptr [rip + @gear_pressed], eax
cmp byte ptr [rip + @gear_ready], 0
je arm_keys
not ecx
and eax, ecx
and eax, 31
jz resume_ui
bsf ecx, eax

mov r10, qword ptr [r15 + 0x18]
test r10, r10
jz resume_ui
mov rax, qword ptr [r10 + 0x70]
sub rax, qword ptr [r10 + 0x68]
jc resume_ui
cmp rax, 12
jb resume_ui
test eax, 3
jnz resume_ui
cmp ecx, 4
jne native_slot
mov ecx, 5
native_slot:
cmp ecx, 3
sete byte ptr [rdi + 0x498]
jne commit_slot
mov eax, 0x3f666666
movd xmm7, eax
commit_slot:
mov dword ptr [rdi + 0x490], ecx
mov dword ptr [rdi + 0x494], 7
mov dword ptr [rdi + 0x49c], 0
mov edx, 1
mov eax, 1
add rsp, 0x38
ret
lose_focus:
mov byte ptr [rip + @gear_ready], 0
jmp resume_ui
arm_keys:
mov byte ptr [rip + @gear_ready], 1
resume_ui:
xor eax, eax
add rsp, 0x38
ret
"""

# Read all five bindings before finding an edge, so holding one chord cannot
# replay it when another button is released. XInput comes from the game's reader.
POLL_RANGES = """
sub rsp, 0x88
xor eax, eax
mov word ptr [rsp + 0x28], ax
mov dword ptr [rsp + 0x30], eax
mov dword ptr [rsp + 0x34], eax
mov eax, {pad_configured}
test eax, eax
jz next_range
xorps xmm0, xmm0
movaps xmmword ptr [rsp + 0x40], xmm0
movaps xmmword ptr [rsp + 0x50], xmm0
movaps xmmword ptr [rsp + 0x60], xmm0
movaps xmmword ptr [rsp + 0x70], xmm0
mov ecx, {pad_player}
lea rdx, [rsp + 0x40]
call 0x814650
test eax, eax
jnz next_range
cmp byte ptr [rsp + 0x60], 0
je next_range
mov ax, word ptr [rsp + 0x40]
mov word ptr [rsp + 0x28], ax
next_range:
mov ecx, dword ptr [rsp + 0x30]
lea r10, [rip + @range_bindings]
lea r10, [r10 + rcx*{range_stride}]
mov qword ptr [rsp + 0x20], r10
movzx edx, word ptr [r10]
test edx, edx
jz keyboard_range
movzx eax, word ptr [rsp + 0x28]
and eax, edx
cmp eax, edx
je range_down
keyboard_range:
movzx eax, byte ptr [r10 + 2]
test eax, eax
jz advance_range
mov dword ptr [rsp + 0x38], 0
next_key:
mov ecx, dword ptr [rsp + 0x38]
movzx ecx, byte ptr [r10 + rcx + 4]
call qword ptr [rip + @get_async_key_state]
test ax, ax
jns advance_range
inc dword ptr [rsp + 0x38]
mov ecx, dword ptr [rsp + 0x38]
mov r10, qword ptr [rsp + 0x20]
cmp cl, byte ptr [r10 + 2]
jb next_key
range_down:
movzx ecx, byte ptr [r10 + 3]
bts dword ptr [rsp + 0x34], ecx
advance_range:
inc dword ptr [rsp + 0x30]
cmp dword ptr [rsp + 0x30], 5
jb next_range
mov eax, dword ptr [rsp + 0x34]
add rsp, 0x88
ret
"""
