/* Called on the world thread, never from the Win32 panel. */
static FuelOrder pumping;
static bool fuel_holds(const Fleet *loan,ULONGLONG now){
    if(!pumping.until || now>=pumping.until)return false;
    for(unsigned i=0;i<2;++i)
        if(pumping.pair[i].peer==loan->peer && pumping.pair[i].publication==loan->publication &&
           pumping.ticket[i]==loan->ticket && loan->ticket)return true;
    return false;
}
static void scan_vessel(FuelScan *scan, void *truck,const float *origin){
    if(!truck || scan->count>=MAX_TANKS || find_truck(truck,true))return;
    const Fleet *loan=find_truck(truck,false);
    Parked *park=mirror_for(truck);
    if(park && (!OPTION(MAINTAIN)||!OPTION(PARKING)||access_disabled||!intact(park)))return;
    if(loan && (loan->phase!=BORROWED || loan->missing_since))return;
    if(!park&&!loan&&truck!=scan->cab && FIELD(void *,scan->cab,0x620)!=truck &&
       !owned_by_driver(scan->driver,truck) && !known_trailer(truck))return;
    Pose at;
    if(!read_truck_pose(truck,at))return;
    FuelTank t={.truck=truck,.id=truck_id(truck),.current=truck==scan->cab,
        .distance=hose_distance(origin,at+12)};
    if(t.id==INVALID_TRUCK || !(t.distance<=HOSE_METRES))return;
    if(park){t.peer=park->peer;t.publication=park->entry.publication;}
    if(loan){t.peer=loan->peer;t.publication=loan->publication;}
    memcpy(t.pos,at+12,sizeof t.pos);
    void *base=FIELD(void *,truck,0x10);
    if(!base || !copy_asset(t.asset,(String*)((char*)base+0x3a8)))return;
    t.trailer=trailer_asset(t.asset)||FIELD(void*,truck,0x618)!=NULL;
    const Vector *attached=(Vector*)((char*)truck+0x150);
    size_t n=vector_size(attached->begin,attached->end);
    if(n>MAX_ADDONS)n=MAX_ADDONS;
    for(unsigned j=0;j<=n && scan->count<MAX_TANKS;j++){
        void *v=j?attached->begin[j-1]:base;
        if(!v)continue;
        t.capacity=FIELD(float,v,0x3ec);t.level=FIELD(float,v,0x3e8);
        if(!isfinite(t.capacity)||!isfinite(t.level)||t.capacity<=0||t.level<0||t.level>t.capacity)continue;
        if(!copy_asset(t.container,(String*)((char*)v+0x3a8)))continue;
        t.model=v;t.slot=(unsigned short)j;
        scan->tanks[scan->count++]=t;
    }
}
static void scan_tanks(FuelScan *s,void *world,void *driver,SteamId lobby,ULONGLONG now){
    s->count=0;s->world=world;s->driver=driver;s->at=now;s->lobby=lobby;
    s->cab=driver&&world?FIELD(void*,driver,0x10):NULL;
    Pose p;
    if(!present(s->cab)||!read_truck_pose(s->cab,p))return;
    scan_vessel(s,s->cab,p+12);
    const Vector *list=truck_list();
    size_t n=vector_size(list->begin,list->end);
    for(size_t i=0;i<n;i++)
        if(list->begin[i]!=s->cab)scan_vessel(s,list->begin[i],p+12);
}
static void pump_level(void *model,float litres){
#ifdef FUEL_TEST
    FIELD(float,model,0x3e8)=litres;
#else
    PROC(void (*)(void *,float),0x8cbde0)(model,litres);
#endif
}
static double pour_now(FuelTank *a,FuelTank *b,unsigned litres){
    double amount=pour_limit(a,b,litres);
    if(!isfinite(amount)||amount<0.001||a->model==b->model)return 0;
    float left=(float)((double)a->level-amount);
    float filled=(float)((double)b->level+amount);
    double removed=(double)a->level-left,added=(double)filled-b->level;
    if(!(left>=0 && filled<=b->capacity && removed>0 && added>0 && fabs(removed-added)<0.001))return 0;
    if(FIELD(float,a->model,0x3e8)!=a->level||FIELD(float,b->model,0x3e8)!=b->level||
       FIELD(float,a->model,0x3ec)!=a->capacity||FIELD(float,b->model,0x3ec)!=b->capacity)return 0;
    pump_level(a->model,left);
    pump_level(b->model,filled);
    if(FIELD(float,a->model,0x3e8)!=left||FIELD(float,b->model,0x3e8)!=filled){
        pump_level(a->model,a->level);pump_level(b->model,b->level);
        return 0;
    }
#ifndef FUEL_TEST
    PROC(void (*)(void *),0x8cc140)(a->model);
    PROC(void (*)(void *),0x8cc140)(b->model);
#endif
    return added;
}
/* Take temporary control of BOTH endpoints before debiting either. If a
 * request is rejected or expires, release the other rig unchanged. */
static int fuel_authority(FuelTank *t,uint64_t *ticket,ULONGLONG now){
    if(!t->peer)return 1;
    if(access_disabled||!includes(trusted,trusted_count,t->peer))return -1;
    Fleet *l=claim_for(t->peer,t->publication);
    if(!l){
        Parked *p=mirror_for(t->truck);
        if(*ticket || !p || !request_truck(p,standalone_trailer(p->parts[0]) ? TRAILER_FUEL : WINCH,now))return -1;
        l=claim_for(t->peer,t->publication);
    }
    if(!l || l->missing_since || (*ticket && *ticket!=l->ticket))return -1;
    *ticket=l->ticket;
    if(l->phase==REQUESTING || (l->phase==BORROWED&&!l->confirmed))return 0;
    if(l->phase!=BORROWED||find_truck(t->truck,false)!=l)return -1;
    return 1;
}
static void finish_pour(const wchar_t *message){
    pumping=(FuelOrder){0};
    AcquireSRWLockExclusive(&pump_lock);
    InterlockedExchange(&pump_busy,0);
    ReleaseSRWLockExclusive(&pump_lock);
#ifndef FUEL_TEST
    show_notice(message,4200);
#endif
}
static void process_pour(FuelScan *s,ULONGLONG now){
    FuelOrder *q=&pumping;
    if(!q->until){
        AcquireSRWLockShared(&pump_lock);*q=pump_inbox;ReleaseSRWLockShared(&pump_lock);
    }
    if(!OPTION(FUEL)||now>=q->until||s->world!=q->world||s->driver!=q->driver||
       s->cab!=q->cab||s->lobby!=q->lobby){
        finish_pour(L"Перелив отменён. Изменились условия или истекло время.");return;
    }
    FuelTank *found[2]={NULL,NULL};
    for(unsigned j=0;j<2;j++)
        for(unsigned i=0;i<s->count;i++)
            if(same_tank(&s->tanks[i],&q->pair[j])){found[j]=&s->tanks[i];break;}
    if(!found[0]||!found[1]||pour_limit(found[0],found[1],q->litres)<0.001){
        finish_pour(L"Перелив отменён. Проверьте расстояние, остаток и свободное место.");return;
    }
    bool wait=false;
    for(unsigned j=0;j<2;j++){
        int ready=fuel_authority(found[j],&q->ticket[j],now);
        if(ready<0){finish_pour(L"Нет доступа к транспорту. Топливо не списано.");return;}
        if(!ready)wait=true;
    }
    if(wait)return;
    double amount=pour_now(found[0],found[1],q->litres);
    if(!amount){finish_pour(L"Не удалось перелить топливо. Проверьте ёмкости.");return;}
    wchar_t result[180];swprintf(result,180,L"Перелито %.2f л. Осталось %.2f л, у получателя %.2f л.",
        amount,(double)FIELD(float,found[0]->model,0x3e8),(double)FIELD(float,found[1]->model,0x3e8));
    finish_pour(result);
}
static void fuel_tick(void *world,void *driver,SteamId lobby,ULONGLONG now){
    static FuelScan fresh;
    if(!InterlockedCompareExchange(&pump_busy,0,0))return;
    scan_tanks(&fresh,world,driver,lobby,now);
    process_pour(&fresh,now);
}
#include "FuelMenu.h"
