.intel_syntax noprefix
.section .text
.global entry, data_start, data_end, iat_kernel32, iat_user32

entry:
    sub rsp, 0xd8
    lea r12, [rsp + 0x50]
    lea r13, [rsp + 0xb8]
    lea rdi, [rsp + 0x50]
    xor eax, eax
    mov ecx, 128
    rep stosb
    mov dword ptr [r12], 104

    xor ecx, ecx
    lea rdx, [rip + module_path]
    mov r8d, 32768
    call [rip + iat_module_name]
    test eax, eax
    jz failed
    cmp eax, 32768
    jae failed

    lea rcx, [rip + env_name]
    lea rdx, [rip + module_path]
    call [rip + iat_environment]
    test eax, eax
    jz failed

    lea rcx, [rip + powershell_path]
    mov edx, 32768
    call [rip + iat_system_directory]
    test eax, eax
    jz failed
    cmp eax, 32700
    jae failed
    lea rdi, [rip + powershell_path]
    lea rdi, [rdi + rax * 2]
    lea rsi, [rip + powershell_suffix]
    mov ecx, (powershell_suffix_end - powershell_suffix) / 2
    rep movsw

    lea rcx, [rip + powershell_path]
    lea rdx, [rip + command_line]
    xor r8d, r8d
    xor r9d, r9d
    mov qword ptr [rsp + 0x20], 0
    mov qword ptr [rsp + 0x28], 0x08000000
    mov qword ptr [rsp + 0x30], 0
    mov qword ptr [rsp + 0x38], 0
    mov qword ptr [rsp + 0x40], r12
    mov qword ptr [rsp + 0x48], r13
    call [rip + iat_create_process]
    test eax, eax
    jz failed

    mov rcx, [r13]
    call [rip + iat_close_handle]
    mov rcx, [r13 + 8]
    call [rip + iat_close_handle]
    xor ecx, ecx
    call [rip + iat_exit_process]

failed:
    xor ecx, ecx
    lea rdx, [rip + error_text]
    lea r8, [rip + app_title]
    mov r9d, 0x10
    call [rip + iat_message_box]
    mov ecx, 1
    call [rip + iat_exit_process]
    ud2

powershell_suffix:
    .incbin "powershell-path.utf16"
powershell_suffix_end:
env_name:
    .incbin "environment-name.utf16"
app_title:
    .incbin "app-title.utf16"
error_text:
    .incbin "error-text.utf16"

.balign 4096, 0
data_start:
iat_kernel32:
iat_module_name:      .quad 0
iat_environment:      .quad 0
iat_system_directory: .quad 0
iat_create_process:   .quad 0
iat_close_handle:     .quad 0
iat_exit_process:     .quad 0
                      .quad 0
iat_user32:
iat_message_box:      .quad 0
                      .quad 0

command_line:
    .incbin "command-line.utf16"
.balign 8, 0
module_path:
    .zero 65536
powershell_path:
    .zero 65536
data_end:
