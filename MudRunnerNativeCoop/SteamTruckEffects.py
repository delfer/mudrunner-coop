"""Hooks for the Steam truck-state record in MudRunner Windows build 9640861."""

FX_WIRE = 0x278
FX_RECEIVED = 0x280
FX_ROOT = 0x288
FX_LAMP = 0x290
FX_PARENT = 0x298
FX_RELATIVE = 0x2A0
FX_PROFILE = 0x2E0
FX_SOUNDS = 0x2E8
FX_RETRY = 0x300
FX_LOAD = 0x308
FX_LOAD_TICK = 0x30C
LOAD_MAX_MS = 512
PARKED = 0x310
TEMPORARY = 0x311
HIDDEN = 0x312
TRUCK_BYTES = 0x318

WIRE_MAGIC = int.from_bytes(b"MRF1", "little")
WIRE_TAIL = 0x2A  # Starts after the last 14-byte wheel record in Steam message 0x27.
MAX_WHEELS = (0x430 - 0x30) // 14
STATE_TIMEOUT_MS = 12_000

LOBBY = """
xor eax, eax
cmp byte ptr [rip + @alternate_network], 0
jne no_lobby
mov r10, qword ptr [rip + @network]
test r10, r10
jz no_lobby
mov rax, qword ptr [r10 + 0xf0]
mov r10, rax
shr r10, 52
and r10d, 15
cmp r10d, 8
je no_lobby
xor eax, eax
no_lobby:
ret
"""

# Driver+0xc0 is the stock tree of locally selectable vehicles. The key is
# a Truck pointer, and the nil sentinel uses the same layout as 0x6cbcf0.
LOCAL_VEHICLE = """
xor eax, eax
test rcx, rcx
jz lookup_done
mov r10, qword ptr [rcx + 0xc0]
test r10, r10
jz lookup_done
mov r10, qword ptr [r10 + 8]
next_node:
cmp byte ptr [r10 + 0x19], 0
jne lookup_done
cmp qword ptr [r10 + 0x20], rdx
je registered_truck
jb right_node
mov r10, qword ptr [r10]
jmp next_node
right_node:
mov r10, qword ptr [r10 + 0x10]
jmp next_node
registered_truck:
mov eax, 1
lookup_done:
ret
"""

# Inside the stock incoming roster reconciliation. RDI is the existing record,
# R15 points to the active IDs, and EBP is their count. Peer and level teardown
# use a separate stock routine, which still destroys all the peer's records.
# Driver deselection clears the headlights (0x6ba243) and pedal (0x6ba27b).
# A removed ID has no final low packet. Retain ignition and the parked hint.
RECONCILE_ROSTER = """
sub rsp, 0x28
test rdi, rdi
jz remove_entry
movzx edx, word ptr [rdi]
xor ecx, ecx
jmp roster_bound
roster_next:
cmp dx, word ptr [r15 + rcx*2]
je roster_active
inc ecx
roster_bound:
cmp ecx, ebp
jb roster_next

cmp dx, 0xffff
je destroy_entry
cmp byte ptr [rdi + {temporary:#x}], 0
jne destroy_entry
cmp byte ptr [rdi + 0x275], 0
je destroy_entry
mov rdx, qword ptr [rdi + 0x170]
test rdx, rdx
jz keep_pending_model
lea r11, [rip + @model_vtable]
cmp qword ptr [rdx], r11
jne destroy_entry
keep_pending_model:
call {lobby:#x}
test rax, rax
jz destroy_entry
mov byte ptr [rdi + {parked:#x}], 1
and word ptr [rdi + {fx_flags:#x}], 5
jmp keep_entry

roster_active:
mov byte ptr [rdi + {parked:#x}], 0
keep_entry:
mov eax, 1
add rsp, 0x28
ret

destroy_entry:
mov rcx, rdi
call 0x786370
mov rcx, rdi
call qword ptr [rip + @deallocate]
remove_entry:
xor eax, eax
add rsp, 0x28
ret
"""

# Only the host's network writers use these views. Rendering, winch lookup
# and inbound ID lookups continue to see the peer's original vector.
ACTIVE_COUNT = """
mov qword ptr [rsp + 8], r10
mov qword ptr [rsp + 0x10], r11
xor eax, eax
mov r10, qword ptr [rcx]
jmp count_bound
count_next:
mov r11, qword ptr [r10]
cmp byte ptr [r11 + {parked:#x}], 0
jne count_advance
inc rax
count_advance:
add r10, 8
count_bound:
cmp r10, qword ptr [rcx + 8]
jb count_next
mov r10, qword ptr [rsp + 8]
mov r11, qword ptr [rsp + 0x10]
ret
"""

# The caller iterates to ACTIVE_COUNT on the game thread. Like the stock
# vector accessor, this requires a valid index and returns the entry's address.
ACTIVE_AT = """
mov qword ptr [rsp + 8], r10
mov qword ptr [rsp + 0x10], r11
mov r10, rdx
mov rax, qword ptr [rcx]
index_next:
mov r11, qword ptr [rax]
cmp byte ptr [r11 + {parked:#x}], 0
jne index_advance
test r10, r10
jz index_found
dec r10
index_advance:
add rax, 8
jmp index_next
index_found:
mov r10, qword ptr [rsp + 8]
mov r11, qword ptr [rsp + 0x10]
ret
"""

# Both constructors use the same heap size and zero-initialize the extended tail.
INIT_TRUCK = "\n".join(
    f"mov qword ptr [rcx + {offset:#x}], 0" for offset in range(FX_WIRE, TRUCK_BYTES, 8)
) + "\njmp 0xaf1a0\n"

PACK_LOCAL = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
mov qword ptr [rsp + 0x28], rdx
call 0x794410
call {lobby:#x}
test rax, rax
jz pack_done
mov r10, qword ptr [rsp + 0x20]
movzx edx, byte ptr [r10 + 0x29]
cmp edx, {max_wheels}
ja pack_done
imul edx, edx, 14
lea r10, [r10 + rdx + {wire_tail:#x}]

mov rax, qword ptr [rsp + 0x28]
mov ecx, dword ptr [rax + 0x5b0]
shr ecx, 1
and ecx, 2
test dword ptr [rax + 0x5b0], 0x200
jnz engine_flags
or ecx, 4
engine_flags:
mov rax, qword ptr [rax + 0x18]
test rax, rax
jz put_local
mov rdx, qword ptr [rsp + 0x28]
test byte ptr [rdx + 0x5b0], 1
jz put_local
mov rdx, qword ptr [rax + 0x70]
sub rdx, qword ptr [rax + 0x68]
cmp rdx, 8
jbe put_local
or ecx, 1

mov edx, dword ptr [rax + 0x44]
cmp dword ptr [rax + 0x84], 0
jge forward_gear
cmp byte ptr [rax + 0x4f], 0
jne pedal_ready
forward_gear:
xor edx, 0x80000000
pedal_ready:
cmp edx, 0x7f800000
jae put_local
movd xmm0, edx
minss xmm0, dword ptr [rip + @one]
mulss xmm0, dword ptr [rip + @byte_max]
cvttss2si edx, xmm0
shl edx, 8
or ecx, edx
put_local:
mov dword ptr [r10], {wire_magic:#x}
mov word ptr [r10 + 4], cx
pack_done:
add rsp, 0x38
ret
"""

# Run inside the stock low-update parser after message size, sender, ordering,
# and vehicle ID have all been resolved. RSI is the remote vehicle record.
DECODE = """
sub rsp, 0x38
call 0xadca0
mov qword ptr [rsi + {fx_wire:#x}], 0
mov qword ptr [rsi + {fx_received:#x}], 0
call {lobby:#x}
test rax, rax
jz decode_done
movzx edx, byte ptr [r15 + 0x29]
cmp edx, {max_wheels}
ja decode_done
imul edx, edx, 14
lea rdx, [r15 + rdx + {wire_tail:#x}]
cmp dword ptr [rdx], {wire_magic:#x}
jne decode_done
movzx ecx, word ptr [rdx + 4]
test cl, 0xf8
jnz decode_done
mov dword ptr [rsi + {fx_wire:#x}], {wire_magic:#x}
mov word ptr [rsi + {fx_flags:#x}], cx
call qword ptr [rip + @clock]
mov qword ptr [rsi + {fx_received:#x}], rax
decode_done:
add rsp, 0x38
ret
"""

# A hosting client rebuilds the low packet from the same vehicle record. Keep
# the extension in that rebuilt packet, with the original ID and destination.
RELAY = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
mov dword ptr [rsp + 0x28], edx
call {lobby:#x}
test rax, rax
jz relay_done
cmp dword ptr [rsi + {fx_wire:#x}], {wire_magic:#x}
jne relay_done
call qword ptr [rip + @clock]
sub rax, qword ptr [rsi + {fx_received:#x}]
cmp rax, {timeout}
jae relay_done
mov r10, qword ptr [rsp + 0x20]
movzx ecx, byte ptr [r10 + 0x29]
cmp ecx, {max_wheels}
ja relay_done
imul ecx, ecx, 14
lea r10, [r10 + rcx + {wire_tail:#x}]
mov dword ptr [r10], {wire_magic:#x}
mov ax, word ptr [rsi + {fx_flags:#x}]
mov word ptr [r10 + 4], ax
relay_done:
mov rcx, qword ptr [rsp + 0x20]
mov edx, dword ptr [rsp + 0x28]
add rsp, 0x38
jmp 0xb81c0
"""

# Keep the stock positional/heartbeat comparison. A change to marked FX data
# also needs a packet, even when both positions are identical.
COMPARE = """
movzx r8d, byte ptr [rcx + 0x29]
movzx r9d, byte ptr [rdx + 0x29]
cmp r8d, r9d
jne normal_compare
cmp r8d, {max_wheels}
ja normal_compare
imul r8d, r8d, 14
lea r9, [rcx + r8 + {wire_tail:#x}]
lea r8, [rdx + r8 + {wire_tail:#x}]
cmp dword ptr [r9], {wire_magic:#x}
jne old_unmarked
cmp dword ptr [r8], {wire_magic:#x}
jne effects_changed
mov ax, word ptr [r9 + 4]
cmp ax, word ptr [r8 + 4]
je normal_compare
jmp effects_changed
old_unmarked:
cmp dword ptr [r8], {wire_magic:#x}
jne normal_compare
effects_changed:
xor eax, eax
ret
normal_compare:
jmp 0x795b90
"""

# R12 is the remote vehicle. The stock loader has just returned its model in
# RAX. The XML node is still at the original call site's RSP+0x70.
CREATE_MODEL = """
sub rsp, 0x38
mov qword ptr [r12 + 0x170], rax
test rax, rax
jz model_done
lea r11, [rip + @model_vtable]
cmp qword ptr [rax], r11
jne model_done
call {lobby:#x}
test rax, rax
jz model_done
mov rcx, qword ptr [r12 + 0x170]
mov edx, 0xfffe
call 0xd830
mov qword ptr [r12 + {fx_root:#x}], rax
mov rcx, r12
call {lookup_profile:#x}
mov qword ptr [r12 + {fx_profile:#x}], rax
mov rcx, r12
lea rdx, [rsp + 0xb0]
cmp qword ptr [rdx], 0
je model_done
call {create_headlight:#x}
model_done:
mov rax, qword ptr [r12 + 0x170]
add rsp, 0x38
ret
"""

CREATE_HEADLIGHT = """
sub rsp, 0xa8
mov qword ptr [rsp + 0x20], rcx
lea r8, [rip + @headlight_name]
lea rcx, [rsp + 0x30]
call 0x85e360
lea rcx, [rsp + 0x30]
call 0x8375b0
test rax, rax
jz lamp_done
lea rcx, [rsp + 0x30]
call 0x888580
test rax, rax
jz lamp_done
mov qword ptr [rsp + 0x38], rax

xor r8d, r8d
xor r9d, r9d
lea rdx, [rip + @parent_name]
lea rcx, [rsp + 0x30]
call 0x85e620
mov r10, qword ptr [rsp + 0x20]
test rax, rax
jz root_frame
mov rdx, rax
xor r8d, r8d
mov rcx, qword ptr [r10 + 0x170]
call 0x870cf0
mov r10, qword ptr [rsp + 0x20]
test rax, rax
jnz parent_ready
root_frame:
mov rax, qword ptr [r10 + {fx_root:#x}]
parent_ready:
test rax, rax
jz free_light
mov qword ptr [r10 + {fx_parent:#x}], rax
mov rcx, qword ptr [rsp + 0x38]
mov rax, qword ptr [rcx]
lea rdx, [rsp + 0x40]
call qword ptr [rax + 8]
mov rcx, qword ptr [rsp + 0x20]
mov r8, qword ptr [rcx + {fx_parent:#x}]
lea rdx, [rsp + 0x40]
add rcx, {fx_relative:#x}
call 0x870da0
mov r10, qword ptr [rsp + 0x20]
mov rax, qword ptr [rsp + 0x38]
mov qword ptr [r10 + {fx_lamp:#x}], rax
jmp lamp_done
free_light:
mov rcx, qword ptr [rsp + 0x38]
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
lamp_done:
add rsp, 0xa8
ret
"""

UPDATE_MODEL = """
sub rsp, 0x48
call 0x784150
mov dword ptr [rsp + 0x24], 0
cmp byte ptr [r12 + {hidden:#x}], 0
jne light_update
call {lobby:#x}
test rax, rax
jz light_update
cmp dword ptr [r12 + {fx_wire:#x}], {wire_magic:#x}
jne light_update
call qword ptr [rip + @clock]
mov qword ptr [rsp + 0x28], rax
sub rax, qword ptr [r12 + {fx_received:#x}]
cmp rax, {timeout}
jae light_update
movzx eax, word ptr [r12 + {fx_flags:#x}]
mov dword ptr [rsp + 0x24], eax
light_update:
mov rcx, qword ptr [r12 + {fx_lamp:#x}]
test rcx, rcx
jz sound_update
test byte ptr [rsp + 0x24], 2
jnz attach_light
cmp qword ptr [rcx + 8], 0
je sound_update
call 0x83c6a0
jmp sound_update
attach_light:
cmp qword ptr [rcx + 8], 0
jne sound_update
mov rdx, qword ptr [r12 + {fx_parent:#x}]
cmp qword ptr [rdx + 0xd0], 0
je sound_update
lea r8, [r12 + {fx_relative:#x}]
call 0x83c780
sound_update:
mov rcx, r12
test byte ptr [rsp + 0x24], 1
jz stop_sound
movzx edx, byte ptr [rsp + 0x25]
mov r8, qword ptr [rsp + 0x28]
call {update_sound:#x}
jmp update_done
stop_sound:
call {close_sounds:#x}
update_done:
add rsp, 0x48
ret
"""

# Release the attached effects before stock teardown removes any scene frames.
DESTROY_MODEL = """
sub rsp, 0x28
mov rcx, rbx
call {unlink_retired_model:#x}
mov rcx, qword ptr [rbx + {fx_lamp:#x}]
test rcx, rcx
jz close_audio
call 0x83c6a0
mov rcx, qword ptr [rbx + {fx_lamp:#x}]
mov qword ptr [rbx + {fx_lamp:#x}], 0
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
close_audio:
mov rcx, rbx
call {close_sounds:#x}
mov qword ptr [rbx + {fx_root:#x}], 0
mov qword ptr [rbx + {fx_parent:#x}], 0
mov rcx, qword ptr [rbx + 0x170]
add rsp, 0x28
ret
"""

# Each build-time profile is a bounded ASCII class name and three offsets into
# the read-only sample table. Resolve only the installed sample paths.
PROFILE_BYTES = 64 + 3 * 4
LOOKUP_PROFILE = """
lea rax, [rip + @default_profile]
mov r11, qword ptr [rcx + 0x18]
test r11, r11
jz profile_done
cmp r11, 48
ja profile_done
lea r10, [rcx + 8]
cmp qword ptr [rcx + 0x20], 16
jb inline_name
mov r10, qword ptr [r10]
test r10, r10
jz profile_done
inline_name:
lea r9, [rip + @profile_table]
next_profile:
cmp byte ptr [r9], 0
je profile_done
cmp byte ptr [r9], r11b
jne advance_profile
xor edx, edx
compare_name:
mov r8b, byte ptr [r9 + rdx + 1]
cmp r8b, byte ptr [r10 + rdx]
jne advance_profile
inc edx
cmp edx, r11d
jb compare_name
mov rax, r9
ret
advance_profile:
add r9, {profile_bytes}
jmp next_profile
profile_done:
ret
"""

# The sound functions below use the same allocators, refcount and playback
# calls as C_SoundCreate, C_SoundPlay and C_SoundDelete in the stock engine.
CREATE_SOUND = """
sub rsp, 0x48
mov qword ptr [rsp + 0x20], rcx
call 0x1e0a0
cmp qword ptr [rax], 0
je sound_failed
mov ecx, 0x110
call qword ptr [rip + @allocate]
test rax, rax
jz sound_failed
mov rcx, rax
movss xmm1, dword ptr [rip + @sound_distance]
call 0x87ef20
mov qword ptr [rsp + 0x28], rax
mov rdx, rax
mov rcx, qword ptr [rsp + 0x20]
call 0x87f520
mov qword ptr [rsp + 0x30], rax
mov rcx, qword ptr [rsp + 0x28]
add rcx, 0xb0
dec dword ptr [rcx + 8]
jne check_sample
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
check_sample:
mov rax, qword ptr [rsp + 0x30]
test rax, rax
jz sound_failed
mov rcx, qword ptr [rax + 0x10]
test rcx, rcx
jz discard_sound
mov rdx, qword ptr [rcx]
cmp rdx, qword ptr [rcx + 8]
je discard_sound
jmp return_sound
discard_sound:
mov rcx, rax
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
sound_failed:
xor eax, eax
return_sound:
add rsp, 0x48
ret
"""

STOP_SOUND = """
sub rsp, 0x28
mov qword ptr [rsp + 0x20], rcx
cmp dword ptr [rcx + 0x18], -1
je unlink_sound
call 0x8958b0
mov rcx, qword ptr [rsp + 0x20]
mov dword ptr [rcx + 0x18], -1
unlink_sound:
xor edx, edx
add rsp, 0x28
jmp 0x87dc20
"""

CLOSE_SOUNDS = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
mov dword ptr [rsp + 0x28], 0
close_next:
mov r10, qword ptr [rsp + 0x20]
mov edx, dword ptr [rsp + 0x28]
mov rcx, qword ptr [r10 + rdx*8 + {fx_sounds:#x}]
test rcx, rcx
jz closed_sound
mov qword ptr [r10 + rdx*8 + {fx_sounds:#x}], 0
mov qword ptr [rsp + 0x30], rcx
call {stop_sound:#x}
mov rcx, qword ptr [rsp + 0x30]
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
closed_sound:
inc dword ptr [rsp + 0x28]
cmp dword ptr [rsp + 0x28], 3
jb close_next
mov r10, qword ptr [rsp + 0x20]
mov qword ptr [r10 + {fx_retry:#x}], 0
mov dword ptr [r10 + {fx_load:#x}], 0
mov dword ptr [r10 + {fx_load_tick:#x}], 0
add rsp, 0x38
ret
"""

# RCX=remote truck, EDX=quantized throttle, R8=local tick count.
# 0x60 holds the transform used by the stock 3D sound emitter.
# Each truck has its own sample clock. Subtract low DWORDs modulo 2^32.
# A fresh ignition starts with one nominal frame. A long pause settles
# at the current pedal position instead of replaying the old transition.
UPDATE_SOUND = """
sub rsp, 0xa8
mov qword ptr [rsp + 0x20], rcx
mov qword ptr [rsp + 0x28], r8
mov r9, qword ptr [rcx + {fx_root:#x}]
test r9, r9
jz sound_update_done
cmp qword ptr [rcx + {fx_profile:#x}], 0
je sound_update_done

cvtsi2ss xmm0, edx
divss xmm0, dword ptr [rip + @byte_max]
movss xmm1, dword ptr [rcx + {fx_load:#x}]
subss xmm0, xmm1
mov eax, dword ptr [rcx + {fx_load_tick:#x}]
mov dword ptr [rcx + {fx_load_tick:#x}], r8d
test eax, eax
jz load_first_frame
sub r8d, eax
mov eax, {load_max_ms}
cmp r8d, eax
cmova r8d, eax
jmp load_elapsed
load_first_frame:
mov r8d, 17
load_elapsed:
lea rax, [rip + @smoothing]
mulss xmm0, dword ptr [rax + r8*4]
addss xmm0, xmm1
movss dword ptr [rcx + {fx_load:#x}], xmm0
movaps xmm1, xmm0
mulss xmm1, dword ptr [rip + @pitch_span]
addss xmm1, dword ptr [rip + @base_pitch]
movss dword ptr [rsp + 0x44], xmm1

addss xmm0, xmm0
movss xmm1, dword ptr [rip + @one]
subss xmm1, xmm0
subss xmm0, dword ptr [rip + @one]
xorps xmm2, xmm2
maxss xmm1, xmm2
maxss xmm0, xmm2
movss xmm2, dword ptr [rip + @one]
subss xmm2, xmm1
subss xmm2, xmm0
mulss xmm1, dword ptr [rip + @engine_gain]
mulss xmm2, dword ptr [rip + @engine_gain]
mulss xmm0, dword ptr [rip + @engine_gain]
movss dword ptr [rsp + 0x48], xmm1
movss dword ptr [rsp + 0x4c], xmm2
movss dword ptr [rsp + 0x50], xmm0

mov eax, dword ptr [r9 + 0x80]
mov edx, dword ptr [r9 + 0x84]
mov ecx, dword ptr [r9 + 0x88]
and eax, 0x7fffffff
and edx, 0x7fffffff
and ecx, 0x7fffffff
cmp eax, 0x7f800000
jae sound_update_done
cmp edx, 0x7f800000
jae sound_update_done
cmp ecx, 0x7f800000
jae sound_update_done
movss xmm1, dword ptr [r9 + 0x80]
movss xmm2, dword ptr [r9 + 0x84]
movss xmm3, dword ptr [r9 + 0x88]
lea rcx, [rsp + 0x60]
call qword ptr [rip + @matrix_translation]

mov r10, qword ptr [rsp + 0x20]
mov rax, qword ptr [rsp + 0x28]
cmp rax, qword ptr [r10 + {fx_retry:#x}]
setae byte ptr [rsp + 0x54]
mov dword ptr [rsp + 0x38], 0
update_next_layer:
mov edx, dword ptr [rsp + 0x38]
mov r10, qword ptr [rsp + 0x20]
mov rax, qword ptr [r10 + rdx*8 + {fx_sounds:#x}]
mov qword ptr [rsp + 0x30], rax
movss xmm0, dword ptr [rsp + rdx*4 + 0x48]
comiss xmm0, dword ptr [rip + @min_gain]
ja upsert_sound
test rax, rax
jz advance_sound
mov rcx, rax
call {stop_sound:#x}
jmp advance_sound
upsert_sound:
test rax, rax
jnz set_sound_pose
cmp byte ptr [rsp + 0x54], 0
je advance_sound
mov rax, qword ptr [r10 + {fx_profile:#x}]
mov edx, dword ptr [rax + rdx*4 + 0x40]
lea rcx, [rip + @profile_table]
add rcx, rdx
call {create_sound:#x}
test rax, rax
jz retry_sound_later
mov qword ptr [rsp + 0x30], rax
mov edx, dword ptr [rsp + 0x38]
mov r10, qword ptr [rsp + 0x20]
mov qword ptr [r10 + rdx*8 + {fx_sounds:#x}], rax
set_sound_pose:
mov rcx, qword ptr [rax + 0x20]
test rcx, rcx
je advance_sound
add rcx, 0x60
mov rax, qword ptr [rcx]
lea rdx, [rsp + 0x60]
call qword ptr [rax + 0x10]

mov rcx, qword ptr [rsp + 0x30]
mov eax, dword ptr [rsp + 0x44]
mov dword ptr [rcx + 0x28], eax
mov dword ptr [rcx + 0x2c], eax
mov dword ptr [rcx + 0x30], eax
mov dword ptr [rcx + 0x34], 0
mov dword ptr [rcx + 0x38], 0x7f7fffff
mov dword ptr [rcx + 0x3c], 4
mov edx, dword ptr [rsp + 0x38]
movss xmm1, dword ptr [rsp + rdx*4 + 0x48]
call 0x87fb10
mov rcx, qword ptr [rsp + 0x30]
mov edx, 1
xor r8d, r8d
call 0x87f9b0
jmp advance_sound
retry_sound_later:
mov r10, qword ptr [rsp + 0x20]
mov rax, qword ptr [rsp + 0x28]
add rax, 1000
mov qword ptr [r10 + {fx_retry:#x}], rax
advance_sound:
inc dword ptr [rsp + 0x38]
cmp dword ptr [rsp + 0x38], 3
jb update_next_layer
sound_update_done:
add rsp, 0xa8
ret
"""
