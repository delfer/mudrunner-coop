#include <wchar.h>
#include <stdio.h>
enum {LIGHTS=1,AUDIO=2,MODELS=4,GEARS=8,PARKING=16,SHARE=32,DRIVE=64,
      TOW=128,HITCH=256,ROPE_YES=512,LOG_YES=1024,MAINTAIN=2048,FUEL=4096};
#define GROUP (PARKING|SHARE|DRIVE|TOW|HITCH|MAINTAIN)
#define DEFAULTS (LIGHTS|AUDIO|MODELS|GEARS|FUEL|GROUP)
#define NOPT 13
#define LOCAL_FLAGS (MODELS|GEARS|LOG_YES|ROPE_YES|FUEL)
#define NETWORK_FLAGS (GROUP|LIGHTS|AUDIO)
enum Profile { VANILLA, LOCAL_ONLY, EXTENDED };
static enum Profile running;
static unsigned normalized(unsigned v){
    if(!(v&PARKING)) v &= ~(DRIVE|HITCH|TOW|MAINTAIN);
    return v;
}
static enum Profile profile(unsigned v){
    v=normalized(v);
    if(v&NETWORK_FLAGS)return EXTENDED;
    return (v&LOCAL_FLAGS)?LOCAL_ONLY:VANILLA;
}
static const wchar_t *const titles[]={L"Оригинальная игра",L"Локальные функции",L"Расширенный кооператив"};
#ifndef COOP_TEST
static const wchar_t *const restart_text=L"Перезапустите игру через Steam. Пересоздания лобби недостаточно.";
#endif
static const wchar_t *const names[NOPT]={
    L"Свет фар напарников",L"Звук двигателей",L"Полные модели вместо маркеров",
    L"Быстрые передачи",L"Свободный транспорт напарников",L"Открыть доступ к моему транспорту",
    L"Управление чужими машинами",L"Лебёдка за свободный транспорт",
    L"Сцепка со свободным прицепом",L"Автоответ «Да» на лебёдку",
    L"Автоответ «Да» на передачу брёвен",L"Передавать ремонт и топливо на стоянке",L"Перелив топлива"};
static const wchar_t *const requirements[NOPT]={
    L"Оба и хост • расширенный",L"Оба и хост • расширенный",L"Только у меня",L"Только у меня",
    L"Оба • нужен доступ",L"Оба • я открываю доступ",L"Оба • нужен доступ",L"Оба • нужен доступ",L"Оба • нужен доступ",
    L"Только у меня • все игроки",L"Только у меня • все игроки",L"Оба • нужен доступ",L"Свои — у меня, чужие — у обоих"};
static wchar_t config_file[1024], log_file[1024];
static bool paths(void){
    wchar_t root[960]; DWORD n=GetModuleFileNameW(NULL,root,930);
    if(!n||n>=930)return false;
    wchar_t *slash=wcsrchr(root,L'\\');
    if(!slash)return false;
    wcscpy(slash+1,L"MudRunnerCoop14");
    if(GetFileAttributesW(root)==INVALID_FILE_ATTRIBUTES)return false;
    swprintf(config_file,1024,L"%ls\\Options.ini",root);
    swprintf(log_file,1024,L"%ls\\Loader.log",root);
    return true;
}
static void report(const char *msg){
    FILE *f=_wfopen(log_file,L"ab");
    if(f){SYSTEMTIME t;GetLocalTime(&t);
        fprintf(f,"%04d-%02d-%02d %02d:%02d:%02d  %s\r\n",t.wYear,t.wMonth,t.wDay,t.wHour,t.wMinute,t.wSecond,msg);fclose(f);}
}
static LONG preferences(void){
    unsigned v=GetPrivateProfileIntW(L"Coop",L"Settings",82u<<16,config_file);
    if((v&0xe000)||v>>16>100)return 82<<16;
    return (LONG)v;
}
static volatile LONG desired, statistics, showing, deferred, bind_request;
static unsigned enabled=DEFAULTS;
static HINSTANCE mod_instance;
static HWND window, checks[NOPT], timing[NOPT], volume, status, explanation, transition;
static HFONT normal,title_font;
static int scale=96;
static int px(int n){return MulDiv(n,scale,96);}
static HWND control(const wchar_t *cls,const wchar_t *label,DWORD flags,int id,int x,int y,int w,int h){
    HWND c=CreateWindowExW(0,cls,label,WS_CHILD|WS_VISIBLE|flags,px(x),px(y),px(w),px(h),
                           window,(HMENU)(INT_PTR)id,mod_instance,NULL);
    SendMessageW(c,WM_SETFONT,(WPARAM)(id==90?title_font:normal),TRUE);
    return c;
}
#include "FuelTypes.h"
static void display(unsigned v){
    for(int i=0;i<NOPT;i++) SendMessageW(checks[i],BM_SETCHECK,(v>>i)&1,0);
    SetDlgItemInt(window,80,v>>16,FALSE);
}
static unsigned selection(void){
    unsigned v=0;
    for(int i=0;i<NOPT;i++)if(IsDlgButtonChecked(window,100+i)==BST_CHECKED)v|=1u<<i;
    return normalized(v);
}
static void refresh(void){
    LONG n=InterlockedCompareExchange(&statistics,0,0);
    wchar_t buf[170];
    bool busy=InterlockedCompareExchange(&deferred,0,0)!=0;
    unsigned picked=selection();
    enum Profile next=profile(picked);
    if(running==EXTENDED && n)
        swprintf(buf,170,L"Сейчас — %ls    •    В лобби %ld    •    Совместимый парк у %ld напарников",titles[running],n>>8,n&255);
    else swprintf(buf,170,L"Сейчас — %ls    •    %ls",titles[running],running==EXTENDED?
        L"Для общего парка всего лобби мод нужен всем":L"Можно играть с участниками без мода");
    SetWindowTextW(status,buf);
    if(next!=running){
        swprintf(buf,170,L"После перезапуска игры — %ls. Одного выхода из лобби недостаточно.",titles[next]);
    } else if(busy)wcscpy(buf,L"Настройки парка ждут возврата транспорта. Перезапуск лобби не нужен.");
    else wcscpy(buf,L"Режим сохраняется. Перезапуск игры и лобби не нужен.");
    SetWindowTextW(transition,buf);
    for(int i=0;i<NOPT;i++){
        unsigned bit=1u<<i;
        bool locked=(bit&(DRIVE|TOW|MAINTAIN|HITCH))&&!(picked&PARKING);
        bool boot=running==VANILLA || (running==LOCAL_ONLY && (bit&NETWORK_FLAGS));
        bool changes_mode=profile(picked^bit)!=running;
        const wchar_t *when=locked?L"Нужен парк":
            (boot || (next!=running&&((bit&NETWORK_FLAGS)||next==VANILLA)) || (next==running && changes_mode))?
            L"Перезапуск игры": (bit&GROUP)?L"Сразу¹":L"Сразу";
        SetWindowTextW(timing[i],when);
    }
}
static void explain(void){
    bool parking=IsDlgButtonChecked(window,104)==BST_CHECKED;
    for(int i=6;i<NOPT;i++) if(i<=8||i==11){
        EnableWindow(checks[i],parking);
        if(!parking)SendMessageW(checks[i],BM_SETCHECK,BST_UNCHECKED,0);
    }
    for(int i=0;i<5;i++)EnableWindow(GetDlgItem(window,200+i),running!=VANILLA && profile(selection())==running);
    SetWindowTextW(explanation,parking?
        L"¹ Если кто-то взял транспорт, настройки парка применятся после возврата. Нужен доступ владельца.":
        L"¹ После возврата занятой машины. Для поездок и буксировки включите свободный транспорт.");
    refresh();
}
static LRESULT CALLBACK panel_proc(HWND w,UINT msg,WPARAM wp,LPARAM lp){
    switch(msg){
    case WM_TIMER:refresh();return 0;
    case WM_COMMAND:{
        UINT id=LOWORD(wp);
        if(id>=100 && id<100+NOPT && HIWORD(wp)==BN_CLICKED){explain();return 0;}
        if(id==81){display(((unsigned)desired&0xffff0000u)|DEFAULTS);explain();return 0;}
        if(id==82){display((unsigned)desired&0xffff0000u);explain();return 0;}
        if(id==83){display(((unsigned)desired&0xffff0000u)|GEARS|MODELS);explain();return 0;}
        if(id==IDCANCEL){DestroyWindow(w);return 0;}
        if(id!=IDOK && (id<200||id>204))break;
        BOOL ok;unsigned v=GetDlgItemInt(w,80,&ok,FALSE);
        if(!ok||v>100){MessageBoxW(w,L"Введите громкость от 0 до 100.",L"MudRunner",MB_OK);return 0;}
        v<<=16;
        v|=selection();
        if(id>=200 && (running==VANILLA||profile(v)!=running))return 0;
        if(id>=200)v|=GEARS;
        wchar_t value[32];swprintf(value,32,L"%u",v);
        if(!WritePrivateProfileStringW(L"Coop",L"Settings",value,config_file)){
            MessageBoxW(w,L"Не удалось сохранить Options.ini",L"MudRunner",MB_OK);return 0;
        }
        InterlockedExchange(&desired,(LONG)v);
#ifndef COOP_TEST
        if(profile(v)!=running){
            wchar_t text[380];
            swprintf(text,380,L"Сохранено — %ls.\nСейчас — %ls.\n\n%ls\nСначала верните чужой транспорт и сохраните прогресс.",titles[profile(v)],titles[running],restart_text);
            MessageBoxW(w,text,L"MudRunner • Смена режима",MB_OK|MB_ICONINFORMATION);
        }
#endif
        if(id>=200)InterlockedExchange(&bind_request,(LONG)id-199);
        DestroyWindow(w);return 0;
    }
    case WM_CLOSE:DestroyWindow(w);return 0;
    case WM_DESTROY:PostQuitMessage(0);return 0;
    }
    return DefWindowProcW(w,msg,wp,lp);
}
static DWORD WINAPI panel_thread(void *unused){
    (void)unused;
    WNDCLASSW cls={.lpfnWndProc=panel_proc,.hInstance=mod_instance,.lpszClassName=L"MudRunnerCoop14",
        .hbrBackground=(HBRUSH)(COLOR_WINDOW+1),.hCursor=LoadCursorW(NULL,MAKEINTRESOURCEW(32512))};
    RegisterClassW(&cls);
    HDC dc=GetDC(NULL);scale=GetDeviceCaps(dc,LOGPIXELSY);ReleaseDC(NULL,dc);
    RECT work;SystemParametersInfoW(SPI_GETWORKAREA,0,&work,0);
    int fit=(work.bottom-work.top-45)*96/630;
    if(fit>0&&fit<scale)scale=fit;
    normal=CreateFontW(-px(16),0,0,0,400,0,0,0,DEFAULT_CHARSET,0,0,CLEARTYPE_QUALITY,0,L"Segoe UI");
    title_font=CreateFontW(-px(23),0,0,0,600,0,0,0,DEFAULT_CHARSET,0,0,CLEARTYPE_QUALITY,0,L"Segoe UI");
    DWORD style=WS_CAPTION|WS_SYSMENU|WS_MINIMIZEBOX;
    RECT rect={0,0,px(840),px(630)};AdjustWindowRectEx(&rect,style,FALSE,WS_EX_TOPMOST);
    int width=rect.right-rect.left,height=rect.bottom-rect.top;
    window=CreateWindowExW(WS_EX_TOPMOST,cls.lpszClassName,L"MudRunner  /  Coop 17",style,
        (work.left+work.right-width)/2,(work.top+work.bottom-height)/2,width,height,NULL,NULL,mod_instance,NULL);
    if(!window){report("Cannot create panel");goto cleanup;}
    control(L"STATIC",L"Настройки кооператива",0,90,22,12,440,34);
    control(L"STATIC",L"Громкость, %",0,0,634,20,115,24);
    volume=control(L"EDIT",L"",WS_TABSTOP|WS_BORDER|ES_NUMBER|ES_CENTER,80,752,16,62,28);
    SendMessageW(volume,EM_SETLIMITTEXT,3,0);
    status=control(L"STATIC",L"",0,0,24,47,800,22);
    transition=control(L"STATIC",L"",0,0,24,69,800,23);
    control(L"STATIC",L"Функция",0,0,24,96,300,23);
    control(L"STATIC",L"Когда применится",0,0,655,96,167,23);
    control(L"STATIC",L"У кого должен быть мод",0,0,385,96,265,23);
    const int order[]={0,1,2,3,12,4,5,6,7,8,11,9,10};
    for(int row=0;row<NOPT;row++){
        int i=order[row],y=122+row*25;
        checks[i]=control(L"BUTTON",names[i],WS_TABSTOP|BS_AUTOCHECKBOX,100+i,24,y,354,25);
        control(L"STATIC",requirements[i],0,0,385,y+2,265,24);
        timing[i]=control(L"STATIC",L"",0,0,655,y+2,166,24);
    }
    explanation=control(L"STATIC",L"",0,0,24,452,806,24);
    control(L"STATIC",running==VANILLA?L"Для назначения кнопок включите быстрые передачи и перезапустите игру.":L"Сохранить и назначить кнопку в игре  •  Esc отменяет назначение",0,0,24,478,795,24);
    const wchar_t *labels[]={L"1   Низкая",L"1+   Высокая",L"R   Задняя",L"A   Авто",L"N   Нейтраль"};
    for(int i=0;i<5;i++)control(L"BUTTON",labels[i],WS_TABSTOP,200+i,24+i*160,507,151,33);
    control(L"BUTTON",L"Расширенный",WS_TABSTOP,81,360,577,145,35);
    control(L"BUTTON",L"Снять все",WS_TABSTOP,82,24,577,124,35);
    control(L"BUTTON",L"Только локальные",WS_TABSTOP,83,158,577,192,35);
    control(L"BUTTON",L"Отмена",WS_TABSTOP,IDCANCEL,562,577,112,35);
    control(L"BUTTON",L"Применить",WS_TABSTOP|BS_DEFPUSHBUTTON,IDOK,684,577,130,35);
    control(L"STATIC",L"Перелив в игре — откройте «Функции», выберите источник топлива и метку получателя.",0,0,24,547,790,26);
    display(InterlockedCompareExchange(&desired,0,0));explain();refresh();
#ifdef COOP_TEST
    if(!GetDlgItem(window,204))abort();
    if(running==EXTENDED){
        if(!IsDlgButtonChecked(window,104)||IsDlgButtonChecked(window,109))abort();
        SendMessageW(window,WM_COMMAND,82,0);
        if(IsWindowEnabled(checks[6])||selection())abort();
    }else if(running==VANILLA){
        if(selection() || IsWindowEnabled(GetDlgItem(window,204)))abort();
        SendMessageW(window,WM_COMMAND,83,0);
        if(selection()!=(MODELS|GEARS))abort();
    }else{
        SendMessageW(checks[0],BM_CLICK,0,0);
        SendMessageW(checks[10],BM_CLICK,0,0);
        if(selection()!=(MODELS|GEARS|LIGHTS|LOG_YES))abort();
    }
    wchar_t preview[256];GetWindowTextW(transition,preview,256);
    if(!wcsstr(preview,L"перезапуска игры"))abort();
    SetDlgItemInt(window,80,54,FALSE);
    SendMessageW(window,WM_COMMAND,IDOK,0);
#else
    SetTimer(window,1,800,NULL);ShowWindow(window,SW_SHOW);SetForegroundWindow(window);
#endif
    MSG message;
    while(GetMessageW(&message,NULL,0,0)>0){
        if(!IsDialogMessageW(window,&message)){TranslateMessage(&message);DispatchMessageW(&message);}
    }
cleanup:
    DeleteObject(normal);DeleteObject(title_font);
    InterlockedExchange(&showing,0);return 0;
}
#ifndef COOP_TEST
static void menu_key(void){
    static bool down;
    bool key=(GetAsyncKeyState(VK_F5)&0x8000)!=0;
    if(key&&!down){
        DWORD id=0;GetWindowThreadProcessId(GetForegroundWindow(),&id);
        if(id==GetCurrentProcessId()&&!InterlockedCompareExchange(&showing,1,0)){
            HANDLE h=CreateThread(NULL,0,panel_thread,NULL,0,NULL);
            if(h)CloseHandle(h);else InterlockedExchange(&showing,0);
        }
    }
    down=key;
}
/* The menu needs no world tick or network hook, even after a vanilla boot. */
static DWORD WINAPI watch_menu(void *unused){
    (void)unused;
    for(;;){Sleep(40);menu_key();}
}
#endif
