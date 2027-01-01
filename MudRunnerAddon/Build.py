from pathlib import Path
import sys,struct,subprocess,tempfile,zipfile,os
here=Path(__file__).resolve().parent
game=here.parent
sys.path.insert(0,str(game/'MudRunnerNativeCoop'))
import BuildOriginal as b
import argparse
parser=argparse.ArgumentParser(description='Build MudRunner Coop portable DLL and verify game compatibility.')
parser.add_argument('zig',help='Path to zig.exe')
mode=parser.add_mutually_exclusive_group()
mode.add_argument('--check',action='store_true',help='Run the full regression suite before packaging')
mode.add_argument('--check-only',action='store_true',help='Build and run all checks without replacing the portable ZIP')
args=parser.parse_args()
zig=args.zig
src=game/'MudRunnerSharedFleet'
stock=(game/'MudRunner.exe').read_bytes()
assert b.sha(stock)==b.models.STOCK_HASH.upper()
base=b.parse(stock,[1,5])
cfg=game/'MudRunnerGearKeys/RangeBindings.json'
config=b.ranges.read_config(cfg)
vehicles=b.models.class_parts(game)
profiles=b.installed_engine_profiles(game)
directory=base.OPTIONAL_HEADER.DATA_DIRECTORY[3]
original_table=base.get_data(directory.VirtualAddress,directory.Size)
def number(v):return hex(v)
def bytearray_c(s):return ','.join(map(str,s))
def build_layout(first,idx):
    slots=b.fleet.process_slots
    visual=b.lights.enable_projectors(b.models.build(stock,vehicles,process_slots=slots,first_rva=first))
    steam=b.steam.build(bytes(visual),profiles,config,process_slots=slots,addon=True)
    loc=slots(b.section(b.parse(steam),b'.fmdata').VirtualAddress)
    protected=b.consent.build_image(bytes(steam),stock,consent_slot=loc['fleet_consent_ptr'])
    data=b.fleet.build(bytes(protected),process_module=b.sha(ref)[:16],fuel=True)
    pe=b.parse(data)
    struct.pack_into('<I',data,pe.OPTIONAL_HEADER.get_field_absolute_offset('CheckSum'),pe.generate_checksum())
    b.verify(stock,bytes(data),ref)
    pe=b.parse(data)
    for i,site in enumerate((0x7b6a84,0x6cec2c,0x6cece7,0x6e58c9)):
        route=pe.get_data(site,5)
        assert route[0]==0xe8
        target=site+5+struct.unpack_from('<i',route,1)[0]
        init=loc['fleet_init_done']
        asm=b.fleet.FUEL_FUNCTIONS[i][1]
        code=b.fleet.assemble(asm,target,dict(fuel_options=init+4,fuel_menu_ptr=init+16,fuel_press_ptr=init+24))
        assert pe.get_data(target,len(code))==code
    assert pe.get_data(0x6cecec,8)==bytes.fromhex('85c00f8420080000')
    assert pe.get_data(0x6e58ce,5)==bytes.fromhex('909090750e')
    # Store only custom routines and newly generated unwind records.
    # Never ship the game's original exception directory.
    extras=pe.sections[len(base.sections):]
    assert extras[0].VirtualAddress==first
    records=[]
    for s in extras:
        block=s.get_data()[:s.Misc_VirtualSize]
        rva=s.VirtualAddress
        pos=block.find(original_table)
        if pos!=-1: block=block.replace(original_table,bytes(len(original_table)))
        assert original_table not in block
        sections.append((rva,s.Misc_VirtualSize,4 if s.Characteristics&0x80000000 else 32))
        import re
        for match in re.finditer(rb'(?:[^\0](?:\0{0,32}[^\0])*)',block):
            records.append((rva+match.start(),match.group()))
    changes=[]
    for s in base.sections:
        a=s.get_data()
        other=pe.get_data(s.VirtualAddress,len(a))
        if a==other:continue
        assert s.Name.startswith(b'.text'),s.Name
        diff=[i for i in range(len(a)) if a[i]!=other[i]]
        for i in diff:
            if not changes or s.VirtualAddress+i>changes[-1][1]+3:changes.append([s.VirtualAddress+i,s.VirtualAddress+i+1])
            else:changes[-1][1]=s.VirtualAddress+i+1
    for block in base.DIRECTORY_ENTRY_BASERELOC:
        for fix in block.entries:
            if fix.type:assert not any(a<=fix.rva<z or fix.rva<a<fix.rva+8 for a,z in changes)
    ds=pe.OPTIONAL_HEADER.DATA_DIRECTORY[3]
    assert pe.get_data(ds.VirtualAddress,directory.Size)==original_table and (ds.Size-directory.Size)%12==0
    code=bytearray()
    regions=[]
    for addr,chunk in records:
        regions.append((addr,len(chunk),len(code)));code.extend(chunk)
    edits=[]
    for a,z in changes:
        edits.append((a,z-a,len(code)))
        code.extend(base.get_data(a,z-a));code.extend(pe.get_data(a,z-a))
    def table(name,typ,rows):
        f.write('static const '+typ+' '+name+str(idx)+'[]={\n')
        for row in rows:f.write('{'+','.join(map(str,row))+'},\n')
        f.write('};\n')
    f.write('static const unsigned char code%d[]={\n'%idx)
    for k in range(0,len(code),512):f.write(bytearray_c(code[k:k+512])+',\n')
    f.write('};\n')
    table('blocks','Block',regions);table('edits','Block',edits);table('segments','Block',sections)
    values=[first,pe.OPTIONAL_HEADER.SizeOfImage-first,ds.VirtualAddress+directory.Size,(ds.Size-directory.Size)//12,loc['fleet_init_done'],len(records),len(edits),len(sections)]
    layouts.append('{'+','.join(map(str,values))+',code%d,blocks%d,edits%d,segments%d}'%(idx,idx,idx,idx))
    print('Layout',hex(first),'memory',values[1],'bytes,',len(edits),'verified ranges,',len(code),'custom bytes')
    assert all(v==loc['fleet_init_done']-(len(b.fleet.IN_PROCESS_EXPORTS)-i)*8 for i,v in enumerate(list(loc.values())[:-1]))
    return data
with tempfile.TemporaryDirectory(prefix='MudRunnerCoop14-') as td:
    tmp=Path(td)
    ref=b.compile_runtime(tmp,zig,config,vehicles,profiles)
    layouts=[]
    with (tmp/'Layout.h').open('w') as f:
        f.write('static const unsigned char expectedHash[]={'+bytearray_c(bytes.fromhex(b.sha(stock)))+'};\n')
        for i,start in enumerate((0x1000000,0x5000000)):
            sections=[]
            data=build_layout(start,i)
            if i == 0 and (args.check or args.check_only):
                # The emulator maps the low layout only. Never run or distribute this image.
                staged=tmp/'layout.bin'
                staged.write_bytes(data)
                subprocess.run([sys.executable,str(here/'CheckFuelMenu.py')],check=True)
                for image in (game/'MudRunner.exe',staged):
                    subprocess.run([sys.executable,str(src/'CheckLocalWinch.py'),str(image)],check=True)
                subprocess.run([sys.executable,str(game/'MudRunnerNativeCoop'/'test_steam_effects.py')],check=True)
                for check in ('Consent','Winch','Effects','Lever'):
                    subprocess.run([sys.executable,str(src/f'Check{check}.py'),str(staged),'--portable'],check=True)
                for check in ('GearData','FleetData','Handoff'):
                    subprocess.run([sys.executable,str(src/f'Check{check}.py'),zig],check=True)
        f.write('static const Layout layouts[]={'+','.join(layouts)+'};\n')
        f.write('static void (*const callbacks[])(void)={'+','.join('(void(*)(void))'+name for name in b.fleet.IN_PROCESS_EXPORTS.values())+'};\n')
    from Portable import compile_archive, export_headers
    archive=compile_archive(tmp,zig,game/'MudRunner.exe')
    assert (game/'MudRunner.exe').read_bytes()==stock
    if args.check_only:
        print('PASS: test archive verified, existing portable ZIP unchanged')
    else:
        if args.check:
            export_headers(tmp)
        b.write_output(here/archive.name,archive.read_bytes())
        print(archive.name,b.sha(archive.read_bytes()))
