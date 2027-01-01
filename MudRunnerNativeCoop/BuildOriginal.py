"""Build the reversible in-process Steam 9640861 edition. Never writes the live EXE."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

import capstone
import pefile
import BuildFleetPatch as fleet
import BuildSteamCoop as steam
import NativeGearRanges as ranges
import FullModels as models
from BuildEngineAudio import installed_engine_profiles, gather_trucks

HERE = Path(__file__).resolve().parent
GAME = HERE.parent
for sibling in ["MudRunnerCoopConsent", "MudRunnerCoopLights"]:
    sys.path.insert(0, str(GAME / sibling))
import BuildConsent as consent
import BuildHeadlights as lights

def sha(data):
    return hashlib.sha256(data).hexdigest().upper()

def require(value, message):
    if not value:
        raise ValueError(message)

def generated_header(config, trailers):
    data, player, _ = config
    lines = []
    for name, codes in (("keyboard_names", ranges.KEY_CODES), ("pad_names", ranges.PAD_CODES)):
        lines.append("static const GameInputName " + name + "[] = {")
        lines.extend(f'    {{"{key}", {value}}},' for key, value in codes.items())
        lines.append("    {NULL, 0}};")
    lines.append("static const Bindings default_ranges = {{")
    for buttons, length, mode, *keys in struct.iter_unpack("<H6B", data):
        lines.append(f"    {{{buttons},{length},{mode},{{{','.join(map(str, keys))}}}}},")
    lines.append(f"}}, {player}}};")
    lines.append("static const char *const trailer_names[] = {")
    lines.extend(f'    "{name}",' for name in sorted(trailers))
    lines.append("    NULL};")
    return "\n".join(lines) + "\n"

def compile_runtime(tmp, zig, config, vehicles, profiles):
    trucks, _ = gather_trucks(GAME)
    trailers = {name for name in vehicles if name not in profiles and
                (name not in trucks or b"<Constraint" in trucks[name][1] or "trailer" in name)}
    (tmp / "CoopKeys.generated.h").write_text(generated_header(config, trailers), encoding="ascii")
    dll = tmp / "Coop.dll"
    source = GAME / "MudRunnerSharedFleet" / "SteamFleet.c"
    subprocess.run([zig, "cc", "-target", "x86_64-windows-gnu", "-std=c17", "-O2", "-g0",
                    "-fms-extensions", "-Wall", "-Wextra", "-Werror", "-DCOOP_IN_PROCESS=1",
                    "-I", tmp, "-shared", "-o", dll, source, "-lbcrypt", "-luser32",
                    "-lcrypt32", "-lgdi32"], check=True, cwd=tmp)
    return dll.read_bytes()

def parse(image, dirs=()):
    pe = pefile.PE(data=bytes(image), fast_load=True)
    if dirs:
        pe.parse_data_directories(directories=list(dirs))
    return pe

def section(pe, name):
    return next(s for s in pe.sections if s.Name.rstrip(b"\0") == name)

def make_image(stock, runtime, config, vehicles, profiles):
    visual = lights.enable_projectors(models.build(stock, vehicles, process_slots=fleet.process_slots))
    effects = steam.build(bytes(visual), profiles, config, process_slots=fleet.process_slots)
    slots = fleet.process_slots(section(parse(effects), b".fmdata").VirtualAddress)
    protected = consent.build_image(bytes(effects), stock, consent_slot=slots["fleet_consent_ptr"])
    image = fleet.build(bytes(protected), process_module=sha(runtime)[:16])
    pe = parse(image)
    checksum = pe.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum")
    struct.pack_into("<I", image, checksum, pe.generate_checksum())
    return bytes(image)

def verify(stock, image, runtime):
    require(sha(stock) == models.STOCK_HASH.upper(), "Only original Steam build 9640861 is supported")
    base, pe, module = parse(stock, [1]), parse(image, [1]), parse(runtime, [0, 1])
    require(pe.verify_checksum(), "Invalid PE checksum")
    require(base.OPTIONAL_HEADER.AddressOfEntryPoint == pe.OPTIONAL_HEADER.AddressOfEntryPoint and
            base.OPTIONAL_HEADER.ImageBase == pe.OPTIONAL_HEADER.ImageBase, "Stock entry point changed")
    for binary in [pe, module]:
        require(binary.FILE_HEADER.Machine == 0x8664, "Expected x64")
        for s in binary.sections:
            require((s.Characteristics & 0xA0000000) != 0xA0000000, "Writable executable section")
        for a, b in zip(binary.sections, binary.sections[1:]):
            require(a.VirtualAddress + a.Misc_VirtualSize <= b.VirtualAddress, "Overlapping sections")
    require({s.name.decode() for s in module.DIRECTORY_ENTRY_EXPORT.symbols} ==
            set(fleet.IN_PROCESS_EXPORTS.values()), "Incomplete module interface")
    require(b"mudrunner_fleet_9640861_14_cars\0" in runtime, "Missing native parking catalog")
    for label in ("F8 — сесть", "F9 — лебёдка", "F10 — дальше"):
        require(label.encode("utf-16le") not in runtime, "Obsolete parking menu in runtime")
    for entry in module.DIRECTORY_ENTRY_IMPORT:
        name = entry.dll.decode().lower()
        require(name in {"kernel32.dll", "user32.dll", "gdi32.dll", "bcrypt.dll", "crypt32.dll",
                         "msvcrt.dll", "ntdll.dll", "ucrtbase.dll"} or name.startswith("api-ms-win-crt-"),
                "Unexpected runtime dependency " + name)
        for f in entry.imports:
            require(not (f.name or b"").startswith((b"CreateProcess", b"WinExec", b"ReadProcessMemory",
                    b"WriteProcessMemory", b"OpenProcess", b"CreateRemoteThread", b"ShellExecute")),
                    "Process helper detected")
    expected = {0x994410: b"GetModuleFileNameW", 0x994548: b"LoadLibraryExW",
                0x9945f8: b"GetProcAddress", 0x994f80: b"GetAsyncKeyState",
                0x9955b0: b"SteamInternal_ContextInit", 0x994568: b"GetTickCount64",
                0x995458: b"D3DXMatrixMultiply", 0x9952f0: b"D3DXMatrixRotationQuaternion"}
    iat = {i.address - pe.OPTIONAL_HEADER.ImageBase: i.name for e in pe.DIRECTORY_ENTRY_IMPORT for i in e.imports}
    require(all(iat.get(k) == v for k,v in expected.items()), "Game imports changed")
    api = parse((GAME / "steam_api64.dll").read_bytes(), [0])
    exports = {item.name for item in api.DIRECTORY_ENTRY_EXPORT.symbols}
    for name in ("ISteamUser_GetSteamID", "ISteamMatchmaking_GetNumLobbyMembers",
                 "ISteamMatchmaking_GetLobbyMemberByIndex", "ISteamMatchmaking_GetLobbyMemberData",
                 "ISteamMatchmaking_SetLobbyMemberData"):
        symbol = ("SteamAPI_" + name).encode()
        require(symbol in exports and symbol + b"\0" in runtime, f"Steam export {name} unavailable")
    suffix = ("MudRunnerSharedFleet\\Coop" + sha(runtime)[:16] + ".dll\0").encode("utf-16le")
    require(image.count(suffix) == 1, "Runtime path differs")
    for name in ["active-permit.bin", "Permit.ps1", "MudRunnerGearKeys.exe", "SteamFleet.dll"]:
        require(all(name.encode(enc) not in binary for enc in ["ascii", "utf-16le"] for binary in [image,runtime]),
                "External control dependency")
    fx = section(pe, b".cpsteam").VirtualAddress
    model = section(pe, b".fmcode").VirtualAddress
    vehicles = models.class_parts(GAME)
    trucks, _ = gather_trucks(GAME)
    missing = sorted(set(trucks) - set(vehicles))
    require(not missing, "Missing parked vehicle models: " + ", ".join(missing))
    roots = {name: models.parse_xml(row[1]) for name, row in trucks.items()}
    for name in trucks:
        _, wheels = models.wheel_layout(roots, name)
        require(len(vehicles[name]) == 1 + len(wheels), "Incomplete parked wheels for " + name)
    table = models.model_tables(vehicles)
    require(pe.get_data(model + models.CLASS_OFFSET, len(table)) == table,
            "Embedded model table differs from the installed truck and wheel assets")
    cf = section(pe, b".cfleet").VirtualAddress
    data = section(pe, b".fmdata").VirtualAddress
    slots = fleet.process_slots(data)
    funcs = {name: fx + steam.CODE_SLOT * i for i,(name,_,_) in enumerate(steam.FUNCTIONS)}
    def target(site, op=0xe8):
        raw = pe.get_data(site,5)
        require(raw[0] == op, f"Bad branch {site:#x}")
        return site + 5 + struct.unpack("<i",raw[1:])[0]
    for site in (0x730348, 0x794488):
        raw = pe.get_data(site, 6)
        require(raw[:2] == b"\xff\x15" and site + 6 + struct.unpack_from("<i", raw, 2)[0] == 0x995458,
                f"Unexpected stock transform at {site:#x}")
    for site, dest in ((0x72cf1a, 0x8a3d00), (0x6e08af, 0x8a3d00), (0x8a4356, 0x4578e0),
                       (0x6ba2e8, 0x8960f0), (0x6ba37e, 0x8963b0), (0x89a37e, 0x8960f0),
                       (0x70542c, 0x67230), (0x672e5, 0x8960f0), (0x6727f, 0x8963b0),
                       (0x705574, 0x89f6f0), (0x89a387, 0x89f6f0),
                       (0x794497, 0xad9e0), (0x781299, 0xad890),
                       (0x77cf0d, 0x794da0), (0x77f8db, 0x794da0),
                       (0x6f6842, 0x8a6f60), (0x6f688c, 0x8a80c0), (0x6f68fa, 0x8a3d00),
                       (0x6f68c9, 0x6b9e80), (0x6f6430, 0x6b9e80), (0x6f5a30, 0x6b9e80),
                       (0x8a3b1e, 0x89c0d0), (0x8a3b36, 0x8cbde0), (0x8a3b44, 0x8cbed0),
                       (0x8a3bd3, 0x8a48c0), (0x6f696e, 0x8a7370),
                       (0x6f5a0e, 0x6f6490), (0x6f640e, 0x6f6490), (0x6f5a35, 0x1e150),
                       (0x72cec4, 0x89fd10), (0x72ced8, 0xd350), (0x72cee3, 0xb870)):
        require(target(site) == dest, f"Unexpected stock vehicle call at {site:#x}")
    # Validate both the high-detail resource fields and the destination (not
    # interpolated) pose that the owner can retain after an interrupted return.
    for site, raw in ((0xd350, "488d8150010000c3"), (0xb870, "488b4108482b0148c1f803c3"),
                      (0x8a81d5, "488d93a8030000"), (0x8a8243, "f30f1083d8020000"),
                      (0x8a8313, "488d9318030000"), (0x8a8323, "f30f1083e8030000"),
                      (0x8a8330, "8b83f0030000"),
                      (0x785849, "8b47348946280fb7473289462c"),
                      (0x794e19, "8b88e8030000896b388bf5894b34"),
                      (0x794e8c, "0fb787c800000066894332"),
                      (0x785dce, "488d5638498d4f14"),
                      (0xade3f, "8b078943508b47048943548b4708f30f114328f30f10442428f30f114b2c894358f30f104c242cf30f114330"),
                      (0xade83, "f30f114b34"), (0xad997, "488bd7488bceff154d798e00")):
        require(pe.get_data(site, len(raw)//2) == bytes.fromhex(raw), f"Stock truck record changed at {site:#x}")
    for addr, name, _ in steam.PATCHES:
        require(target(addr) == funcs[name], "Incorrect Steam route " + name)
    original = parse(stock)
    require(target(ranges.LEVER_SITE) == funcs["gear_update"] and target(0x7BA5C6) == 0x5D90,
            "Closed lever entry or native UI continuation changed")
    gate = pe.get_data(ranges.LEVER_SITE, len(ranges.LEVER_BYTES))
    require(gate[5:11] == bytes.fromhex("450f57ff891d") and
            ranges.LEVER_SITE + 15 + struct.unpack_from("<i", gate, 11)[0] == 0xBB886C and
            gate[15:19] == bytes.fromhex("85c00f85") and
            ranges.LEVER_SITE + 23 + struct.unpack_from("<i", gate, 19)[0] == 0x7B9C2B,
            "Shortcut must return to the stock lever selector")
    for start, end in [(0x7B9110, ranges.LEVER_SITE), (0x7BA5C6, 0x7BAC44)]:
        require(pe.get_data(start,end-start) == original.get_data(start,end-start),
                "Native mouse/R3 controller changed")
    require(target(steam.ROSTER_GATE) == funcs["reconcile_roster"] and
            target(steam.WINCH_GATE) == funcs["allow_endpoint"], "Roster/winch routing")
    for addr, _ in lights.PROJECTOR_GATES:
        require(pe.get_data(addr, 4) == b"\x90"*4, "Projector gate")
    for addr, offset in [(0x6C0485,0), (0x6C1048,0x40), (0x6C13D5,0x300)]:
        require(target(addr) == model + offset, "Marker route")
    for i,(_, site,_, callback, skip,_) in enumerate(consent.ACTION_SITES):
        wrapper = cf + i * 0x80
        require(target(site) == wrapper, "Consent route")
        require(site + 14 + struct.unpack("<i",pe.get_data(site+10,4))[0] == skip, "Dialog continuation")
        cs = capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64)
        calls = [int(x.op_str,16) for x in cs.disasm(pe.get_data(wrapper,0x70),wrapper)
                 if x.mnemonic == "call" and x.op_str.startswith("0x")]
        require(calls == [cf+0x100,callback,consent.STEAM_FRIENDS], "Stock consent callbacks")
    require(cf+0x107+struct.unpack("<i",pe.get_data(cf+0x103,4))[0] ==
            slots["fleet_consent_ptr"], "Wrong consent pointer")
    start = target(0x7029CF) - steam.CODE_SLOT * 2
    require(cf < start < pe.OPTIONAL_HEADER.SizeOfImage and not start % 4096, "Fleet code location")
    functions, _ = fleet.process_functions(suffix)
    entries = {name: start + steam.CODE_SLOT*i for i,(name,_,_) in enumerate(functions)}
    for site, name in [(0x7029CF,"tick"), (0x73255D,"save"), (0x6BA412,"seat_register"),
                       (0x6B9EB2,"seat"), (0x7871D2,"collect"), (0x7050F7,"world_truck"),
                       (0x6CBCF0,"register_truck"), fleet.WINCH_SITE[:2], fleet.HITCH_SITE[:2], *[a[:2] for a in fleet.RECOVERY_SITES],
                       *[a[:2] for a in fleet.OWNERSHIP_CALLS],
                       *[a[:2] for a in fleet.OWNERSHIP_INLINE]]:
        require(target(site, 0xe9 if site==0x6CBCF0 else 0xe8) == entries[name], "Wrong hook " + name)
    # A lent trailer can be the final element. Verify the taken branch
    # restores the bounds pointer used after the loop, before skipping.
    world = entries["world_truck"]
    body = pe.get_data(world, steam.CODE_SLOT)
    restore = base.get_data(0x7053C3, 7)
    skip = body.find(restore + b"\x48\x8d\x05")
    require(restore == bytes.fromhex("4d8db7d0020000") and skip >= 0 and
            world + skip + 14 + struct.unpack_from("<i",body,skip+10)[0] == 0x70557F and
            any(body[i] == 0x75 and i+2+body[i+1] == skip for i in range(skip-1)),
            "Last lent truck must preserve world bounds for 0x7057C7")
    for site, _, raw, *_ in fleet.MAP_SITES:
        require(pe.get_data(site,len(raw)//2) == bytes.fromhex(raw), "Stock truck ID search was modified")
    for site in [0x6d260a, 0x7003a5]:
        require(target(site) == 0x6b9e80, "Stock cab selection was modified")
    for site in (0x6bb1d4,0x6d2a1c,0x6e1be1):
        require(target(site) == 0x8a5890, "Stock winch call was modified")
    require(pe.get_data(0x8a5890,0x650) == base.get_data(0x8a5890,0x650) and
            pe.get_data(0x8a5ee8,30) == base.get_data(0x8a5ee8,30), "Stock rope creation or cleanup changed")
    cs.detail = True
    def references(addr, size):
        for ins in cs.disasm(pe.get_data(addr,size),addr):
            for operand in ins.operands:
                if operand.type == capstone.x86.X86_OP_MEM and operand.mem.base == capstone.x86.X86_REG_RIP:
                    yield ins.address + ins.size + operand.mem.disp
            if ins.mnemonic == "ret": break
    loader = list(references(entries["load"],steam.CODE_SLOT))
    require(all(addr in loader for addr in slots.values()), "Loader does not publish every pointer")
    require(slots["fleet_marker_ptr"] in list(references(model+0x300,0x500)), "Marker filter missing")
    require(slots["fleet_ranges_ptr"] in list(references(funcs["poll_ranges"],0x100)), "Range reader missing")
    require(slots["fleet_owned_ptr"] in list(references(entries["lookup_owned"],0x80)), "Ownership lookup missing")
    require(slots["fleet_map_ptr"] in list(references(entries["seat"],0x80)), "Native seat event missing")
    hitch = entries["hitch_result"]
    require(slots["fleet_hitch_ptr"] in list(references(hitch,0x80)) and target(hitch+14)==0x8a4a30,
            "Manual hitch must keep the original joint routine")
    winch = entries["winch_result"]
    require(slots["fleet_winch_ptr"] in list(references(winch,0x80)), "Missing winch result dispatch")
    code = list(cs.disasm(pe.get_data(winch,0x50),winch))
    require([i.mnemonic for i in code[:13]] == [
        "sub","test","je","mov","test","je","mov","mov","call","mov","lea","add","ret"] and
        code[1].op_str == "al, al" and code[7].op_str == "rcx, rsi" and code[8].op_str == "r10" and
        code[6].op_str == "qword ptr [rsp + 0x20], rax" and code[9].op_str == "rax, qword ptr [rsp + 0x20]" and
        code[10].op_str == "r11, [rsp + 0x170]" and code[11].op_str == "rsp, 0x38" and
        all(int(code[i].op_str,16) == code[10].address for i in (2,5)), "Invalid winch result or frame restore")
    for _, name, _ in fleet.RECOVERY_SITES:
        callback = "fleet_recall_ptr" if name == "recall_selected" else "fleet_recovery_ptr"
        require(slots[callback] in list(references(entries[name],0x80)),
                "Missing recovery callback " + name)
    require(pe.get_data(0x6f5922,9) == bytes.fromhex("4885ed0f8459010000") and
            pe.get_data(0x6f5a46,10) == bytes.fromhex("c7872c050000cdcc4c3e") and
            pe.get_data(0xa51aac,4) == struct.pack("<f",8) and pe.get_data(0xa51b00,4) == struct.pack("<f",16),
            "Stock recall continuation or search distances changed")
    require(target(entries["recover_cab"]+4) == 0x89fd10, "Rescue must use the stock factory")
    require(pe.get_data(0x6f68d7,14) == bytes.fromhex("498b07ba01000000498bcfff5010"),
            "Recovery no longer retires the original truck")
    def recovery_code(name):
        body = []
        for ins in cs.disasm(pe.get_data(entries[name],0x80), entries[name]):
            body.append((ins.mnemonic,ins.op_str))
            if ins.mnemonic == "ret": break
        return body
    require(recovery_code("recover_cab")[-6:-2] == [
                ("mov","rcx, r15"), ("mov","rdx, rax"), ("call","r10"),
                ("mov","rax, qword ptr [rsp + 0x20]")], "Incorrect rescue cab arguments")
    require(pe.get_data(0x6f685d,1) == b"\x90" and recovery_code("recover_trailer")[-6:-2] == [
                ("mov","rax, qword ptr [rbx]"), ("mov","rdx, qword ptr [rsp + 0x20]"),
                ("mov","rcx, rbx"), ("call","qword ptr [rax + 0x10]")],
            "Missing stock trailer removal path")
    require(pe.get_data(0x6fb888,4) == bytes.fromhex("3c020f84") and
            target(0x6fb883+8, 0x84) == 0x6fbb3a, "Wrong stowed vehicle cleanup")
    require(pe.get_data(0x872467, 0x27) == base.get_data(0x872467, 0x27), "Native ID allocator changed")
    for name in ["owned", *[row[1] for row in fleet.OWNERSHIP_INLINE]]:
        ins = cs.disasm(pe.get_data(entries[name], steam.CODE_SLOT), entries[name])
        require(any(i.mnemonic == "call" and int(i.op_str, 16) == entries["lookup_owned"] for i in ins),
                "Missing ownership dispatch " + name)
    for name in fleet.IN_PROCESS_EXPORTS.values():
        require(any(pe.get_data(rva,len(name)+1) == name.encode()+b"\0" for rva in loader),
                "Unresolved export " + name)
    def table(binary):
        d = binary.OPTIONAL_HEADER.DATA_DIRECTORY[3]
        return binary.get_data(d.VirtualAddress, d.Size)
    unwind = table(pe)
    require(unwind.startswith(table(base)), "Stock unwind table changed")
    last = 0
    for a,b,c in struct.iter_unpack("<III",unwind):
        require(last <= a < b and c < pe.OPTIONAL_HEADER.SizeOfImage, "Unsorted x64 unwind records")
        last = b
    print(f"Checked stock lever routing, {len(steam.PATCHES)} Steam/effect/input sites, two roster/winch gates, three model sites, "
          "two projectors, both consent paths, 23 fleet sites, 34 vehicle and recovery calls, native truck fields, "
          "four native ID searches, both cab selectors, three winch calls, manual hitch, fourteen exports, x64 unwind records and game imports.")

def delta(stock, image):
    # Keep the game's original content on its own PC. Reuse its existing
    # exception directory at each point where the builder extends that table.
    pe = parse(stock)
    d = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    table = pe.get_data(d.VirtualAddress,d.Size)
    offset = pe.get_offset_from_rva(d.VirtualAddress)
    result = bytearray(b"MRCOOP01" + struct.pack("<I", len(image)))
    def block(dst, size, source=-1):
        if not size: return
        result.extend(struct.pack("<IIi", dst, size, source))
        if source == -1: result.extend(image[dst:dst+size])
    i = 0
    while i < len(stock):
        if stock[i:i+4096] == image[i:i+min(4096, len(stock)-i)]:
            i += 4096
            continue
        if stock[i] == image[i]:
            i += 1
            continue
        begin = i
        while i < len(stock) and stock[i] != image[i]:
            i += 1
        block(begin, i-begin)
    i = len(stock)
    while True:
        j = image.find(table,i)
        if j < 0:
            block(i,len(image)-i)
            break
        block(i,j-i)
        block(j,len(table),offset)
        i = j+len(table)
    return result

def write_output(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
    os.replace(f.name,path)

def package():
    files = [HERE/name for name in ("OriginalProcess.ps1", "Original.json", "Original.runtime",
                                     "Original.delta", "CoopPatch.md")]
    files.append(GAME/"MudRunnerGearKeys"/"RangeBindings.json")
    destination = HERE/"MudRunner-Coop-9640861.zip"
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        archive = Path(tmp)/destination.name
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for path in files:
                z.write(path, path.relative_to(GAME).as_posix())
        with zipfile.ZipFile(archive) as z:
            require(z.testzip() is None and len(z.infolist()) == len(files), "Incomplete patch archive")
            for path in files:
                require(path.read_bytes() == z.read(path.relative_to(GAME).as_posix()), "Archive mismatch")
        os.replace(archive,destination)
    print("Patch-only archive", destination, sha(destination.read_bytes()))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock", type=Path, default=GAME/"MudRunner.exe")
    parser.add_argument("--zig",default="zig")
    parser.add_argument("--verify-installed",action="store_true")
    args = parser.parse_args()
    stock = args.stock.read_bytes()
    require(sha(stock) == models.STOCK_HASH.upper(), "Need the original backup of Steam build 9640861")
    if args.verify_installed:
        image = (GAME/"MudRunner.exe").read_bytes()
        manifest = json.loads((HERE/"Original.json").read_text())
        runtime = (GAME/"MudRunnerSharedFleet"/("Coop"+manifest["Runtime"][:16]+".dll")).read_bytes()
        require(manifest["Protocol"] == 13 and sha(image)==manifest["Patched"] and
                sha(runtime)==manifest["Runtime"],"Receipt mismatch")
        verify(stock,image,runtime)
        return
    vehicles = models.class_parts(GAME)
    profiles = installed_engine_profiles(GAME)
    config = ranges.read_config(GAME/"MudRunnerGearKeys"/"RangeBindings.json")
    with tempfile.TemporaryDirectory(prefix="MudRunnerOriginal-") as work:
        runtime = compile_runtime(Path(work),args.zig,config,vehicles,profiles)
    image = make_image(stock,runtime,config,vehicles,profiles)
    verify(stock,image,runtime)
    changes = delta(stock,image)
    manifest = dict(Protocol=13,Stock=sha(stock),Patched=sha(image),Runtime=sha(runtime),Delta=sha(changes),
                    Vehicles=len(vehicles),Profiles=len(profiles))
    write_output(HERE/"Original.delta",changes)
    write_output(HERE/"Original.runtime",runtime)
    write_output(HERE/"Original.json",json.dumps(manifest,indent=2).encode())
    package()
    print(json.dumps(manifest,indent=2))

if __name__ == "__main__":
    main()
