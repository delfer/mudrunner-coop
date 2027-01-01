"""Verify dialog routing in a staged image with simulated game callbacks."""
from pathlib import Path
import sys,pefile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'MudRunnerNativeCoop'))
import BuildOriginal as b
from unicorn import Uc,UC_ARCH_X86,UC_MODE_64,UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RIP,UC_X86_REG_RSP,UC_X86_REG_RBP,UC_X86_REG_R12,
    UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_RAX)
pe=pefile.PE(sys.argv[1],fast_load=True)
ptr=b.fleet.process_slots(b.section(pe,b'.fmdata').VirtualAddress)['fleet_consent_ptr']
u=Uc(UC_ARCH_X86,UC_MODE_64)
u.mem_map(0,0x2000000)
u.mem_write(0,pe.get_memory_mapped_image())
sp,frame,guard,friends,lookup=range(0x1800000,0x1850000,0x10000)
def put(a,v,n=8): u.mem_write(a,v.to_bytes(n,'little'))
put(friends,friends+0x100)
put(friends+0x138,lookup)
def observe(uc,a,size,data):
    pair=(uc.reg_read(UC_X86_REG_RCX),uc.reg_read(UC_X86_REG_RDX))
    if a==guard:
        assert pair==(peer,action)
        uc.reg_write(UC_X86_REG_RAX,allowed)
    elif a==b.consent.STEAM_FRIENDS: uc.reg_write(UC_X86_REG_RAX,friends)
    elif a==lookup:
        assert pair==(friends,peer)
        events.append('dialog')
    else:
        assert a==callback and pair==(1,index)
        events.append('yes')
for addr in (guard,b.consent.STEAM_FRIENDS,lookup,0x6ba820,0x6ba9e0):
    u.mem_write(addr,b'\xc3')
    u.hook_add(UC_HOOK_CODE,observe,begin=addr,end=addr)
for action,site,offset,callback,skip,original in b.consent.ACTION_SITES:
    for index in range(3):
        peer=0x0110000100000002+index
        put(sp+offset,peer)
        put(frame+0x208,index if action==2 else 99,4)
        for allowed in (None,0,1):
            events=[]
            put(ptr,0 if allowed is None else guard)
            for reg,v in [(UC_X86_REG_RSP,sp),(UC_X86_REG_RBP,frame),(UC_X86_REG_R12,index if action==1 else 99)]:
                u.reg_write(reg,v)
            dest=skip if allowed else site+len(bytes.fromhex(original))
            u.emu_start(site,dest,count=60)
            assert u.reg_read(UC_X86_REG_RIP)==dest and u.reg_read(UC_X86_REG_RSP)==sp
            assert events==(['yes'] if allowed else ['dialog'])
print('PASS: both native dialogs, all three peer slots, accepted, declined and missing runtime')
