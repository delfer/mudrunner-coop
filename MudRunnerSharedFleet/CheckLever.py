"""Exercise the compiled lever path against the game's stock selector in Unicorn.
Pass a staged patched EXE. Window, input and rendering calls are simulated.
"""
import sys, struct
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'MudRunnerNativeCoop'))
import BuildSteamCoop as steam
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RSP,UC_X86_REG_RBP,UC_X86_REG_R15,
    UC_X86_REG_RDI,UC_X86_REG_RAX,UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_RBX,
    UC_X86_REG_R12,UC_X86_REG_RIP)
pe=pefile.PE(sys.argv[1], fast_load=True)
sections={s.Name.rstrip(b'\0'):s.VirtualAddress for s in pe.sections}
poll=sections[b'.cpsteam']+steam.CODE_SLOT*next(i for i,f in enumerate(steam.FUNCTIONS) if f[0]=='poll_ranges')
state=sections[b'.fmdata']+steam.COOP_LIGHT_STATE_OFFSET+steam.winch.LINK_STATE_BYTES
u=Uc(UC_ARCH_X86,UC_MODE_64)
u.mem_map(0,0x2000000)
u.mem_write(0,pe.get_memory_mapped_image())
def put(a,v,n=8):
    u.mem_write(a,v.to_bytes(n,'little'))
def get(a,n=4):
    return int.from_bytes(u.mem_read(a,n),'little')
truck,engine,lever,driver,inputs,window,foreground,sp=[0x1800000+i*0x10000 for i in range(8)]
frame=sp+0x200
for a,v in [(0xbb8228,driver),(driver+16,truck),(truck+24,engine),(frame-64,engine+64),
            (0xbacf50,inputs),(state,foreground),(window+0x168,1234),(engine+0x68,0x30000)]:
    put(a,v)
put(truck+16,truck+0x2000)
put(truck+0x21a0,truck+0x3000)
put(truck+0x3170,0x3f800000,4)
for a in [poll,0x811240,foreground,0x8727d0,0x7bba20]:
    u.mem_write(a,b'\xc3')
def callback(emu,address,size,data):
    if address==0x7b9c2b:
        commits.append(emu.reg_read(UC_X86_REG_RCX))
    elif address==0x7b91e7:
        emu.emu_stop()
    else:
        emu.reg_write(UC_X86_REG_RAX,{poll:mask,0x811240:window,foreground:1234,0x8727d0:0}[address])
for addr in [poll,0x811240,foreground,0x8727d0,0x7b9c2b,0x7b91e7]:
    u.hook_add(UC_HOOK_CODE,callback,begin=addr,end=addr)
def drive(held,span,opened=False,backwards=False,forward=False):
    global mask,commits
    mask,commits=held,[]
    put(truck+0x3230,0xbf800000 if backwards else 0x3f800000 if forward else 0,4)
    put(engine+0x70,0x30000+span)
    put(lever+0x1c8,int(opened),1)
    put(engine+0x84,77,4)
    put(engine+0x4f,1,1)
    for reg,val in [(UC_X86_REG_RSP,sp),(UC_X86_REG_RBP,frame),(UC_X86_REG_R15,truck),
                    (UC_X86_REG_RDI,lever),(UC_X86_REG_RAX,engine+64),(UC_X86_REG_RCX,lever+0x428),
                    (UC_X86_REG_RBX,0),(UC_X86_REG_R12,2**64-1)]:
        u.reg_write(reg,val)
    u.emu_start(0x7b91db,0x7ba5c6,count=2000)
    assert u.reg_read(UC_X86_REG_RIP)==(0x7b91e7 if opened else 0x7ba5c6)
    assert u.reg_read(UC_X86_REG_RSP)==sp
    if not commits:
        assert get(engine+0x84)==77 and get(engine+0x4f,1)==1
    return commits
for n in (3,4,6,9,12):
    for slot,gear in enumerate((0xffffffff,1,n-1,0,0)):
        assert drive(0,n*4)==[]
        assert drive(1<<slot,n*4)==[5 if slot==4 else slot]
        assert get(engine+0x4f,1)==int(slot==3)
        if slot==3:
            assert 1<=get(engine+0x84)<n
        else:
            assert get(engine+0x84)==gear
        assert get(lever+0x490)==(5 if slot==4 else slot) and get(lever+0x494)==7
        assert drive(1<<slot,n*4)==[]
    assert not drive(0,n*4) and drive(8,n*4,backwards=True)==[3]
    assert get(engine+0x4f,1)==1 and get(engine+0x84)==0xffffffff
    assert not drive(0,n*4) and drive(8,n*4,forward=True)==[3]
    assert get(engine+0x4f,1)==1 and 1<=get(engine+0x84)<n
    # Losing focus must disarm shortcuts even if Auto was pressed off-screen.
    assert not drive(0,n*4)
    put(window+0x168,4321)
    assert not drive(8,n*4)
    put(window+0x168,1234)
    assert not drive(8,n*4)
    assert not drive(0,n*4) and drive(8,n*4)==[3]
for span in (-4,0,4,8,13):
    assert not drive(0,span) and not drive(4,span)
for key in (1,2,4,8,16,32,128):
    assert not drive(0,24) and not drive(key,24,True)
    if key>16: assert not drive(key,24)
print("PASS: native R/1/1+/A/N across 5 layouts, Auto stopped/forward/backward, focus, held keys, open lever, invalid spans, unsupported bits, stack")
