/* World and vessel identities are checked again on the simulation tick. */
enum { MAX_TANKS=128, HOSE_METRES=15 };
typedef struct {
    void *truck, *model;
    uint64_t peer, publication;
    unsigned short id, slot;
    char asset[64], container[64];
    float pos[3], level, capacity, distance;
    bool current, trailer;
} FuelTank;
typedef struct {
    void *world, *driver, *cab;
    uint64_t lobby;
    ULONGLONG at;
    unsigned count;
    FuelTank tanks[MAX_TANKS];
} FuelScan;
typedef struct {
    void *world, *driver, *cab;
    uint64_t lobby;
    FuelTank pair[2];
    ULONGLONG until;
    unsigned litres; /* zero means as much as fits */
    uint64_t ticket[2];
} FuelOrder;
static SRWLOCK pump_lock=SRWLOCK_INIT;
static FuelOrder pump_inbox;
static volatile LONG pump_busy;
static bool same_tank(const FuelTank *a,const FuelTank *b){
    return a->truck==b->truck && a->model==b->model && a->id==b->id && a->slot==b->slot &&
        a->peer==b->peer && a->publication==b->publication && a->capacity==b->capacity &&
        !strcmp(a->asset,b->asset) && !strcmp(a->container,b->container);
}
static float hose_distance(const float *a,const float *b){
    float x=a[0]-b[0],y=a[1]-b[1],z=a[2]-b[2];
    return sqrtf(x*x+y*y+z*z);
}
static double pour_limit(const FuelTank *a,const FuelTank *b,unsigned litres){
    if(a->model==b->model || !(hose_distance(a->pos,b->pos)<=HOSE_METRES))return 0;
    double amount=(double)b->capacity-b->level;
    if(amount>a->level)amount=a->level;
    if(litres && amount>litres)amount=litres;
    return amount;
}
static bool queue_pour(const FuelScan *s,unsigned from,unsigned to,unsigned litres){
    if(from>=s->count || to>=s->count || !s->world ||
       pour_limit(&s->tanks[from],&s->tanks[to],litres)<0.001)return false;
    AcquireSRWLockExclusive(&pump_lock);
    bool ok=!pump_busy;
    if(ok){
        pump_inbox=(FuelOrder){.world=s->world,.driver=s->driver,.cab=s->cab,.lobby=s->lobby,
            .pair={s->tanks[from],s->tanks[to]},.litres=litres,.until=GetTickCount64()+15000};
        InterlockedExchange(&pump_busy,1);
    }
    ReleaseSRWLockExclusive(&pump_lock);
    return ok;
}