#!/usr/bin/env python3
"""Build the standalone x64 Windows launcher using GNU binutils on Linux."""
import base64
import gzip
import struct
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT.parent / "dist" / "模拟打字助手-Windows.exe"
ENVIRONMENT_NAME = "PTA_TYPING_LAUNCHER_PATH"
IMPORTS = (
    ("kernel32.dll", "iat_kernel32", (
        "GetModuleFileNameW", "SetEnvironmentVariableW", "GetSystemDirectoryW",
        "CreateProcessW", "CloseHandle", "ExitProcess",
    )),
    ("user32.dll", "iat_user32", ("MessageBoxW",)),
)


def align(value, boundary):
    return (value + boundary - 1) // boundary * boundary


def build_launcher(command_line):
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        strings = {
            "powershell-path": r"\WindowsPowerShell\v1.0\powershell.exe",
            "environment-name": ENVIRONMENT_NAME,
            "app-title": "模拟打字助手",
            "error-text": "无法启动 Windows PowerShell。请确认系统组件可用。",
            "command-line": command_line,
        }
        for name, value in strings.items():
            (directory / f"{name}.utf16").write_bytes((value + "\0").encode("utf-16le"))
        subprocess.run(["as", "--64", "-o", "launcher.o", ROOT / "launcher.s"],
                       cwd=directory, check=True)
        subprocess.run(
            ["objcopy", "-O", "binary", "-j", ".text", "launcher.o", "launcher.bin"],
            cwd=directory, check=True,
        )
        table = subprocess.check_output(["nm", "-n", "launcher.o"], cwd=directory, text=True)
        symbols = {}
        for line in table.splitlines():
            address, _, name = line.split()
            symbols[name] = int(address, 16)
        return (directory / "launcher.bin").read_bytes(), symbols


def build_pe(launcher, symbols):
    text_rva = 0x1000
    data_start = symbols["data_start"]
    data_rva = text_rva + data_start
    data_size = symbols["data_end"] - data_start
    idata_rva = align(data_rva + data_size, 0x1000)
    import_size = 20 * (len(IMPORTS) + 1)
    idata = bytearray(import_size)

    def add_import_data(data, boundary=1):
        idata.extend(b"\0" * (-len(idata) % boundary))
        rva = idata_rva + len(idata)
        idata.extend(data)
        return rva

    for index, (dll, iat, functions) in enumerate(IMPORTS):
        name_rva = add_import_data(dll.encode("ascii") + b"\0")
        addresses = [
            add_import_data(b"\0\0" + method.encode("ascii") + b"\0", 2)
            for method in functions
        ]
        lookup_rva = add_import_data(struct.pack(f"<{len(addresses) + 1}Q", *addresses, 0), 8)
        struct.pack_into("<IIIII", idata, index * 20, lookup_rva, 0, 0, name_rva,
                         text_rva + symbols[iat])

    sections = (
        (".text", launcher[:data_start].rstrip(b"\0"), text_rva, data_start, 0x60000020),
        (".data", launcher[data_start:].rstrip(b"\0"), data_rva, data_size, 0xC0000040),
        (".idata", idata, idata_rva, len(idata), 0x40000040),
    )
    header_size = 0x200
    dos = bytearray(0x80)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)
    coff = struct.pack("<HHIIIHH", 0x8664, len(sections), 0, 0, 0, 0xF0, 0x22)
    optional = bytearray(0xF0)
    struct.pack_into("<H", optional, 0, 0x20B)
    struct.pack_into("<IIII", optional, 4, align(len(sections[0][1]), 0x200),
                     sum(align(len(section[1]), 0x200) for section in sections[1:]), 0, text_rva)
    struct.pack_into("<I", optional, 20, text_rva)
    struct.pack_into("<Q", optional, 24, 0x140000000)
    struct.pack_into("<II", optional, 32, 0x1000, 0x200)
    struct.pack_into("<HH", optional, 40, 6, 1)
    struct.pack_into("<HH", optional, 48, 6, 1)
    struct.pack_into("<II", optional, 56, align(idata_rva + len(idata), 0x1000), header_size)
    struct.pack_into("<HH", optional, 68, 2, 0x100)
    struct.pack_into("<QQQQ", optional, 72, 0x100000, 0x1000, 0x100000, 0x1000)
    struct.pack_into("<I", optional, 108, 16)
    struct.pack_into("<II", optional, 120, idata_rva, import_size)
    iat_start = symbols["iat_kernel32"]
    iat_size = sum((len(methods) + 1) * 8 for _, _, methods in IMPORTS)
    struct.pack_into("<II", optional, 112 + 12 * 8, text_rva + iat_start, iat_size)

    headers = bytearray(dos + b"PE\0\0" + coff + optional)
    data = bytearray()
    for name, content, rva, size, flags in sections:
        raw_size = align(len(content), 0x200)
        headers.extend(name.encode("ascii").ljust(8, b"\0"))
        headers.extend(struct.pack("<IIIIIIHHI", size, rva, raw_size, header_size + len(data),
                                   0, 0, 0, 0, flags))
        data.extend(content.ljust(raw_size, b"\0"))
    return headers.ljust(header_size, b"\0") + data


def build_payload():
    script = (ROOT / "type_clipboard_windows.ps1").read_text(encoding="utf-8-sig")
    xaml = (ROOT / "appearance.xaml").read_text(encoding="utf-8")
    if script.count("__EMBEDDED_XAML__") != 1:
        raise RuntimeError("Expected one XAML placeholder")
    return gzip.compress(script.replace("__EMBEDDED_XAML__", xaml.replace("'", "''")).encode("utf-8"), mtime=0)


def build_command():
    loader = f"""
$ErrorActionPreference = 'Stop'
try {{
    $path = [Environment]::GetEnvironmentVariable('{ENVIRONMENT_NAME}', 'Process')
    [Environment]::SetEnvironmentVariable('{ENVIRONMENT_NAME}', $null, 'Process')
    $file = [IO.File]::OpenRead($path)
    try {{
        $footer = [IO.BinaryReader]::new($file, [Text.Encoding]::UTF8, $true)
        try {{
            [void]$file.Seek(-12, [IO.SeekOrigin]::End)
            if ($footer.ReadUInt64() -ne 0x3153545050415450L) {{ throw '找不到内置程序' }}
            $length = $footer.ReadInt32()
            if ($length -le 0 -or $length + 12 -gt $file.Length) {{ throw '内置程序大小无效' }}
            [void]$file.Seek(-12 - $length, [IO.SeekOrigin]::End)
            $bytes = $footer.ReadBytes($length)
        }} finally {{ $footer.Dispose() }}
    }} finally {{ $file.Dispose() }}
    $stream = [IO.MemoryStream]::new($bytes)
    $gzip = [IO.Compression.GZipStream]::new($stream, [IO.Compression.CompressionMode]::Decompress)
    $reader = [IO.StreamReader]::new($gzip)
    try {{ $scriptText = $reader.ReadToEnd() }} finally {{ $reader.Dispose() }}
    & ([ScriptBlock]::Create($scriptText))
}} catch {{
    Add-Type -AssemblyName PresentationFramework
    [void][System.Windows.MessageBox]::Show($_.Exception.GetBaseException().Message, '模拟打字助手无法启动')
    exit 1
}}
"""
    encoded = base64.b64encode(loader.encode("utf-16le")).decode("ascii")
    return "powershell.exe -NoLogo -NoProfile -NonInteractive -STA -EncodedCommand " + encoded


def main():
    launcher, symbols = build_launcher(build_command())
    payload = build_payload()
    footer = struct.pack("<Qi", 0x3153545050415450, len(payload))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(build_pe(launcher, symbols) + payload + footer)
    OUTPUT.chmod(0o755)
    print(OUTPUT)


if __name__ == "__main__":
    main()
