/* Portable MudRunner 9640861 x64. No external process, network service or installer. */
static void update_effect_options(unsigned mask,unsigned gain);
#include "SteamFleet.c"
typedef struct { DWORD rva,size,arg; } Block;
typedef struct {
    DWORD start,length,pdata,count,init,blocks,edits,segments;
    const unsigned char *data;
    const Block *copies,*changes,*pages;
} Layout;
#include "Layout.h"
static unsigned char *live_options;
static void update_effect_options(unsigned mask,unsigned gain){
    if (!live_options) return;
    *(DWORD*)live_options=mask;
    *(float*)(live_options+4)=(float)gain/100.0f;
}
static bool stock_hash(HANDLE file){
    BCRYPT_ALG_HANDLE a=NULL; BCRYPT_HASH_HANDLE h=NULL;
    unsigned char buf[16384],digest[32];
    bool good=false;
    if(BCryptOpenAlgorithmProvider(&a,BCRYPT_SHA256_ALGORITHM,NULL,0)<0)return false;
    if(BCryptCreateHash(a,&h,NULL,0,NULL,0,0)>=0){
        DWORD n;
        while(ReadFile(file,buf,sizeof buf,&n,NULL)){
            if(!n){
                good=BCryptFinishHash(h,digest,32,0)>=0 && !memcmp(digest,expectedHash,32);break;
            }
            if(BCryptHashData(h,buf,n,0)<0)break;
        }
        BCryptDestroyHash(h);
    }
    BCryptCloseAlgorithmProvider(a,0);
    return good;
}
/* Only these original code ranges belong to the private UI, marker renderer,
 * gear lever and incoming dialogs. Everything else requires extended mode. */
static bool selected_range(Block b){
    if(running==VANILLA)return false;
    if(running==EXTENDED)return true;
    static const DWORD ranges[][2]={
        {0x7029cf,5},{0x7ba5ab,27},{0x7b6a84,5},{0x6cec2c,5},{0x6cece7,19},
        {0x6c0485,8},{0x6c1048,13},{0x6c138f,23},{0x6c13d5,5},
        {0x6d8628,20},{0x6d8fd2,20}
    };
    for(unsigned i=0;i<sizeof ranges/sizeof *ranges;i++){
        if(b.rva>=ranges[i][0] && b.rva+b.size<=ranges[i][0]+ranges[i][1])return true;
    }
    return false;
}
static bool matches_text(const unsigned char *image,const Layout *p){
    for(DWORD i=0;i<p->edits;i++){
        Block b=p->changes[i];
        if(!selected_range(b))continue;
        if(memcmp(image+b.rva,p->data+b.arg,b.size))return false;
    }
    return true;
}
static bool apply_local(unsigned char *image,const Layout *p){
    if(running==VANILLA)return true;
    if(!matches_text(image,p))return false;
    void *space=VirtualAlloc(image+p->start,p->length,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE);
    if(!space)return false;
    for(DWORD i=0;i<p->blocks;i++){
        Block b=p->copies[i];
        memcpy(image+b.rva,p->data+b.arg,b.size);
    }
    memcpy(image+p->init-sizeof callbacks,callbacks,sizeof callbacks);
    image[p->init]=1;
    const void *fuel_ui[]={ (void *)native_fuel_targets, (void *)native_fuel_click };
    memcpy(image+p->init+16,fuel_ui,sizeof fuel_ui);
    live_options=image+p->init+4;
    enabled=normalized(desired)&0x1fff;
    update_effect_options(enabled,(unsigned)desired>>16);
    DWORD old;
    for(DWORD i=0;i<p->segments;i++){
        Block b=p->pages[i];
        if(!VirtualProtect(image+b.rva,b.size,b.arg,&old))goto fail;
    }
    if(!FlushInstructionCache(GetCurrentProcess(),space,p->length))goto fail;
    PRUNTIME_FUNCTION table=(PRUNTIME_FUNCTION)(image+p->pdata);
    if(!RtlAddFunctionTable(table,p->count,(DWORD64)image))goto fail;
    /* Prepare every page before changing any instructions. Startup only. */
    struct {void *start; DWORD old;} pages[192];
    unsigned total=0;
    for(DWORD i=0;i<p->edits;i++){
        Block b=p->changes[i];
        if(!selected_range(b))continue;
        for(DWORD page=b.rva&~4095u;page<b.rva+b.size;page+=4096){
            if(total && pages[total-1].start==image+page)continue;
            if(total>=192||!VirtualProtect(image+page,4096,PAGE_EXECUTE_READWRITE,&pages[total].old)){
                while(total){--total;VirtualProtect(pages[total].start,4096,pages[total].old,&old);}
                RtlDeleteFunctionTable(table);goto fail;
            }
            pages[total++].start=image+page;
        }
    }
    for(DWORD i=0;i<p->edits;i++){
        Block b=p->changes[i];
        if(!selected_range(b))continue;
        memcpy(image+b.rva,p->data+b.arg+b.size,b.size);
    }
    while(total){--total;VirtualProtect(pages[total].start,4096,pages[total].old,&old);}
    FlushInstructionCache(GetCurrentProcess(),image,0x994000);
    return true;
fail:
    live_options=NULL;VirtualFree(space,0,MEM_RELEASE);return false;
}
#ifndef COOP_TEST
typedef HRESULT (WINAPI *InputCreate)(HINSTANCE,DWORD,REFIID,LPVOID*,void *);
static InputCreate input_create;
static INIT_ONCE once=INIT_ONCE_STATIC_INIT;
static BOOL CALLBACK start_local(PINIT_ONCE init,PVOID context,PVOID *out){
    (void)init;(void)context;(void)out;
    wchar_t path[1024];
    UINT n=GetSystemDirectoryW(path,1024);
    if(!n||n>990)return FALSE;
    wcscat(path,L"\\dinput8.dll");
    HMODULE input=LoadLibraryW(path);
    if(!input)return FALSE;
    FARPROC proc=GetProcAddress(input,"DirectInput8Create");
    memcpy(&input_create,&proc,sizeof proc);
    if(!input_create)return FALSE;
    n=GetModuleFileNameW(NULL,path,1024);
    if(!n||n>=1024||!wcsrchr(path,L'\\')||_wcsicmp(wcsrchr(path,L'\\')+1,L"MudRunner.exe")||!paths())return TRUE;
    HANDLE f=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_DELETE,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(f==INVALID_HANDLE_VALUE){report("Could not verify EXE. Original game only.");return TRUE;}
    bool stock=stock_hash(f);CloseHandle(f);
    if(!stock){report("Expected stock Steam build 9640861. No changes applied.");return TRUE;}
    if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_PIN,
        (LPCWSTR)&start_local,&mod_instance))return TRUE;
    desired=(LONG)normalized(preferences());
    running=profile(desired);
    if(running==VANILLA)report("Vanilla: unchanged game code. F5 settings only.");
    else {
        unsigned char *base=(unsigned char *)GetModuleHandleW(NULL);
        bool applied=false;
        for(unsigned i=0;i<sizeof layouts/sizeof *layouts;i++)
            if(apply_local(base,&layouts[i])){applied=true;break;}
        if(!applied){
            running=VANILLA;
            report("Game code conflict or layout unavailable. No changes applied.");
        } else report(running==EXTENDED?"Coop 17 extended":"Local controls only. Stock network.");
    }
    HANDLE watcher=CreateThread(NULL,0,watch_menu,NULL,0,NULL);
    if(watcher)CloseHandle(watcher);
    else report("F5 menu unavailable.");
    return TRUE;
}
__declspec(dllexport) HRESULT WINAPI DirectInput8Create(HINSTANCE h,DWORD version,REFIID iid,LPVOID *result,void * outer){
    if(!InitOnceExecuteOnce(&once,start_local,NULL,NULL)||!input_create)return E_FAIL;
    return input_create(h,version,iid,result,outer);
}
#else
#include <assert.h>
int main(int argc,char **argv){
    assert(argc==2 && paths());
    desired=preferences();assert(desired==(82<<16) && profile(desired)==VANILLA);
    for(unsigned flags=0;flags<8192;flags++){
        unsigned norm=normalized(flags);
        assert(normalized(norm)==norm);
        assert(profile(flags)==profile(flags|(55u<<16)));
        if(!norm)assert(profile(flags)==VANILLA);
        else if(norm & (PARKING|SHARE|LIGHTS|AUDIO))assert(profile(flags)==EXTENDED);
        else assert(profile(flags)==LOCAL_ONLY);
    }
    assert(reload_ranges());
    HANDLE f=CreateFileA(argv[1],GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,0,NULL);
    assert(f!=INVALID_HANDLE_VALUE && stock_hash(f));
    HANDLE map=CreateFileMappingW(f,NULL,PAGE_READONLY|SEC_IMAGE_NO_EXECUTE,0,0,NULL);
    assert(map);
    void *file=MapViewOfFile(map,FILE_MAP_READ,0,0,0);assert(file);
    for(int mode=VANILLA;mode<=EXTENDED;mode++)
    for(unsigned i=0;i<sizeof layouts/sizeof *layouts;i++){
        desired=(82<<16)|(mode==EXTENDED?DEFAULTS:mode==LOCAL_ONLY?LOCAL_FLAGS:0);
        running=profile(desired);
        live_options=NULL;
        const Layout *p=layouts+i;
        unsigned char *image=VirtualAlloc(NULL,p->start+p->length,MEM_RESERVE,PAGE_NOACCESS);
        assert(image && VirtualFree(image,0,MEM_RELEASE));
        assert(VirtualAlloc(image,0xc61000,MEM_RESERVE|MEM_COMMIT,PAGE_READWRITE)==image);
        memcpy(image+0x1000,(char*)file+0x1000,0x9921af);
        if(running==VANILLA){
            assert(apply_local(image,p));
            assert(!live_options && !memcmp(image+0x1000,(char*)file+0x1000,0x9921af));
            MEMORY_BASIC_INFORMATION q;
            assert(VirtualQuery(image+p->start,&q,sizeof q) && q.State==MEM_FREE);
            VirtualFree(image,0,MEM_RELEASE);continue;
        }
        unsigned j=0;
        while(j<p->edits&&!selected_range(p->changes[j]))++j;
        assert(j<p->edits);
        image[p->changes[j].rva]^=1;
        assert(!apply_local(image,p));
        image[p->changes[j].rva]^=1;
        assert(apply_local(image,p));
        for(unsigned j=0;j<p->edits;j++){
            Block b=p->changes[j];
            assert(!memcmp(image+b.rva,p->data+b.arg+(selected_range(b)?b.size:0),b.size));
        }
        assert(!memcmp(image+p->init-sizeof callbacks,callbacks,sizeof callbacks));
        assert(image[p->init]==1 && *(DWORD*)live_options==((DWORD)desired&0x1fff));
        if(running==LOCAL_ONLY){
            const DWORD calls[]={0x7029cf,0x7ba5ab,0x6c0485,0x6c1048,0x6c13d5,0x6d8628,0x6d8fd2};
            for(unsigned k=0;k<sizeof calls/sizeof *calls;k++)
                assert(memcmp(image+calls[k],(char*)file+calls[k],5)!=0);
            /* Check original serializers, roster, relay, FX, ownership and winch. */
            assert(!memcmp(image+0x770000,(char*)file+0x770000,0x7b6a84-0x770000));
            assert(!memcmp(image+0x7b6a89,(char*)file+0x7b6a89,0x7ba5ab-0x7b6a89));
            assert(!memcmp(image+0x7ba5c6,(char*)file+0x7ba5c6,0x800000-0x7ba5c6));
            assert(!memcmp(image+0x6bb152,(char*)file+0x6bb152,17));
            assert(!memcmp(image+0x73255d,(char*)file+0x73255d,5));
            assert(!memcmp(image+0xb831d,(char*)file+0xb831d,5));
        }
        update_effect_options(1,50);
        assert(*(float*)(live_options+4)==0.5f && *(DWORD*)live_options==1);
        assert(RtlDeleteFunctionTable((PRUNTIME_FUNCTION)(image+p->pdata)));
        VirtualFree(image+p->start,0,MEM_RELEASE); VirtualFree(image,0,MEM_RELEASE);
    }
    UnmapViewOfFile(file);CloseHandle(map);CloseHandle(f);
    mod_instance=GetModuleHandleW(NULL);
    for(int step=0;step<3;step++){
        running=profile(desired);
        panel_thread(NULL);
        assert(preferences()==desired);
        assert(profile(desired)==(step==0?VANILLA:step==1?LOCAL_ONLY:EXTENDED));
    }
    puts("PASS: all 8192 masks, original text identical in vanilla, local stock networking, extended -> off -> local -> extended");
    puts("PASS: hidden F5 panel, dependency controls, independent switches, volume and settings persistence");
    puts("PASS: verified stock, conflict rejection, two layouts, page protections, callbacks, sound gain and range config");
    return 0;
}
#endif