#!/usr/bin/env python3
"""Exercise the actual render patch machine instructions with stub engine calls."""

import argparse
from pathlib import Path
import struct

import pefile
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, Uc
from unicorn.x86_const import (
    UC_X86_REG_R13, UC_X86_REG_R14, UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RAX,
    UC_X86_REG_RBP, UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSP,
    UC_X86_REG_XMM10,
)

from FullModels import build, class_parts


BASE = 0x140000000
HEAP = 0x20000000
STACK = HEAP + 0xF000
STOP = HEAP + 0xE000
CONTEXT = HEAP + 0x100
RECORD = HEAP + 0x400
QUEUE_ENTRY = HEAP + 0x600
PLACEHOLDER = HEAP + 0x900
MESHES = HEAP + 0x1000
MARKER_CALL = BASE + 0x8BE2F0
LOAD_CALL = BASE + 0x84DF70


class Fixture:
    def __init__(self, image):
        pe = pefile.PE(data=bytes(image), fast_load=True)
        code = next(section for section in pe.sections if section.Name.strip(b"\0") == b".fmcode")
        scratch = next(section for section in pe.sections if section.Name.strip(b"\0") == b".fmdata")
        self.code = BASE + code.VirtualAddress
        self.scratch = BASE + scratch.VirtualAddress
        self.calls = []
        self.draws = []
        self.handles = {}
        self.missing = set()
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        self.uc.mem_map(BASE, pe.OPTIONAL_HEADER.SizeOfImage)
        for section in pe.sections:
            self.uc.mem_write(BASE + section.VirtualAddress, section.get_data())
        self.uc.mem_map(HEAP, 0x10000)
        self.write(HEAP + 0x39, b"\xc3")
        for address in (MARKER_CALL, LOAD_CALL):
            self.write(address, b"\xc3")
            self.uc.hook_add(UC_HOOK_CODE, self.engine, begin=address, end=address)
        self.write(BASE + 0xBACF58, struct.pack("<Q", CONTEXT))

    def read(self, address, size):
        return bytes(self.uc.mem_read(address, size))

    def write(self, address, data):
        self.uc.mem_write(address, data)

    def reg(self, name):
        return self.uc.reg_read(name)

    def set(self, name, value):
        self.uc.reg_write(name, value)

    def qword(self, address):
        return struct.unpack("<Q", self.read(address, 8))[0]

    def engine(self, uc, address, size, data):
        del uc, size, data
        assert self.reg(UC_X86_REG_RSP) % 16 == 8
        assert self.reg(UC_X86_REG_RCX) == CONTEXT
        if address == LOAD_CALL:
            pointer = self.reg(UC_X86_REG_RDX)
            path = self.read(pointer, 128).split(b"\0")[0].decode("ascii")
            self.calls.append(path)
            if path in self.missing:
                self.set(UC_X86_REG_RAX, 0)
                return
            if path not in self.handles:
                handle = MESHES + 0x100 * len(self.handles)
                self.handles[path] = handle
                self.write(handle + 8, struct.pack("<I", 1))
            handle = self.handles[path]
            count = struct.unpack("<I", self.read(handle + 8, 4))[0]
            assert count == 1
            self.write(handle + 8, struct.pack("<I", count + 1))
            self.set(UC_X86_REG_RAX, handle)
        else:
            rsp = self.reg(UC_X86_REG_RSP)
            self.draws.append((
                self.reg(UC_X86_REG_RDX),
                self.reg(UC_X86_REG_R8),
                struct.unpack("<16f", self.read(self.reg(UC_X86_REG_R9), 64)),
                self.qword(rsp + 0x28),
                self.qword(rsp + 0x30),
                self.qword(rsp + 0x38),
            ))

    def invoke(self, address):
        self.set(UC_X86_REG_RSP, STACK - 8)
        self.write(STACK - 8, struct.pack("<Q", STOP))
        self.uc.emu_start(address, STOP, count=200000)
        assert self.reg(UC_X86_REG_RIP) == STOP
        assert self.reg(UC_X86_REG_RSP) == STACK

    def reset(self):
        self.set(UC_X86_REG_RBP, HEAP + 0x380)
        self.write(HEAP + 0x380 - 0x48, bytes([0xFF] * 8))
        self.invoke(self.code)
        assert self.read(HEAP + 0x380 - 0x48, 8) == bytes(8)
        assert self.read(self.scratch, 4) == bytes(4)

    def capture(self, identifier, transform):
        name = identifier.encode("ascii")
        self.write(RECORD, bytes(104))
        if len(name) < 16:
            self.write(RECORD, name)
            self.write(RECORD + 0x10, struct.pack("<QQ", len(name), 15))
        else:
            self.write(HEAP + 0x800, name + b"\0")
            self.write(RECORD, struct.pack("<QQQQ", HEAP + 0x800, 0, len(name), len(name)))
        self.write(RECORD + 0x20, struct.pack("<16f", *transform))
        self.set(UC_X86_REG_R13, RECORD)
        self.set(UC_X86_REG_RAX, QUEUE_ENTRY)
        self.set(UC_X86_REG_RDX, QUEUE_ENTRY)
        self.set(UC_X86_REG_XMM10, 0x41500000)
        self.invoke(self.code + 0x40)
        assert self.read(QUEUE_ENTRY, 5) == b"\0\0\x50\x41\0"
        assert self.reg(UC_X86_REG_RAX) == QUEUE_ENTRY
        assert self.reg(UC_X86_REG_RDX) == QUEUE_ENTRY
        assert self.reg(UC_X86_REG_R13) == RECORD

    def draw(self, transform):
        self.set(UC_X86_REG_RCX, CONTEXT)
        self.set(UC_X86_REG_RDX, PLACEHOLDER)
        self.set(UC_X86_REG_R8, 0)
        self.set(UC_X86_REG_R9, QUEUE_ENTRY + 8)
        self.write(QUEUE_ENTRY + 8, struct.pack("<16f", *transform))
        self.write(STACK + 0x20, struct.pack("<QQQ", 2, 0xABCD, 0xDEAD))
        self.invoke(self.code + 0x300)


def verify(game, built, verify_fixture):
    models = class_parts(game)
    stock = (game / "MudRunner.exe").read_bytes()
    fixture = Fixture(built.read_bytes() if built is not None else build(stock, models))
    transform = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 9, 10, 11, 1)
    fixture.reset()
    fixture.capture("uaz469", transform)
    fixture.draw(transform)
    assert fixture.calls == [part.mesh for part in models["uaz469"]]
    assert len(fixture.draws) == 5
    expected_body = (fixture.handles[models["uaz469"][0].mesh], 0, transform, 2, 0, 0)
    assert fixture.draws[0] == expected_body
    for draw, part in zip(fixture.draws[1:], models["uaz469"][1:], strict=True):
        assert draw[2][0] == (-1 if part.right else 1)
        expected_position = (transform[12] + part.x, transform[13] + part.y, transform[14] + part.z)
        assert all(abs(a - b) < 0.00001 for a, b in zip(draw[2][12:15], expected_position, strict=True))
        assert draw[3:] == (2, 0, 0)
    assert all(fixture.read(handle + 8, 4) == b"\1\0\0\0" for handle in fixture.handles.values())
    print("Verified known body, four stock wheel placements, normal material, and balanced borrowed references.")

    fixture.reset()
    fixture.calls.clear()
    fixture.draws.clear()
    fixture.capture("uaz468", transform)
    fixture.draw(transform)
    assert not fixture.calls and fixture.draws == [(PLACEHOLDER, 0, transform, 2, 0xABCD, 0xDEAD)]
    print("Verified same-length unknown identifier keeps the stock silhouette and material callback.")

    long_id = next(key for key in models if len(key) >= 16)
    fixture.reset()
    fixture.calls.clear()
    fixture.draws.clear()
    fixture.capture(long_id, transform)
    fixture.missing.add(models[long_id][0].mesh)
    fixture.draw(transform)
    assert fixture.calls == [models[long_id][0].mesh]
    assert fixture.draws == [(PLACEHOLDER, 0, transform, 2, 0xABCD, 0xDEAD)]
    print("Verified long engine string layout and mesh-load failure fallback.")

    fixture.reset()
    fixture.write(fixture.scratch, struct.pack("<I", 128))
    fixture.capture("uaz469", transform)
    assert fixture.read(fixture.scratch, 4) == struct.pack("<I", 128)
    print("Verified queue limit rejects further captures without advancing.")

    if verify_fixture:
        offline = Fixture(build(stock, models, offline_fixture=True))
        offline.write(BASE + 0x9540, b"\xc3")
        offline.write(BASE + 0x6C65E0, b"\xc3")
        inverse_view = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 9, 10, 11, 1)
        offline.write(CONTEXT + 0x80, struct.pack("<16f", *inverse_view))
        offline.write(BASE + 0xBB8220, struct.pack("<Q", HEAP + 0xA00))
        offline.write(HEAP + 0xA08, struct.pack("<Q", CONTEXT))
        offline.write(HEAP + 0xB00 + 0x128, struct.pack("<Q", PLACEHOLDER))
        offline.set(UC_X86_REG_R14, HEAP + 0xB00)
        offline.invoke(offline.code + 0x800)
        assert len(offline.draws) == 5
        x, y, z = offline.draws[0][2][12:15]
        assert abs(x - 11.4) < 0.00001 and y == 10 and z == 18
        offline.write(BASE + 0xBAE098, struct.pack("<Q", HEAP + 0xB00))
        offline.invoke(offline.code + 0x800)
        assert len(offline.draws) == 5
        print("Verified offline camera placement and fixture suppression when the network context exists.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--image", type=Path, help="verify thunks in an existing native or combined executable")
    parser.add_argument("--verify-fixture", action="store_true", help="also emulate the separate offline fixture build")
    args = parser.parse_args()
    verify(args.game, args.image, args.verify_fixture)
