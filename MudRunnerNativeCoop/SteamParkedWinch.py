"""Keep the stock remote winch associated with its actual local truck."""

# Stored in writable space reserved by the model patch. A link is current only
# while its driver and remote body match the stock driver's own bookkeeping.
LINK_STATE_BYTES = 48
LINK_SELECT = """
sub rsp, 0x38
mov qword ptr [rsp + 0x20], rcx
xor eax, eax
test rcx, rcx
jz selected_done
cmp qword ptr [rip + @link_driver], rcx
jne selected_truck
mov rax, qword ptr [rcx + 0x48]
test rax, rax
jz selected_truck
cmp qword ptr [rip + @link_body], rax
jne selected_truck
mov rdx, qword ptr [rip + @link_truck]
call {local_vehicle:#x}
test al, al
jz selected_truck
mov rax, qword ptr [rip + @link_truck]
mov rdx, qword ptr [rax + 0x10]
test rdx, rdx
jz selected_truck
movzx edx, word ptr [rdx + 0x50]
cmp word ptr [rip + @link_id], dx
jne selected_truck
cmp qword ptr [rax + 0x6b8], 0
jne selected_done
selected_truck:
mov rcx, qword ptr [rsp + 0x20]
mov rax, qword ptr [rcx + 0x10]
selected_done:
add rsp, 0x38
ret
"""

# A parked target sends full stock state only while the owner is simulating a
# confirmed remote winch. Ordinary parked trucks stay on the receiver's cache.
COLLECT_TOWED = """
sub rsp, 0x68
mov rax, qword ptr [rsp + 0x90]
mov qword ptr [rsp + 0x20], rax
mov qword ptr [rsp + 0x30], rcx
mov qword ptr [rsp + 0x38], rdx
call 0x787020
cmp qword ptr [rip + @link_truck], 0
je tow_done
call {lobby:#x}
test rax, rax
jz tow_done
call 0x1d1b0
mov rcx, qword ptr [rax]
test rcx, rcx
jz tow_done
mov qword ptr [rsp + 0x40], rcx
call {link_select:#x}
test rax, rax
jz tow_done
cmp rax, qword ptr [rip + @link_truck]
jne tow_done
mov rcx, qword ptr [rsp + 0x40]
cmp rax, qword ptr [rcx + 0x10]
je tow_done
mov qword ptr [rsp + 0x48], rax

mov r10, qword ptr [rax + 0x10]
test r10, r10
jz tow_done
cmp word ptr [r10 + 0x50], 0xffff
je tow_done
mov r10, qword ptr [r10 + 0x1a0]
test r10, r10
jz tow_done
cmp qword ptr [r10 + 0x10], 0
je tow_done
mov r10, qword ptr [rax + 0x170]
sub r10, qword ptr [rax + 0x168]
cmp r10, 8 * {max_wheels}
ja tow_done

mov rdx, qword ptr [rsp + 0x38]
mov r10, qword ptr [rdx]
find_towed_marker:
cmp r10, qword ptr [rdx + 8]
jae tow_done
cmp qword ptr [r10], rax
je found_towed_marker
add r10, 8
jmp find_towed_marker
found_towed_marker:
mov qword ptr [rsp + 0x50], r10
mov rcx, qword ptr [rsp + 0x30]
mov rax, qword ptr [rcx + 8]
cmp rax, qword ptr [rcx + 0x10]
jb append_towed
mov rdx, rax
sub rdx, qword ptr [rcx]
sar rdx, 3
inc rdx
call 0xb3a20
append_towed:
mov rcx, qword ptr [rsp + 0x30]
mov rax, qword ptr [rcx + 8]
mov r10, qword ptr [rsp + 0x48]
mov qword ptr [rax], r10
add qword ptr [rcx + 8], 8

mov rdx, qword ptr [rsp + 0x38]
mov r10, qword ptr [rsp + 0x50]
sub qword ptr [rdx + 8], 8
compact_markers:
cmp r10, qword ptr [rdx + 8]
jae tow_done
mov r11, qword ptr [r10 + 8]
mov qword ptr [r10], r11
add r10, 8
jmp compact_markers
tow_done:
add rsp, 0x68
ret
"""

# The stock request and Yes response have already been processed. Preserve
# the stock selected-truck path and admit an unlocked in-world parked truck.
ALLOW_ENDPOINT = """
sub rsp, 0x28
test r14, r14
jz endpoint_no
cmp qword ptr [r14 + 0x10], 0
je endpoint_no
test dword ptr [rdi + 0x5b0], 0x200
jnz release_previous
call {lobby:#x}
test rax, rax
jz endpoint_no
cmp qword ptr [rip + @candidate_model], 0
je endpoint_no
cmp qword ptr [rdi + 0x6b8], 0
jne endpoint_no
cmp qword ptr [rdi + 0x6d8], 0
jne endpoint_no
mov rax, qword ptr [rdi + 0x10]
test rax, rax
jz endpoint_no
mov rax, qword ptr [rax + 0x1a0]
test rax, rax
jz endpoint_no
cmp qword ptr [rax + 0x10], 0
je endpoint_no
mov rcx, r13
mov rdx, rdi
call {local_vehicle:#x}
test al, al
jz endpoint_no
release_previous:
mov rcx, r13
call {link_select:#x}
cmp rax, qword ptr [r13 + 0x10]
je previous_done
test rax, rax
jz previous_done
mov rcx, rax
mov edx, 1
call 0x8a5670
previous_done:
test dword ptr [rdi + 0x5b0], 0x200
jnz endpoint_yes
cmp qword ptr [r13 + 0x48], 0
jne endpoint_no
endpoint_yes:
mov eax, 1
jmp gate_done
endpoint_no:
xor eax, eax
gate_done:
add rsp, 0x28
ret
"""

START_LOOKUP = """
mov qword ptr [rsp + 0x80], rsi
mov qword ptr [rip + @candidate_model], 0
ret
"""

FOUND_REMOTE = """
sub rsp, 0x28
call 0x87cd50
test rax, rax
jz no_socket
mov qword ptr [rip + @candidate_model], rsi
no_socket:
add rsp, 0x28
ret
"""

ATTACHED = """
mov qword ptr [r13 + 0x48], r14
test dword ptr [rdi + 0x5b0], 0x200
jnz attach_return
mov qword ptr [rip + @link_driver], r13
mov qword ptr [rip + @link_truck], rdi
mov qword ptr [rip + @link_body], r14
mov rax, qword ptr [rip + @candidate_model]
mov qword ptr [rip + @link_remote], rax
mov rax, qword ptr [rdi + 0x10]
mov ax, word ptr [rax + 0x50]
mov word ptr [rip + @link_id], ax
attach_return:
mov rcx, r14
ret
"""

COLLECT_ENDPOINT = """
sub rsp, 0x28
mov rcx, r14
call {link_select:#x}
mov r14, rax
add rsp, 0x28
test r14, r14
ret
"""

RELEASE_FOR_PEER = """
sub rsp, 0x28
mov rcx, r14
call {link_select:#x}
mov rcx, rax
add rsp, 0x28
test rcx, rcx
ret
"""

RELEASE_INVALID = """
sub rsp, 0x28
mov rcx, r14
call {link_select:#x}
mov rbx, rax
add rsp, 0x28
test rbx, rbx
ret
"""

LENGTH_ENDPOINT = """
sub rsp, 0x28
mov rcx, r14
call {link_select:#x}
mov qword ptr [rsp + 0x20], rax
test rax, rax
jz selected_length
mov rcx, rax
xor edx, edx
xor r8d, r8d
xor r9d, r9d
call 0x8a5540
test al, al
jnz selected_length
mov rcx, qword ptr [rsp + 0x20]
call 0xd360
mov qword ptr [rsp + 0x20], rax
selected_length:
mov rbx, qword ptr [rsp + 0x20]
add rsp, 0x28
ret
"""

# Called during the matched remote model's teardown, before Havok removes it.
UNLINK_RETIRED_MODEL = """
sub rsp, 0x28
cmp qword ptr [rip + @link_remote], rcx
jne unlink_done
call 0x1d1b0
mov rcx, qword ptr [rax]
test rcx, rcx
jz clear_link
cmp rcx, qword ptr [rip + @link_driver]
jne clear_link
call {link_select:#x}
test rax, rax
jz clear_link
cmp rax, qword ptr [rip + @link_truck]
jne clear_link
mov rcx, rax
mov edx, 1
call 0x8a5670
clear_link:
mov qword ptr [rip + @link_driver], 0
mov qword ptr [rip + @link_remote], 0
unlink_done:
add rsp, 0x28
ret
"""
