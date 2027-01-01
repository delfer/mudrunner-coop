"""Exercise the stock Functions second click for local physical targets.

Run with an offline Steam 9640861 image. The native truck lookup and argument
setup run unchanged. Separately exercise native distance, wake and link
checks with synthetic bodies. Stop before allocating a physics constraint.
"""
from pathlib import Path
import struct
import sys

import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RSP, UC_X86_REG_RIP, UC_X86_REG_R13,
    UC_X86_REG_R14, UC_X86_REG_R15, UC_X86_REG_RSI, UC_X86_REG_RDI,
    UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9)


def check(image):
    u = Uc(UC_ARCH_X86, UC_MODE_64)
    u.mem_map(0, 0x2000000)
    u.mem_write(0, image)
    sp, source, target, points, vec, items = range(0x1900000, 0x1960000, 0x10000)

    def put(addr, fmt, *values):
        u.mem_write(addr, struct.pack('<' + fmt, *values))

    def get(addr, fmt='Q'):
        return struct.unpack('<' + fmt, u.mem_read(addr, struct.calcsize('<' + fmt)))[0]

    for truck, ident in ((source, 127), (target, 145)):
        put(truck + 0x10, 'Q', truck + 0x1000)
        put(truck + 0x1050, 'H', ident)
    put(vec, 'QQQ', items, items + 16, items + 16)
    put(items, 'QQ', source, target)
    for offset, ident, socket, bone, x in ((0, 127, 2, 0x1234, 1.), (64, 145, 7, 0x5678, -2.)):
        put(points + offset, 'HHIQ', ident, socket, 0, bone)
        put(points + offset + 0x1c, 'fff', x, 3., 4.)
    # Stub only the stock peer request sender. A physical target clears
    # pending requests, while a network point sends one request to its peer.
    sent = []
    def record(uc, addr, size, data):
        sent.append((uc.reg_read(UC_X86_REG_RDX), uc.reg_read(UC_X86_REG_R8)))
    u.mem_write(0x797a00, b'\xc3')
    u.hook_add(UC_HOOK_CODE, record, begin=0x797a00, end=0x797a00)
    put(0xbae098, 'Q', 1)

    # 257 and 827 were the mirror and fuel trailer in the two-client test.
    # A missing target with the same low byte must never pick the other rig.
    for physical, peer, ident, stop in (
        (145, -1, 145, 0x8a5890), (145, -1, 29, 0x6e1d62), (145, 1, 145, 0x6e1d62),
        (257, -1, 257, 0x8a5890), (827, -1, 827, 0x8a5890),
        (257, -1, 1, 0x6e1d62), (827, -1, 59, 0x6e1d62),
    ):
        sent.clear()
        put(target + 0x1050, 'H', physical)
        put(points + 64, 'H', ident)
        put(points + 64 + 0x38, 'i', peer)
        for reg, value in ((UC_X86_REG_RSP, sp), (UC_X86_REG_R13, points),
                           (UC_X86_REG_R14, points + 64), (UC_X86_REG_R15, vec),
                           (UC_X86_REG_RDI, 0), (UC_X86_REG_RSI, source)):
            u.reg_write(reg, value)
        u.emu_start(0x6e1ac9, stop, count=500)
        assert u.reg_read(UC_X86_REG_RIP) == stop
        assert sent == [(i, 7 if i == peer else 0xffff) for i in range(3)]
        if stop == 0x8a5890:
            assert u.reg_read(UC_X86_REG_RCX) == source
            assert u.reg_read(UC_X86_REG_RDX) == 2 and u.reg_read(UC_X86_REG_R8) == 0x1234
            assert get(u.reg_read(UC_X86_REG_R9), 'f') == 1.
            assert get(sp + 0x20) == target and get(sp + 0x28, 'H') == 7
            assert get(sp + 0x30) == 0x5678 and get(sp + 0x38) == 0
            assert get(get(sp + 0x40), 'f') == -2.
    print('PASS: Functions physical target ID and sockets, 16-bit mirror and trailer IDs, missing ID, remote negotiation')

    # Resume after the engine computes the distance between its two sockets.
    # The body wake operation is supplied by the physics engine.
    from unicorn.x86_const import (UC_X86_REG_RBP, UC_X86_REG_XMM6)
    wake = []
    u.mem_write(0x8963b0, b'\xc3')
    u.hook_add(UC_HOOK_CODE, lambda uc, *_: wake.append(uc.reg_read(UC_X86_REG_RCX)),
               begin=0x8963b0, end=0x8963b0)
    frame, first, second, cart = range(0x1960000, 0x19a0000, 0x10000)
    for distance, joint, awake in ((4., 0, 0), (4., 0x618, 0), (4., 0x620, 1), (12., 0, 0)):
        wake.clear()
        put(frame + 0xa8, 'f', 10.)
        put(target + 0x18, 'Q', target + 0x2000)
        put(target + 0x204c, 'B', 1)
        put(target + 0x20, 'I', awake)
        put(target + 0x618, 'QQ', 0, 0)
        if joint:
            put(target + joint, 'Q', cart)
        for truck in (source, target):
            put(truck + 0x6d8, 'Q', 0)
        for body in (first, second):
            put(body + 0x10, 'Q', 1)
        for reg, value in ((UC_X86_REG_RSP, sp), (UC_X86_REG_RBP, frame),
                           (UC_X86_REG_RSI, source), (UC_X86_REG_RDI, target),
                           (UC_X86_REG_R14, first), (UC_X86_REG_R15, second),
                           (UC_X86_REG_XMM6, struct.unpack('<I', struct.pack('<f', distance))[0])):
            u.reg_write(reg, value)
        accepted = distance <= 10.
        stop = 0x8a5baf if accepted else 0x8a5ede
        u.emu_start(0x8a5b15, stop, count=100)
        assert u.reg_read(UC_X86_REG_RIP) == stop
        assert get(source + 0x6d8) == (target if accepted else 0)
        assert get(target + 0x6d8) == (source if accepted else 0)
        assert get(target + 0x20, 'I') == awake + accepted
        assert wake == ([] if awake or not accepted else [target] + ([cart] if joint else []))
    print('PASS: native winch distance, wake, reciprocal links for truck and trailer')


if __name__ == '__main__':
    stock = Path(__file__).resolve().parents[1] / 'MudRunnerNativeCoop' / 'MudRunner.exe.stock'
    check(pefile.PE(str(sys.argv[1] if len(sys.argv) > 1 else stock), fast_load=True).get_memory_mapped_image())
