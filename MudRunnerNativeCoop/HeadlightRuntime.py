"""Steam peer headlights for the game's rendered remote truck models."""

LAMP_OFFSET = 0x200
CREATE_OFFSET = 0x800
DESTROY_OFFSET = 0xA80
LAMP_DATA_OFFSET = 0xB80
LAMP_FILE = b"MudRunnerNativeCoop\\peer.headlight.bin\0"
LAMP_MAGIC = int.from_bytes(b"MRLIGHT1", "little")
LAMP_NAMES = b"HeadLight\0ParentFrame\0"
HEADLIGHT_TICK_SITE = 0x7029CF
REMOTE_CREATE_SITE = 0x780A94
REMOTE_DESTROY_SITE = 0x19634F

LAMP_API = {
    "open": 0x994490,
    "size": 0x9944A0,
    "read": 0x994488,
    "close": 0x994678,
    "now": 0x994560,
    "lobby_manager": 0xBAE098,
    "model_vtable": 0xA4EEE8,
}

# The stock remote loader constructed the model in RAX, with the truck XML node
# at caller RSP+0x70. Build a light from that node and keep it owned by the mod
# until the stock destructor for this exact model type runs.
# Each entry stores the model, projector, its parent frame, the scene root, and
# the projector transform relative to its parent.
REMOTE_CREATE = """
sub rsp, 0xb8
mov qword ptr [r12 + 0x170], rax
mov qword ptr [rsp + 0x40], rax
test rax, rax
jz return_model
lea r11, [rip + @model_vtable]
cmp qword ptr [rax], r11
jne return_model
cmp qword ptr [rsp + 0x130], 0
je return_model
lea r10, [rip + @lamp_entries]
mov ecx, {capacity}
find_free:
cmp qword ptr [r10], 0
je found_free
add r10, {stride}
dec ecx
jnz find_free
jmp return_model
found_free:
mov qword ptr [rsp + 0x48], r10

mov rcx, qword ptr [rsp + 0x40]
mov edx, 0xfffe
call 0xd830
test rax, rax
jz return_model
mov qword ptr [rsp + 0xa8], rax

lea r8, [rip + @headlight_name]
lea rdx, [rsp + 0x130]
lea rcx, [rsp + 0x90]
call 0x85e360
lea rcx, [rsp + 0x90]
call 0x8375b0
test rax, rax
jz return_model
lea rcx, [rsp + 0x90]
call 0x888580
test rax, rax
jz return_model
mov qword ptr [rsp + 0x98], rax

xor r8d, r8d
xor r9d, r9d
lea rdx, [rip + @parent_name]
lea rcx, [rsp + 0x90]
call 0x85e620
test rax, rax
jz root_frame
mov rdx, rax
xor r8d, r8d
mov rcx, qword ptr [rsp + 0x40]
call 0x870cf0
test rax, rax
jnz parent_ready
root_frame:
mov rax, qword ptr [rsp + 0xa8]
parent_ready:
mov qword ptr [rsp + 0xa0], rax

mov rcx, qword ptr [rsp + 0x98]
mov rax, qword ptr [rcx]
lea rdx, [rsp + 0x50]
call qword ptr [rax + 8]
mov r8, qword ptr [rsp + 0xa0]
lea rdx, [rsp + 0x50]
mov rcx, qword ptr [rsp + 0x48]
add rcx, 0x20
call 0x870da0
mov r10, qword ptr [rsp + 0x48]
mov rax, qword ptr [rsp + 0x98]
mov qword ptr [r10 + 8], rax
mov rax, qword ptr [rsp + 0xa0]
mov qword ptr [r10 + 0x10], rax
mov rax, qword ptr [rsp + 0xa8]
mov qword ptr [r10 + 0x18], rax
mov rax, qword ptr [rsp + 0x40]
mov qword ptr [r10], rax
inc dword ptr [rip + @lamp_count]
return_model:
mov rax, qword ptr [rsp + 0x40]
add rsp, 0xb8
ret
"""

REMOTE_DESTROY = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
cmp dword ptr [rip + @lamp_count], 0
je proceed_destroy
lea r10, [rip + @lamp_entries]
mov edx, {capacity}
seek_model_light:
cmp qword ptr [r10], rcx
je delete_model_light
add r10, {stride}
dec edx
jnz seek_model_light
jmp proceed_destroy
delete_model_light:
mov qword ptr [r10], 0
dec dword ptr [rip + @lamp_count]
mov rcx, qword ptr [r10 + 8]
mov qword ptr [rsp + 0x28], rcx
call 0x83c6a0
mov rcx, qword ptr [rsp + 0x28]
mov rax, qword ptr [rcx]
mov edx, 1
call qword ptr [rax]
proceed_destroy:
mov rcx, qword ptr [rsp + 0x20]
call 0x878bd0
add rsp, 0x38
ret
"""

# Stack 0x40 contains the fixed 36-byte local record. 0x68 and up are scratch values.
# The stock remote update at 0x7812D8 writes the root frame's world matrix
# at frame+0x50 via 0x872C10, with translation at +0x80.
LAMP_TICK = """
sub rsp, 0xc8
cmp dword ptr [rip + @lamp_count], 0
je done
lea rcx, [rsp + 0x70]
call qword ptr [rip + @now]
mov rax, qword ptr [rip + @lamp_state]
sub rax, qword ptr [rsp + 0x70]
jbe poll
cmp rax, 1000000
jbe done
poll:
mov rax, qword ptr [rsp + 0x70]
add rax, 1000000
mov qword ptr [rip + @lamp_state], rax
mov qword ptr [rsp + 0x88], 0
mov rax, qword ptr [rip + @lobby_manager]
test rax, rax
jz reconcile
mov rax, qword ptr [rax + 0xf0]
mov rcx, rax
shr rcx, 52
and ecx, 15
cmp ecx, 8
jne reconcile
mov qword ptr [rsp + 0x78], rax

lea rcx, [rip + @lamp_path]
mov edx, 0x80000000
mov r8d, 5
xor r9d, r9d
mov qword ptr [rsp + 0x20], 3
mov qword ptr [rsp + 0x28], 0x80
mov qword ptr [rsp + 0x30], 0
call qword ptr [rip + @open]
cmp rax, -1
je reconcile
mov qword ptr [rsp + 0x80], rax
mov rcx, rax
lea rdx, [rsp + 0xb0]
call qword ptr [rip + @size]
test eax, eax
jz close_unread
cmp qword ptr [rsp + 0xb0], 36
jne close_unread
mov rcx, qword ptr [rsp + 0x80]
lea rdx, [rsp + 0x40]
mov r8d, 36
lea r9, [rsp + 0x68]
mov qword ptr [rsp + 0x20], 0
call qword ptr [rip + @read]
test eax, eax
jz close_unread
cmp dword ptr [rsp + 0x68], 36
jne close_unread
mov rcx, qword ptr [rsp + 0x80]
call qword ptr [rip + @close]
movabs rax, {magic:#x}
cmp qword ptr [rsp + 0x40], rax
jne reconcile
mov rax, qword ptr [rsp + 0x78]
cmp qword ptr [rsp + 0x48], rax
jne reconcile
mov rax, qword ptr [rsp + 0x50]
sub rax, qword ptr [rsp + 0x70]
jbe reconcile
cmp rax, 10000000
ja reconcile

lea r10, [rip + @lamp_entries]
mov ecx, {capacity}
find_candidate:
cmp qword ptr [r10], 0
jz next_candidate
mov rax, qword ptr [r10 + 0x18]
cmp qword ptr [rax + 0xd0], 0
jz next_candidate
movss xmm0, dword ptr [rax + 0x80]
movss xmm1, dword ptr [rax + 0x84]
movss xmm2, dword ptr [rax + 0x88]
subss xmm0, dword ptr [rsp + 0x58]
subss xmm1, dword ptr [rsp + 0x5c]
subss xmm2, dword ptr [rsp + 0x60]
mulss xmm0, xmm0
mulss xmm1, xmm1
mulss xmm2, xmm2
addss xmm0, xmm1
addss xmm0, xmm2
mov eax, 0x40c80000
movd xmm1, eax
ucomiss xmm0, xmm1
jp next_candidate
ja next_candidate
cmp qword ptr [rsp + 0x88], 0
jne ambiguous
mov qword ptr [rsp + 0x88], r10
next_candidate:
add r10, {stride}
dec ecx
jnz find_candidate
jmp reconcile
ambiguous:
mov qword ptr [rsp + 0x88], 0
jmp reconcile
close_unread:
mov rcx, qword ptr [rsp + 0x80]
call qword ptr [rip + @close]

reconcile:
lea r10, [rip + @lamp_entries]
mov qword ptr [rsp + 0x90], r10
mov dword ptr [rsp + 0x98], {capacity}
reconcile_model:
mov r10, qword ptr [rsp + 0x90]
cmp qword ptr [r10], 0
je next_model
mov rcx, qword ptr [r10 + 8]
cmp qword ptr [rsp + 0x88], r10
je attach_chosen
cmp qword ptr [rcx + 8], 0
je next_model
call 0x83c6a0
jmp next_model
attach_chosen:
cmp qword ptr [rcx + 8], 0
jne next_model
mov rdx, qword ptr [r10 + 0x10]
cmp qword ptr [rdx + 0xd0], 0
je next_model
lea r8, [r10 + 0x20]
call 0x83c780
next_model:
add qword ptr [rsp + 0x90], {stride}
dec dword ptr [rsp + 0x98]
jnz reconcile_model
done:
add rsp, 0xc8
jmp 0x1e150
"""
