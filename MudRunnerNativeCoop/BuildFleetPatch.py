"""Add the opt-in Steam shared fleet runtime to the combined MudRunner EXE."""

import argparse
import hashlib
import struct
from pathlib import Path

import pefile

import NativeGearRanges as ranges
import SteamParkedWinch as winch
import SteamTruckEffects as effects
from BuildSteamCoop import ASSET_REFS, CODE_SLOT, unwind_info
from FullModels import COOP_LIGHT_STATE_OFFSET, align, assemble, call_patch, patch_at, put32


MODULE_SUFFIX = "MudRunnerSharedFleet\\SteamFleet.dll\0".encode("utf-16le")
STATE_NAMES = ("fleet_tick_ptr", "fleet_save_ptr", "fleet_lent_ptr", "fleet_proxy_ptr", "fleet_collect_ptr",
               "fleet_map_ptr", "fleet_init_done")
DATA = {
    "fleet_suffix": MODULE_SUFFIX,
    "tick_name": b"FleetTick\0",
    "save_name": b"FleetBuildSave\0",
    "lent_name": b"FleetIsLent\0",
    "proxy_name": b"FleetIsBorrowed\0",
    "collect_name": b"FleetCollectMode\0",
    "map_name": b"FleetSelectRemote\0",
}
IN_PROCESS_EXPORTS = {
    "fleet_tick_ptr": "FleetTick", "fleet_save_ptr": "FleetBuildSave",
    "fleet_lent_ptr": "FleetIsLent", "fleet_proxy_ptr": "FleetIsBorrowed",
    "fleet_collect_ptr": "FleetCollectMode", "fleet_map_ptr": "FleetSelectRemote",
    "fleet_consent_ptr": "FleetConsent", "fleet_ranges_ptr": "FleetPollRanges",
    "fleet_marker_ptr": "FleetSkipMarker",
    "fleet_owned_ptr": "FleetOwns", "fleet_recovery_ptr": "FleetRecovery",
    "fleet_recall_ptr": "FleetRecall", "fleet_winch_ptr": "FleetWinch", "fleet_hitch_ptr": "FleetHitch",
}
IN_PROCESS_STATE = (*IN_PROCESS_EXPORTS, "fleet_init_done")


def process_slots(scratch_rva):
    offset = COOP_LIGHT_STATE_OFFSET + winch.LINK_STATE_BYTES + ranges.STATE_SIZE
    return {key: scratch_rva + offset + i * 8 for i, key in enumerate(IN_PROCESS_STATE)}


def process_functions(suffix):
    # Resolve the full interface in local storage before exposing any callback.
    # The stock Windows loader resolves dependencies relative to the runtime
    # and System32. No remote process, background worker, or global search path.
    data = {"fleet_suffix": suffix}
    loader = LOAD.split("lea rdx, [rip + @tick_name]")[0]
    copy = []
    for i, (key, export) in enumerate(IN_PROCESS_EXPORTS.items()):
        symbol = key.removesuffix("_ptr") + "_name"
        data[symbol] = export.encode("ascii") + b"\0"
        slot = 0x30 + 8 * i
        loader += f"""
        mov rcx, qword ptr [rsp + 0x20]
        lea rdx, [rip + @{symbol}]
        call qword ptr [rip + @get_proc_address]
        test rax, rax
        jz load_done
        mov qword ptr [rsp + {slot:#x}], rax
        """
        copy.append(f"mov rax, qword ptr [rsp + {slot:#x}]\nmov qword ptr [rip + @{key}], rax")
    loader += "\n".join(copy) + "\nload_done:\nadd rsp, 0x458\nret\n"
    # Gear bindings also work outside multiplayer. The runtime itself gates
    # multiplayer work on the game's live Steam lobby and world.
    tick = TICK.replace("call {lobby:#x}\ntest rax, rax\njz resume_world_tick\n", "")
    overrides = {"load": loader, "tick": tick, "seat": SEAT.replace("@fleet_lent_ptr", "@fleet_map_ptr")}
    # Physical parked trucks have local game IDs. Let the original two
    # selection loops resolve them, without the legacy remote-ID fallback.
    functions = tuple((name, overrides.get(name, body), size) for name, body, size in FUNCTIONS
                      if not name.startswith("map_"))
    return functions + OWNERSHIP_FUNCTIONS + RECOVERY_FUNCTIONS + (("winch_result", WINCH_RESULT, 0x38),
        ("hitch_result", HITCH_RESULT, 0x38)), data


# At the stock exit RSI is still the initiating truck. Preserve the result
# and reproduce LEA R11,[RSP+130h] including the return address and our frame.
# Only the manual attach action. Leave spawning, recovery and restoration
# alone. The stock routine still receives its original points and options.
HITCH_SITE = (0x6d06c6, "hitch_result", "e865431d00")
HITCH_RESULT = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
mov qword ptr [rsp + 0x28], rdx
call 0x8a4a30
mov r10, qword ptr [rip + @fleet_hitch_ptr]
test r10, r10
jz hitch_done
mov qword ptr [rsp + 0x30], rax
mov rcx, qword ptr [rsp + 0x20]
mov rdx, qword ptr [rsp + 0x28]
call r10
mov rax, qword ptr [rsp + 0x30]
hitch_done:
add rsp, 0x38
ret
"""

WINCH_SITE = (0x8a5ee0, "winch_result", "4c8d9c2430010000")
WINCH_RESULT = """
sub rsp, 0x38
test al, al
jz restore_winch_frame
mov r10, qword ptr [rip + @fleet_winch_ptr]
test r10, r10
jz restore_winch_frame
mov qword ptr [rsp + 0x20], rax
mov rcx, rsi
call r10
mov rax, qword ptr [rsp + 0x20]
restore_winch_frame:
lea r11, [rsp + 0x170]
add rsp, 0x38
ret
"""


# The regular recovery command constructs the replacement before deleting
# the current cab. The old Truck* in R15 and new Truck* in RAX are both live
# here. Let the stock factory assign the ID and do not rewrite it.
RECOVERY_CAB = """
sub rsp, 0x38
call 0x89fd10
test rax, rax
jz recover_done
mov r10, qword ptr [rip + @fleet_recovery_ptr]
test r10, r10
jz recover_done
mov qword ptr [rsp + 0x20], rax
mov rcx, r15
mov rdx, rax
call r10
mov rax, qword ptr [rsp + 0x20]
recover_done:
add rsp, 0x38
ret
"""

# Rescue may discard a detached trailer. An owner's borrowed trailer must
# remain a separate physical object, so it can be returned at its real pose.
RECOVERY_TRAILER = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rdx
mov r10, qword ptr [rip + @fleet_recovery_ptr]
test r10, r10
jz drop_trailer
mov rcx, rbx
xor edx, edx
call r10
test al, al
jnz keep_trailer
drop_trailer:
mov rax, qword ptr [rbx]
mov rdx, qword ptr [rsp + 0x20]
mov rcx, rbx
call qword ptr [rax + 0x10]
keep_trailer:
add rsp, 0x38
ret
"""
# At this point the stock map recall callback has found the exact target in
# RSI by its ID. RBP is replaced by the current cab, or NULL for the stock
# 'no current cab' branch which closes the menu without moving anything.
RECALL_SELECTED = """
sub rsp, 0x28
mov rax, qword ptr [rip + @fleet_recall_ptr]
test rax, rax
jz local_recall
mov rcx, rsi
call rax
test al, al
jnz wait_recall
local_recall:
mov rax, qword ptr [r14]
mov rbp, qword ptr [rax + 0x10]
jmp recall_done
wait_recall:
xor ebp, ebp
recall_done:
add rsp, 0x28
ret
"""
RECOVERY_FUNCTIONS = (("recover_cab", RECOVERY_CAB, 0x38),
                      ("recover_trailer", RECOVERY_TRAILER, 0x38),
                      ("recall_selected", RECALL_SELECTED, 0x28))
RECOVERY_SITES = ((0x6f6898, "recover_cab", "e873941a00"),
                  (0x6f6858, "recover_trailer", "488bcbff5010"),
                  (0x6f591b, "recall_selected", "498b06488b6810"))


# The map and nearby selector inline Driver::contains. Preserve the volatile
# registers, including the map's live XMM2/3 coordinates. Leave AL as the
# result and execute the original success and failure branches.
OWNERSHIP_INLINE = (
    (0x6CC188, "discovery_owned", "r14", "rbx",
     "498b86c0000000488b4808488bd080791900751c0f1f4000483959207306488b4910eb06488bd1488b098079190074e8483bd07412483b5a20720c4889542448488d4c2448eb0848894580488d4d804839010f95c0"),
    (0x6E21B8, "unlock_owned", "r13", "rdi",
     "498b85c0000000488b48084c8bc080791900751c0f1f4000483979207306488b4910eb064c8bc1488b098079190074e84c3bc07416493b782072104c898530010000488d8d30010000eb0e48898538010000488d8d380100004839010f95c0"),
    (0x6E360F, "event_owned", "r8", "rdi",
     "498b80c0000000488b4808488bd0807919007518483979207306488b4910eb06488bd1488b098079190074e8483bd0740a483b7a204889556f73044889456f488d4d6f4839010f95c0"),
    (0x6CDF78, "nearby_owned", "r14", "rbx",
     "498b8ec0000000488b51084c8bc1807a1900751c0f1f400048395a207306488b5210eb064c8bc2488b12807a190074e84c3bc17410493b5820720a4c8945a8488d45a8eb0848894d28488d45284839080f95c0"),
    (0x6CF6C8, "cab_owned", "r15", "r13",
     "498b8fc0000000488b51084c8bc1807a1900751c0f1f40004c396a207306488b5210eb064c8bc2488b12807a190074e84c3bc174104d3b6820720a4c894520488d4520eb0848894db0488d45b04839080f95c0"),
    (0x6FB883, "map_owned", "r9", "rbx",
     "498b89c0000000488b51084c8bc140387a19751848395a207306488b5210eb064c8bc2488b12807a190074e84c3bc17416493b582072104c898530010000488d8530010000eb0a48894c2468488d4424684839080f95c0"),
)
OWNERSHIP_CALLS = (
    (0x6E936C, "owned", "e8ffa192ff"), (0x6E9391, "owned", "e8daa192ff"),
    (0x6DA719, "owned", "e8528e93ff"), (0x70C261, "owned", "e80a7390ff"),
    (0x70D056, "owned", "e8156590ff"),
)
OWNED = """
mov rax, qword ptr [rip + @fleet_owned_ptr]
test rax, rax
jz original_owns
jmp rax
original_owns:
jmp 0x13570
"""

def ownership_wrapper(driver, truck, usage):
    instructions = ["sub rsp, 0xb8"]
    registers = ("rcx", "rdx", "r8", "r9", "r10", "r11")
    for i, reg in enumerate(registers):
        instructions.append(f"mov qword ptr [rsp + {0x20+i*8:#x}], {reg}")
    for i in range(6):
        instructions.append(f"movaps xmmword ptr [rsp + {0x50+i*16:#x}], xmm{i}")
    instructions.extend([f"mov rcx, {driver}", f"mov rdx, {truck}", f"mov r8d, {usage}", "call {lookup_owned:#x}"])
    for i in range(6):
        instructions.append(f"movaps xmm{i}, xmmword ptr [rsp + {0x50+i*16:#x}]")
    for i, reg in enumerate(registers):
        instructions.append(f"mov {reg}, qword ptr [rsp + {0x20+i*8:#x}]")
    return "\n".join(instructions + ["add rsp, 0xb8", "ret"])

OWNERSHIP_FUNCTIONS = (("lookup_owned", OWNED, 0), ("owned", ownership_wrapper("rcx","rdx",0),0xb8)) + tuple(
    (name, ownership_wrapper(driver, truck, 2 if name=="map_owned" else 1), 0xb8)
    for _, name, driver, truck, _ in OWNERSHIP_INLINE)

# Look for the companion of this executable in its own directory.
# Resolve all runtime entry points before any of the game hooks can use them.
LOAD = """
sub rsp, 0x458
mov byte ptr [rip + @fleet_init_done], 1
xor ecx, ecx
lea rdx, [rsp + 0x30]
mov r8d, 512
call qword ptr [rip + @module_path]
test eax, eax
jz load_done
cmp eax, 512
jae load_done
mov ecx, eax
find_folder:
dec ecx
js load_done
cmp word ptr [rsp + rcx*2 + 0x30], 0x5c
jne find_folder
inc ecx
cmp ecx, 512 - {suffix_words}
ja load_done
lea rdx, [rsp + rcx*2 + 0x30]
lea r10, [rip + @fleet_suffix]
xor ecx, ecx
copy_suffix:
mov ax, word ptr [r10 + rcx*2]
mov word ptr [rdx + rcx*2], ax
inc ecx
cmp ecx, {suffix_words}
jb copy_suffix
lea rcx, [rsp + 0x30]
xor edx, edx
mov r8d, 0x900
call qword ptr [rip + @load_library]
test rax, rax
jz load_done
mov qword ptr [rsp + 0x20], rax
mov rcx, rax
lea rdx, [rip + @tick_name]
call qword ptr [rip + @get_proc_address]
mov qword ptr [rsp + 0x28], rax
mov rcx, qword ptr [rsp + 0x20]
lea rdx, [rip + @save_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz load_done
mov qword ptr [rsp + 0x430], rax
mov rcx, qword ptr [rsp + 0x20]
lea rdx, [rip + @lent_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz load_done
mov qword ptr [rsp + 0x438], rax
mov rcx, qword ptr [rsp + 0x20]
lea rdx, [rip + @proxy_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz load_done
mov qword ptr [rsp + 0x440], rax
mov rcx, qword ptr [rsp + 0x20]
lea rdx, [rip + @collect_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz load_done
mov qword ptr [rsp + 0x448], rax
mov rcx, qword ptr [rsp + 0x20]
lea rdx, [rip + @map_name]
call qword ptr [rip + @get_proc_address]
test rax, rax
jz load_done
mov rdx, qword ptr [rsp + 0x28]
test rdx, rdx
jz load_done
mov qword ptr [rip + @fleet_map_ptr], rax
mov rax, qword ptr [rsp + 0x448]
mov qword ptr [rip + @fleet_collect_ptr], rax
mov rax, qword ptr [rsp + 0x440]
mov qword ptr [rip + @fleet_proxy_ptr], rax
mov rax, qword ptr [rsp + 0x430]
mov qword ptr [rip + @fleet_save_ptr], rax
mov rax, qword ptr [rsp + 0x438]
mov qword ptr [rip + @fleet_lent_ptr], rax
mov qword ptr [rip + @fleet_tick_ptr], rdx
load_done:
add rsp, 0x458
ret
"""

TICK = """
sub rsp, 0x28
cmp byte ptr [rip + @fleet_init_done], 0
jne update_fleet
call {lobby:#x}
test rax, rax
jz resume_world_tick
call {load:#x}
update_fleet:
mov rax, qword ptr [rip + @fleet_tick_ptr]
test rax, rax
jz resume_world_tick
call rax
resume_world_tick:
add rsp, 0x28
jmp 0x1e150
"""

SAVE = """
mov rax, qword ptr [rip + @fleet_save_ptr]
test rax, rax
jz stock_save
jmp rax
stock_save:
jmp 0x72f430
"""

# The target is already in RSI and the driver in RDI. Resume the stock
# routine with its original arguments, or follow its standard no-op path.
SEAT = """
sub rsp, 0x28
mov rax, qword ptr [rip + @fleet_lent_ptr]
test rax, rax
jz check_selected
mov rcx, rsi
call rax
test al, al
jnz keep_selected
check_selected:
cmp qword ptr [rdi + 0x10], rsi
je keep_selected
lea rax, [rip + @seat_next]
jmp resume_seat
keep_selected:
lea rax, [rip + @seat_done]
resume_seat:
mov rcx, rdi
mov rdx, r12
mov r8, rsi
mov r9d, r15d
add rsp, 0x28
ret
"""

# The stock seat function inserts the target in its permanent ownership tree.
# An active loan is tracked by this runtime so the entry never outlives the car.
SEAT_REGISTER = """
sub rsp, 0x58
mov rax, qword ptr [rip + @fleet_proxy_ptr]
test rax, rax
jz insert_stock
mov qword ptr [rsp + 0x20], rcx
mov qword ptr [rsp + 0x28], rdx
mov qword ptr [rsp + 0x30], r8
mov qword ptr [rsp + 0x38], r9
mov rcx, rsi
call rax
test al, al
jnz insert_done
mov rcx, qword ptr [rsp + 0x20]
mov rdx, qword ptr [rsp + 0x28]
mov r8, qword ptr [rsp + 0x30]
mov r9, qword ptr [rsp + 0x38]
insert_stock:
add rsp, 0x58
jmp 0x31600
insert_done:
add rsp, 0x58
ret
"""

# This routine is also called by stock unlock and world-event code.
REGISTER_TRUCK = """
sub rsp, 0x48
mov rax, qword ptr [rip + @fleet_proxy_ptr]
test rax, rax
jz register_stock
mov qword ptr [rsp + 0x20], rcx
mov qword ptr [rsp + 0x28], rdx
mov qword ptr [rsp + 0x30], r8
mov rcx, rdx
call rax
test al, al
jnz register_done
mov rcx, qword ptr [rsp + 0x20]
mov rdx, qword ptr [rsp + 0x28]
mov r8, qword ptr [rsp + 0x30]
register_stock:
add rsp, 0x48
mov qword ptr [rsp + 0x10], rdx
jmp 0x6cbcf5
register_done:
add rsp, 0x48
ret
"""

# A stowed original keeps its pointer and save identity. Skip the world update
# loop that normally reattaches scene nodes and bodies for nearby vehicles.
# The stock loop clears r14 on entry and restores the bounds pointer at
# 0x7053c3. The last iteration must leave it live for 0x7057c7 even on skip.
WORLD_TRUCK = """
sub rsp, 0x28
mov rax, qword ptr [rip + @fleet_lent_ptr]
test rax, rax
jz world_resume
mov rcx, rsi
call rax
test al, al
jnz world_next
world_resume:
mov rdi, qword ptr [rsi + 0x4e0]
lea rax, [rip + @world_active]
jmp world_done
world_next:
lea r14, [r15 + 0x2d0]
lea rax, [rip + @world_skip]
world_done:
add rsp, 0x28
ret
"""

# The current simulator uses the standard full-update list. Once a loan ends,
# the owner sends the returned pose under the original ID before parking again.
COLLECT = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rdx
mov rax, qword ptr [rip + @fleet_collect_ptr]
test rax, rax
jz collect_stock
mov rcx, r14
call rax
cmp eax, 1
je skip_lent
cmp eax, 2
je collect_full
collect_stock:
mov qword ptr [rbp + 0x50], r14
lea rcx, [rbp + 0x50]
test dword ptr [r14 + 0x5b0], 0x200
jz collect_marker
collect_full:
mov qword ptr [rbp + 0x50], r14
lea rcx, [rbp + 0x50]
lea rax, [rip + @collect_active]
jmp collect_done
collect_marker:
lea rax, [rip + @collect_parked]
jmp collect_done
skip_lent:
lea rax, [rip + @collect_next]
collect_done:
mov rdx, qword ptr [rsp + 0x20]
add rsp, 0x38
ret
"""

# Preserve the local search. If it finds no physical object for the selected
# ID, try the parked rosters of permitted Steam peers.
MAP_SITES = (
    (0x6D25AB, "map_list_empty", "488bf84885c00f84a6000000",
     "mov rdi, rax\ntest rax, rax\njne map_found", "", "si", 0x6D25B7, 0x6D265D),
    (0x6D25E1, "map_list_end", "ffc38bcb483bcf72d6eb71",
     "inc ebx\nmov ecx, ebx\ncmp rcx, rdi\njb map_found", "", "si", 0x6D25C0, 0x6D265D),
    (0x70034E, "map_selection_empty", "4885c07476488bfe",
     "test rax, rax\njne map_found", "mov rdi, rsi", "r14w", 0x700356, 0x7003C9),
    (0x700390, "map_selection_end", "483bf872c1eb32",
     "cmp rdi, rax\njb map_found", "", "r14w", 0x700356, 0x7003C9),
)


def map_fallback(name, check, resume, truck):
    return f"""
sub rsp, 0x28
{check}
mov rax, qword ptr [rip + @fleet_map_ptr]
test rax, rax
jz map_missing
movzx ecx, {truck}
call rax
map_missing:
lea rax, [rip + @{name}_missing]
jmp map_done
map_found:
{resume}
lea rax, [rip + @{name}_next]
map_done:
add rsp, 0x28
ret
"""


FUNCTIONS = (
    ("lobby", effects.LOBBY, 0), ("load", LOAD, 0x458),
    ("tick", TICK, 0x28), ("save", SAVE, 0),
    ("seat", SEAT, 0x28), ("seat_register", SEAT_REGISTER, 0x58),
    ("register_truck", REGISTER_TRUCK, 0x48), ("collect", COLLECT, 0x38),
    ("world_truck", WORLD_TRUCK, 0x28),
) + tuple((name, map_fallback(name, check, resume, truck), 0x28)
          for _, name, _, check, resume, truck, _, _ in MAP_SITES)


def append_to_consent(image, pe, base, code):
    # This build has filled the section header table. Expand the final
    # executable section, preserving all existing virtual and file offsets.
    section = pe.sections[-1]
    headers = pe.OPTIONAL_HEADER
    if section.Name.rstrip(b"\0") != b".mrcnsnt" or section.Characteristics & 0x20000020 != 0x20000020:
        raise ValueError("The consent section must be the final executable section.")
    if section.PointerToRawData + section.SizeOfRawData != len(image):
        raise ValueError("Unexpected data follows the consent section.")
    content_offset = base - section.VirtualAddress
    if content_offset < max(section.Misc_VirtualSize, section.SizeOfRawData):
        raise ValueError("The appended code overlaps the consent patch.")
    virtual_size = content_offset + len(code)
    raw_size = align(virtual_size, headers.FileAlignment)
    output = bytearray(image)
    output.extend(bytes(content_offset - section.SizeOfRawData))
    output.extend(code)
    output.extend(bytes(raw_size - virtual_size))
    offset = section.get_field_absolute_offset("Name")
    output[offset:offset + 8] = b".cfleet\0"
    put32(output, section.get_field_absolute_offset("Misc_VirtualSize"), virtual_size)
    put32(output, section.get_field_absolute_offset("SizeOfRawData"), raw_size)
    put32(output, headers.get_field_absolute_offset("SizeOfImage"),
          align(section.VirtualAddress + virtual_size, headers.SectionAlignment))
    put32(output, headers.get_field_absolute_offset("SizeOfCode"),
          headers.SizeOfCode + raw_size - section.SizeOfRawData)
    return output


FUEL_FUNCTIONS = (
    ("fuel_source", """
        test dword ptr [rip + @fuel_options], 0x1000
        jz stock_source
        xor eax,eax
        ret
    stock_source:
        mov rax,qword ptr [rcx+0x10]
        ret
    """,0),
    ("fuel_menu", """
        test dword ptr [rip + @fuel_options], 0x1000
        jz stock_menu
        jmp qword ptr [rip + @fuel_menu_ptr]
    stock_menu:
        jmp 0x6e4e10
    """,0),
    ("fuel_press", """
        sub rsp,0x28
        xor eax,eax
        cmp byte ptr [rbx+0x65],0
        je done
        test r14b,r14b
        jz done
        mov eax,1
        test dword ptr [rip + @fuel_options],0x1000
        jz done
        cmp dword ptr [rbx+0x68],-1
        jne done
        mov rcx,rbx
        mov edx,r15d
        call qword ptr [rip + @fuel_press_ptr]
    done:
        xor r11d,r11d
        add rsp,0x28
        ret
    """,0x28),
    # The stock builder appends Steam records after the local target list.
    # Preserve the stock JNE and destructor path for absent/hidden models.
    # Only the extended layout installs this site and expands Steam records.
    ("fuel_remote", f"""
        cmp byte ptr [rbx+{effects.HIDDEN:#x}],1
        je done
        cmp qword ptr [rbx+0x170],0
    done:
        ret
    """,0),
)

def build(image, process_module=None, fuel=False):
    pe = pefile.PE(data=image, fast_load=True)
    if not {b".cpsteam", b".mrcnsnt"} <= {section.Name.rstrip(b"\0") for section in pe.sections}:
        raise ValueError("Build the combined Steam copy first.")
    scratch = next(section for section in pe.sections if section.Name.rstrip(b"\0") == b".fmdata")
    offset = COOP_LIGHT_STATE_OFFSET + winch.LINK_STATE_BYTES + ranges.STATE_SIZE
    if process_module:
        if not process_module.isascii() or not process_module.isalnum():
            raise ValueError("Invalid compiled runtime ID.")
        suffix = ("MudRunnerSharedFleet\\Coop" + process_module + ".dll\0").encode("utf-16le")
        functions, data_items = process_functions(suffix)
        if fuel: functions += FUEL_FUNCTIONS
        slots = process_slots(scratch.VirtualAddress)
    else:
        suffix, functions, data_items = MODULE_SUFFIX, FUNCTIONS, DATA
        slots = {name: scratch.VirtualAddress + offset + i * 8 for i, name in enumerate(STATE_NAMES)}
    if scratch.Misc_VirtualSize < offset + 8 * len(slots):
        raise ValueError("The fleet runtime state does not fit the model section.")
    base = pe.OPTIONAL_HEADER.SizeOfImage
    directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    pdata = bytearray(pe.get_data(directory.VirtualAddress, directory.Size))
    entries = {name: base + i * CODE_SLOT for i, (name, _, _) in enumerate(functions)}
    refs = dict(ASSET_REFS)
    refs.update(module_path=0x994410, load_library=0x994548, seat_next=0x6B9EBC, seat_done=0x6BA6B1,
                collect_active=0x7871E8, collect_parked=0x787254, collect_next=0x7872B6,
                world_active=0x7050FE, world_skip=0x70557F)
    refs.update(slots)
    if fuel:
        init=slots["fleet_init_done"]
        assert process_module and init+32 <= scratch.VirtualAddress+scratch.Misc_VirtualSize
        refs.update(fuel_options=init+4,fuel_menu_ptr=init+16,fuel_press_ptr=init+24)
    for _, name, _, _, _, _, next_site, missing in MAP_SITES:
        refs[f"{name}_next"] = next_site
        refs[f"{name}_missing"] = missing
    code = bytearray(len(entries) * CODE_SLOT)
    for symbol, data in data_items.items():
        refs[symbol] = base + len(code)
        code.extend(data)
    code.extend(bytes(align(len(code), 8) - len(code)))
    dimensions = entries | {"suffix_words": len(suffix) // 2}
    for name, body, stack in functions:
        start = entries[name]
        native = assemble(body.format(**dimensions), start, refs)
        if len(native) > CODE_SLOT:
            raise ValueError(f"The fleet hook {name} exceeds its code region.")
        code[start - base:start - base + len(native)] = native
        if stack:
            pdata.extend(struct.pack("<III", start, start + len(native), base + len(code)))
            code.extend(unwind_info(native, stack))
    table_rva = base + len(code)
    code.extend(pdata)
    output = append_to_consent(image, pe, base, code)
    put32(output, directory.get_field_absolute_offset("VirtualAddress"), table_rva)
    put32(output, directory.get_field_absolute_offset("Size"), len(pdata))
    for site, symbol, original in (
        (0x7029CF, "tick", "e87cb791ff"),
        (0x73255D, "save", "e8ceceffff"),
        (0x6BA412, "seat_register", "e8e97197ff"),
    ):
        call_patch(output, pe, site, entries[symbol], original)
    if fuel:
        call_patch(output,pe,0x7b6a84,entries["fuel_source"],"e8273f89ff")
        call_patch(output,pe,0x6cec2c,entries["fuel_menu"],"e8df610100")
        site=0x6e58c9
        patch_at(output,pe,site,bytes.fromhex("4883bb7001000000"),
                 assemble(f"call {entries['fuel_remote']:#x}",site,{}).ljust(8,b"\x90"))
        site=0x6cece7
        original=bytes.fromhex("44385b650f84230800004584f60f841a080000")
        invoke=assemble(f"call {entries['fuel_press']:#x}\ntest eax,eax\njz 0x6cf514",site,{})
        patch_at(output,pe,site,original,invoke.ljust(len(original),b"\x90"))
    branch_hooks = (
        (0x6B9EB2, "seat", "4c3941100f84f5070000"),
        (0x7871D2, "collect", "4c897550418b86b0050000c1e809488d4d50a801746c"),
        (0x7050F7, "world_truck", "488bbee0040000"),
    ) + (() if process_module else tuple(site[:3] for site in MAP_SITES))
    if process_module:
        for site, symbol, raw in (*RECOVERY_SITES, WINCH_SITE, HITCH_SITE):
            original = bytes.fromhex(raw)
            invoke = b"\xe8" + struct.pack("<i", entries[symbol] - site - 5)
            patch_at(output, pe, site, original, invoke.ljust(len(original), b"\x90"))
        for site, symbol, original in OWNERSHIP_CALLS:
            call_patch(output, pe, site, entries[symbol], original)
        for site, symbol, _, _, raw in OWNERSHIP_INLINE:
            blob = bytes.fromhex(raw)
            invoke = b"\xe8" + struct.pack("<i", entries[symbol] - site - 5)
            if symbol == "map_owned":
                # The owner's stowed original is not a second selectable icon.
                # Branch through the stock string destructor before advancing.
                invoke += bytes.fromhex("3c020f84") + struct.pack("<i", 0x6fbb3a - site - 13)
            patch_at(output, pe, site, blob, invoke.ljust(len(blob), b"\x90"))
    for site, symbol, original in branch_hooks:
        original = bytes.fromhex(original)
        replacement = b"\xe8" + struct.pack("<i", entries[symbol] - site - 5) + b"\xff\xe0"
        patch_at(output, pe, site, original, replacement.ljust(len(original), b"\x90"))
    start = 0x6CBCF0
    register = b"\xe9" + struct.pack("<i", entries["register_truck"] - start - 5)
    patch_at(output, pe, start, bytes.fromhex("4889542410"), register)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--expected-input-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        image = args.input.read_bytes()
        if hashlib.sha256(image).hexdigest() != args.expected_input_sha256.lower():
            raise ValueError("The combined input does not match its receipt.")
        result = build(image)
        with args.output.open("xb") as file:
            file.write(result)
        digest = hashlib.sha256(result).hexdigest().upper()
        args.output.with_name(args.output.name + ".coop-consent.sha256").write_text(digest, encoding="ascii")
    except (OSError, ValueError, pefile.PEFormatError) as error:
        parser.error(str(error))
    print(f"Built Steam shared fleet copy {args.output}")
    print("SHA256:", digest)


if __name__ == "__main__":
    main()
