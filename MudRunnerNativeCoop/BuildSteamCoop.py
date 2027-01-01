"""Append native Steam truck effects to the version-locked combined patch."""

import argparse
import hashlib
from pathlib import Path
import struct
import sys

import pefile

import NativeGearRanges as ranges
import SteamParkedWinch as winch
import SteamTruckEffects as effects
from BuildEngineAudio import installed_engine_profiles

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "MudRunnerGhostMarkers"))
from FullModels import COOP_LIGHT_STATE_OFFSET, align, assemble, call_patch, patch_at, put32, sections


FUNCTIONS = (
    ("lobby", effects.LOBBY, 0),
    ("local_vehicle", effects.LOCAL_VEHICLE, 0),
    ("reconcile_roster", effects.RECONCILE_ROSTER, 0x28),
    ("active_count", effects.ACTIVE_COUNT, 0),
    ("active_at", effects.ACTIVE_AT, 0),
    ("init_truck", effects.INIT_TRUCK, 0),
    ("pack_local", effects.PACK_LOCAL, 0x38),
    ("decode", effects.DECODE, 0x38),
    ("relay", effects.RELAY, 0x38),
    ("compare", effects.COMPARE, 0),
    ("create_model", effects.CREATE_MODEL, 0x38),
    ("create_headlight", effects.CREATE_HEADLIGHT, 0xA8),
    ("update_model", effects.UPDATE_MODEL, 0x48),
    ("destroy_model", effects.DESTROY_MODEL, 0x28),
    ("lookup_profile", effects.LOOKUP_PROFILE, 0),
    ("create_sound", effects.CREATE_SOUND, 0x48),
    ("stop_sound", effects.STOP_SOUND, 0x28),
    ("close_sounds", effects.CLOSE_SOUNDS, 0x38),
    ("update_sound", effects.UPDATE_SOUND, 0xA8),
    ("link_select", winch.LINK_SELECT, 0x38),
    ("collect_towed", winch.COLLECT_TOWED, 0x68),
    ("allow_endpoint", winch.ALLOW_ENDPOINT, 0x28),
    ("start_lookup", winch.START_LOOKUP, 0),
    ("found_remote", winch.FOUND_REMOTE, 0x28),
    ("attached", winch.ATTACHED, 0),
    ("collect_endpoint", winch.COLLECT_ENDPOINT, 0x28),
    ("release_for_peer", winch.RELEASE_FOR_PEER, 0x28),
    ("release_invalid", winch.RELEASE_INVALID, 0x28),
    ("length_endpoint", winch.LENGTH_ENDPOINT, 0x28),
    ("unlink_retired_model", winch.UNLINK_RETIRED_MODEL, 0x28),
    ("gear_update", ranges.GEAR_UPDATE, 0x38),
    ("poll_ranges", ranges.POLL_RANGES, 0x88),
)
CODE_SLOT = 0x400
PATCHES = (
    (0x77C2A3, "collect_towed", "e878ad0000"),
    (0x77F5D1, "collect_towed", "e84a7a0000"),
    # Host-only views of other peers' NetTruck vectors for relay and roster assembly.
    (0x77C481, "active_count", "e85abb89ff"),
    (0x77C496, "active_at", "e855bb89ff"),
    (0x77C4B5, "active_count", "e826bb89ff"),
    (0x77CB40, "active_count", "e89bb489ff"),
    (0x77CB56, "active_at", "e895b489ff"),
    (0x77CD74, "active_count", "e867b289ff"),
    (0x77D19E, "active_count", "e83dae89ff"),
    (0x77D1B6, "active_at", "e835ae89ff"),
    (0x77D1FC, "active_count", "e8dfad89ff"),
    (0x77D304, "active_count", "e8d7ac89ff"),
    (0x77D31B, "active_at", "e8d0ac89ff"),
    (0x77DADA, "active_count", "e801a589ff"),
    (0x77E285, "active_count", "e8569d89ff"),
    (0x77E299, "active_at", "e8529d89ff"),
    (0x77E2E0, "active_count", "e8fb9c89ff"),
    (0x77E70E, "active_count", "e8cd9889ff"),
    (0x77E779, "active_count", "e8629889ff"),
    (0x77E989, "active_at", "e8629689ff"),
    (0x77EA59, "active_at", "e8929589ff"),
    (0x77C9F4, "pack_local", "e8177a0100"),
    (0x77F745, "pack_local", "e8c64c0100"),
    (0x784ABE, "init_truck", "e8dda692ff"),
    (0x78574E, "init_truck", "e84d9a92ff"),
    (0x785DD6, "decode", "e8c57e92ff"),
    (0x77CC94, "relay", "e827b593ff"),
    (0xB831D, "compare", "e86ed86d00"),
    (0x780A94, "create_model", "4989842470010000"),
    (0x7812F1, "update_model", "e85a2e0000"),
    (0x7863A4, "destroy_model", "488b8b70010000"),
    (0x6BAE74, "start_lookup", "4889742478"),
    (0x6BB059, "found_remote", "e8f21c1c00"),
    (0x6BB1DD, "attached", "4d897548498bce"),
    (0x78707E, "collect_endpoint", "4d8b76104d85f6"),
    (0x6D89ED, "release_for_peer", "498b4e104885c9"),
    (0x6D8A2A, "release_invalid", "498b5e104885db"),
    (0x6DA31C, "length_endpoint", "4533c94533c033d2498b4e10e813b21c0084c07406498b5e10eb0c498b4e10e8203093ff488bd8"),
)
ROSTER_GATE = 0x785EE1
ROSTER_GATE_BYTES = bytes.fromhex(
    "85ed741e0fb717498bc70f1f440000663b100f840a010000ffc14883c0023bcd72ed"
    "4885ff7411488bcfe860040000488bcfff15efea2000"
)
WINCH_GATE = 0x6BB152
WINCH_GATE_BYTES = bytes.fromhex("8b87b0050000c1e809a8010f84fe000000")
ASSET_REFS = {
    "network": 0xBAE098,
    "alternate_network": 0xB7AFBE,
    "driver": 0xBB8228,
    "game_input": 0xBACF50,
    "model_vtable": 0xA4EEE8,
    "clock": 0x994568,
    "allocate": 0x994A10,
    "deallocate": 0x994A08,
    "matrix_translation": 0x995308,
    "get_module_handle": 0x994578,
    "get_proc_address": 0x9945F8,
    "get_async_key_state": 0x994F80,
}
CONSTANTS = {
    "headlight_name": b"HeadLight\0",
    "parent_name": b"ParentFrame\0",
    "one": struct.pack("<f", 1.0),
    "byte_max": struct.pack("<f", 255.0),
    "sound_distance": struct.pack("<f", 12.0),
    "base_pitch": struct.pack("<f", 0.88),
    "pitch_span": struct.pack("<f", 0.46),
    # Match the original 14% step at 60 Hz for any elapsed time in ms.
    "smoothing": b"".join(struct.pack("<f", 1.0 - 0.86 ** (ms * 0.060))
                          for ms in range(effects.LOAD_MAX_MS)) + struct.pack("<f", 1.0),
    "engine_gain": struct.pack("<f", 0.82),
    "min_gain": struct.pack("<f", 0.015),
    "gear_user_module": b"user32.dll\0",
    "gear_foreground_name": b"GetForegroundWindow\0",
}


def profile_table(profiles):
    if "kraz255" not in profiles:
        raise ValueError("The installed default engine sample profile is missing.")
    width = effects.PROFILE_BYTES
    table = bytearray((len(profiles) + 1) * width)
    sample_offsets = {}
    fallback = 0
    for index, (vehicle, samples) in enumerate(profiles.items()):
        key = vehicle.encode("ascii")
        offset = index * width
        if vehicle == "kraz255":
            fallback = offset
        for sample in samples:
            if sample not in sample_offsets:
                sample_offsets[sample] = len(table)
                table.extend(sample.encode("ascii") + b"\0")
        struct.pack_into("<B63s3I", table, offset, len(key), key, *(sample_offsets[s] for s in samples))
    return table, fallback


def unwind_info(code, stack):
    if stack <= 0x80:
        prologue = bytes.fromhex("4883ec") + bytes((stack,))
        unwind = bytes((1, 4, 1, 0, 4, ((stack // 8 - 1) << 4) | 2, 0, 0))
    else:
        prologue = bytes.fromhex("4881ec") + struct.pack("<I", stack)
        unwind = struct.pack("<6BH", 1, 7, 2, 0, 7, 1, stack // 8)
    if not code.startswith(prologue):
        raise ValueError("The x64 unwind data does not describe the emitted prologue.")
    return unwind


def build(image, profiles, range_config, process_slots=None, addon=False):
    pe = pefile.PE(data=image, fast_load=True)
    base = pe.OPTIONAL_HEADER.SizeOfImage
    directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    old_table = pe.get_data(directory.VirtualAddress, directory.Size)

    entries = {name: base + i * CODE_SLOT for i, (name, _, _) in enumerate(FUNCTIONS)}
    code = bytearray(len(entries) * CODE_SLOT)
    refs = dict(ASSET_REFS)
    scratch = next((section for section in pe.sections if section.Name.rstrip(b"\0") == b".fmdata"), None)
    state_bytes = winch.LINK_STATE_BYTES + ranges.STATE_SIZE
    if scratch is None or scratch.Misc_VirtualSize < COOP_LIGHT_STATE_OFFSET + state_bytes:
        raise ValueError("Build the full-model stage before adding the Steam patch.")
    link_base = scratch.VirtualAddress + COOP_LIGHT_STATE_OFFSET
    refs.update({name: link_base + 8 * i for i, name in enumerate(
        ("link_driver", "link_truck", "link_body", "link_remote", "link_id", "candidate_model"))})
    gear_base = link_base + winch.LINK_STATE_BYTES
    refs.update(gear_foreground=gear_base, gear_pressed=gear_base + 8, gear_ready=gear_base + 12)
    if process_slots:
        refs.update(process_slots(scratch.VirtualAddress))
    bindings, pad_player, pad_configured = range_config
    for name, value in (CONSTANTS | {"range_bindings": bindings}).items():
        code.extend(bytes(align(len(code), 4) - len(code)))
        refs[name] = base + len(code)
        code.extend(value)
    table, fallback = profile_table(profiles)
    refs["profile_table"] = base + len(code)
    refs["default_profile"] = refs["profile_table"] + fallback
    code.extend(table)
    code.extend(bytes(align(len(code), 8) - len(code)))

    dimensions = {name.lower(): value for name, value in vars(effects).items()
                  if name.isupper() and isinstance(value, int)}
    dimensions["fx_flags"] = effects.FX_WIRE + 4
    dimensions["timeout"] = effects.STATE_TIMEOUT_MS
    dimensions.update(pad_player=pad_player, pad_configured=int(pad_configured),
                      range_stride=ranges.RECORD_SIZE)
    function_table = bytearray(old_table)
    for name, body, stack in FUNCTIONS:
        start = entries[name]
        if addon:
            refs["coop_options"] = refs["fleet_init_done"] + 4
            refs["coop_gain"] = refs["fleet_init_done"] + 8
            if name == "update_model":
                body = body.replace("light_update:\n", """light_update:
test dword ptr [rip + @coop_options], 1
jnz light_enabled
and byte ptr [rsp + 0x24], 0xfd
light_enabled:
test dword ptr [rip + @coop_options], 2
jnz sound_enabled
and byte ptr [rsp + 0x24], 0xfe
sound_enabled:
""")
            if name == "update_sound": body = body.replace("@engine_gain","@coop_gain")
        if addon and process_slots and name == "gear_update":
            # Pass the verified foreground window, driven vehicle and previous
            # gate state to the portable DLL. Bits 16..20 carry keyboard edges
            # independently of held levels, even on consecutive frames.
            body = body.replace("call {poll_ranges:#x}", """mov rcx, rax
mov rdx, r15
movzx r8d, byte ptr [rip + @gear_ready]
call {poll_ranges:#x}
mov edx, eax
shr edx, 16""").replace("and eax, 31", "or eax, edx\nand eax, 31")
        if process_slots and name == "poll_ranges":
            body = body.replace("sub rsp, 0x88", """sub rsp, 0x88
mov rax, qword ptr [rip + @fleet_ranges_ptr]
test rax, rax
jz baked_defaults
call rax
add rsp, 0x88
ret
baked_defaults:""")
        native = assemble(body.format(**(dimensions | entries)), start, refs)
        if addon and name == "lobby":
            # Steam client: 6 -> 3 (connecting) -> 1 (playing). Keep
            # membership only in 3 and 1. Menu and failures leave as usual.
            keep_room = start + len(native)
            native += assemble("""
mov eax, dword ptr [rbx + 0x10]
and eax, 0xfffffffd
cmp eax, 1
jne stock_check
xor eax, eax
ret
stock_check:
jmp 0x8e90
""", keep_room, {})
        if len(native) > CODE_SLOT:
            raise ValueError(f"Native hook {name} exceeds its code region.")
        offset = start - base
        code[offset:offset + len(native)] = native
        if stack:
            function_table.extend(struct.pack("<III", start, start + len(native), base + len(code)))
            code.extend(unwind_info(native, stack))

    table_rva = base + len(code)
    code.extend(function_table)
    patched = sections(image, ((b".cpsteam", code, 0x60000020),))
    put32(patched, directory.get_field_absolute_offset("VirtualAddress"), table_rva)
    put32(patched, directory.get_field_absolute_offset("Size"), len(function_table))
    for rva, symbol, original in PATCHES:
        call_patch(patched, pe, rva, entries[symbol], original)
    if addon:
        site = 0x78ae8d
        assert pe.get_data(site-7, 7) == bytes.fromhex("488d8bf0000000")
        patch_at(patched, pe, site, struct.pack("<Bi", 0xe8, 0x8e90-site-5),
                 struct.pack("<Bi", 0xe8, keep_room-site-5))
        # Steam host: after SetLobbyGameServer, close admission with
        # ISteamMatchmaking009::SetLobbyJoinable(room,false) instead of
        # leaving and clearing the room ID. Keep stock teardown on exit.
        site = 0x7f680d
        old = bytes.fromhex("e8fe1d81ff4c8b00498b96f0000000488bc841ff5078"
                            "488d8de8040000e8614d85ff488b0849898ef0000000")
        new = assemble("""call 0x8610
mov rcx, rax
mov rax, [rcx]
mov rdx, [r14 + 0xf0]
xor r8d, r8d
call qword ptr [rax + 0x110]
""", site, {})
        assert len(new) <= len(old)
        patch_at(patched, pe, site, old, new.ljust(len(old), b"\x90"))
    gate = assemble(ranges.LEVER_GATE.format(**entries, commit=ranges.LEVER_COMMIT),
                    ranges.LEVER_SITE, {"lever_timer": 0xBB886C})
    if len(gate) > len(ranges.LEVER_BYTES):
        raise ValueError("Lever gate exceeds the stock closed-lever branch")
    patch_at(patched, pe, ranges.LEVER_SITE, ranges.LEVER_BYTES, gate.ljust(len(ranges.LEVER_BYTES), b"\x90"))
    for rva in (0x784AA7, 0x785737):
        patch_at(patched, pe, rva, bytes.fromhex("b978020000"), b"\xb9" + struct.pack("<I", effects.TRUCK_BYTES))
    # Resume the stock loop's keep or erase path after processing this record.
    roster_gate = assemble(
        f"call {entries['reconcile_roster']:#x}\ntest al, al\njnz 0x786003", ROSTER_GATE, {}
    )
    patch_at(patched, pe, ROSTER_GATE, ROSTER_GATE_BYTES,
             roster_gate + b"\x90" * (len(ROSTER_GATE_BYTES) - len(roster_gate)))
    winch_gate = assemble(f"call {entries['allow_endpoint']:#x}\ntest al, al\njz 0x6bb261", WINCH_GATE, {})
    patch_at(patched, pe, WINCH_GATE, WINCH_GATE_BYTES,
             winch_gate + b"\x90" * (len(WINCH_GATE_BYTES) - len(winch_gate)))
    return patched


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--expected-input-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    image_path = options.input.resolve()
    output = options.output.resolve()
    if output in (image_path, ROOT / "MudRunner.exe"):
        parser.error("Choose a separate output executable.")
    try:
        image = image_path.read_bytes()
        if hashlib.sha256(image).hexdigest() != options.expected_input_sha256.lower():
            raise ValueError("The input EXE does not match the previous build stage.")
        profiles = installed_engine_profiles(ROOT)
        range_config = ranges.read_config(ROOT / "MudRunnerGearKeys" / "RangeBindings.json")
        patch = build(image, profiles, range_config)
        with output.open("xb") as file:
            file.write(patch)
    except (OSError, ValueError, pefile.PEFormatError) as error:
        parser.error(str(error))
    print(f"Built native Steam truck effects {output}")
    print(f"Vehicle sound profiles: {len(profiles)}")
    print("SHA256:", hashlib.sha256(patch).hexdigest().upper())


if __name__ == "__main__":
    main()
