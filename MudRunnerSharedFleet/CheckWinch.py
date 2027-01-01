"""Emulate the Steam winch entry, socket forwarding, selection and cleanup.
Only the engine physics, body lookup and driver accessor are stand-ins."""
from pathlib import Path
import sys,struct,pefile
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'MudRunnerNativeCoop'))
import BuildOriginal as b
from unicorn import Uc,UC_ARCH_X86,UC_MODE_64,UC_HOOK_CODE
from unicorn.x86_const import *
s=b.steam
pe=pefile.PE(sys.argv[1],fast_load=True)
base=b.section(pe,b'.cpsteam').VirtualAddress
data=b.section(pe,b'.fmdata').VirtualAddress
fn={name:base+s.CODE_SLOT*i for i,(name,_,_) in enumerate(s.FUNCTIONS)}
u=Uc(UC_ARCH_X86,UC_MODE_64)
u.mem_map(0,0x2000000)
u.mem_write(0,pe.get_memory_mapped_image())
def put(a,v,n=8): u.mem_write(a,v.to_bytes(n,'little'))
def get(a,n=8): return int.from_bytes(u.mem_read(a,n),'little')
sp,frame,driver,head,node,selected,parked,remote,body,net,notify,end=range(0x1800000,0x18c0000,0x10000)
reg=u.reg_read
setreg=u.reg_write
for a,v in [(s.ASSET_REFS['network'],net),(net+0xf0,8<<52),(s.ASSET_REFS['driver'],driver),
            (driver+0x10,selected),(driver+0xc0,head),(head+8,node),(node,head),(node+16,head),
            (node+32,parked),(body+0x10,1),(b.fleet.process_slots(data)['fleet_winch_ptr'],notify)]:
    put(a,v)
put(head+0x19,1,1)
put(s.ASSET_REFS['alternate_network'],0,1)
for i,t in enumerate((selected,parked)):
    put(t+16,t+0x1000)
    put(t+0x1050,42+i,2)
    put(t+0x11a0,t+0x2000)
    put(t+0x2010,1)
    u.mem_write(t+0x13a8,b'truck\0')
put(selected+0x5b0,0x200,4)
calls=[]
def stub(uc,a,size,unused):
    if a==0x87cd50: setreg(UC_X86_REG_RAX,body)
    if a==0x1d1b0: setreg(UC_X86_REG_RAX,s.ASSET_REFS['driver'])
    if a==0x8a5670: calls.append(('release',reg(UC_X86_REG_RCX)))
    if a==notify:
        calls.append(('notify',reg(UC_X86_REG_RCX)))
        setreg(UC_X86_REG_RAX,0)
    if a==0x8a5890:
        stack=reg(UC_X86_REG_RSP)
        assert reg(UC_X86_REG_RCX)==parked and reg(UC_X86_REG_RDX)==19
        assert reg(UC_X86_REG_R8)==0x1234 and get(stack+0x40)==body
        assert u.mem_read(reg(UC_X86_REG_R9),12)==struct.pack('<fff',1.25,2.5,-3)
        assert get(get(stack+0x48))==0x5678
        put(parked+0x6b8,1)
        setreg(UC_X86_REG_RAX,1)
        calls.append(('attach',parked))
for a in [0x87cd50,0x1d1b0,0x8a5670,0x8a5890,notify]:
    u.mem_write(a,b'\xc3')
    u.hook_add(UC_HOOK_CODE,stub,begin=a,end=a)
def run(start,stop,stack=sp):
    setreg(UC_X86_REG_RSP,stack)
    u.emu_start(start,stop,count=500)
    assert reg(UC_X86_REG_RIP)==stop and reg(UC_X86_REG_RSP)==sp
def invoke(name,rcx):
    setreg(UC_X86_REG_RCX,rcx)
    put(sp-8,end)
    run(fn[name],end,sp-8)
    return reg(UC_X86_REG_RAX)
setreg(UC_X86_REG_RSI,remote)
setreg(UC_X86_REG_R13,driver)
setreg(UC_X86_REG_R14,body)
setreg(UC_X86_REG_RDI,parked)
setreg(UC_X86_REG_RBP,frame)
setreg(UC_X86_REG_R15,0xffff)
invoke('start_lookup',0)
assert not invoke('allow_endpoint',0)
invoke('found_remote',0)
put(parked+0x6d8,selected)
assert not invoke('allow_endpoint',0)
put(parked+0x6d8,0)
put(node+32,selected)
assert not invoke('allow_endpoint',0)
put(node+32,parked)
assert invoke('allow_endpoint',0)==1
put(frame+2,19,2)
put(frame+8,0x1234)
put(frame-0x70,0x5678)
u.mem_write(frame+0x1c,struct.pack('<fff',1.25,2.5,-3))
setreg(UC_X86_REG_RSI,0)
run(0x6bb152,0x6bb1e4)
assert calls==[('attach',parked)] and get(driver+0x48)==body
assert invoke('link_select',driver)==parked
put(driver+16,selected+0x4000)
assert invoke('link_select',driver)==parked
put(parked+0x1050,97,2)
assert invoke('link_select',driver)==selected+0x4000
put(parked+0x1050,43,2)
invoke('unlink_retired_model',remote+64)
assert len(calls)==1
invoke('unlink_retired_model',remote)
assert calls.pop()==('release',parked) and invoke('link_select',driver)==selected+0x4000
for ok in (0,1):
    setreg(UC_X86_REG_RSI,parked)
    setreg(UC_X86_REG_RAX,ok)
    run(0x8a5ee0,0x8a5ee8)
    assert reg(UC_X86_REG_R11)==sp+0x130 and reg(UC_X86_REG_RAX)==ok
assert calls==[('attach',parked),('notify',parked)]
hitch_cb=notify+0x100
def manual(uc,a,size,unused):
    assert reg(UC_X86_REG_RCX)==selected and reg(UC_X86_REG_RDX)==parked
    if a==0x8a4a30:
        assert reg(UC_X86_REG_R8)==frame and reg(UC_X86_REG_R9)==1
        setreg(UC_X86_REG_RCX,0)
        setreg(UC_X86_REG_RDX,0)
        setreg(UC_X86_REG_RAX,42)
    else:
        setreg(UC_X86_REG_RAX,0)
    calls.append(a)
for a in [0x8a4a30,hitch_cb]:
    u.mem_write(a,b'\xc3')
    u.hook_add(UC_HOOK_CODE,manual,begin=a,end=a)
for cb in [0,hitch_cb]:
    put(b.fleet.process_slots(data)['fleet_hitch_ptr'],cb)
    calls.clear()
    for r,v in [(UC_X86_REG_RCX,selected),(UC_X86_REG_RDX,parked),(UC_X86_REG_R8,frame),(UC_X86_REG_R9,1)]:
        setreg(r,v)
    run(0x6d06c6,0x6d06cb)
    assert reg(UC_X86_REG_RAX)==42 and calls==([0x8a4a30,cb] if cb else [0x8a4a30])
print('PASS: original manual trailer joint, native sockets, preserved result and hitch callback')
print('PASS: parked winch, socket arguments, cab switch, reused ID, peer cleanup, successful attach only')
