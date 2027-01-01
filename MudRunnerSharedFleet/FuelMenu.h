/* The stock Functions action supplies a model index, not a truck ID.
 * Keep the game's ordering, including mounts with zero fuel capacity. */
static void *fuel_source_at(void *cab,unsigned index){
    for(unsigned depth=0;cab && depth<RIG_PARTS;depth++,cab=FIELD(void*,cab,0x620)){
        if(!index)return FIELD(void*,cab,0x10);
        Vector *v=&FIELD(Vector,cab,0x150);
        size_t n=vector_size(v->begin,v->end);
        if(n>MAX_ADDONS)return NULL;
        if(index<=n)return v->begin[index-1];
        index-=(unsigned)n+1;
    }
    return NULL;
}
typedef void (*StockTargets)(void *,Vector *,float,int,int,uint8_t);
enum { MARKER_BASE=0xf000,MARKER_SIZE=0x90 };
/* UI projections only. The temporary ID distinguishes vessels that share a
 * chassis through the game's visibility filter and sort. It never leaves the
 * builder, enters the world vector, or gets sent to a peer. */
typedef struct {
    _Alignas(16) unsigned char truck[0x1c0],model[0x400];
    void *marker;
} FuelProjection;
static FuelProjection projections[MAX_TANKS];
static FuelScan menu_scan;
static int menu_action=-1;
static unsigned menu_from;
#ifdef FUEL_TEST
static void test_targets(void *,Vector *,float,int,int,uint8_t);
static unsigned char test_markers[MAX_TANKS*MARKER_SIZE];
static size_t test_marker_count;
#endif
static void native_fuel_targets(void *cab,Vector *original,float radius,int action,int repair,uint8_t other){
#ifdef FUEL_TEST
    StockTargets stock=test_targets;
    void *owner=session.driver;
    SteamId lobby=session.steam.lobby;
#else
    StockTargets stock=PROC(StockTargets,0x6e4e10);
    void *owner=GLOBAL(void*,0xbb8228),*net=GLOBAL(void*,0xbae098);
    SteamId lobby=net&&!GLOBAL(uint8_t,0xb7afbe)?FIELD(SteamId,net,0xf0):0;
#endif
    menu_action=-1;
    if(!OPTION(FUEL)||!cab||action<0||repair!=-1||!FIELD(void*,cab,0x18))goto original_menu;
    FuelScan *s=&menu_scan;
    scan_tanks(s,game_world(),owner,lobby,GetTickCount64());
    if(s->cab!=cab)goto original_menu;
    void *source=fuel_source_at(cab,(unsigned)action);
    unsigned from=0;
    while(from<s->count && s->tanks[from].model!=source)from++;
    if(from==s->count)goto original_menu;
    void *list[MAX_TANKS];
    unsigned count=0;
    for(unsigned i=0;i<s->count;i++){
        FuelTank *t=&s->tanks[i];
        FuelProjection *p=&projections[i];
        p->marker=NULL;
        if(i==from || !(hose_distance(s->tanks[from].pos,t->pos)<=HOSE_METRES))continue;
        void *base=FIELD(void*,t->truck,0x10);
        void *mesh=FIELD(void*,base,0x60);
        if(!mesh || !FIELD(void*,mesh,0x50) || !FIELD(void*,base,0x68))continue;
        FIELD(void*,p->truck,0x10)=p->model;
        FIELD(void*,p->truck,0x18)=FIELD(void*,cab,0x18);
        memcpy(p->truck+0x180,(char*)t->truck+0x180,sizeof(Pose));
        FIELD(uint16_t,p->model,0x50)=(uint16_t)(MARKER_BASE+i);
        FIELD(void*,p->model,0x60)=mesh;
        FIELD(void*,p->model,0x68)=FIELD(void*,base,0x68);
        FIELD(String,p->model,0x3a8)=FIELD(String,t->model,0x3a8);
        FIELD(float,p->model,0x3e8)=t->level;
        FIELD(float,p->model,0x3ec)=t->capacity;
        list[count++]=p->truck;
    }
    Vector targets={list,list+count,list+count};
    stock(cab,&targets,radius,action,repair,other);
#ifdef FUEL_TEST
    uintptr_t begin=(uintptr_t)test_markers,end=begin+test_marker_count*MARKER_SIZE;
#else
    uintptr_t begin=GLOBAL(uintptr_t,0xbaedd8),end=GLOBAL(uintptr_t,0xbaede0);
#endif
    menu_from=from;
    menu_action=action;
    if(!begin || end<begin || (end-begin)%MARKER_SIZE)return;
    for(uintptr_t mark=begin;mark<end;mark+=MARKER_SIZE){
        if(FIELD(int,mark,0x68)!=-1)continue;
        unsigned i=(unsigned)FIELD(uint16_t,mark,0)-MARKER_BASE;
        if(i>=s->count)continue;
        FIELD(uint16_t,mark,0)=s->tanks[i].id;
        projections[i].marker=(void*)mark;
    }
    return;
original_menu:
    stock(cab,original,radius,action,repair,other);
}
/* 1 continues the original action, 0 consumes the selected Functions marker. */
static int native_fuel_click(void *marker,int action){
    if(menu_action<0||FIELD(int,marker,0x68)!=-1)return 1;
    if(action!=menu_action||!OPTION(FUEL))return 0;
    for(unsigned i=0;i<menu_scan.count;i++){
        if(projections[i].marker!=marker)continue;
        FuelTank *a=&menu_scan.tanks[menu_from],*b=&menu_scan.tanks[i];
        if(FIELD(uint16_t,marker,0)!=b->id || a->level>=2147483648.f || b->capacity>=2147483648.f)return 0;
        unsigned left=(unsigned)a->level, room=(unsigned)b->capacity-(unsigned)b->level;
        unsigned litres=left/2;
        if(litres<100)litres=100;
        if(litres>left)litres=left;
        if(litres>room)litres=room;
        if(litres)queue_pour(&menu_scan,menu_from,i,litres);
        return 0;
    }
    return 0;
}