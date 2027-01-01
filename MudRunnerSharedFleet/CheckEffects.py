"""Run the staged Steam effects path with synthetic trucks and mock audio/scene calls."""
from pathlib import Path
import sys, struct
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'MudRunnerNativeCoop'))
import BuildSteamCoop as s
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RSP,UC_X86_REG_RIP,UC_X86_REG_R12,
    UC_X86_REG_RAX,UC_X86_REG_RCX,UC_X86_REG_RDX,UC_X86_REG_XMM1,
    UC_X86_REG_RSI,UC_X86_REG_R15)
pe=pefile.PE(sys.argv[1],fast_load=True)
base=next(sec.VirtualAddress for sec in pe.sections if sec.Name.rstrip(b'\0')==b'.cpsteam')
fn={name:base+s.CODE_SLOT*i for i,(name,_,_) in enumerate(s.FUNCTIONS)}
u=Uc(UC_ARCH_X86,UC_MODE_64)
u.mem_map(0,0x2000000)
u.mem_write(0,pe.get_memory_mapped_image())
def put(a,v,n=8): u.mem_write(a,v.to_bytes(n,'little'))
def get(a,n=8): return int.from_bytes(u.mem_read(a,n),'little')
def fl(a): return struct.unpack('<f',u.mem_read(a,4))[0]
if '--portable' in sys.argv[2:]:
    import BuildOriginal as b
    data=b.section(pe,b'.fmdata').VirtualAddress
    init=b.fleet.process_slots(data)['fleet_init_done']
    # Emulate the loader's feature switches and default 82% gain.
    put(init+4,3,4)
    u.mem_write(init+8,struct.pack('<f',.82))
clock,matrix,pose,release,end=range(0x1800000,0x1800050,16)
put(s.ASSET_REFS['clock'],clock)
put(s.ASSET_REFS['matrix_translation'],matrix)
sp=0x187fff8
put(sp,end)
active=set()
volumes={}
def mock(uc,addr,size,data):
    rcx=uc.reg_read(UC_X86_REG_RCX)
    if addr==clock: uc.reg_write(UC_X86_REG_RAX,now)
    elif addr==fn['lobby']: uc.reg_write(UC_X86_REG_RAX,1)
    elif addr==0x83c780: put(rcx+8,uc.reg_read(UC_X86_REG_RDX))
    elif addr==0x83c6a0: put(rcx+8,0)
    elif addr==fn['create_sound']:
        obj=0x1900000+len(volumes)*0x400
        put(obj,obj+0x100)
        put(obj+0x100,release)
        put(obj+0x20,obj+0x200)
        put(obj+0x260,obj+0x300)
        put(obj+0x310,pose)
        volumes[obj]=0
        uc.reg_write(UC_X86_REG_RAX,obj)
    elif addr==0x87fb10:
        volumes[rcx]=struct.unpack('<f',struct.pack('<I',uc.reg_read(UC_X86_REG_XMM1)&0xffffffff))[0]
    elif addr==0x87f9b0: active.add(rcx)
    elif addr==fn['stop_sound']: active.discard(rcx)
    elif addr==release: assert rcx not in active
for a in [clock,matrix,pose,release,fn['lobby'],fn['create_sound'],fn['stop_sound'],
          0x784150,0x83c780,0x83c6a0,0x87fb10,0x87f9b0]:
    u.mem_write(a,b'\xc3')
    u.hook_add(UC_HOOK_CODE,mock,begin=a,end=a)
def step(t,flags,age=0,hidden=False):
    global now
    now=t
    put(truck+0x27c,flags,2)
    put(truck+0x280,now-age)
    put(truck+0x312,int(hidden),1)
    u.reg_write(UC_X86_REG_RSP,sp)
    u.reg_write(UC_X86_REG_R12,truck)
    u.emu_start(fn['update_model'],end,count=900)
    assert u.reg_read(UC_X86_REG_RIP)==end and u.reg_read(UC_X86_REG_RSP)==sp+8
    return fl(truck+0x308)
for i,fps in enumerate((30,60,144)):
    truck=0x1810000+i*0x10000
    lamp,parent=truck+0x1000,truck+0x2000
    for off,value in [(0x278,s.effects.WIRE_MAGIC),(0x288,parent),(0x290,lamp),(0x298,parent),(0x2e0,truck+0x3000)]:
        put(truck+off,value)
    put(parent+0xd0,1)
    start=0xffffffff-50
    assert step(start,3)==0 and get(lamp+8)==parent and len(active)==1
    for frame in range(1,fps//2+1):
        ms=round(1000*frame/fps)
        load=step(start+ms,0xff03)
        assert abs(load-(1-.86**(.060*ms)))<2e-6
        if ms==500: print(f'{fps} FPS at 500 ms: load={load:.6f}')
        assert abs(sum(volumes[x] for x in active)-.82)<.016
    assert step(start+500,1)==load and not get(lamp+8)
    assert step(start+1100,1)==0 and len(active)==1
    assert step(start+1200,2)==0 and not active and get(lamp+8)
    assert step(start+1300,0xff03)>0
    assert step(start+1400,3,hidden=True)==0 and not active and not get(lamp+8)
    assert step(start+1500,0xff03)>0
    assert step(start+13500,3,age=12000)==0 and not active and not get(lamp+8)
print('PASS: throttle, layer gains, clock wrap, zero elapsed, pause, ignition, light toggle, hidden and expired trucks')
if '--portable' in sys.argv[2:]:
    # Leave both bits on at the sender while independently changing local playback.
    for i,mask in enumerate((3,1,2,0,2,3,0)):
        put(init+4,mask,4)
        u.mem_write(init+8,struct.pack('<f',.35))
        step(start+14000+i*500,3)
        assert get(lamp+8)==(parent if mask&1 else 0)
        assert len(active)==int(bool(mask&2))
        if mask&2:
            assert abs(sum(volumes[x] for x in active)-.35)<.016
    put(init+4,3,4)
    u.mem_write(init+8,struct.pack('<f',.82))
    print('PASS: independent local headlight and engine options, volume, live disable and re-enable')

# Exercise the compiled writer, host reader, host relay, and destination reader.
# Mock only the pose codecs and the send queue. Use the actual 0x27 size function.
src,engine,host,wire,relay,old=range(0x1a00000,0x1a60000,0x10000)
put(src+0x18,engine)
put(engine+0x68,0x20000)
put(engine+0x70,0x20018)
for a in [0x794410,0xadca0,0xb81c0]:
    u.mem_write(a,b'\xc3')
u.mem_write(0x795b90,b'\xb8\x01\x00\x00\x00\xc3')
def invoke(addr,rcx,rdx=0,rsi=0,r15=0):
    for reg,val in [(UC_X86_REG_RSP,sp),(UC_X86_REG_RCX,rcx),(UC_X86_REG_RDX,rdx),
                    (UC_X86_REG_RSI,rsi),(UC_X86_REG_R15,r15)]:
        u.reg_write(reg,val)
    u.emu_start(addr,end,count=600)
    assert u.reg_read(UC_X86_REG_RIP)==end and u.reg_read(UC_X86_REG_RSP)==sp+8
    return u.reg_read(UC_X86_REG_RAX)
def decode(packet,dest):
    invoke(fn['decode'],packet+0x14,dest+0x38,dest,packet)
def empty_packet(buf,wheels):
    u.mem_write(buf,bytes(0x440))
    put(buf,0x27,2)
    put(buf+0x10,0x1357,2)
    put(buf+0x29,wheels,1)
    u.mem_write(buf+0x2a,b'\xa7'*(14*wheels))
    return invoke(0xae680,buf)
now=123000
for wheels in range(s.effects.MAX_WHEELS+1):
    size=empty_packet(wire,wheels)
    assert size==0x30+wheels*14
    tail=size-6
    for flags,pedal,gear,auto,expected in [(5,-1.,1,0,0xff07),(1,-.5,1,0,0x7f05),
            (1,1.,-1,1,0xff05),(4,0.,1,0,6),(0x200,0.,1,0,0)]:
        now+=5
        put(src+0x5b0,flags,4)
        put(engine+0x84,gear&0xffffffff,4)
        put(engine+0x4f,auto,1)
        u.mem_write(engine+0x44,struct.pack('<f',pedal))
        before=bytes(u.mem_read(wire,0x440))
        u.mem_write(old,before)
        invoke(fn['pack_local'],wire,src)
        encoded=b'MRF1'+expected.to_bytes(2,'little')
        assert u.mem_read(wire,0x440)==before[:tail]+encoded+before[size:]
        assert invoke(fn['compare'],wire,old)==0
        assert invoke(fn['compare'],wire,wire)==1
        decode(wire,host)
        assert get(host+0x27c,2)==expected and get(host+0x280)==now
        empty_packet(relay,wheels)
        invoke(fn['relay'],relay,2,host)
        assert u.reg_read(UC_X86_REG_RCX)==relay and u.reg_read(UC_X86_REG_RDX)==2
        assert u.mem_read(relay,0x440)==u.mem_read(wire,0x440)
        decode(relay,truck)
        assert get(truck+0x27c,2)==expected and get(truck+0x280)==now
        u.reg_write(UC_X86_REG_R12,truck)
        invoke(fn['update_model'],0)
        assert bool(get(lamp+8))==bool(flags&4) and bool(active)==bool(flags&1)
    now+=12000
    empty_packet(relay,wheels)
    invoke(fn['relay'],relay,2,host)
    assert get(relay+tail,6)==0
    decode(relay,truck)
    assert get(truck+0x278)==get(truck+0x280)==0
    put(wire+tail+4,0xff,1)
    decode(wire,host)
    assert get(host+0x278)==get(host+0x280)==0
print('PASS: sender -> host -> receiver -> model, native packet sizes, light, engine, relay expiry, unknown flags')

# Resolve each installed engine bank through the assembled lookup routine.
# Long class names use the game's heap-backed string representation.
import BuildOriginal as build
profiles=build.installed_engine_profiles(build.GAME)
vehicles=build.models.class_parts(build.GAME)
trucks,_=build.gather_trucks(build.GAME)
bank,_=s.profile_table(profiles)
table=0
for i,(name,samples) in enumerate(profiles.items()):
    assert name in vehicles
    parent=name
    seen=set()
    while True:
        assert parent and parent not in seen, name
        seen.add(parent)
        if build.models.parse_xml(trucks[parent][1]).find('./Truck/HeadLight') is not None: break
        parent=trucks[parent][2]
    key=name.encode('ascii')
    put(src+0x18,len(key))
    put(src+0x20,max(15,len(key)))
    if len(key)>=16: put(src+8,src+0x1000)
    u.mem_write(src+8 if len(key)<16 else src+0x1000,key+b'\0')
    row=invoke(fn['lookup_profile'],src)
    if not i:
        table=row
        assert u.mem_read(table,len(bank))==bank
    assert row==table+i*s.effects.PROFILE_BYTES,name
    for j,sample in enumerate(samples):
        path=sample.encode('ascii')+b'\0'
        assert u.mem_read(table+get(row+64+4*j,4),len(path))==path
print(f'PASS: {len(profiles)} stock engine lookups, three layers per truck, headlight definitions including inheritance')
