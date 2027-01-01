"""Build a separate MudRunner EXE for scoped, local consent to stock Steam co-op prompts."""

import argparse
import hashlib
import os
import struct
import tempfile
from pathlib import Path

import capstone
import keystone
import pefile
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP


ROOT = Path(__file__).resolve().parent.parent
STOCK = ROOT / "MudRunner.exe"
STOCK_SHA256 = "D030802772C9148A2E986ABD99DE94EDA47B8BA92B94EE44CEE8503CFEFBD926"
OUTPUT = ROOT / "MudRunner.964086102.exe"
SECTION = b".mrcnsnt"
PERMIT_NAME = "MudRunnerCoopConsent\\active-permit.bin"
PERMIT_MAGIC = int.from_bytes(b"MRCONS01", "little")
PERMIT_SIZE = 40
MAX_PEERS = 3
GUARD_STACK = 0xF8
STEAM_MANAGER = 0xBAE098
STEAM_FRIENDS = 0x13780
ACTION_SITES = (
    # action, dialog name lookup range, caller's peer stack offset, Yes callback, skip-dialog continuation
    (1, 0x6D8628, 0x58, 0x6BA9E0, 0x6D882B, "E853B193FF4C8B00488B542458488BC841FF5038"),
    (2, 0x6D8FD2, 0x78, 0x6BA820, 0x6D9128, "E8A9A793FF4C8B00488B542478488BC841FF5038"),
)
API = {
    "open": 0x994490,
    "size": 0x9944A0,
    "read": 0x994488,
    "close": 0x994678,
    "now": 0x994560,
}


def align(value, alignment):
    return (value + alignment - 1) & -alignment


def sha256(data):
    return hashlib.sha256(data).hexdigest().upper()


def assemble(source, rva, targets=None):
    targets = targets or {}
    lookup = {}
    for index, (label, target) in enumerate(targets.items()):
        marker = 0x12345000 + index * 0x100
        token = f"RIP_{label.upper()}"
        if token not in source:
            raise ValueError(f"Unused address: {label}")
        source = source.replace(token, f"rip + {marker:#x}")
        lookup[marker] = target

    assembler = keystone.Ks(keystone.KS_ARCH_X86, keystone.KS_MODE_64)
    encoded, _ = assembler.asm(source, addr=rva)
    code = bytearray(encoded)
    disassembler = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    disassembler.detail = True
    seen = set()
    for instruction in disassembler.disasm(code, rva):
        for operand in instruction.operands:
            if operand.type != X86_OP_MEM or operand.mem.base != X86_REG_RIP:
                continue
            marker = operand.mem.disp
            if marker not in lookup or instruction.disp_size != 4:
                raise ValueError("Unexpected RIP-relative operand in generated machine code")
            displacement = lookup[marker] - (instruction.address + instruction.size)
            offset = instruction.address - rva + instruction.disp_offset
            struct.pack_into("<i", code, offset, displacement)
            seen.add(marker)
    if seen != set(lookup):
        raise ValueError("Missing RIP-relative reference in generated machine code")
    return bytes(code)


def build_guard(rva, permit_name_rva):
    # Windows x64 outgoing arguments end at 0x38. Up to three existing-format
    # permits follow at 0x40, then the file parameters and scratch fields.
    return assemble(
        f"""
        sub rsp, {GUARD_STACK:#x}
        mov qword ptr [rsp + 0xd0], rcx
        mov dword ptr [rsp + 0xd8], edx
        lea rcx, [RIP_PERMIT]
        mov edx, 0x80000000
        mov r8d, 5
        xor r9d, r9d
        mov qword ptr [rsp + 0x20], 3
        mov qword ptr [rsp + 0x28], 0x80
        mov qword ptr [rsp + 0x30], 0
        call qword ptr [RIP_OPEN]
        cmp rax, -1
        je denied
        mov qword ptr [rsp + 0xc8], rax
        mov rcx, rax
        lea rdx, [rsp + 0xb8]
        call qword ptr [RIP_SIZE]
        test eax, eax
        jz close_denied
        mov rax, qword ptr [rsp + 0xb8]
        cmp rax, {PERMIT_SIZE}
        je read_permits
        cmp rax, {PERMIT_SIZE * 2}
        je read_permits
        cmp rax, {PERMIT_SIZE * MAX_PEERS}
        jne close_denied
        read_permits:
        mov rcx, qword ptr [rsp + 0xc8]
        lea rdx, [rsp + 0x40]
        mov r8d, eax
        lea r9, [rsp + 0xc0]
        mov qword ptr [rsp + 0x20], 0
        call qword ptr [RIP_READ]
        test eax, eax
        jz close_denied
        mov eax, dword ptr [rsp + 0xb8]
        cmp dword ptr [rsp + 0xc0], eax
        jne close_denied
        mov rcx, qword ptr [rsp + 0xc8]
        call qword ptr [RIP_CLOSE]
        mov rcx, qword ptr [RIP_MANAGER]
        test rcx, rcx
        jz denied
        mov rdx, qword ptr [rcx + 0xf0]
        test rdx, rdx
        jz denied
        mov r10, qword ptr [rsp + 0xd0]
        mov rax, r10
        test eax, eax
        jz denied
        shr rax, 32
        cmp eax, 0x01100001
        jne denied
        lea r11, [rsp + 0x40]
        mov r9d, dword ptr [rsp + 0xb8]
        add r9, r11
        movabs r8, {PERMIT_MAGIC:#x}
        find_peer:
        cmp qword ptr [r11], r8
        jne next_peer
        cmp qword ptr [r11 + 8], rdx
        jne next_peer
        cmp qword ptr [r11 + 0x10], r10
        jne next_peer
        mov rax, qword ptr [r11 + 0x18]
        cmp rax, 7
        ja next_peer
        test eax, dword ptr [rsp + 0xd8]
        jz next_peer
        mov rax, qword ptr [r11 + 0x20]
        mov qword ptr [rsp + 0xe8], rax
        lea rcx, [rsp + 0xe0]
        call qword ptr [RIP_NOW]
        mov rax, qword ptr [rsp + 0xe8]
        sub rax, qword ptr [rsp + 0xe0]
        jbe denied
        movabs rcx, 144000000000
        cmp rax, rcx
        ja denied
        mov eax, 1
        jmp done
        next_peer:
        add r11, {PERMIT_SIZE}
        cmp r11, r9
        jb find_peer
        jmp denied
        close_denied:
        mov rcx, qword ptr [rsp + 0xc8]
        call qword ptr [RIP_CLOSE]
        denied:
        xor eax, eax
        done:
        add rsp, {GUARD_STACK:#x}
        ret
        """,
        rva,
        {**API, "permit": permit_name_rva, "manager": STEAM_MANAGER},
    )


def build_wrapper(rva, guard, action, original_peer, confirm):
    frame_peer = original_peer + 8 + 0x28
    slot = "r12d" if action == 1 else "dword ptr [rbp + 0x208]"
    return assemble(
        f"""
        sub rsp, 0x28
        mov rcx, qword ptr [rsp + {frame_peer:#x}]
        mov edx, {action}
        call {guard:#x}
        test eax, eax
        jz show_dialog
        mov ecx, 1
        mov edx, {slot}
        call {confirm:#x}
        mov r10d, 1
        jmp done
        show_dialog:
        call {STEAM_FRIENDS:#x}
        mov r8, qword ptr [rax]
        mov rdx, qword ptr [rsp + {frame_peer:#x}]
        mov rcx, rax
        call qword ptr [r8 + 0x38]
        xor r10d, r10d
        done:
        add rsp, 0x28
        ret
        """,
        rva,
    )


def preserve_unwind(pe, section_payload, base, runtime_functions):
    entries = bytearray()
    for begin, end, extra in runtime_functions:
        payload_offset = align(len(section_payload), 4)
        section_payload.extend(b"\0" * (payload_offset - len(section_payload)))
        # UNWIND_INFO for the single stack allocation in the entry prologue.
        if extra == 0x28:
            section_payload.extend(bytes.fromhex("01 04 01 00 04 42 00 00"))
        else:
            section_payload.extend(bytes.fromhex("01 07 02 00 07 01") + struct.pack("<H", extra // 8))
        entries.extend(struct.pack("<III", begin, end, base + payload_offset))

    directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    original = pe.get_data(directory.VirtualAddress, directory.Size)
    if not original or len(original) != directory.Size or len(original) % 12:
        raise ValueError("Invalid x64 exception directory")
    if base <= struct.unpack_from("<I", original, len(original) - 12)[0]:
        raise ValueError("Cannot append sorted runtime function entries")
    table_rva = base + len(section_payload)
    section_payload.extend(original)
    section_payload.extend(entries)
    return directory.get_file_offset(), table_rva, len(original) + len(entries)


def build_image(image, stock, consent_slot=None):
    pe = pefile.PE(data=image, fast_load=True)
    canonical = pefile.PE(data=stock, fast_load=True)
    header = pe.OPTIONAL_HEADER
    if pe.FILE_HEADER.Machine != 0x8664 or header.Magic != 0x20B:
        raise ValueError("Expected Windows x64 PE")
    if header.DATA_DIRECTORY[4].Size:
        raise ValueError("Expected an unsigned input image")
    if any(section.Name.rstrip(b"\0") == SECTION for section in pe.sections):
        raise ValueError("Consent patch section already exists")
    new_header = pe.sections[-1].get_file_offset() + 40
    if new_header + 40 > header.SizeOfHeaders or any(image[new_header : new_header + 40]):
        raise ValueError("No unused PE section header slot")
    base = align(header.SizeOfImage, header.SectionAlignment)
    guard = base + 0x100
    permit_name = base + 0x400
    code = bytearray()
    runtime = []
    staged = bytearray(image)
    for index, (action, site, peer, callback, skip, expected_hex) in enumerate(ACTION_SITES):
        wanted = bytes.fromhex(expected_hex)
        block_start = 0x6D85B0 if action == 1 else 0x6D8EE0
        block_end = 0x6D883F if action == 1 else 0x6D92BF
        if pe.get_data(block_start, block_end - block_start) != canonical.get_data(
            block_start, block_end - block_start
        ):
            raise ValueError(f"Unexpected dialog path around RVA {site:#x}")
        if pe.get_data(site, len(wanted)) != wanted:
            raise ValueError(f"Unexpected instructions at RVA {site:#x}")
        offset = index * 0x80
        code.extend(b"\0" * (offset - len(code)))
        wrapper = build_wrapper(base + offset, guard, action, peer, callback)
        if len(wrapper) > 0x80:
            raise ValueError("Consent wrapper exceeds its slot")
        code.extend(wrapper)
        runtime.append((base + offset, base + len(code), 0x28))

        # The wrapper performs the stock name lookup on denial. A separate volatile flag chooses
        # the exact stock loop continuation only after the stock Yes callback returns.
        replacement = b"\xe8" + struct.pack("<i", base + offset - (site + 5))
        replacement += b"\x45\x85\xd2\x0f\x85" + struct.pack("<i", skip - (site + 14))
        replacement += b"\x90" * (len(wanted) - len(replacement))
        start = pe.get_offset_from_rva(site)
        staged[start : start + len(wanted)] = replacement

    code.extend(b"\0" * (guard - base - len(code)))
    if consent_slot is None:
        code.extend(build_guard(guard, permit_name))
        runtime.append((guard, base + len(code), GUARD_STACK))
        if len(code) > permit_name - base:
            raise ValueError("Consent guard overlaps its path data")
        code.extend(b"\0" * (permit_name - base - len(code)))
        code.extend(PERMIT_NAME.encode("utf-16le") + b"\0\0")
    else:
        # A leaf tail call. The game passes the authenticated sender and action,
        # and a missing runtime follows the original dialog path.
        code.extend(assemble("""
            mov rax, qword ptr [RIP_SLOT]
            test rax, rax
            jz dialog
            jmp rax
            dialog:
            xor eax, eax
            ret
        """, guard, {"slot": consent_slot}))
    directory_offset, exception_rva, exception_size = preserve_unwind(pe, code, base, runtime)

    raw_offset = align(len(image), header.FileAlignment)
    raw_size = align(len(code), header.FileAlignment)
    struct.pack_into(
        "<8sIIIIIIHHI", staged, new_header, SECTION, len(code), base, raw_size, raw_offset,
        0, 0, 0, 0, 0x60000020,
    )
    struct.pack_into("<H", staged, pe.FILE_HEADER.get_field_absolute_offset("NumberOfSections"), len(pe.sections) + 1)
    struct.pack_into(
        "<I", staged, header.get_field_absolute_offset("SizeOfImage"),
        align(base + len(code), header.SectionAlignment),
    )
    struct.pack_into("<I", staged, header.get_field_absolute_offset("SizeOfCode"), header.SizeOfCode + raw_size)
    struct.pack_into("<II", staged, directory_offset, exception_rva, exception_size)
    staged.extend(b"\0" * (raw_offset - len(staged)))
    staged.extend(code)
    staged.extend(b"\0" * (raw_size - len(code)))
    return staged


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
        temp = Path(handle.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=STOCK)
    parser.add_argument("--expected-input-sha256")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    try:
        source = args.input.resolve(strict=True)
        destination = args.output.resolve()
        if destination.suffix.lower() != ".exe" or destination in (STOCK.resolve(), source):
            raise ValueError("Choose a separate EXE output path")
        stock = STOCK.read_bytes()
        if sha256(stock) != STOCK_SHA256:
            raise ValueError("This patch requires the verified stock Steam build 9640861")
        incoming = stock if source == STOCK.resolve() else source.read_bytes()
        expected = args.expected_input_sha256 or STOCK_SHA256
        if sha256(incoming) != expected.upper():
            raise ValueError("Input image differs from the intended hash")
        final = build_image(incoming, stock)
        digest = sha256(final)
        if destination.exists() and sha256(destination.read_bytes()) != digest:
            raise ValueError(f"Output contains a different image: {destination}")
        if not destination.exists():
            write_atomic(destination, final)
        write_atomic(Path(str(destination) + ".coop-consent.sha256"), (digest + "\n").encode("ascii"))
        print(f"Built {destination}")
        print(digest)
    except (OSError, ValueError, pefile.PEFormatError, keystone.KsError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
