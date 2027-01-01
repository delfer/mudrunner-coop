"""Build two isolated copies of the fleet code. Replace game/Steam services
with an in-memory roster and member data. Run from game root with Zig path."""
from pathlib import Path
import tempfile,subprocess,sys,re
src=Path(__file__).resolve().parent
sys.path.insert(0,str(src.parent/'MudRunnerNativeCoop'))
import BuildOriginal as b
code=(src/'SteamFleet.c').read_text('utf8').replace('__declspec(dllexport)','static')
code=code.replace('static Session session;',r'''
static Session session;
#include <assert.h>
#include <stdio.h>
static unsigned char cab[0x800],model[0x500],body[0x500],driver[0x200],engine[0x100],other[0x800],other_model[0x500];
extern int towing,disconnect,reentry,catalog_case;
static unsigned char remote_records[2][0x318];
static void *remote_parts[]={remote_records[0],remote_records[1]};
static Vector samples={remote_parts,remote_parts,remote_parts+2};
static unsigned char trailer_car[0x800],trailer_model[0x500];
static void *addons[]={body},*vehicles[]={cab,other,trailer_car,NULL};
static Vector roster={vehicles,vehicles+3,vehicles+3};
static uint64_t fake_clock;
#define GetTickCount64() fake_clock
#define FUEL_TEST 1
#include "FuelTypes.h"
extern void send_data(void *,SteamId,const char*,const char*);
extern const char *get_data(void *,SteamId,SteamId,const char*);
static void name_model(void *model,const char *name){
    String *s=(String*)((char*)model+0x3a8);
    assert(strlen(name)<16);
    strcpy(s->local,name);s->size=strlen(name);s->capacity=15;
}
static void identity(void *p){
    Pose m={1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1};
    memcpy(p,m,sizeof m);
}
''')
def stub(name,body):
    global code
    pat=r'(?m)^static [^;\n{]*\b'+name+r'\([^;\n]*\) \{'
    m=re.search(pat,code)
    assert m,name
    code=code[:m.end()]+'\n'+body+code[code.index('\n}',m.end()):]
stub('game_world','return &roster;')
stub('truck_list','return &roster;')
stub('owned_by_driver','return truck==other || (truck==cab && session.steam.self==0x0110000100000001ULL);')
stub('select_truck','FIELD(void*,session.driver,0x10)=truck;')
stub('read_truck_pose','memcpy(out,(char*)truck+0x180,sizeof(Pose)); return valid_pose(out);')
stub('place_rig_part','memcpy((char*)truck+0x180,state->pose,sizeof(Pose));')
stub('can_mount_configuration','return true;')
stub('replace_addons','assert(state->addon_count==1); name_model(body,state->addons[0].asset); return true;')
stub('create_truck','''void *t=!strcmp(state->asset,"trailer")?trailer_car:cab;
    place_rig_part(t,state,true);
    if(t==cab) replace_addons(t,state);
    apply_resources(t,state);return t;''')
stub('detach_trailer','''void *part=FIELD(void*,truck,0x620);
    if(part) FIELD(void*,part,0x618)=NULL;
    FIELD(void*,truck,0x620)=NULL;''')
code=code.replace('PROC(void (*)(void *, void *, const NativeHitch *, bool), 0x8a4a30)(truck, trailer, &hitch, true);',
    '''memcpy((char*)truck+0x5b8,&hitch,sizeof hitch);
    FIELD(void*,truck,0x620)=trailer; FIELD(void*,trailer,0x618)=truck;''')
stub('stash_owner','return true;')
code=code.replace('PROC(void (*)(void *, unsigned), 0x8a5670)(tow, 1);',
    '''{assert(tow==other); FIELD(void*,other,0x6d8)=FIELD(void*,cab,0x6d8)=NULL;}''')
stub('delete_truck','assert(truck==cab || truck==trailer_car); memset((char*)truck+0x180,0,sizeof(Pose));')
stub('remote_trucks','return &samples;')
code=code.replace('if (!GLOBAL(MatrixFromQuaternion,0x9952f0)(pose,rotation)) return false;', 'identity(pose);')
for name in ['wake_owner','erase_remote','hide_parked_model','show_parked_model','announce_return']:
    stub(name,'')
for key,replacement in [('0x8cbde0','FIELD(float,model,0x3e8)=fuel;'),('0x8cbed0','FIELD(uint32_t,model,0x3f0)=repair;'),('0x8a48c0',''),('0x7ca680','addon->load_points=0;')]:
    lines=[line for line in code.splitlines() if key in line and 'PROC(' in line]
    assert len(lines)==1,lines
    code=code.replace(lines[0],replacement)
code=code.replace('#include "CoopParking.h"',(src/'CoopParking.h').read_text('utf8').replace('__declspec(dllexport)','static'))
code=code.replace('PROC(void (*)(void *,unsigned),0x8a5670)(initiator,1);',
    '''assert(initiator==source && other==trailer_car);
        FIELD(void*,source,0x6d8)=FIELD(void*,other,0x6d8)=NULL;''')
code=code.replace('#include "CoopControls.h"',(src/'CoopControls.h').read_text('utf8').replace('__declspec(dllexport)','static'))
code=code.replace('GLOBAL(void *,0xbb8228)','(void*)driver')
code+=r'''
static void test_targets(void *c,Vector *targets,float radius,int action,int repair,uint8_t alt){
    test_marker_count=0;
    if(action<0){assert(targets==&roster);return;}
    assert(targets!=&roster && c==FIELD(void*,driver,0x10) && repair==-1);
    /* Reverse order to ensure a sorted marker cannot select the wrong tank. */
    for(void **v=targets->end;v!=targets->begin;){
        void *t=*--v;
        assert(FIELD(void*,t,0x18)==engine);
        void *m=FIELD(void*,t,0x10);
        unsigned char *ptr=test_markers+MARKER_SIZE*test_marker_count++;
        FIELD(int,ptr,0x68)=-1;
        FIELD(uint16_t,ptr,0)=FIELD(uint16_t,m,0x50);
    }
}
static void select_pump(int action,void *target){
    native_fuel_targets(FIELD(void*,driver,0x10),&roster,15.f,action,-1,0);
    assert(menu_action==action);
    for(unsigned i=0;i<menu_scan.count;i++){
        if(menu_scan.tanks[i].model!=target)continue;
        void *mark=projections[i].marker;
        assert(mark && FIELD(uint16_t,mark,0)==truck_id(menu_scan.tanks[i].truck));
        FIELD(int,mark,0x68)=1;
        assert(native_fuel_click(mark,action)==1);
        FIELD(int,mark,0x68)=-1;
        assert(native_fuel_click(mark,action)==0);
        return;
    }
    assert(0);
}
static void prepare_mesh(void *v){
    static unsigned char mesh[0xc0];
    FIELD(void*,mesh,0x50)=mesh;
    FIELD(void*,v,0x60)=mesh;
    FIELD(void*,v,0x68)=mesh;
}
static void test_fuel(uint64_t now){
    static unsigned char extra[0x800],tank[0x500],cis[0x500],barrel[0x500];
    static void *own[]={cis},*mounts[]={barrel};
    identity(other+0x180); identity(extra+0x180);
    FIELD(float,other,0x1b0)=FIELD(float,extra,0x1b0)=412;
    memcpy(other+0x1b4,trailer_car+0x1b4,8);
    memcpy(extra+0x1b4,trailer_car+0x1b4,8);
    FIELD(void*,other,0x18)=engine;
    name_model(other_model,"other");name_model(tank,"tank");
    name_model(cis,"cistern");name_model(barrel,"barrel");
    FIELD(void*,other,0x620)=extra;
    FIELD(void*,extra,0x10)=tank;
    FIELD(uint16_t,tank,0x50)=98;
    FIELD(Vector,other,0x150)=(Vector){own,own+1,own+1};
    FIELD(Vector,extra,0x150)=(Vector){mounts,mounts+1,mounts+1};
    vehicles[3]=extra; roster.end=roster.capacity=vehicles+4;
    prepare_mesh(other_model);prepare_mesh(tank);prepare_mesh(trailer_model);
    void *parts[]={other_model,cis,tank,barrel};
    for(unsigned i=0;i<4;i++){
        assert(fuel_source_at(other,i)==parts[i]);
        FIELD(float,parts[i],0x3ec)=500;
    }
    native_fuel_targets(other,&roster,15,-1,0,0);
    assert(menu_action==-1);
    for(int a=0;a<4;a++)for(int b=0;b<4;b++)if(a!=b){
        for(int i=0;i<4;i++)FIELD(float,parts[i],0x3e8)=i==a?270:20;
        select_pump(a,parts[b]);
        assert(pump_busy && !queue_pour(&menu_scan,0,1,1));
        fuel_tick(&roster,driver,99,now);
        assert(!pump_busy);
        for(int i=0;i<4;i++)assert(FIELD(float,parts[i],0x3e8)==(i==a?135:i==b?155:20));
    }
    FIELD(float,other_model,0x3e8)=120;
    FIELD(float,tank,0x3e8)=480.5f;
    select_pump(0,tank);FIELD(float,extra,0x1b0)=450;
    fuel_tick(&roster,driver,99,now);
    assert(!pump_busy && FIELD(float,other_model,0x3e8)==120);
    FIELD(float,extra,0x1b0)=412;
    select_pump(0,tank);fuel_tick(&roster,driver,100,now);
    assert(!pump_busy && FIELD(float,other_model,0x3e8)==120);
    select_pump(0,tank);fuel_tick(&roster,driver,99,now);
    assert(!pump_busy && FIELD(float,other_model,0x3e8)==100.5f && FIELD(float,tank,0x3e8)==500);
    select_pump(0,tank);assert(!pump_busy);
    FIELD(void*,other,0x620)=NULL;
    roster.end=roster.capacity=vehicles+3;
    select_pump(0,trailer_model);
    assert(pump_busy);
}
#define OWNER 0x0110000100000001ULL
#define GUEST 0x0110000100000002ULL
void STEP(int host,unsigned tick){
    const SteamId peer=host?GUEST:OWNER;
    SteamId members[]={OWNER,GUEST};
    uint64_t now=fake_clock=1000+tick*100;
    if(!tick){
        session.steam=(Steam){.matchmaking=(void*)(uintptr_t)(host?OWNER:GUEST),.self=host?OWNER:GUEST,
            .lobby=99,.set=send_data,.get=get_data};
        session.driver=driver; session.world=&roster; session.epoch=host?31:41;
        FIELD(void*,driver,0x10)=other;
        FIELD(void*,other,0x10)=other_model;
        FIELD(uint16_t,other_model,0x50)=90;
        FIELD(void*,cab,0x10)=model;
        FIELD(void*,cab,0x18)=engine;
        FIELD(uint16_t,model,0x50)=host?10:21;
        FIELD(uintptr_t,engine,0x70)=24;
        FIELD(uint32_t,cab,0xcc)=1000;
        FIELD(float,model,0x3ec)=300;
        FIELD(float,model,0x3e8)=host?50:0;
        FIELD(uint32_t,body,0x3f4)=100;
        FIELD(Vector,cab,0x150)=(Vector){addons,addons+1,addons+1};
        /* Preallocated guest objects have no valid pose until create_truck. */
        if(host) identity(cab+0x180);
        identity(body+0x2d8);
        Pose first={0}, second={0};
        first[12]=432.6f; first[13]=18.f; first[14]=377.4f;
        second[12]=432.6f; second[13]=18.7f; second[14]=377.2f;
        assert(parking_overlap(first,second));
        second[12]+=6.f;
        assert(!parking_overlap(first,second));
        /* A detached tank and cab share a pivot. Test both load orders,
         * using a valid quarter turn and a long model name on the roster. */
        Pose cart={0,0,1,0, 0,1,0,0, -1,0,0,0, 108.27f,18.92f,-401.74f,1};
        Pose center;
        memcpy(center,cart,sizeof center);
        parking_center(center,"trailer_cistern_cart");
        assert(fabsf(center[14]+408.2435f)<0.001f);
        identity(center);
        parking_center(center,"trailer_utility_cart");
        assert(fabsf(center[12]+6.292f)<0.001f);
        identity(center);
        parking_center(center,"trailer_medium_cart");
        assert(fabsf(center[12]+6.877f)<0.001f);
        RigState parked={0};
        memcpy(parked.parts[0].pose,cart,sizeof cart);
        strcpy(parked.parts[0].asset,"trailer_cistern_cart");
        memcpy(other+0x180,cart,sizeof cart);
        name_model(other_model,"truck");
        assert(!parking_blocked(&parked));
        assert(!memcmp(parked.parts[0].pose,cart,sizeof cart));
        FIELD(float,other,0x1b8)=-408.2435f;
        assert(parking_blocked(&parked));
        memcpy(other+0x180,cart,sizeof cart);
        char tank_name[]="trailer_cistern_cart";
        FIELD(String,other_model,0x3a8)=(String){.heap=tank_name,.size=strlen(tank_name),.capacity=31};
        assert(parking_blocked(&parked));
        strcpy(parked.parts[0].asset,"truck");
        assert(!parking_blocked(&parked));
        parked.parts[0].pose[14]=-408.2435f;
        assert(parking_blocked(&parked));
        memset(other+0x180,0,sizeof cart);
        memset(other_model+0x3a8,0,sizeof(String));
        name_model(model,"truck");name_model(body,"flatbed");
        if(host){
            Pose marker;
            identity(marker);
            marker[13]=0.7f;
            void *scene=FIELD(void*,model,0x58);
            FIELD(void*,model,0x58)=engine;
            assert(occupied_start_marker("truck",marker));
            assert(occupied_start_marker(NULL,marker));
            assert(!occupied_start_marker("different",marker));
            marker[12]=1.2f;
            assert(!occupied_start_marker("truck",marker));
            marker[12]=0;
            FIELD(void*,model,0x58)=NULL;
            assert(!occupied_start_marker("truck",marker));
            FIELD(void*,model,0x58)=scene;
        }
        if(towing){
            FIELD(void*,trailer_car,0x10)=trailer_model;
            FIELD(uint16_t,trailer_model,0x50)=host?11:22;
            FIELD(uint32_t,trailer_car,0xcc)=700;
            FIELD(float,trailer_model,0x3ec)=1200;
            FIELD(float,trailer_model,0x3e8)=host?900:0;
            FIELD(uint32_t,trailer_model,0x3f4)=400;
            if(host) identity(trailer_car+0x180);
            name_model(trailer_model,"trailer");
            Hitch joint={.tractor={.node="rear"},.trailer={.node="front"}};
            if(host){
                assert(connect_trailer(cab,trailer_car,&joint));
                select_truck(cab);
            }
        }
    }
    if(host && towing && tick==2){
        assert(FIELD(void*,driver,0x10)==cab && FIELD(void*,cab,0x620)==trailer_car);
        assert(FIELD(float,trailer_model,0x3e8)==900);
        select_truck(other);
    }
    if(reentry && host){
        if(tick==24){
            assert(FIELD(void*,cab,0x620)==trailer_car);
            select_truck(cab);
        }
        if(tick==25) detach_trailer(cab);
        if(tick==27) select_truck(other);
    }
    if(host && tick==66){
        FIELD(void*,other,0x6d8)=cab;
        FIELD(void*,cab,0x6d8)=other;
        FleetWinch(other);
        FIELD(float,cab,0x1b0)=182;
        FIELD(void*,other,0x6d8)=FIELD(void*,cab,0x6d8)=NULL;
    }
    if(host && tick>=69 && tick<=72) FIELD(float,cab,0x1b0)+=0.5f;
    if(host && tick>=73 && tick<=79) FIELD(float,cab,0x1b4)=4.0f+(tick%2)*0.01f;
    if(host && tick==84){
        Pose rotated={-1,0,0,0,0,1,0,0,0,0,-1,0,184,4,-68,1};
        memcpy(cab+0x180,rotated,sizeof rotated);
    }
    if(host && tick==110 && catalog_case==3) select_truck(cab);
    if(!host && tick==110){
        assert(mirror_count==1);
        FIELD(void*,other,0x6d8)=cab;
        FIELD(void*,cab,0x6d8)=other;
        FleetWinch(other);
    }
    if(!host && tick==118){
        assert(transaction(peer,TAKE_WINCH)->confirmed);
        FIELD(float,cab,0x1b0)=200;
        FIELD(void*,other,0x6d8)=FIELD(void*,cab,0x6d8)=NULL;
    }
    if(!host && tick>=119 && tick<=124){
        FIELD(float,cab,0x1b0)=200+(tick-118)*0.25f;
        FIELD(uint32_t,cab,0xc8)=30+(tick-118);
    }
    if(!host && (tick==140 || tick==150)){
        FIELD(void*,other,0x6d8)=cab;
        FIELD(void*,cab,0x6d8)=other;
        FleetWinch(other);
    }
    if(!host && (tick==148 || tick==155))
        FIELD(void*,other,0x6d8)=FIELD(void*,cab,0x6d8)=NULL;
    if(!host && tick>=155 && tick<=185)
        FIELD(float,cab,0x1b0)=210+(tick-155)*0.25f;
    if(disconnect && host && tick>=14 && tick<=16){
        samples.end=remote_parts+((tick==14 || disconnect>=2)?2:1);
        for(unsigned j=0;j<(unsigned)(samples.end-samples.begin);j++){
            unsigned char *r=remote_records[j];
            FIELD(uint16_t,r,0)=21+j;
            String *label=(String*)(r+8);
            strcpy(label->local,j?"trailer":"truck");
            label->size=strlen(label->local);label->capacity=15;
            FIELD(uint8_t,r,0x275)=1;
            FIELD(uint32_t,r,0x278)=0x3146524d;
            FIELD(uint64_t,r,0x280)=now;
            FIELD(float,r,0x6c)=1;
            FIELD(float,r,0x88)=tick==14?40+j:90+j;
            FIELD(float,r,0x28)=tick==14?20+j:80+j;
            FIELD(uint32_t,r,0x2c)=tick==14?10+j:120+j;
            if(tick==15 && disconnect==3) {
                if(j) FIELD(uint32_t,r,0x2c)=701;
                else FIELD(float,r,0x28)=301;
            }
            if(tick==16) FIELD(float,r,0x6c)=NAN;
        }
    }
    if(disconnect && tick>=17){
        samples.end=remote_parts;
        memset(remote_records,0,sizeof remote_records);
        for(size_t i=0;i<MAX_LOANS;i++)if(session.loans[i].peer)
            poll_peer(&session.loans[i],NULL,false,false,now);
        if(tick==36) assert(transaction(peer,GIVE_SEAT)->phase==LENDING);
        if(tick==38){
            assert(!transaction(peer,GIVE_SEAT));
            assert(FIELD(float,cab,0x1b0)==90 && FIELD(float,model,0x3e8)==(disconnect==3?20:80) && FIELD(uint32_t,cab,0xc8)==120);
            assert(FIELD(float,trailer_car,0x1b0)==(disconnect>=2?91:41));
            assert(FIELD(float,trailer_model,0x3e8)==(disconnect>=2?81:21));
            assert(FIELD(uint32_t,trailer_car,0xc8)==(disconnect==2?121:11));
            assert(FIELD(void*,cab,0x620)==(disconnect>=2?trailer_car:NULL));
        }
        return;
    }
    discover_parking(members,2);
    for(size_t i=0;i<MAX_LOANS;i++)if(session.loans[i].peer)
        poll_peer(&session.loans[i],NULL,!!trusted_count,true,now);
    track_peers(trusted,trusted_count,members,2);
    publish_parking(now);
    if(reentry && host && tick==27) assert(published.count==2);
    if(host && towing && tick<2)assert(!listing_for(&published,truck_id(cab)));
    if(host && towing && tick==6){
        const Listing *rig=listing_for(&published,truck_id(cab));
        assert(rig && rig->ids[TRAILER]==truck_id(trailer_car));
    }
    /* At 95 the guest may already have claimed the cab in this tick. */
    if(host && tick>=66 && tick<95){
        assert(published.count==1);
        assert(published.entries[0].revision==(tick<80?0:tick<92?1:2));
    }
    if(host && tick==95)
        assert(published.count==(transaction(peer,GIVE_SEAT)->phase==LENDING?0:1));
    if(!host){
        sync_parking(NULL,now);
        if(catalog_case && tick>=110 && (tick==110 || catalog_case!=1)){
            bool held=catalog_case!=3 && tick<114;
            assert((mirror_for(cab)!=NULL)==held);
            assert((FIELD(void*,other,0x6d8)==cab)==held);
            for(size_t i=0;i<MAX_LOANS;i++)
                assert(session.loans[i].phase!=REQUESTING && session.loans[i].phase!=BORROWED);
        }
        finish_seat_change(now);
        if(reentry && tick>=24){
            if(tick==26) assert(!mirror_for(cab));
            if(tick==28) assert(!mirror_for(cab) && mirror_for(trailer_car));
            if(tick==31){
                assert(mirror_count==2 && mirror_for(cab) && FleetOwns(driver,cab,1));
                assert(!FIELD(void*,cab,0x620) && !FIELD(void*,trailer_car,0x618));
                TruckState refreshed;
                assert(capture(cab,&refreshed) && !strcmp(refreshed.addons[0].asset,"kraz_carriage"));
                assert(FleetSelectRemote(cab));
            }
            if(tick==38){
                assert(transaction(peer,TAKE_SEAT)->confirmed && FIELD(void*,driver,0x10)==cab);
                assert(mirror_count==1 && mirror_for(trailer_car));
            }
            return;
        }
        if(towing && tick==194) assert(FleetSelectRemote(cab));
        if(towing && tick==201){
            assert(FIELD(void*,driver,0x10)==cab && FIELD(void*,cab,0x620)==trailer_car);
            detach_trailer(cab);
            FIELD(float,trailer_car,0x1b0)=214;
            FIELD(float,trailer_model,0x3e8)=341;
            FIELD(float,cab,0x1b0)=245;
            select_truck(other);
        }
        if(tick>=148 && tick<185) assert(transaction(peer,TAKE_WINCH)->phase==BORROWED);
        if(tick==185) assert(transaction(peer,TAKE_WINCH)->phase==RETURNING);
        if(tick==68) assert(mirror_count==1 && FIELD(float,cab,0x1b0)==182);
        if(tick==83) assert(mirror_count==1 && FIELD(float,cab,0x1b0)==184);
        if(tick==95){
            assert(mirror_count==1 && FIELD(float,cab,0x180)==-1 && FIELD(float,cab,0x1b0)==184);
            assert(FleetSelectRemote(cab));
        }
        if(tick==101) assert(FIELD(void*,driver,0x10)==cab && FIELD(float,cab,0x1b0)==184);
        if(towing && tick==101){
            assert(FIELD(void*,cab,0x620)==trailer_car);
            /* The fake hitch has no physics solver. Move the cart with the cab
             * after the earlier towing test so the hose reaches the recipient. */
            FIELD(float,trailer_car,0x1b0)=FIELD(float,cab,0x1b0);
            identity(other+0x180);
            memcpy(other+0x1b0,cab+0x1b0,12);
            FIELD(float,other,0x1b0)+=5;
            FIELD(void*,other,0x18)=engine;
            name_model(other_model,"other");
            prepare_mesh(other_model);
            FIELD(float,other_model,0x3ec)=300;
            FIELD(float,other_model,0x3e8)=20;
            unsigned index=0;
            while(index<16 && fuel_source_at(cab,index)!=trailer_model)++index;
            assert(index<16);
            select_pump(index,other_model);
            assert(pump_busy);
            fuel_tick(&roster,driver,99,now);
            assert(!pump_busy && FIELD(float,other_model,0x3e8)==300);
            assert(FIELD(float,trailer_model,0x3e8)==531);
        }
        if(tick==102) select_truck(other);
        if(towing && tick==109){
            assert(FIELD(void*,driver,0x10)==other);
            assert(FIELD(float,other_model,0x3e8)==300);
            assert(FIELD(float,trailer_model,0x3e8)==531);
            assert(transaction(peer,TAKE_SEAT)->phase==IDLE);
            puts("PASS: owner parks coupled rig, guest uses trailer to fill own truck, returns rig with 531 L");
        }
        if(tick==8){
            assert(mirror_count==1 && FIELD(float,model,0x3e8)==50);
            if(towing) assert(mirrors[0].parts[1]==trailer_car && FIELD(float,trailer_model,0x3e8)==900);
            assert(FleetSelectRemote(cab));
            assert(transaction(peer,TAKE_SEAT)->phase==REQUESTING);
        }
        if(tick==15){
            assert(FIELD(void*,driver,0x10)==cab && transaction(peer,TAKE_SEAT)->confirmed);
            FIELD(float,model,0x3e8)=240;
            FIELD(uint32_t,cab,0xc8)=180;
            name_model(body,reentry?"kraz_carriage":"repair_box");
            FIELD(uint32_t,body,0x3f0)=70;
            Pose moved={0,0,-1,0,0,1,0,0,1,0,0,0,125,4,-68,1};
            memcpy(cab+0x180,moved,sizeof moved);
            if(towing){
                assert(FIELD(void*,cab,0x620)==trailer_car);
                FIELD(float,trailer_model,0x3e8)=622;
                FIELD(uint32_t,trailer_model,0x3f0)=117;
                FIELD(uint32_t,trailer_car,0xc8)=81;
                moved[14]=-62;
                memcpy(trailer_car+0x180,moved,sizeof moved);
            }
            select_truck(other);
        }
        if(tick==24){
            assert(mirror_count==1 && transaction(peer,TAKE_SEAT)->phase==IDLE);
            mirrors[0].towed=true;
            FIELD(float,cab,0x1b0)=171;
        }
    }
    if(towing && host && tick==205){
        assert(transaction(peer,GIVE_SEAT)->phase==LENDING);
        assert(FIELD(float,model,0x3e8)==290 && FIELD(float,trailer_model,0x3e8)==531);
        assert(FIELD(float,cab,0x1b0)!=245);
    }
    if(towing && tick==232){
        assert(transaction(peer,host?GIVE_SEAT:TAKE_SEAT)->phase==IDLE);
        assert(!FIELD(void*,cab,0x620) && FIELD(float,cab,0x1b0)==245);
        if(host){
            assert(!FIELD(void*,trailer_car,0x618) && FIELD(float,trailer_car,0x1b0)==214);
            assert(FIELD(float,trailer_model,0x3e8)==341);
        }else {
            assert(mirror_count==2 && mirror_for(trailer_car) && mirror_for(cab));
            assert(FleetSelectRemote(trailer_car) && !pending_seat.until);
            assert(FleetOwns(driver,trailer_car,0));
            FIELD(void*,other,0x6d8)=trailer_car;
            FIELD(void*,trailer_car,0x6d8)=other;
            FleetWinch(other);
        }
    }
    if(towing && !host && tick==240){
        assert(transaction(peer,TAKE_WINCH)->confirmed);
        FIELD(float,trailer_car,0x1b0)=262;
        FIELD(void*,other,0x6d8)=FIELD(void*,trailer_car,0x6d8)=NULL;
    }
    if(towing && host && tick==240){
        assert(cart_in_use(trailer_car) && !FleetOwns(driver,trailer_car,0));
        Hitch hitch={.tractor={.node="rear"},.trailer={.node="front"}};
        assert(connect_trailer(other,trailer_car,&hitch));
        FleetHitch(other,trailer_car);
        assert(!FIELD(void*,other,0x620) && !FIELD(void*,trailer_car,0x618));
        FIELD(void*,other,0x6d8)=trailer_car;
        FIELD(void*,trailer_car,0x6d8)=other;
        FIELD(void*,other,0x6b8)=engine;
        FleetWinch(other);
        assert(!FIELD(void*,other,0x6d8) && !FIELD(void*,trailer_car,0x6d8));
        FIELD(void*,other,0x6b8)=NULL;
    }
    if(towing && tick==256){
        assert(FIELD(float,trailer_car,0x1b0)==262);
        if(!host){
            assert(mirror_for(trailer_car));
            Hitch hitch={.tractor={.node="rear"},.trailer={.node="front"}};
            FleetHitch(other,trailer_car);
            assert(!mirror_for(trailer_car)->towed);
            assert(connect_trailer(other,trailer_car,&hitch));
            FleetHitch(other,trailer_car);
            assert(mirror_for(trailer_car)->towed);
        }
    }
    if(towing && tick==299){
        assert(FIELD(void*,driver,0x10)==other);
        if(host) assert(transaction(peer,GIVE_WINCH)->phase==LENDING);
        else {
            assert(transaction(peer,TAKE_WINCH)->phase==BORROWED);
            assert(FIELD(void*,other,0x620)==trailer_car && FIELD(void*,trailer_car,0x618)==other);
            FIELD(float,trailer_car,0x1b0)=412;
            FIELD(float,trailer_model,0x3e8)=123;
            FIELD(uint32_t,trailer_car,0xc8)=176;
            detach_trailer(other);
        }
    }
    if(towing && tick==320){
        assert(FIELD(float,trailer_car,0x1b0)==412 && !FIELD(void*,trailer_car,0x618));
        assert(FIELD(float,trailer_model,0x3e8)==123 && FIELD(uint32_t,trailer_car,0xc8)==176);
        assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
        if(!host) assert(mirror_count==2 && mirror_for(trailer_car));
    }
    if(towing && tick>=321 && tick<=370){
        static int saw_cart_reservation;
        if(!host && tick==321)test_fuel(now);
        fuel_tick(&roster,driver,99,now);
        if(host){
            const Fleet *reservation=find_truck(trailer_car,true);
            if(reservation){
                assert(reservation->intent==TRAILER_FUEL && !reservation->model_count[0]);
                assert(!FleetIsLent(trailer_car));
                saw_cart_reservation=1;
            }
        }
        if(tick==370){
            if(host)assert(saw_cart_reservation && known_trailer(trailer_car));
            assert(!pump_busy && FIELD(float,trailer_model,0x3e8)==223);
            if(!host)assert(FIELD(float,other_model,0x3e8)==0.5f);
            assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
        }
    }
    if(towing && !host && tick==371) assert(FleetSelectRemote(cab));
    if(towing && !host && tick==380){
        assert(FIELD(void*,driver,0x10)==cab && mirror_for(trailer_car));
        Hitch joint={.tractor={.node="new_rear"},.trailer={.node="new_front"}};
        assert(connect_trailer(cab,trailer_car,&joint));
        FleetHitch(cab,trailer_car);
    }
    if(towing && !host && tick==395){
        assert(transaction(peer,TAKE_SEAT)->confirmed && transaction(peer,TAKE_WINCH)->confirmed);
        assert(FIELD(void*,driver,0x10)==cab && FIELD(void*,cab,0x620)==trailer_car);
        FIELD(float,cab,0x1b0)=435;
        FIELD(float,trailer_car,0x1b0)=441;
        FIELD(float,trailer_model,0x3e8)=144;
        select_truck(other);
        /* An identical physical joint across different owners must stay
         * borrowed even when the guest is in a third truck. */
        Fleet *a=transaction(peer,TAKE_SEAT), *b=transaction(peer,TAKE_WINCH);
        b->peer=peer+10;
        update_loan(a,NULL,NULL,now);
        update_loan(b,NULL,NULL,now);
        assert(a->phase==BORROWED && b->phase==BORROWED && !a->released_at && !b->released_at);
        assert(FIELD(void*,cab,0x620)==trailer_car && FIELD(void*,trailer_car,0x618)==cab);
        b->peer=peer;
    }
    if(towing && host && tick==407){
        assert(transaction(peer,GIVE_SEAT)->phase==LENDING && transaction(peer,GIVE_WINCH)->phase==LENDING);
        assert(!FIELD(void*,cab,0x620));
    }
    if(towing && tick==440){
        assert(transaction(peer,host?GIVE_SEAT:TAKE_SEAT)->phase==IDLE);
        assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
        RigState rig;
        assert(capture_rig(cab,trailer_car,&rig) && rig.coupled);
        assert(!strcmp(rig.hitch.tractor.node,"new_rear") && !strcmp(rig.hitch.trailer.node,"new_front"));
        assert(rig.parts[0].pose[12]==435 && rig.parts[1].pose[12]==441 && rig.parts[1].fuel==144);
        if(host) assert(published.count==1 && published.entries[0].ids[1]==truck_id(trailer_car));
        else assert(mirror_count==1 && mirror_for(cab)==mirror_for(trailer_car));
    }
    if(tick==192){
        assert(FIELD(float,cab,0x1b0)==217.5f);
        assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
    }
    if(tick==138){
        assert(FIELD(float,cab,0x1b0)==201.5f && FIELD(uint32_t,cab,0xc8)==36);
        assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
    }
    if(tick==36 && !host){
        assert(mirror_count==1);
        FIELD(float,model,0x3e8)=290;
        FIELD(uint32_t,cab,0xc8)=30;
        if(towing) FIELD(float,trailer_model,0x3e8)=811;
    }
    if(towing && (tick==23 || tick==65 || tick==192)){
        RigState rig;
        assert(capture_rig(cab,trailer_car,&rig) && rig.coupled);
        assert(!strcmp(rig.hitch.tractor.node,"rear") && !strcmp(rig.hitch.trailer.node,"front"));
        assert(rig.parts[1].fuel==(tick==23?622:tick==192?531:811) && rig.parts[1].repair==117);
        assert(rig.parts[1].damage==81 && rig.parts[1].pose[14]==-62 && rig.parts[1].pose[2]==-1);
    }
    if(tick==23||(!reentry && tick==35)||tick==65){
        TruckState final;
        assert(capture(cab,&final));
        assert(final.pose[12]==(tick==23?125:171) && final.pose[14]==-68 && final.pose[2]==-1);
        assert(final.fuel==(tick==65?290:240) && final.damage==(tick==65?30:180) && final.addons[0].repair==70);
        assert(!strcmp(final.addons[0].asset,reentry?"kraz_carriage":"repair_box"));
        assert(FIELD(void*,driver,0x10)==other);
        assert(transaction(peer,host?GIVE_SEAT:TAKE_SEAT)->phase==IDLE);
        assert(transaction(peer,host?GIVE_WINCH:TAKE_WINCH)->phase==IDLE);
    }
}
'''
main=r'''
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <assert.h>
typedef uint64_t Id;
static struct {Id who;char key[128],value[8192];} records[100];
static unsigned n;
static unsigned tick;
static char stale[8192];
int towing,disconnect,reentry,catalog_case;
static char coupled[8192];
void send_data(void *who,Id lobby,const char *key,const char *value){
    unsigned i=0;
    while(i<n&&(records[i].who!=(Id)who||strcmp(records[i].key,key)))i++;
    if(i==n)n++;
    assert(n<=100&&strlen(key)<128&&strlen(value)<8192&&lobby==99);
    records[i].who=(Id)who;
    strcpy(records[i].key,key);strcpy(records[i].value,value);
}
const char *get_data(void *who,Id lobby,Id peer,const char *key){
    if((uint32_t)peer==1 && strstr(key,"_cars") &&
        ((catalog_case==1 && tick==110) || (catalog_case==2 && tick>=110)))return "";
    /* Withhold the standalone cart's RETURN, then delay only the cab's ACK. */
    if((uint32_t)peer==2 && tick>=398 && tick<=410 && !strcmp(key+strlen(key)-2,"v3"))return "";
    if((uint32_t)peer==1 && tick>=411 && tick<=417 && !strcmp(key+strlen(key)-2,"v0"))return "";
    for(unsigned i=0;i<n;i++)if(records[i].who==peer&&!strcmp(records[i].key,key)){
        /* Steam can deliver the new catalog before the cab record. */
        if(reentry && (uint32_t)peer==1 && strstr(key,"000000000000000bv")){
            if(tick<24) strcpy(coupled,records[i].value);
            if(tick>=27 && tick<=28){assert(*coupled);return coupled;}
        }
        if((uint32_t)peer==2 && !strcmp(key+strlen(key)-2,"t1")){
            if(tick<192) strcpy(stale,records[i].value);
            if(tick>=202 && tick<208){assert(*stale);return stale;}
        }
        return records[i].value;
    }
    return "";
}
void owner(int,unsigned);void guest(int,unsigned);
int main(int argc,char **argv){
    reentry=argc>1 && strchr(argv[1],'R');
    towing=argc>1 && strchr(argv[1],'T');
    int guest_first=argc>1 && strchr(argv[1],'G');
    catalog_case=strchr(argv[1],'M')?1:strchr(argv[1],'P')?2:strchr(argv[1],'W')?3:0;
    disconnect=strchr(argv[1],'D')?1:strchr(argv[1],'C')?2:strchr(argv[1],'X')?3:0;
    for(unsigned i=0;i<=((disconnect||reentry)?38:towing?440:192);i++){
        tick=i;
        if(disconnect && i>=14){owner(1,i);continue;}
        if(guest_first)guest(0,i);
        if(i!=9 && i!=16 && i!=17 && i!=26)owner(1,i);
        if(!guest_first)guest(0,i);
        if((catalog_case==2 && i==114) || (catalog_case==3 && i==110)){
            puts(catalog_case==2?"PASS: missing catalog times out":"PASS: owner withdrawal disconnects winch immediately");
            return 0;
        }
    }
    if(reentry){puts("PASS: platform return, owner detaches, delayed solo record, guest retakes cab");return 0;}
    if(disconnect){printf("PASS: disconnect, discarded invalid rotation, %s\n",disconnect==3?"independent resource fallback":disconnect==2?"current trailer sample":"older trailer sample");return 0;}
    if(towing) puts("PASS: stale trailer held back, detached trailer, 12 tank routes, full tank, distance, lobby, parked fuel return, foreign hitch held, joint return with delayed cart and cab ACK");
    printf("PASS (%s first, %s): parking, driving, fuel, damage, body, repairs, pose, towing, parked service, delayed returns, owner winch, roll, rotation, reselection, guest coast, reattach and timeout\n",guest_first?"guest":"owner",towing?"trailer":"solo");
}
'''
with tempfile.TemporaryDirectory() as work:
    tmp=Path(work)
    cfg=b.ranges.read_config(src.parent/'MudRunnerGearKeys'/'RangeBindings.json')
    (tmp/'CoopKeys.generated.h').write_text(b.generated_header(cfg,['trailer']))
    for role in ['owner','guest']:
        (tmp/(role+'.c')).write_text('#define STEP '+role+'\n'+code,'utf8')
    (tmp/'main.c').write_text(main)
    exe=tmp/'handoff.exe'
    subprocess.run([sys.argv[1],'cc','-fms-extensions','-std=c17','-O2','-UNDEBUG','-I',str(tmp),'-I',str(src),'owner.c','guest.c','main.c','-luser32','-lgdi32','-lcrypt32','-lbcrypt','-o',str(exe)],cwd=work,check=True)
    for mode in ('OM','GTM','OP','OW','OTR','GTR','OTC','OTD','OTX','O','G','OT','GT'):
        subprocess.run([exe,mode],cwd=work,check=True,timeout=10)
