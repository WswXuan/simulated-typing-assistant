# Simulated Typing Assistant

[简体中文](README.md) | **English**

> Tired of online judge pages that block copy and paste? Or of "input simulation" plugins that dump a giant space into your editor? Give this a try — it works on PTA and any other site that restricts pasting. If it helps, a star is always welcome.

A small desktop tool for Linux and Windows that replays text you typed or pasted as real keyboard events. It suits web editors, code editors, and any field that needs a character-by-character input process.

![Linux UI](docs/images/linux.png)

## Features

- 5-second countdown so you can switch to the target window
- Fixed 10 ms per character, no speed slider (already the best balance of speed and accuracy)
- Linux: GTK 3 + PyGObject; Windows: WPF + PowerShell
- Light glassmorphism UI, dark mode, compact window controls
- Code indentation fix, structural brace paste, post-input verification
- Common ASCII punctuation is sent as key events to avoid extra Enter presses triggering autocomplete
- Character count, line count, cursor position, progress, and result feedback
- Clipboard save and restore; on Linux it also switches IBus input method temporarily and restores it

## Project Structure

```text
.
├── type_clipboard.py          # Linux main program
├── appearance.css             # Linux GTK styles
├── start.sh                   # Linux launcher
├── bin/                       # Linux x86_64 input backend
│   ├── ydotool
│   └── ydotoold
├── windows/
│   ├── type_clipboard_windows.ps1
│   ├── appearance.xaml        # Windows WPF UI
│   ├── build_exe.py           # single-file EXE build script
│   └── launcher.s             # EXE launcher assembly source
├── packaging/                 # desktop shortcut template
├── docs/
│   ├── linux.md               # Linux-specific notes (Chinese)
│   └── images/linux.png
├── .gitignore
├── LICENSE
├── README.en.md               # English documentation
└── README.md
```

`dist/` holds local build output and is not tracked by Git. The Windows single-file build is distributed via GitHub Releases.

## Linux Installation and Usage

### Ubuntu / Debian

```bash
sudo apt update
sudo apt install python3 python3-gi gir1.2-gtk-3.0 wl-clipboard
```

On X11 you may also want `xclip` or `xsel`. IBus is optional; if installed, the app switches it automatically.

### Launch

```bash
chmod +x start.sh
./start.sh
```

The repository ships x86_64 builds of `ydotool` and `ydotoold`, and the launcher prefers them. The app connects to an existing `ydotoold` service, or starts its own daemon when none is available. On other distributions or architectures, install the matching `ydotool` package and make sure `ydotool` and `ydotoold` are on `PATH`.

### Desktop Shortcut

Edit [packaging/模拟打字助手.desktop](packaging/模拟打字助手.desktop), replace `/path/to/模拟打字助手` with the real project path, then copy it to `~/.local/share/applications/`. The app then appears in your application menu.

## Windows Build

The Windows build requires Windows PowerShell 5.1+ and .NET Framework / WPF. The target machine does not need Python.

Building on Linux requires GNU binutils:

```bash
sudo apt install binutils
python3 windows/build_exe.py
```

Output:

```text
dist/模拟打字助手-Windows.exe
```

`build_exe.py` packs the PowerShell program, the XAML UI, and a native x86_64 launcher into a single EXE, and starts PowerShell with `-STA` so clipboard access works.

## How to Use

1. Type or paste the text into the editor area.
2. Click "Start in 5 s", or press `Ctrl+Enter`.
3. Within 5 seconds, switch to the target window and place the cursor at the starting position.
4. Wait for typing to finish; click "Stop" or press `Esc` to abort.

Three input options are on by default:

| Option | Effect |
| --- | --- |
| Fix code indentation | After a newline, clears the editor's auto-indent before typing the original indentation |
| Paste opening braces | Structural `{` is pasted via clipboard to reduce autocomplete interference |
| Verify after typing | Compares the target content and reports differences, without deleting or changing anything |

The app recognizes braces inside strings, characters, and comments to avoid false positives. A failed check is only a notice; the target content is always left for you to decide.

## Caveats

- The app sends keystrokes to the currently focused window. Make sure the target window and cursor position are correct before starting.
- Some websites, games, elevated windows, or secure input fields reject synthetic keystrokes.
- Post-input verification relies on the clipboard; non-text clipboard content such as images may not be restored perfectly.
- Structural brace paste and post-input verification use the clipboard temporarily.
- `bin/` contains prebuilt Linux x86_64 binaries. If you do not trust them, install `ydotool` from a trusted source, or audit and rebuild them yourself.

## Further Reading

- [Linux notes (Chinese)](docs/linux.md)

## License

Released under the [MIT License](LICENSE). Free to use, modify, and distribute, as long as the copyright notice is kept.
