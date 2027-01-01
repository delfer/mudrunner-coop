"""Run with python test_steam_effects.py (build dependencies plus unicorn).

Build in memory against the installed EXE. Execute the portable x64 hooks with
stand-ins for the game's scene, sound system, clock and Steam connection.
"""
import struct
import unittest

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from unicorn import x86_const as x

import BuildOriginal as build
import SteamTruckEffects as fx

LOCAL, ENGINE, PEER, PACKET, RELAY = range(0x2000000, 0x2005000, 0x1000)
LOBBY, ROOT, LAMP, SOUND, CLOCK = range(0x2005000, 0x200a000, 0x1000)
STACK = 0x201eff8


class SteamEffects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        game = build.GAME
        stock = (game / "MudRunner.exe").read_bytes()
        if build.sha(stock) != build.models.STOCK_HASH.upper():
            raise ValueError("Tests require stock Steam 9640861.")
        visual = build.models.build(stock, build.models.class_parts(game),
                                    process_slots=build.fleet.process_slots, first_rva=0x1000000)
        data = build.steam.build(bytes(build.lights.enable_projectors(visual)),
                                 build.installed_engine_profiles(game),
                                 build.ranges.read_config(game / "MudRunnerGearKeys/RangeBindings.json"),
                                 process_slots=build.fleet.process_slots, addon=True)
        pe = build.parse(data)
        cls.section = build.section(pe, b".cpsteam")
        scratch = build.section(pe, b".fmdata").VirtualAddress
        cls.settings = build.fleet.process_slots(scratch)["fleet_init_done"] + 4
        cls.entry = {name: cls.section.VirtualAddress + i * build.steam.CODE_SLOT
                     for i, (name, _, _) in enumerate(build.steam.FUNCTIONS)}
        for site, name, _ in build.steam.PATCHES:
            op, rel = struct.unpack("<Bi", pe.get_data(site, 5))
            if op != 0xe8 or site + 5 + rel != cls.entry[name]:
                raise AssertionError(f"Incorrect route at {site:#x} for {name}")
        cls.stock_size = pe.get_data(0xae680, 13)

    def put(self, addr, fmt, *values):
        self.cpu.mem_write(addr, struct.pack("<" + fmt, *values))

    def get(self, addr, fmt="Q"):
        return struct.unpack("<" + fmt, self.cpu.mem_read(addr, struct.calcsize("<" + fmt)))[0]

    def stub(self, addr, body=""):
        self.cpu.mem_write(addr, bytes(build.models.assemble(body + "\nret", addr, {})))

    def setUp(self):
        self.cpu = Uc(UC_ARCH_X86, UC_MODE_64)
        self.cpu.mem_map(0x1000, 0x2020000 - 0x1000)
        self.cpu.mem_write(self.section.VirtualAddress, self.section.get_data())
        self.cpu.mem_write(0xae680, self.stock_size)
        refs = build.steam.ASSET_REFS
        self.put(refs["network"], "Q", LOBBY)
        self.put(LOBBY + 0xf0, "Q", 0x0186000000000001)
        self.put(refs["clock"], "Q", CLOCK)
        self.stub(CLOCK, f"mov rax, qword ptr [{CLOCK + 64}]")
        self.put(CLOCK + 64, "Q", 10000)
        self.put(self.settings, "If", 3, 0.75)
        for addr in (0x794410, 0xadca0, 0xb81c0, 0x784150, 0x87dc20, 0x8958b0):
            self.stub(addr)
        self.stub(0x795b90, "mov eax, 1")
        self.put(LOCAL + 0x18, "Q", ENGINE)
        self.put(LOCAL + 0x5b0, "I", 5)
        self.put(ENGINE + 0x68, "QQ", 0x100, 0x120)
        self.put(ENGINE + 0x44, "f", -0.5)
        self.put(PACKET + 0x29, "B", 6)
        self.put(PEER + 8, "16sQQ", b"kraz255", 7, 15)

    def execute(self, name, rcx=0, rdx=0):
        self.put(STACK, "Q", STACK + 8)
        for register, value in ((x.UC_X86_REG_RSP, STACK), (x.UC_X86_REG_RCX, rcx),
                                (x.UC_X86_REG_RDX, rdx), (x.UC_X86_REG_R15, PACKET),
                                (x.UC_X86_REG_RSI, PEER), (x.UC_X86_REG_R12, PEER)):
            self.cpu.reg_write(register, value)
        self.cpu.emu_start(self.entry.get(name, name), STACK + 8, count=5000)
        self.assertEqual(self.cpu.reg_read(x.UC_X86_REG_RSP), STACK + 8)
        return self.cpu.reg_read(x.UC_X86_REG_RAX)

    def test_wire_and_relay(self):
        for wheels in (0, 6, fx.MAX_WHEELS):
            self.put(PACKET + 0x29, "B", wheels)
            end = self.execute(0xae680, PACKET)
            self.put(PACKET + end, "B", 0xab)
            self.execute("pack_local", PACKET, LOCAL)
            self.assertEqual(self.cpu.mem_read(PACKET + end - 6, 7), b"MRF1\x07\x7f\xab")
            self.execute("decode")
            self.put(RELAY + 0x29, "B", wheels)
            self.execute("relay", RELAY)
            self.assertEqual(self.execute("compare", PACKET, RELAY), 1)
            self.put(RELAY + end - 2, "B", 5)
            self.assertEqual(self.execute("compare", PACKET, RELAY), 0)
        self.put(PACKET + end - 2, "B", 0xff)
        self.execute("decode")
        self.assertEqual(self.get(PEER + fx.FX_WIRE), 0)

    def test_steam_only_and_bounds(self):
        self.put(LOBBY + 0xf0, "Q", 0)
        self.execute("pack_local", PACKET, LOCAL)
        self.assertEqual(self.get(PACKET + fx.WIRE_TAIL + 14 * 6), 0)
        self.put(LOBBY + 0xf0, "Q", 0x0186000000000001)
        self.put(PACKET + 0x29, "B", fx.MAX_WHEELS + 1)
        self.execute("pack_local", PACKET, LOCAL)
        self.assertEqual(self.get(PACKET + fx.WIRE_TAIL + 14 * (fx.MAX_WHEELS + 1)), 0)

    def test_ignition_light_and_reverse(self):
        self.put(ENGINE + 0x84, "i", -1)
        self.put(ENGINE + 0x4f, "B", 1)
        self.put(ENGINE + 0x44, "f", 1.0)
        for flags, expected in ((4, 2), (1, 0xff01), (5, 0xff03), (0, 0)):
            self.put(LOCAL + 0x5b0, "I", flags | 0x200)
            self.execute("pack_local", PACKET, LOCAL)
            self.execute("decode")
            self.assertEqual(self.get(PEER + fx.FX_WIRE + 4, "H"), expected)

    def test_stock_h_edge_to_steam_headlight(self):
        # Execute the stock binding, action query, key edge and truck toggle.
        # Supply keyboard snapshots directly and leave controller input idle.
        pe = build.parse((build.GAME / "MudRunner.exe").read_bytes())
        for start, end in ((0x7ed375, 0x7ed37c), (0x7aff39, 0x7aff8b),
                           (0x7f2200, 0x7f22e0), (0x8127b0, 0x81286e)):
            self.cpu.mem_write(start, pe.get_data(start, end - start))
        driver, actions, keys = 0x200a000, 0x200b000, 0x200c000
        self.stub(0x811240, f"mov rax, {keys}")
        self.stub(0x7ee320, "mov byte ptr [r9], 0")
        self.cpu.reg_write(x.UC_X86_REG_RCX, actions)
        self.cpu.emu_start(0x7ed375, 0x7ed37c)
        self.assertEqual(self.get(actions + 0x16, "B"), ord("H"))
        self.put(driver + 8, "Q", LOCAL)
        self.put(LOCAL + 0x5b0, "I", 0x201)
        self.put(ENGINE + 0x44, "f", 0)
        self.put(PEER + fx.FX_LAMP, "Q", LAMP)
        self.put(PEER + fx.FX_PARENT, "Q", ROOT)
        self.put(ROOT + 0xd0, "Q", ROOT)
        self.stub(0x83c780, "mov [rcx + 8], rdx")
        self.stub(0x83c6a0, "mov qword ptr [rcx + 8], 0")
        previous = 0
        for pressed, expected in ((0, 1), (1, 3), (1, 3), (0, 3), (1, 1)):
            self.put(keys + 0x570 + ord("H"), "B", pressed)
            self.put(keys + 0x670 + ord("H"), "B", previous)
            previous = pressed
            self.cpu.reg_write(x.UC_X86_REG_RSP, STACK - 8)
            self.cpu.reg_write(x.UC_X86_REG_R14, driver)
            self.cpu.reg_write(x.UC_X86_REG_RSI, actions)
            self.cpu.emu_start(0x7aff39, 0x7aff8b, count=500)
            self.assertEqual(self.cpu.reg_read(x.UC_X86_REG_RIP), 0x7aff8b)
            self.execute("pack_local", PACKET, LOCAL)
            self.execute("decode")
            self.assertEqual(self.get(PEER + fx.FX_WIRE + 4, "H"), expected)
            self.execute("update_model")
            self.assertEqual(self.get(LAMP + 8), ROOT if expected == 3 else 0)

    def test_projector_and_spatial_audio(self):
        self.execute("pack_local", PACKET, LOCAL)
        self.execute("decode")
        # Enter the model hook with the stock loader's RAX and XML stack slot.
        self.cpu.reg_write(x.UC_X86_REG_RAX, ROOT)
        self.put(ROOT, "Q", build.steam.ASSET_REFS["model_vtable"])
        self.put(STACK + 8 + 0x70, "Q", ROOT + 0x400)
        self.put(LAMP, "Q", LAMP + 0x100)
        self.put(LAMP + 0x108, "Q", CLOCK + 384)
        self.stub(CLOCK + 384)
        self.stub(0xd830, "mov rax, rcx")
        self.stub(0x85e360, "mov rax, [rdx]\nmov [rcx], rax")
        self.stub(0x8375b0, "mov rax, [rcx]")
        self.stub(0x888580, f"mov rax, {LAMP}")
        self.stub(0x85e620, "xor eax, eax")
        self.stub(0x870da0)
        self.assertEqual(self.execute("create_model"), ROOT)
        self.assertEqual(self.get(PEER + fx.FX_LAMP), LAMP)
        self.assertEqual(self.get(PEER + fx.FX_PARENT), ROOT)
        self.put(ROOT + 0xd0, "Q", ROOT)
        self.put(ROOT + 0x80, "fff", 2, -3, 7)
        self.stub(0x83c780, "mov [rcx + 8], rdx")
        self.stub(0x83c6a0, "mov qword ptr [rcx + 8], 0")
        self.put(build.steam.ASSET_REFS["matrix_translation"], "Q", CLOCK + 128)
        self.stub(CLOCK + 128, """movss [rcx], xmm1
movss [rcx+4], xmm2
movss [rcx+8], xmm3""")
        self.stub(0x1e0a0, f"mov rax, {SOUND}")
        self.put(build.steam.ASSET_REFS["allocate"], "Q", CLOCK + 448)
        self.stub(CLOCK + 448, f"mov rax, {SOUND + 0x300}")
        self.stub(0x87ef20, "mov rax, rcx\nmov dword ptr [rcx+0xb8], 2")
        self.stub(0x87f520, f"mov rax, {SOUND}\nmov [rax+0x100], rcx")
        self.put(SOUND, "Q", SOUND + 0x200)
        self.put(SOUND + 0x10, "Q", SOUND + 0x180)
        self.put(SOUND + 0x180, "QQ", 0x100, 0x108)
        self.put(SOUND + 0x20, "Q", SOUND + 0x300)
        self.put(SOUND + 0x360, "Q", SOUND + 0x200)
        self.put(SOUND + 0x200, "QQQ", CLOCK + 256, 0, CLOCK + 320)
        self.stub(CLOCK + 256, "inc dword ptr [rcx+0x110]")
        self.stub(CLOCK + 320, "movups xmm0, [rdx]\nmovups [rcx+8], xmm0")
        self.stub(0x87fb10, "movss [rcx+0x58], xmm1")
        self.stub(0x87f9b0, "mov [rcx+0x5c], dl")
        self.put(PEER + fx.FX_LOAD_TICK, "I", 9000)
        self.execute("update_model")
        self.assertEqual(self.get(LAMP + 8), ROOT)
        self.assertEqual(self.cpu.mem_read(self.get(SOUND + 0x100), 16), b"engine/kraz_low\0")
        self.assertEqual(self.get(SOUND + 0x5c, "B"), 1)
        self.assertAlmostEqual(self.get(SOUND + 0x58, "f"), 0.75 * 254 / 255, places=5)
        self.assertEqual(self.cpu.mem_read(SOUND + 0x368, 12), struct.pack("<fff", 2, -3, 7))
        self.put(self.settings, "I", 2)
        self.execute("update_model")
        self.assertEqual(self.get(LAMP + 8), 0)
        self.assertEqual(self.get(PEER + fx.FX_SOUNDS + 8), SOUND)
        self.put(self.settings, "I", 1)
        self.execute("update_model")
        self.assertEqual(self.get(LAMP + 8), ROOT)
        self.assertEqual(self.get(SOUND + 0x110, "I"), 1)
        self.put(CLOCK + 64, "Q", 10000 + fx.STATE_TIMEOUT_MS)
        self.execute("update_model")
        self.assertEqual(self.get(LAMP + 8), 0)
        self.assertEqual(self.get(SOUND + 0x110, "I"), 1)


if __name__ == "__main__":
    unittest.main()
