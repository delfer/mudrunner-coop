"""Run from the game directory with the path to Zig. Uses only a temporary config."""
import sys, tempfile, subprocess, shutil
from pathlib import Path
src=Path(__file__).resolve().parent
sys.path.insert(0,str(src.parent/'MudRunnerNativeCoop'))
import BuildOriginal as build
with tempfile.TemporaryDirectory() as work:
    tmp=Path(work)
    cfg=tmp/'MudRunnerGearKeys'/'RangeBindings.json'
    cfg.parent.mkdir()
    shutil.copyfile(src.parent/'MudRunnerGearKeys'/cfg.name,cfg)
    header=build.generated_header(build.ranges.read_config(cfg),[])
    (tmp/'CoopKeys.generated.h').write_text(header)
    controls=(src/'CoopControls.h').read_text('utf8').split('static void reset_access(')[0]
    (tmp/'check.c').write_text(r"""
#include <windows.h>
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#ifdef NDEBUG
#error assertions disabled
#endif
typedef uint64_t SteamId;
enum {MAX_PEERS=3};
static uintptr_t game;
static uint16_t buttons_held;
static int pad_stub(unsigned player,void *state){
    assert(player==2);
    memcpy(state,&buttons_held,2);
    ((unsigned char*)state)[0x20]=1;
    return 0;
}
#define PROC(t,a) pad_stub
static short keys_held[256];
#define GetAsyncKeyState(vk) keys_held[vk]
#define COOP_TAP_TEST
#include <commctrl.h>
static DWORD fake_time=500;
static HWND focus=(HWND)1;
#define GetKeyState(vk) keys_held[vk]
#define GetFocus() focus
#define GetWindowThreadProcessId(w,p) GetCurrentThreadId()
#define GetTickCount() fake_time
#define GetMessageTime() fake_time
#define GetForegroundWindow() focus
""" +controls+r"""
static BOOL WINAPI removed(HWND w,SUBCLASSPROC cb,UINT_PTR id){return TRUE;}
static LRESULT WINAPI forwarded(HWND w,UINT msg,WPARAM key,LPARAM flags){return 123;}
static void press(int key){
    keys_held[key]=0x8000;
    assert(gear_message(focus,WM_KEYDOWN,key,0,0,0)==123);
    keys_held[key]=0;
    assert(gear_message(focus,WM_KEYUP,key,0,0,0)==123);
}
static void brief_taps(void){
    unsubscribe=removed;
    next_message=forwarded;
    taps.window=focus;
    void *truck=(void *)7;
    assert(!FleetPollRanges(focus,truck,false));
    press('1');
    assert(FleetPollRanges(focus,truck,true)==1u<<16);
    assert(!FleetPollRanges(focus,truck,true));
    keys_held['1']=0x8000;
    gear_message(focus,WM_KEYDOWN,'1',0,0,0);
    keys_held[VK_LCONTROL]=0x8000;
    gear_message(focus,WM_KEYDOWN,VK_CONTROL,0,0,0);
    keys_held[VK_LCONTROL]=0;
    gear_message(focus,WM_KEYUP,VK_CONTROL,0,0,0);
    assert(FleetPollRanges(focus,truck,true)==4u<<16);
    assert(!FleetPollRanges(focus,truck,true));
    keys_held['1']=0;
    gear_message(focus,WM_KEYUP,'1',0,0,0);
    press('1');
    assert(FleetPollRanges(focus,truck,true)==1u<<16);
    press('2');
    assert(!FleetPollRanges(focus,(void *)8,true));
    press('2');
    assert(!FleetPollRanges(focus,truck,false));
    press('2');
    gear_message(focus,WM_KILLFOCUS,0,0,0,0);
    press('2');
    assert(!FleetPollRanges(focus,truck,true));
    gear_message(focus,WM_KEYDOWN,'2',1u<<30,0,0);
    assert(!taps.pending);
    press('2');
    fake_time+=151;
    assert(!FleetPollRanges(focus,truck,true));
    press('2');
    reload_down=true;
    assert(!FleetPollRanges(focus,truck,true));
    assert(!taps.window && !taps.pending);
    reload_down=false;
    assert(!FleetPollRanges(NULL,NULL,true));
    puts("PASS: brief taps, chord priority, focus, autorepeat, expiration");
}
#define FleetPollRanges() FleetPollRanges(NULL,NULL,true)
int main(int argc,char **argv){
    assert(reload_ranges());
    Bindings desired;
    assert(parse_ranges("{\"GamepadPlayer\":3,\"Keyboard\":{\"Reverse\":\"D1\",\"High\":\"LControlKey+D1\",\"Low\":\"D2\",\"Auto\":\"D4\",\"Neutral\":\"D5\"},\"Gamepad\":{\"Reverse\":\"A\",\"Low\":\"B\",\"High\":\"LB+A\",\"Auto\":\"X\",\"Neutral\":\"Y\"}}",&desired));
    if(argc==1){
        // Check the shipped keypad layout before overwriting the temporary
        // file with the chord/restart fixture. Use Win32 virtual key codes.
        const unsigned keypad[RANGE_COUNT]={VK_DECIMAL,VK_NUMPAD1,VK_NUMPAD3,VK_NUMPAD2,VK_NUMPAD0};
        ranges_ready=true;
        assert(!FleetPollRanges());
        for(unsigned i=0;i<RANGE_COUNT;i++){
            keys_held[keypad[i]]=0x8000;
            assert(FleetPollRanges()==(1u<<i));
            keys_held[keypad[i]]=0;
            assert(!FleetPollRanges());
        }
        puts("PASS: shipped keypad Decimal/1/3/2/0 -> R/1/1+/A/N");
        assert(commit_binding(&desired)==EDIT_SAVED);
        return 0;
    }
    assert(!memcmp(&desired,&ranges,sizeof desired));
    ranges_ready=true;
    brief_taps();
    buttons_held=0x1100;
    assert(FleetPollRanges()==4);
    buttons_held=0x1000;
    assert(FleetPollRanges()==0);
    keys_held['1']=0x8000;
    assert(FleetPollRanges()==1);
    keys_held['1']=0;
    buttons_held=0;
    assert(FleetPollRanges()==0);
    buttons_held=0x1000;
    assert(FleetPollRanges()==1);
    buttons_held=0x2000;
    assert(FleetPollRanges()==2);
    buttons_held=0;
    keys_held['1']=keys_held[VK_LCONTROL]=0x8000;
    assert(FleetPollRanges()==4);
    keys_held[VK_LCONTROL]=0;
    assert(FleetPollRanges()==0);
    keys_held['1']=0;
    keys_held['2']=0x8000;
    assert(FleetPollRanges()==2);
    keys_held['2']=0;
    for(unsigned i=3;i<5;i++){
        keys_held['1'+i]=0x8000;
        assert(FleetPollRanges()==(1u<<i));
        keys_held['1'+i]=0;
        buttons_held=0x4000<<(i-3);
        assert(FleetPollRanges()==(1u<<i));
        buttons_held=0;
    }
    // Holding Auto across F6 must not create a new shift on release.
    keys_held['4']=0x8000;
    assert(FleetPollRanges()==8);
    reload_down=true;
    assert(FleetPollRanges()==0);
    reload_down=false;
    assert(FleetPollRanges()==0);
    buttons_held=0x4000;
    assert(FleetPollRanges()==8);
    buttons_held=0;
    assert(FleetPollRanges()==0);
    keys_held['4']=0;
    assert(FleetPollRanges()==0);
    keys_held['4']=0x8000;
    assert(FleetPollRanges()==8);
    keys_held['4']=0;
    // Cancel setup with a pad chord held. Neither High nor Reverse
    // should fire as the player releases its buttons individually.
    editing.stage=EDIT_CHORD;
    buttons_held=0x1100;
    assert(FleetPollRanges()==0);
    editing.stage=0;
    assert(FleetPollRanges()==0);
    buttons_held=0x1000;
    assert(FleetPollRanges()==0);
    buttons_held=0;
    assert(FleetPollRanges()==0);
    buttons_held=0x1100;
    assert(FleetPollRanges()==4);
    desired.modes[1].buttons=0x1000;
    assert(commit_binding(&desired)==EDIT_DUPLICATE);
    puts("PASS: restart, pad slot 3, low/high/reverse/auto/neutral on both devices, chord priority, release, reload, cancel, duplicate");
}
""",'utf8')
    exe=tmp/'check.exe'
    subprocess.run([sys.argv[1],'cc','-O2','-UNDEBUG','-I',str(tmp),'-I',str(src),str(tmp/'check.c'),'-luser32','-lgdi32','-o',str(exe)],cwd=tmp,check=True)
    subprocess.run([exe],cwd=tmp,check=True,timeout=10)
    build.ranges.read_config(cfg)
    subprocess.run([exe,'restart'],cwd=tmp,check=True,timeout=10)
