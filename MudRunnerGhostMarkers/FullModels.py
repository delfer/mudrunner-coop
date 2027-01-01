#!/usr/bin/env python3
"""Build a version-pinned native visual patch for MudRunner parked markers."""

import argparse
from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import capstone
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
import keystone
import pefile


STOCK_HASH = "d030802772c9148a2e986abd99de94eda47b8ba92b94ee44cee8503cfefbd926"
CAPACITY = 128
CLASS_SIZE = 80
RECORD_SIZE = 72
COOP_LIGHT_STATE_OFFSET = 16 + CAPACITY * RECORD_SIZE
COOP_LIGHT_CAPACITY = 32
COOP_LIGHT_RECORD_SIZE = 96
COOP_LIGHT_STATE_SIZE = 16 + COOP_LIGHT_CAPACITY * COOP_LIGHT_RECORD_SIZE
CLASS_OFFSET = 0x1000
CLASS_ID = re.compile(r"[a-z0-9_-]{1,63}")
MESH_PATH = re.compile(r"(?:[a-z0-9_-]+/)*[a-z0-9_-]+")
STOCK_PACKAGES = ("Media.zip", "_dlc_valley.zip", "_dlc_ridge.zip", "_dlc_usa.zip", "_dlc_oldtimers.zip")


@dataclass(frozen=True)
class Part:
    mesh: str
    right: bool = False
    x: float = 0
    y: float = 0
    z: float = 0


def parse_xml(blob):
    source = blob.decode("utf-8-sig").strip()
    if source.startswith("<?xml"):
        source = source.split("?>", 1)[1]
    # Four stock US trucks repeat the same flag in one Exhaust element.
    # Only normalize this exact redundant attribute in the in-memory copy.
    source = re.sub(r'(<Exhaust\b[^<>]*?\sIsLight="true"[^<>]*?)\s+IsLight="true"(?=\s*/>)',
                    r'\1', source)
    return ET.fromstring("<ArchiveEntry>" + source + "</ArchiveEntry>")


def mesh_exists(path, cache):
    return path and MESH_PATH.fullmatch(path) and path.replace("/", "_") in cache


def axis(value, default):
    result = float(value) if value is not None else default
    if not math.isfinite(result) or not -25 <= result <= 25:
        raise ValueError(f"unusable wheel hardpoint {result}")
    return result


def parent_file(root):
    parent = root.find("_parent")
    return parent.get("File", "").lower() if parent is not None else ""


def wheel_template(roots, class_id, name, visited=()):
    target = (class_id, name)
    if not name or not CLASS_ID.fullmatch(name.lower()) or target in visited or class_id not in roots:
        return {}
    root = roots[class_id]
    template = root.find("./_templates/Wheel/" + name)
    if template is None:
        return wheel_template(roots, parent_file(root), name, visited + (target,))
    inherited = wheel_template(roots, class_id, template.get("_template"), visited + (target,))
    return inherited | template.attrib


def wheel_layout(roots, class_id, visited=()):
    if class_id not in roots or class_id in visited:
        return {}, []
    root = roots[class_id]
    node = root.find("Truck")
    if node is None:
        node = root.find("TruckAddon")
    wheels = node.find("Wheels") if node is not None else None
    flags, positions = {}, []
    if wheels is None or wheels.get("_noinherit") != "true":
        flags, positions = wheel_layout(roots, parent_file(root), visited + (class_id,))
    if wheels is None:
        return flags, positions
    rows = wheels.findall("Wheel")
    merged = []
    for index in range(min(16, max(len(rows), len(positions)))):
        base = positions[index] if index < len(positions) else {}
        if index < len(rows):
            row = rows[index]
            if row.get("_inheritRemove") == "true":
                continue
            base = base | wheel_template(roots, class_id, row.get("_template")) | row.attrib
        merged.append(base)
    return flags | wheels.attrib, merged


def class_parts(game):
    truck_data, wheel_data = {}, {}
    with zipfile.ZipFile(game / "MeshCache.zip") as archive:
        cache = set(archive.namelist())
    for package in STOCK_PACKAGES:
        path = game / package
        if not path.is_file():
            continue
        with zipfile.ZipFile(path) as archive:
            for entry in archive.namelist():
                match = re.fullmatch(r"classes/(trucks|wheels)/([a-z0-9_-]+)\.xml", entry)
                if match is None:
                    continue
                owner = truck_data if match[1] == "trucks" else wheel_data
                try:
                    owner.setdefault(match[2], parse_xml(archive.read(entry)))
                except (ET.ParseError, UnicodeError):
                    continue

    vehicles = {}
    for class_id, root in sorted(truck_data.items()):
        if not CLASS_ID.fullmatch(class_id):
            continue
        node = root.find("./Truck")
        if node is None:
            addon = root.find("./TruckAddon")
            if addon is not None and addon.find("Wheels") is not None:
                node = addon
        if node is None:
            continue
        body = node.find("PhysicsModel")
        if body is None or not mesh_exists(body.get("Mesh"), cache):
            continue
        parts = [Part(body.get("Mesh"))]
        flags, wheels = wheel_layout(truck_data, class_id)
        for values in wheels:
            wheel_class = wheel_data.get(values.get("Type"))
            mesh = wheel_class.find("TruckWheel") if wheel_class is not None else None
            if mesh is None or not mesh_exists(mesh.get("Mesh"), cache):
                continue
            try:
                x = axis(values.get("HardpointX"), 0)
                y = axis(values.get("HardpointY"), axis(flags.get("HardpointDefaultY"), 0))
                z = axis(values.get("HardpointZ"), axis(flags.get("HardpointDefaultZ"), 0))
                y += axis(values.get("HardpointOffsetY"), 0)
            except ValueError:
                continue
            right = values.get("RightSide", "false").lower() == "true"
            parts.append(Part(mesh.get("Mesh"), right, x, y, -z if right else z))
        vehicles[class_id] = parts
    if not vehicles:
        raise ValueError("No compatible stock model assets were found.")
    return vehicles


def align(number, multiple):
    return (number + multiple - 1) & -multiple


def put16(data, offset, value):
    struct.pack_into("<H", data, offset, value)


def put32(data, offset, value):
    struct.pack_into("<I", data, offset, value)


def sections(base, definitions, first_rva=None):
    """Append sections without relocating the original image, import table or image base."""
    data = bytearray(base)
    pe = pefile.PE(data=base, fast_load=True)
    header = pe.sections[-1].get_file_offset() + 40
    first_raw = min(sec.PointerToRawData for sec in pe.sections if sec.PointerToRawData)
    if header + len(definitions) * 40 > first_raw:
        raise ValueError("No header space remains for model-render sections.")
    rva = first_rva or pe.OPTIONAL_HEADER.SizeOfImage
    code = pe.OPTIONAL_HEADER.SizeOfCode
    initialized = pe.OPTIONAL_HEADER.SizeOfInitializedData
    for name, payload, flags in definitions:
        start = align(len(data), pe.OPTIONAL_HEADER.FileAlignment)
        size = align(len(payload), pe.OPTIONAL_HEADER.FileAlignment)
        struct.pack_into("<8sIIIIIIHHI", data, header, name, len(payload), rva, size, start, 0, 0, 0, 0, flags)
        data.extend(bytes(start - len(data)))
        data.extend(payload)
        data.extend(bytes(size - len(payload)))
        rva = align(rva + len(payload), pe.OPTIONAL_HEADER.SectionAlignment)
        if flags & 0x20:
            code += size
        if flags & 0x40:
            initialized += size
        header += 40
    put16(data, pe.FILE_HEADER.get_field_absolute_offset("NumberOfSections"), len(pe.sections) + len(definitions))
    put32(data, pe.OPTIONAL_HEADER.get_field_absolute_offset("SizeOfImage"), rva)
    put32(data, pe.OPTIONAL_HEADER.get_field_absolute_offset("SizeOfCode"), code)
    put32(data, pe.OPTIONAL_HEADER.get_field_absolute_offset("SizeOfInitializedData"), initialized)
    return data


def assemble(source, rva, references):
    """Resolve symbolic data RVAs after Keystone has selected instruction lengths."""
    markers = {}

    def marker(match):
        symbol = match[1]
        value = 0x13572400 + len(markers)
        markers[value] = references[symbol]
        return str(value)

    source = re.sub(r"@([a-z_]+)", marker, source)
    assembler = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
    encoding, _ = assembler.asm(source, rva, as_bytes=True)
    assembly = bytearray(encoding)
    disassembler = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    disassembler.detail = True
    patched = set()
    for instruction in disassembler.disasm(encoding, rva):
        for operand in instruction.operands:
            if operand.type != X86_OP_MEM or operand.mem.base != X86_REG_RIP or operand.mem.disp not in markers:
                continue
            displacement = operand.mem.disp
            delta = markers[displacement] - instruction.address - instruction.size
            struct.pack_into("<i", assembly, instruction.address - rva + instruction.disp_offset, delta)
            patched.add(displacement)
    if patched != set(markers):
        raise ValueError("A model-render data reference could not be resolved.")
    return assembly


RESET = """
mov qword ptr [rbp - 0x48], 0
mov dword ptr [rip + @scratch], 0
ret
"""

CAPTURE = """
movss dword ptr [rax], xmm10
movzx ecx, byte ptr [r13 + 0x60]
mov byte ptr [rax + 4], cl
mov r10, qword ptr [r13 + 0x10]
test r10, r10
jz capture_return
cmp r10, 63
ja capture_return
mov r8, r13
cmp qword ptr [r13 + 0x18], 16
jb capture_inline
mov r8, qword ptr [r13]
test r8, r8
jz capture_return
capture_inline:
lea r11, [rip + @classes]
capture_next:
cmp dword ptr [r11], 0
je capture_return
cmp dword ptr [r11], r10d
jne capture_advance
xor ecx, ecx
capture_compare:
mov r9b, byte ptr [r8 + rcx]
cmp r9b, byte ptr [r11 + rcx + 16]
jne capture_advance
inc rcx
cmp rcx, r10
jb capture_compare
lea r8, [rip + @scratch]
mov ecx, dword ptr [r8]
cmp ecx, 128
jae capture_return
inc dword ptr [r8]
imul ecx, ecx, 72
lea r8, [r8 + rcx + 16]
mov qword ptr [r8], r11
movups xmm0, xmmword ptr [r13 + 0x20]
movups xmm1, xmmword ptr [r13 + 0x30]
movups xmm2, xmmword ptr [r13 + 0x40]
movups xmm3, xmmword ptr [r13 + 0x50]
movups xmmword ptr [r8 + 0x08], xmm0
movups xmmword ptr [r8 + 0x18], xmm1
movups xmmword ptr [r8 + 0x28], xmm2
movups xmmword ptr [r8 + 0x38], xmm3
ret
capture_advance:
add r11, 80
jmp capture_next
capture_return:
ret
"""

DRAW = """
sub rsp, 0xd8
mov qword ptr [rsp + 0x40], rcx
mov qword ptr [rsp + 0x48], rdx
mov qword ptr [rsp + 0x50], r8
mov qword ptr [rsp + 0x58], r9
lea r11, [rip + @scratch]
mov r10d, dword ptr [r11]
cmp r10d, 128
ja fallback
add r11, 16
draw_search:
test r10d, r10d
jz fallback
movups xmm0, xmmword ptr [r9]
movups xmm1, xmmword ptr [r11 + 8]
pcmpeqb xmm0, xmm1
movups xmm2, xmmword ptr [r9 + 16]
movups xmm1, xmmword ptr [r11 + 24]
pcmpeqb xmm2, xmm1
pand xmm0, xmm2
movups xmm2, xmmword ptr [r9 + 32]
movups xmm1, xmmword ptr [r11 + 40]
pcmpeqb xmm2, xmm1
pand xmm0, xmm2
movups xmm2, xmmword ptr [r9 + 48]
movups xmm1, xmmword ptr [r11 + 56]
pcmpeqb xmm2, xmm1
pand xmm0, xmm2
pmovmskb eax, xmm0
cmp eax, 65535
je draw_found
add r11, 72
dec r10d
jmp draw_search
draw_found:
mov r11, qword ptr [r11]
mov eax, dword ptr [r11 + 4]
test eax, eax
jz fallback
cmp eax, 17
ja fallback
mov dword ptr [rsp + 0x60], eax
mov eax, dword ptr [r11 + 8]
lea r11, [rip + @code]
add r11, rax
mov qword ptr [rsp + 0x68], r11
mov dword ptr [rsp + 0x70], 0
draw_part:
mov rcx, qword ptr [rip + @manager]
test rcx, rcx
jz next_part
mov r11, qword ptr [rsp + 0x68]
mov eax, dword ptr [r11]
lea rdx, [rip + @code]
add rdx, rax
xor r8d, r8d
call 0x84df70
test rax, rax
jz next_part
mov qword ptr [rsp + 0x78], rax
mov r9, qword ptr [rsp + 0x58]
cmp dword ptr [rsp + 0x70], 0
je issue_draw
mov r11, qword ptr [rsp + 0x68]
movups xmm0, xmmword ptr [r9]
movups xmm1, xmmword ptr [r9 + 16]
movups xmm2, xmmword ptr [r9 + 32]
movups xmm3, xmmword ptr [r9 + 48]
movss xmm4, dword ptr [r11 + 8]
shufps xmm4, xmm4, 0
mulps xmm4, xmm0
addps xmm3, xmm4
movss xmm4, dword ptr [r11 + 12]
shufps xmm4, xmm4, 0
mulps xmm4, xmm1
addps xmm3, xmm4
movss xmm4, dword ptr [r11 + 16]
shufps xmm4, xmm4, 0
mulps xmm4, xmm2
addps xmm3, xmm4
test dword ptr [r11 + 4], 1
jz wheel_basis
mov eax, 0x80000000
movd xmm4, eax
shufps xmm4, xmm4, 0
xorps xmm0, xmm4
xorps xmm2, xmm4
wheel_basis:
movaps xmmword ptr [rsp + 0x80], xmm0
movaps xmmword ptr [rsp + 0x90], xmm1
movaps xmmword ptr [rsp + 0xa0], xmm2
movaps xmmword ptr [rsp + 0xb0], xmm3
lea r9, [rsp + 0x80]
issue_draw:
mov rcx, qword ptr [rsp + 0x40]
mov rdx, qword ptr [rsp + 0x78]
xor r8d, r8d
mov eax, dword ptr [rsp + 0x100]
mov dword ptr [rsp + 0x20], eax
mov qword ptr [rsp + 0x28], 0
mov qword ptr [rsp + 0x30], 0
call 0x8be2f0
mov rcx, qword ptr [rsp + 0x78]
dec dword ptr [rcx + 8]
jne part_drawn
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
part_drawn:
inc dword ptr [rsp + 0x70]
dec dword ptr [rsp + 0x60]
jz finish_draw
add qword ptr [rsp + 0x68], 20
jmp draw_part
next_part:
cmp dword ptr [rsp + 0x70], 0
je fallback
dec dword ptr [rsp + 0x60]
jz finish_draw
add qword ptr [rsp + 0x68], 20
jmp draw_part
finish_draw:
add rsp, 0xd8
ret
fallback:
mov rcx, qword ptr [rsp + 0x40]
mov rdx, qword ptr [rsp + 0x48]
mov r8, qword ptr [rsp + 0x50]
mov r9, qword ptr [rsp + 0x58]
add rsp, 0xd8
jmp 0x8be2f0
"""


FIXTURE = """
sub rsp, 0xd8
cmp qword ptr [rip + @multiplayer], 0
jne fixture_done
mov rax, qword ptr [rip + @view_owner]
test rax, rax
jz fixture_done
mov rcx, qword ptr [rax + 8]
test rcx, rcx
jz fixture_done
mov qword ptr [rsp + 0x40], rcx
lea rdx, [rsp + 0x50]
call 0x9540
mov rcx, qword ptr [rsp + 0x40]
movups xmm0, xmmword ptr [rcx + 0xa0]
mov eax, 0x40e00000
movd xmm1, eax
shufps xmm1, xmm1, 0
mulps xmm0, xmm1
movups xmm2, xmmword ptr [rcx + 0x80]
mov eax, 0x4019999a
movd xmm1, eax
shufps xmm1, xmm1, 0
mulps xmm2, xmm1
addps xmm0, xmm2
movups xmm2, xmmword ptr [rcx + 0xb0]
addps xmm0, xmm2
movaps xmmword ptr [rsp + 0x90], xmm0
mov dword ptr [rsp + 0x9c], 0x3f800000
xorps xmm0, xmm0
movaps xmmword ptr [rsp + 0x60], xmm0
movaps xmmword ptr [rsp + 0x70], xmm0
movaps xmmword ptr [rsp + 0x80], xmm0
mov dword ptr [rsp + 0x60], 0x3f800000
mov dword ptr [rsp + 0x74], 0x3f800000
mov dword ptr [rsp + 0x88], 0x3f800000
lea r10, [rip + @scratch]
lea r11, [rip + @fixture_class]
mov dword ptr [r10], 1
mov qword ptr [r10 + 16], r11
movaps xmm0, xmmword ptr [rsp + 0x60]
movups xmmword ptr [r10 + 24], xmm0
movaps xmm0, xmmword ptr [rsp + 0x70]
movups xmmword ptr [r10 + 40], xmm0
movaps xmm0, xmmword ptr [rsp + 0x80]
movups xmmword ptr [r10 + 56], xmm0
movaps xmm0, xmmword ptr [rsp + 0x90]
movups xmmword ptr [r10 + 72], xmm0
mov rdx, qword ptr [r14 + 0x128]
test rdx, rdx
jz fixture_done
xor r8d, r8d
lea r9, [rsp + 0x60]
mov dword ptr [rsp + 0x20], 2
mov qword ptr [rsp + 0x28], 0
mov qword ptr [rsp + 0x30], 0
call {draw:#x}
fixture_done:
add rsp, 0xd8
jmp 0x6c65e0
"""


def model_tables(vehicles):
    classes = bytearray(CLASS_SIZE * (len(vehicles) + 1))
    part_offset = CLASS_OFFSET + len(classes)
    parts = bytearray()
    names = bytearray()
    names_offset = part_offset + 20 * sum(map(len, vehicles.values()))
    paths = {}
    for index, (class_id, pieces) in enumerate(vehicles.items()):
        key = class_id.encode("ascii")
        struct.pack_into("<4I64s", classes, index * CLASS_SIZE, len(key), len(pieces), part_offset + len(parts), 0, key)
        for part in pieces:
            if part.mesh not in paths:
                paths[part.mesh] = names_offset + len(names)
                names.extend(part.mesh.encode("ascii") + b"\0")
            parts.extend(struct.pack("<IIfff", paths[part.mesh], int(part.right), part.x, part.y, part.z))
    return classes + parts + names


def patch_at(data, pe, rva, expected, replacement):
    offset = pe.get_offset_from_rva(rva)
    if len(expected) != len(replacement) or data[offset : offset + len(expected)] != expected:
        raise ValueError(f"Unexpected instruction bytes at RVA {rva:#x}.")
    data[offset : offset + len(expected)] = replacement


def call_patch(data, pe, source, target, original):
    expected = bytes.fromhex(original)
    replacement = b"\xe8" + struct.pack("<i", target - source - 5) + b"\x90" * (len(expected) - 5)
    patch_at(data, pe, source, expected, replacement)


def build(stock, vehicles, offline_fixture=False, process_slots=None, first_rva=None):
    if hashlib.sha256(stock).hexdigest() != STOCK_HASH:
        raise ValueError("This patch requires the original MudRunner.exe from Steam build 9640861.")
    pe = pefile.PE(data=stock, fast_load=True)
    table_dir = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    original_table = pe.get_data(table_dir.VirtualAddress, table_dir.Size)
    render_rva = first_rva or pe.OPTIONAL_HEADER.SizeOfImage
    table = model_tables(vehicles)
    unwind_offset = align(CLASS_OFFSET + len(table), 4)
    # UWOP_ALLOC_LARGE, code offset 7, stack size 0xd8.
    unwind = bytes((1, 7, 2, 0, 7, 1, 0x1B, 0))
    pdata_offset = unwind_offset + len(unwind)
    table_extra = 24 if offline_fixture else 12
    code_size = pdata_offset + len(original_table) + table_extra
    scratch_rva = align(render_rva + code_size, pe.OPTIONAL_HEADER.SectionAlignment)
    refs = {
        "scratch": scratch_rva,
        "classes": render_rva + CLASS_OFFSET,
        "code": render_rva,
        "manager": 0xBACF58,
    }
    reset_rva = render_rva
    capture_rva = render_rva + 0x40
    draw_rva = render_rva + 0x300
    fixture_rva = render_rva + 0x800
    reset = assemble(RESET, reset_rva, refs)
    capture = assemble(CAPTURE, capture_rva, refs)
    draw_code = DRAW
    if process_slots:
        # A retained NetTruck already has the game-rendered body and its
        # attachments. Do not draw the marker mesh over that model.
        refs["fleet_marker_ptr"] = process_slots(scratch_rva)["fleet_marker_ptr"]
        draw_code = DRAW.replace("draw_found:\n", """draw_found:
mov rax, qword ptr [rip + @fleet_marker_ptr]
test rax, rax
jz use_marker
mov qword ptr [rsp + 0x78], r11
mov rcx, qword ptr [r11]
add rcx, 16
mov rdx, r9
call rax
test eax, eax
jnz finish_draw
mov r11, qword ptr [rsp + 0x78]
use_marker:
""")
    if first_rva:
        refs["coop_options"] = process_slots(scratch_rva)["fleet_init_done"] + 4
        # A stock silhouette can reach DRAW without a matching CAPTURE entry.
        # Ask the runtime about the pose before falling back to the white mesh.
        draw_code = draw_code.replace("jz fallback\nmovups xmm0, xmmword ptr [r9]", """jnz compare_marker
mov rax, qword ptr [rip + @fleet_marker_ptr]
test rax, rax
jz fallback
xor ecx, ecx
mov rdx, r9
call rax
test eax, eax
jnz finish_draw
jmp fallback
compare_marker:
movups xmm0, xmmword ptr [r9]""")
        draw_code = draw_code.replace("use_marker:\n", "use_marker:\ntest dword ptr [rip + @coop_options], 4\njz fallback\n")
    draw = assemble(draw_code, draw_rva, refs)
    if len(reset) > 0x40 or len(capture) > 0x2C0 or len(draw) > fixture_rva - draw_rva:
        raise ValueError("Model-render routines exceed their allocated spans.")
    if draw[:7] != bytes.fromhex("4881ecd8000000"):
        raise ValueError("Model-render unwind data and prologue do not match.")
    payload = bytearray(code_size)
    payload[:len(reset)] = reset
    payload[0x40:0x40 + len(capture)] = capture
    payload[0x300:0x300 + len(draw)] = draw
    if offline_fixture:
        fixture_refs = refs | {
            "fixture_class": refs["classes"] + CLASS_SIZE * list(vehicles).index("uaz469"),
            "multiplayer": 0xBAE098,
            "view_owner": 0xBB8220,
        }
        fixture = assemble(FIXTURE.format(draw=draw_rva), fixture_rva, fixture_refs)
        if len(fixture) > CLASS_OFFSET - 0x800 or fixture[:7] != bytes.fromhex("4881ecd8000000"):
            raise ValueError("Offline fixture code and unwind data do not fit their allocated span.")
        payload[0x800:0x800 + len(fixture)] = fixture
        struct.pack_into("<III", payload, pdata_offset + len(original_table) + 12,
                         fixture_rva, fixture_rva + len(fixture), render_rva + unwind_offset)
    payload[CLASS_OFFSET:CLASS_OFFSET + len(table)] = table
    payload[unwind_offset:pdata_offset] = unwind
    payload[pdata_offset:pdata_offset + len(original_table)] = original_table
    struct.pack_into("<III", payload, pdata_offset + len(original_table),
                     draw_rva, draw_rva + len(draw), render_rva + unwind_offset)
    output = sections(stock, (
        (b".fmcode", payload, 0x60000020),
        (b".fmdata", bytes(COOP_LIGHT_STATE_OFFSET + COOP_LIGHT_STATE_SIZE), 0xC0000040),
    ), first_rva)
    put32(output, table_dir.get_field_absolute_offset("VirtualAddress"), render_rva + pdata_offset)
    put32(output, table_dir.get_field_absolute_offset("Size"), len(original_table) + table_extra)

    call_patch(output, pe, 0x6C0485, reset_rva, "48c745b800000000")
    call_patch(output, pe, 0x6C1048, capture_rva, "f3440f1110410fb64d60884804")
    call_patch(output, pe, 0x6C13D5, draw_rva, "e816cf1f00")
    if offline_fixture:
        call_patch(output, pe, 0x6BC597, fixture_rva, "e844a00000")
    patch_at(output, pe, 0x6C138F, bytes.fromhex("f30f590549043900"), bytes.fromhex("f30f590565053900"))
    patch_at(output, pe, 0x6C1397, bytes.fromhex("48c745a800000000c745b000000000"),
             bytes.fromhex("b80000803f8945a88945ac8945b090"))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="original MudRunner.exe")
    parser.add_argument("--output", type=Path, required=True, help="explicit output executable for the build")
    parser.add_argument("--offline-fixture", action="store_true", help="draw a cosmetic UAZ in the offline camera")
    args = parser.parse_args()
    source, destination = args.input.resolve(), args.output.resolve()
    game = Path(__file__).resolve().parent.parent
    if source == destination or destination == game / "MudRunner.exe":
        parser.error("Choose an output path distinct from the original executable.")
    stock = source.read_bytes()
    vehicles = class_parts(game)
    patched = build(stock, vehicles, args.offline_fixture)
    if destination.exists():
        if destination.read_bytes() != patched:
            parser.error("The destination already contains a different file.")
    else:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=destination.name + ".", delete=False) as handle:
            path = Path(handle.name)
            try:
                handle.write(patched)
            except BaseException:
                handle.close()
                path.unlink(missing_ok=True)
                raise
        try:
            os.rename(path, destination)
        finally:
            path.unlink(missing_ok=True)
    wheel_vehicles = sum(len(parts) > 1 for parts in vehicles.values())
    print(f"Built {destination}")
    print(f"Models: {len(vehicles)}, with stock wheels: {wheel_vehicles}")
    print("SHA256:", hashlib.sha256(patched).hexdigest().upper())


if __name__ == "__main__":
    main()
