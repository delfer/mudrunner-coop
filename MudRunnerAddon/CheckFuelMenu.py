"""Run the stock x64 refuel marker code and portable menu routes offline.
Camera, allocation and localization services use fixtures. No game process."""
import struct,sys
from pathlib import Path
import pefile,unicorn as uc
from unicorn.x86_const import *
game=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(game/'MudRunnerNativeCoop'))
import BuildFleetPatch as b
pe=pefile.PE(str(game/'MudRunner.exe'),fast_load=True)
img=pe.get_memory_mapped_image()
u=uc.Uc(uc.UC_ARCH_X86,uc.UC_MODE_64)
base=0x1000000
u.mem_map(base,0x2000000)
u.mem_write(base,bytes(img))
def put(a,fmt,*v):u.mem_write(a,struct.pack('<'+fmt,*v))
def get(a,fmt):return struct.unpack('<'+fmt,u.mem_read(a,struct.calcsize('<'+fmt)))[0]
reg=u.reg_read
setreg=u.reg_write
sp=0x2f00008
cab,model,addon,engine,mesh,root,bones,vector,mount,store=range(0x2200000,0x220a000,4096)
target,ui=0x2220000,0x2221000
put(cab+16,'QQ',model,engine)
put(cab+0x150,'QQQ',mount,mount+8,mount+8)
put(mount,'Q',addon)
for m in (model,addon,ui):
    put(m+0x60,'QQ',mesh,bones)
    put(m+0x3a8,'16sQQ',b'tank',4,15)
put(mesh+0x50,'Q',root)
put(target+16,'QQ',ui,engine)
put(engine+0x68,'QQ',bones,bones+24)
put(vector,'QQQQ',vector+24,vector+32,vector+32,target)
put(ui+0x50,'H',0xf003)
put(base+0xbae098,'Q',0)
samples=[]
def stub(u,addr,size,_):
    site=addr-base
    x,y=reg(UC_X86_REG_RCX),reg(UC_X86_REG_RDX)
    if site==0x6e4eb3:put(x,'QQQ',store,store,store+128)
    elif site in (0x6e54b7,0x6e55e1,0x6e57a8):put(x,'16f',*([0.]*16))
    elif site==0x6e5613:setreg(UC_X86_REG_XMM0,0)
    elif site==0x6e5820:
        put(x,'ff',0.,0.)
        put(y,'ff',300.,200.)
        setreg(UC_X86_REG_RAX,1)
    elif site==0x6e5fe5:
        samples.append((get(y,'H'),get(y+0x68,'i'),get(y+0x65,'B')))
        u.emu_stop()
        return
    else:
        if site==0x6e5c32:samples.append(reg(UC_X86_REG_R8))
        setreg(UC_X86_REG_RAX,x)
    setreg(UC_X86_REG_RIP,addr+size)
import capstone
decoder=capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64)
for i in decoder.disasm(img[0x6e4e10:0x6e6000],base+0x6e4e10):
    if i.mnemonic=='call':u.hook_add(uc.UC_HOOK_CODE,stub,begin=i.address,end=i.address)
for action,level,remaining,expected in [(0,270,500,135),(1,125,500,100),(0,30,500,30),(1,400,40,40),(1,0,500,0),(0,200,0,0)]:
    samples.clear()
    put(model+0x3e8,'ff',0 if action else level,500)
    put(addon+0x3e8,'ff',level if action else 0,500)
    put(ui+0x3e8,'ff',500-remaining,500)
    put(sp+0x28,'i4xB',-1,0)
    for r,val in ((UC_X86_REG_RSP,sp),(UC_X86_REG_RCX,cab),(UC_X86_REG_RDX,vector),
                  (UC_X86_REG_XMM2,0x41700000),(UC_X86_REG_R9,action)):setreg(r,val)
    try:u.emu_start(base+0x6e4e10,base+0x6e6000,count=4000)
    except uc.UcError:
        print(hex(reg(UC_X86_REG_RIP)-base));raise
    assert samples==([expected] if expected else [])+[(0xf003,-1,int(bool(expected)))],samples
print("PASS: stock marker builder, tank and addon, quantities, full/empty, ID, local flag")
refs={'fuel_options':0x1110000,'fuel_menu_ptr':0x1110010,'fuel_press_ptr':0x1110018}
stop=base+0x1180000
put(base+refs['fuel_menu_ptr'],'QQ',stop,stop+16)
for i,(name,asm,stack) in enumerate(b.FUEL_FUNCTIONS):
    start=0x1100000+i*0x100
    u.mem_write(base+start,bytes(b.assemble(asm,start,refs)))
    if name=='fuel_remote':
        site=0x6e58c9
        route=bytes(b.assemble(f"call {start:#x}",site,{})).ljust(8,b'\x90')
        u.mem_write(base+site,route)
        for hidden in (0,1):
            for ptr in (0,model):
                put(ui+b.effects.HIDDEN,'B',hidden)
                put(ui+0x170,'Q',ptr)
                setreg(UC_X86_REG_RSP,sp-8)
                setreg(UC_X86_REG_RBX,ui)
                dest=base+(0x6e58e1 if ptr and not hidden else 0x6e58d3)
                u.ctl_flush_tb()
                u.emu_start(base+site,dest,count=12)
                assert reg(UC_X86_REG_RIP)==dest and reg(UC_X86_REG_RSP)==sp-8
        print('PASS: stock remote marker branch keeps visible peers and skips hidden or absent models')
        continue
    for on in (0,4096):
        put(base+refs['fuel_options'],'I',on)
        for valid,pressed,remote in [(0,1,-1),(1,0,-1),(1,1,2),(1,1,-1)]:
            put(sp,'Q',stop)
            put(ui+0x65,'Bxxi',valid,remote)
            setreg(UC_X86_REG_RSP,sp)
            setreg(UC_X86_REG_RCX,cab)
            setreg(UC_X86_REG_RBX,ui)
            setreg(UC_X86_REG_R14,pressed)
            setreg(UC_X86_REG_R15,3)
            if i==1 and not on:dest=base+0x6e4e10
            elif i==2 and on and valid and pressed and remote==-1:dest=stop+16
            else:dest=stop
            u.ctl_flush_tb()
            u.emu_start(base+start,dest,count=24)
            assert reg(UC_X86_REG_RIP)==dest,(name,on,valid,pressed,remote,hex(reg(UC_X86_REG_RIP)),hex(dest))
            if i==0:assert reg(UC_X86_REG_RAX)==(0 if on else model)
            if i==2 and dest==stop:assert reg(UC_X86_REG_RAX)==(pressed and valid) and reg(UC_X86_REG_R11)==0
            if dest==stop+16:assert reg(UC_X86_REG_RCX)==ui and reg(UC_X86_REG_RDX)==3 and reg(UC_X86_REG_RSP)%16==8
print('PASS: all three x64 routes, enabled and disabled, remote, inactive, hover, local click')
