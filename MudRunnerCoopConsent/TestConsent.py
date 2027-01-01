"""Verify the patched UI branches with mocked Win32 I/O and native Yes callbacks."""

import struct
from pathlib import Path

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, Uc
from unicorn.x86_const import (
    UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_R10, UC_X86_REG_R12, UC_X86_REG_RAX, UC_X86_REG_RBP,
    UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSP,
)

from BuildConsent import ACTION_SITES, API, PERMIT_NAME, SECTION, STEAM_FRIENDS, STEAM_MANAGER, STOCK, build_image


PEER = 0x0110000100019876
LOBBY = 0x0184000011987654
NOW = 140000000000000000
SCRATCH = 0x10000000
STACK = SCRATCH + 0x3000
MANAGER = SCRATCH + 0x100
FRIENDS = SCRATCH + 0x300
FRIENDS_VTABLE = SCRATCH + 0x400
NAME_FUNCTION = SCRATCH + 0x500
PERSONA = SCRATCH + 0x600
FILE = 0x100


def u64(data):
    return struct.pack("<Q", data)


def permit(lobby=LOBBY, peer=PEER, actions=3, expiry=NOW + 10000000, magic=b"MRCONS01"):
    return struct.pack("<8sQQQQ", magic, lobby, peer, actions, expiry)


def emulate(pe, request, effective, file, *, lobby=LOBBY, peer=PEER, size_ok=True, read_ok=True, short=False):
    action, site, peer_offset, expected_yes, skip, original = request
    look_up_continue = site + len(bytes.fromhex(original))
    image = pe.get_memory_mapped_image()
    base = pe.OPTIONAL_HEADER.ImageBase
    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    uc.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
    uc.mem_write(base, image)
    uc.mem_map(SCRATCH, 0x4000)
    uc.mem_write(FRIENDS, u64(FRIENDS_VTABLE))
    uc.mem_write(FRIENDS_VTABLE + 0x38, u64(NAME_FUNCTION))
    uc.mem_write(PERSONA, b"Trusted player\x00")
    uc.mem_write(base + STEAM_MANAGER, u64(MANAGER) if lobby is not None else u64(0))
    uc.mem_write(MANAGER + 0xF0, u64(lobby or 0))
    uc.mem_write(STACK + peer_offset, u64(peer))
    uc.reg_write(UC_X86_REG_RSP, STACK)
    uc.reg_write(UC_X86_REG_RBP, SCRATCH + 0x1000)
    uc.mem_write(SCRATCH + 0x1208, struct.pack("<I", 2))
    r12 = 2 if action == 1 else 0
    uc.reg_write(UC_X86_REG_R12, r12)

    calls = []
    branches = []
    opened = False

    def reg(register):
        return uc.reg_read(register)

    def read(address, size):
        return int.from_bytes(uc.mem_read(address, size), "little")

    def native_return(rax):
        rsp = reg(UC_X86_REG_RSP)
        assert rsp % 16 == 8
        uc.reg_write(UC_X86_REG_RIP, read(rsp, 8))
        uc.reg_write(UC_X86_REG_RSP, rsp + 8)
        uc.reg_write(UC_X86_REG_RAX, rax)
        for register in (UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_R10):
            uc.reg_write(register, 0xFF)

    api_names = {}
    for index, (name, iat) in enumerate(API.items()):
        function = SCRATCH + 0x800 + index * 0x100
        uc.mem_write(base + iat, u64(function))
        api_names[function] = name

    def hook(uc, address, size, data):
        nonlocal opened
        rva = address - base
        if rva in (look_up_continue, skip):
            branches.append((rva, reg(UC_X86_REG_RAX), reg(UC_X86_REG_R10)))
            uc.emu_stop()
        elif rva == STEAM_FRIENDS:
            calls.append("steam_friends")
            native_return(FRIENDS)
        elif address == NAME_FUNCTION:
            assert reg(UC_X86_REG_RCX) == FRIENDS and reg(UC_X86_REG_RDX) == peer
            calls.append("persona")
            native_return(PERSONA)
        elif rva == expected_yes:
            assert reg(UC_X86_REG_RCX) == 1 and reg(UC_X86_REG_RDX) == 2
            calls.append("yes")
            native_return(0)
        elif address in api_names:
            name = api_names[address]
            rcx = reg(UC_X86_REG_RCX)
            rdx = reg(UC_X86_REG_RDX)
            calls.append(name)
            if name == "open":
                assert uc.mem_read(rcx, len(PERMIT_NAME) * 2 + 2).decode("utf-16le") == PERMIT_NAME + "\0"
                assert rdx == 0x80000000 and reg(UC_X86_REG_R8) == 5 and not opened
                assert read(reg(UC_X86_REG_RSP) + 0x28, 8) == 3
                opened = file is not None
                native_return(FILE if opened else 0xFFFFFFFFFFFFFFFF)
            elif name == "size":
                assert opened and rcx == FILE
                uc.mem_write(rdx, u64(len(file)))
                native_return(int(size_ok))
            elif name == "read":
                assert opened and rcx == FILE and reg(UC_X86_REG_R8) == 40
                portion = file[:-1] if short else file
                uc.mem_write(rdx, portion)
                uc.mem_write(reg(UC_X86_REG_R9), struct.pack("<I", len(portion)))
                native_return(int(read_ok))
            elif name == "close":
                assert opened and rcx == FILE
                opened = False
                native_return(1)
            else:
                uc.mem_write(rcx, u64(NOW))
                native_return(0)

    uc.hook_add(UC_HOOK_CODE, hook)
    uc.emu_start(base + site, 0, count=1000)
    assert reg(UC_X86_REG_RSP) == STACK and reg(UC_X86_REG_R12) == r12
    assert not opened and len(branches) == 1
    if effective:
        assert branches[0] == (skip, 0, 1)
        assert calls[-1] == "yes" and calls.count("yes") == 1 and "persona" not in calls
    else:
        assert branches[0] == (look_up_continue, PERSONA, 0)
        assert calls[-2:] == ["steam_friends", "persona"] and "yes" not in calls


def main():
    stock = Path(STOCK).read_bytes()
    pe = pefile.PE(data=bytes(build_image(stock, stock)), fast_load=True)
    assert pe.sections[-1].Name.rstrip(b"\0") == SECTION
    runtime = pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    original = pefile.PE(data=stock, fast_load=True).OPTIONAL_HEADER.DATA_DIRECTORY[3]
    assert runtime.Size == original.Size + 3 * 12
    cases = 0
    for request in ACTION_SITES:
        action = request[0]
        for file, effective, kwargs in (
            (permit(), True, {}),
            (permit(actions=action), True, {}),
            (permit(actions=3 ^ action), False, {}),
            (None, False, {}),
            (permit(peer=PEER + 1), False, {}),
            (permit(lobby=LOBBY + 1), False, {}),
            (permit(), False, {"lobby": None}),
            (permit(), False, {"lobby": 0}),
            (permit(peer=1), False, {"peer": 1}),
            (permit(expiry=NOW), False, {}),
            (permit(expiry=NOW - 1), False, {}),
            (permit(expiry=NOW + 144000000000), True, {}),
            (permit(expiry=NOW + 144000000001), False, {}),
            (permit(magic=b"INVALID!"), False, {}),
            (permit(actions=0), False, {}),
            (permit(actions=0x100000003), False, {}),
            (permit()[:-1], False, {}),
            (permit() + b"x", False, {}),
            (permit(), False, {"size_ok": False}),
            (permit(), False, {"read_ok": False}),
            (permit(), False, {"short": True}),
        ):
            emulate(pe, request, effective, file, **kwargs)
            cases += 1
    print(f"{cases} native UI branch cases passed")


if __name__ == "__main__":
    main()
