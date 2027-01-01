"""Run from the game root with the Zig executable path as the argument.
Compile the current C helpers against synthetic trucks, a mock Steam
mailbox and a mock save writer. No game code or real saves are loaded.
"""
from pathlib import Path
import tempfile,subprocess,sys
c=Path("MudRunnerSharedFleet/SteamFleet.c").read_text("utf8")
h=Path("MudRunnerSharedFleet/CoopParking.h").read_text("utf8")
controls=Path("MudRunnerSharedFleet/CoopControls.h").read_text("utf8")
test=c[:c.index("static void *placing_truck;")]+"\n"+next(line for line in c.splitlines() if line.startswith("#define FIELD("))+"\n"
test+=c[c.index("static size_t vector_size("):c.index("static bool present(")]
test+="#define OPTION(flag) true\n"
test+=h[:h.index("} Parked;")+9]+"\n"
test+=h[h.index("static bool read_levels("):h.index("static bool external_hitch(")]
test+=c[c.index("static bool same_truck("):c.index("static uint16_t truck_id(",c.index("static bool same_truck("))]
test+=h[h.index("static bool returned_configuration("):h.index("static bool park_returned(")]
test+=c[c.index("static bool matches("):c.index("static Vector *remote_trucks(")]
test+="static int receipts; static void publish(const Fleet *l,unsigned m,const RigState *r){if(m==ACK&&!r) ++receipts;}\n"
test+=c[c.index("static void finish_receipt("):c.index("static void update_loan(")]
test+=c[c.index("static Fleet *transaction("):c.index("static void track_peers(")]
test+="""
static bool includes(const SteamId *members,size_t n,SteamId id){for(size_t i=0;i<n;i++) if(members[i]==id)return true;return false;}
static int skipped;
static bool receive(SteamId from,SteamId to,unsigned ch,Message *p){
    bool take=ch&1;
    SteamId b=take?from:to,o=take?to:from;
    if(skipped && b==1 && o==2 && ch==TAKE_SEAT)return false;
    *p=(Message){.message=take?ACCEPTED:READY,.sender=from,.receiver=to,.ticket=11,.publication=44,.aliases={10,11},.originals={7,8},.intent=SEAT};
    return true;
}
#define show_parked_model(...) ((void)0)
#define hide_parked_model(...) ((void)0)
#define mark_remote_loan(...) ((void)0)
"""
test+=c[c.index("static bool matching_offer("):c.index("static void close_session(")]
test+="""
#ifdef NDEBUG
#error assertions disabled
#endif
#include <assert.h>
#include <stdio.h>
static Vector world;
static Vector *truck_list(void){return &world;}
static void *game_world(void){return &world;}
static void *saved_trucks[MAX_WORLD_TRUCKS], *placing_truck;
static size_t mirror_count;
static Parked mirrors[MAX_PARKED];
static bool save_coupling(const Fleet *l){return false;}
static void *previous_truck(const Fleet *l){return NULL;}
"""
test+=c[c.index("static bool present("):c.index("static bool owned_by_driver(")]
test+=c[c.index("static uint16_t truck_id("):c.index("static bool valid_hitch_point(")]
test+=c[c.index("static const Fleet *find_truck("):c.index("/* Keep the refresh independently")]
test+=h[h.index("static Parked *mirror_for("):h.index("static bool is_parked_copy(")]
test+=h[h.index("static const char catalog_key"):h.index("static Parked mirrors[")]
test+="""
static SteamId trusted[MAX_PEERS], roster[MAX_MEMBERS];
static size_t trusted_count;
static bool access_disabled;
static char wire_catalog[8192], fake_globals[0xbc0000], fake_network[0x100];
#define GLOBAL(type,offset) FIELD(type,fake_globals,offset)
static int member_count(void *m,SteamId l){return 2;}
static SteamId member_at(void *m,SteamId l,int i){return roster[i];}
static const char *member_data(void *m,SteamId l,SteamId p,const char *key){
    return p==roster[1] && !strcmp(key,catalog_key) ? wire_catalog : "";
}
static void set_catalog(uint64_t epoch,uint32_t format){
    Catalog cat={.member=roster[1],.epoch=epoch,.lobby=session.steam.lobby,.format=format};
    DWORD len=sizeof wire_catalog;
    assert(CryptBinaryToStringA((BYTE*)&cat,offsetof(Catalog,entries),CRYPT_STRING_BASE64|CRYPT_STRING_NOCRLF,wire_catalog,&len));
}
static void set_epoch(uint64_t epoch){set_catalog(epoch,version);}
"""
test+=c[c.index("static size_t lobby_members(const Steam *steam, SteamId members[MAX_MEMBERS]) {"):c.index("static uint64_t random_ticket(")]
test+=h[h.index("static bool read_catalog("):h.index("static const Listing *listing_for(")]
test+=controls[controls.index("__declspec(dllexport) unsigned FleetConsent("):]
test+="static ULONGLONG next_poll; static uint64_t random_ticket(void){return 123;}\n"
test+=h[h.index("static bool intact("):h.index("static bool read_levels(")]
test+=c[c.index("static bool winch_free("):c.index("static bool capture_addon(")]
test+="""
static char cars[7][0x700],models[7][0x100],driver[0x100];
static int stashed, awakened;
static bool trailer_asset(const char *name){return !strcmp(name,"cart");}
static bool standalone_trailer(const void *t){return t==cars[1];}
static void *parked_local(uint16_t id,uint64_t pub){return id==51 ? cars[1]:cars[0];}
static bool capture_rig(void *truck,void *part,RigState *out){
    *out=(RigState){0};
    strcpy(out->parts[0].asset,standalone_trailer(truck)?"cart":"cab");
    return true;
}
static bool stash_owner(Fleet *l,unsigned part,void *t,size_t n){++stashed;return true;}
static void wake_owner(const Fleet *l,unsigned part,void *t){++awakened;}
static void place_rig_part(void *t,const TruckState *s,bool loaded){FIELD(float,t,0x180)=s->pose[12];}
static void apply_resources(void *t,const TruckState *s){FIELD(uint32_t,t,0xc8)=s->damage;}
static void release_rope(void *t,unsigned mode){assert(0);}
#define PROC(t,r) release_rope
#define show_notice(...) ((void)0)
#define select_truck(...) ((void)assert(0))
#define detach_trailer(...) ((void)assert(0))
#define connect_trailer(...) ((void)assert(0))
#define can_mount_configuration(...) false
#define replace_addons(...) false
#define set_resources(...) ((void)assert(0))
"""
test+=c[c.index("static void announce_return("):c.index("/* A detached trailer occupies")]
test+=c[c.index("static bool reserved_cart("):c.index("static bool is_parked_copy(")]
test+=c[c.index("static void accept_request("):c.index("static bool matching_rig(")]
test+=h[h.index("static void invalidate_parking("):h.index("__declspec(dllexport) void FleetHitch(")]
test+=h[h.index("static Fleet *claim_for("):h.index("static void cancel_request(")]
test+=c[c.index("__declspec(dllexport) bool FleetIsLent"):c.index("static bool save_coupling(")]
test+="""
#undef PROC
static void fake_save(void *unused){
    assert(world.end-world.begin==5);
    assert(world.begin[0]==cars[0] && world.begin[1]==cars[2] && world.begin[2]==cars[4] && world.begin[4]==cars[6]);
    assert(!FIELD(void*,cars[0],0x620) && !FIELD(void*,cars[2],0x618));
    assert(FIELD(void*,cars[4],0x620)==cars[5] && FIELD(void*,cars[5],0x618)==cars[4]);
    assert(FIELD(void*,driver,0x10)==cars[0]);
}
#define PROC(t,r) fake_save
"""
test+=c[c.index("typedef struct { void **slot; void *value; } SaveLink;"):]
test+="""
int main(void){
    {
        void *trucks[]={cars[0],cars[1],cars[2]};
        world=(Vector){trucks,trucks+3,trucks+3};
        session.world=&world;session.driver=driver;
        GLOBAL(void*,0xbb8228)=driver;
        FIELD(void*,driver,0x10)=cars[0];
        for(unsigned i=0;i<3;i++){
            FIELD(void*,cars[i],0x10)=models[i];
            FIELD(uint16_t,models[i],0x50)=50+i;
            strcpy(models[i]+0x60,"same_truck");
        }
        Fleet *owner=&session.loans[0];
        Message request={.intent=WINCH,.originals={51,INVALID_TRUCK},.publication=77};
        for(int race=0;race<3;++race){
            accept_request(owner,&request,100);
            assert(owner->phase==LENDING && !stashed && find_truck(cars[1],true)==owner);
            assert(!FleetIsLent(cars[1]) && FleetCollectMode(cars[1])==COLLECT_SKIP);
            RigState returned=owner->original;
            returned.parts[0].pose[12]=401+race;
            returned.parts[0].damage=25+race;
            if(race==1)FIELD(void*,cars[1],0x618)=cars[0];
            if(race==2)FIELD(void*,cars[1],0x6d8)=cars[0];
            restore_owner(owner,&returned);
            assert(!awakened && !find_truck(cars[1],true));
            assert(FIELD(float,cars[1],0x180)==401 && FIELD(uint32_t,cars[1],0xc8)==25);
            FIELD(void*,cars[1],0x618)=FIELD(void*,cars[1],0x6d8)=NULL;
        }
        request.originals[0]=50;
        accept_request(owner,&request,200);
        assert(stashed==1 && FleetIsLent(cars[0]));
        restore_owner(owner,NULL);
        assert(awakened==1);
        puts("PASS: standalone tow keeps owner in scene, skips network echo, returns pose and damage, preserves local joints, cab still stashed");
        mirror_count=trusted_count=2;
        for(unsigned i=0;i<2;++i){
            trusted[i]=101+i;
            mirrors[i]=(Parked){.peer=trusted[i],.epoch=44,.parts={cars[i+1]},.ids={51+i,INVALID_TRUCK},
                .entry={.publication=77,.ids={9,INVALID_TRUCK}}};
            session.loans[i]=(Fleet){.peer=trusted[i],.channel=TAKE_WINCH,.greeted=true,.peer_epoch=44};
        }
        FIELD(void*,cars[0],0x6d8)=cars[2];
        FIELD(void*,cars[2],0x6d8)=cars[0];
        FleetWinch(cars[0]);
        assert(!mirrors[0].towed && mirrors[1].towed);
        assert(request_truck(&mirrors[1],WINCH,100));
        assert(!claim_for(101,77) && claim_for(102,77)==&session.loans[1]);
        assert(session.loans[1].originals[0]==9 && session.loans[0].phase==IDLE);
        memset(cars,0,sizeof cars);memset(models,0,sizeof models);
        memset(driver,0,sizeof driver);memset(mirrors,0,sizeof mirrors);
        mirror_count=trusted_count=0;world=(Vector){0};memset(&session,0,sizeof session);
        puts("PASS: two parked trucks with matching owner-local IDs and tickets, winch targets only selected peer");
    }
    {
        game=1;
        session.world=&world;session.driver=driver;
        SteamId peer=0x0110000100000002ULL;
        roster[0]=0x0110000100000001ULL;roster[1]=peer;
        session.steam=(Steam){.self=roster[0],.lobby=55,.number=member_count,.member=member_at,.get=member_data};
        GLOBAL(void*,0xbae098)=fake_network;
        FIELD(SteamId,fake_network,0xf0)=55;
        GLOBAL(void*,0xbb8228)=driver;
        session.loans[0]=(Fleet){.peer=peer,.channel=GIVE_SEAT,.peer_epoch=77,.greeted=true};
        discover_parking(roster,2);
        assert(!trusted_count && !FleetConsent(peer,1));
        set_catalog(77,0x464d000d);
        discover_parking(roster,2);
        assert(!trusted_count && !FleetConsent(peer,1));
        set_epoch(77);
        discover_parking(roster,2);
        for(unsigned action=1;action<=2;++action){
            assert(FleetConsent(peer,action)==1);
            access_disabled=true;
            assert(!FleetConsent(peer,action));
            access_disabled=false;
            wire_catalog[0]=0;
            assert(!FleetConsent(peer,action));
            set_epoch(78);
            assert(!FleetConsent(peer,action));
            set_epoch(77);
            session.loans[0].greeted=false;
            assert(!FleetConsent(peer,action));
            session.loans[0].greeted=true;
            assert(!FleetConsent(peer+1,action));
            assert(FleetConsent(peer,action)==1);
        }
        assert(!FleetConsent(peer,3));
        memset(&session,0,sizeof session);
        puts("PASS: vanilla and old peers ignored, both consent actions, F7, withdrawal and rejoin between polls, unknown requester");
    }
    {
        void *all[7];
        for(int i=0;i<7;i++){
            all[i]=cars[i];
            FIELD(void*,cars[i],0x10)=models[i];
            FIELD(uint16_t,models[i],0x50)=i;
        }
        world=(Vector){all,all+7,all+7};
        session.world=&world;session.driver=driver;
        session.loans[0]=(Fleet){.proxy={cars[3],cars[6]},.aliases={3,22},.previous=cars[0],.previous_id=0};
        mirrors[0]=(Parked){.parts={cars[1]},.ids={1}};
        mirror_count=1;
        FIELD(void*,driver,0x10)=cars[3];
        FIELD(void*,cars[0],0x620)=cars[1];FIELD(void*,cars[1],0x618)=cars[0];
        FIELD(void*,cars[3],0x620)=cars[2];FIELD(void*,cars[2],0x618)=cars[3];
        FIELD(void*,cars[4],0x620)=cars[5];FIELD(void*,cars[5],0x618)=cars[4];
        FleetBuildSave(NULL);
        assert(world.begin==all && world.end==all+7 && FIELD(void*,driver,0x10)==cars[3]);
        assert(FIELD(void*,cars[0],0x620)==cars[1] && FIELD(void*,cars[2],0x618)==cars[3] && !save_link_count);
        puts("PASS: save view, mixed hitches both directions, retained local hitch, reused address, restored seat and roster");
        memset(&session,0,sizeof session);
    }
    {
        session.steam.self=4;
        SteamId peers[]={1,2,3},members[]={1,2,3,4};
        for(int i=0;i<6;i++)session.loans[i]=(Fleet){.peer=1+i/2,.channel=(i%2)?TAKE_WINCH:TAKE_SEAT,.greeted=true,.peer_epoch=77};
        session.loans[0].phase=BORROWED;
        session.loans[1].phase=RETURNING;
        assert(!available_transfer(1,77,SEAT));
        assert(available_transfer(2,77,SEAT)==&session.loans[2]);
        session.loans[2].phase=REQUESTING;
        assert(available_transfer(2,77,SEAT)==&session.loans[3]);
        assert(!available_transfer(2,76,WINCH));
        session.loans[3].missing_since=100;
        assert(!available_transfer(2,77,WINCH));
        assert(available_transfer(3,77,WINCH)==&session.loans[5]);
        for(skipped=0;skipped<2;skipped++){
            observe_loans(NULL,peers,3,members,4);
            unsigned count=0;
            for(int i=0;i<MAX_OBSERVED;i++){
                ObservedLoan *v=&session.observed[i];
                if(!v->borrower)continue;
                assert(v->borrower!=v->owner);
                if(skipped)assert(v->borrower!=1||v->owner!=2||v->channel!=TAKE_SEAT);
                count++;
            }
            assert(count==12-skipped);
        }
        puts("PASS: four members, simultaneous cross-owner transactions, 12 distinct observations, independent removal");
    }
    {
        Fleet owner={.phase=ACKNOWLEDGING,.peer_epoch=77,.nonce=5,.peer_nonce=3,.ticket=11,.publication=44,.intent=SEAT,.revision=2,.originals={7,8},.aliases={10,11},.since=100};
        Message msg={.epoch=77,.sender=3,.receiver=5,.ticket=11,.publication=44,.intent=SEAT,.message=RETURN,.revision=2,.originals={7,8},.aliases={10,11}};
        finish_receipt(&owner,NULL,18000);
        finish_receipt(&owner,&msg,5099);
        assert(!receipts);
        finish_receipt(&owner,&msg,19000);
        finish_receipt(&owner,&msg,19100);
        assert(receipts==1 && owner.phase==ACKNOWLEDGING);
        msg.aliases[1]=31;
        finish_receipt(&owner,&msg,26000);
        msg.aliases[1]=11;
        msg.revision=1;
        finish_receipt(&owner,&msg,27000);
        msg.revision=2;
        msg.ticket=9;
        finish_receipt(&owner,&msg,28000);
        assert(receipts==1);
        msg.ticket=11;
        finish_receipt(&owner,&msg,29000);
        assert(receipts==2);
        msg.message=HELLO;
        finish_receipt(&owner,&msg,29100);
        assert(owner.phase==IDLE && receipts==2);
        puts("PASS: delayed RETURN after 19s, retry interval, stale aliases/revision/ticket, receipt closure");
    }
    { TruckState old={.asset="truck",.fuel_capacity=100},sent=old;
    sent.fuel_capacity=300;
    sent.addon_count=1;
    strcpy(sent.addons[0].asset,"tank");
    TruckState confirmed=sent, nowLive=sent;
    nowLive.fuel=42;
    assert(returned_configuration(&sent,&confirmed,&nowLive));
    assert(!returned_configuration(&sent,&old,&nowLive));
    assert(!returned_configuration(&sent,&confirmed,&old));
    nowLive.fuel_capacity=100;
    assert(!returned_configuration(&sent,&confirmed,&nowLive));
    nowLive=sent;
    strcpy(nowLive.addons[0].asset,"flatbed");
    assert(!returned_configuration(&sent,&confirmed,&nowLive));
    puts("PASS: body change, rejected body, stale model, capacity mismatch, changed mount");
    }
    _Alignas(16) char cab[0x400]={0},trailer[0x400]={0},tank[0x400]={0},engine[0x400]={0},body[0x400]={0};
    void *addons[]={tank};
    FIELD(void*,cab,0x10)=engine;
    FIELD(void*,trailer,0x10)=body;
    FIELD(Vector,cab,0x150)= (Vector){addons,addons+1,addons+1};
    FIELD(float,engine,0x3e8)=100;
    FIELD(float,tank,0x3e8)=30;
    FIELD(uint32_t,body,0x3f0)=80;
    FIELD(uint32_t,cab,0xc8)=200;
    Parked m={.parts={cab,trailer}};
    remember_levels(&m);
    assert(!service_changed(&m,1));
    FIELD(float,engine,0x3e8)=120;
    FIELD(float,tank,0x3e8)=20;
    FIELD(uint32_t,cab,0xc8)=130;
    FIELD(uint32_t,body,0x3f0)=10;
    assert(service_changed(&m,1500));
    assert(service_changed(&m,2050) && m.changed_at==1500);
    RigState offer={0};
    offer.parts[0].fuel=110;
    offer.parts[0].damage=100;
    offer.parts[0].addon_count=1;
    offer.parts[0].addons[0].fuel=50;
    offer.parts[1].repair=50;
    merge_service(&m,&offer);
    assert(offer.parts[0].fuel==130 && offer.parts[0].damage==30);
    assert(offer.parts[0].addons[0].fuel==40 && offer.parts[1].repair==0);
    Fleet f={.proxy={cab,trailer},.snapshot=m.observed,.changed_at=1500};
    FIELD(float,engine,0x3e8)=125;
    assert(service_in_progress(&f,2200));
    assert(service_in_progress(&f,2949));
    assert(!service_in_progress(&f,2950));
    const Levels sent=f.snapshot;
    FIELD(float,engine,0x3e8)=138;
    m.initial=m.observed=sent;
    assert(service_changed(&m,5000));
    RigState accepted={0};accepted.parts[0].fuel=135;
    for(int retry=0;retry<4;++retry){
        RigState adjusted=accepted;merge_service(&m,&adjusted);
        assert(adjusted.parts[0].fuel==148);
        assert(sent.parts[0].stores[0].fuel==125);
    }
    FIELD(void*,cab,0x10)=tank;
    assert(!service_changed(&m,5100));
    assert(adjusted_count(UINT32_MAX,5,50)==UINT32_MAX);
    puts("PASS: parked baseline, additive fuel, tanker, damage, trailer, idle timing, late changes on repeated ACK, model identity, bounds");
}
"""
with tempfile.TemporaryDirectory() as work:
 src=Path(work)/'levels.c'
 src.write_text(test,"utf8")
 exe=Path(work)/'levels.exe'
 subprocess.run([sys.argv[1],"cc","-fms-extensions","-std=c17","-O2","-UNDEBUG",str(src),"-lcrypt32","-o",str(exe)],cwd=work,check=True)
 subprocess.run([str(exe)],cwd=work,check=True,timeout=10)
