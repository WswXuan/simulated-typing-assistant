# 模拟打字助手 · Simulated Typing Assistant

**简体中文** | [English](README.en.md)

> 还在为编程作业页面不能复制粘贴而头疼？还在被某些模拟输入插件塞进来的“雷霆大空格”整崩溃？不妨试试模拟打字助手——无论是 PTA，还是其他限制粘贴的网站，都可以拿来试试。觉得好用的话，欢迎动动发财的手指点个 Star！

一个面向 Linux 和 Windows 的桌面小工具：把预先输入或粘贴的文本，以真实键盘事件的方式发送到目标窗口。适合需要保留逐字输入过程的网页编辑器、代码编辑器等场景。

![Linux 版界面](docs/images/linux.png)

## 功能

- 5 秒倒计时，留出切换目标窗口的时间
- 固定 10 ms/字，速度不可调（已证明是速度与准确度兼备的最优速度）
- Linux：GTK 3 + PyGObject；Windows：WPF + PowerShell
- 浅色玻璃拟态界面、深色模式、迷你窗口控制按钮
- 代码缩进修正、结构左大括号粘贴、输入后只读检查
- 常用 ASCII 标点直接发送键盘事件，避免额外回车触发补全
- 字符数、行数、光标位置、输入进度和结果提示
- 剪贴板保存与恢复；Linux 下临时切换并恢复 IBus 输入法

## 项目结构

```text
.
├── type_clipboard.py          # Linux 主程序
├── appearance.css             # Linux GTK 样式
├── start.sh                   # Linux 启动脚本
├── bin/                       # Linux x86_64 输入后端
│   ├── ydotool
│   └── ydotoold
├── windows/
│   ├── type_clipboard_windows.ps1
│   ├── appearance.xaml        # Windows WPF 界面
│   ├── build_exe.py           # 单文件 EXE 构建脚本
│   └── launcher.s             # EXE 启动器汇编源码
├── packaging/                 # 桌面快捷方式模板
├── docs/
│   ├── linux.md               # Linux 版详细说明
│   └── images/linux.png
├── .gitignore
├── LICENSE
├── README.en.md               # 英文版说明
└── README.md
```

`dist/` 用于存放本地构建产物，不纳入 Git。Windows 单文件程序可通过 GitHub Releases 分发。

## Linux 安装与运行

### Ubuntu / Debian

```bash
sudo apt update
sudo apt install python3 python3-gi gir1.2-gtk-3.0 wl-clipboard
```

X11 环境可额外安装 `xclip` 或 `xsel`。IBus 为可选项；安装后程序会自动处理输入法切换。

### 启动

```bash
chmod +x start.sh
./start.sh
```

项目自带 x86_64 版本的 `ydotool` 和 `ydotoold`，启动脚本会优先使用它们。程序会尝试连接现有 `ydotoold` 服务；没有可用服务时启动自己的后台进程。其他发行版或架构请安装对应的 `ydotool` 包，并确保 `ydotool`、`ydotoold` 在 `PATH` 中。

### 桌面快捷方式

编辑 [packaging/模拟打字助手.desktop](packaging/模拟打字助手.desktop)，将 `/path/to/模拟打字助手` 替换为实际项目路径，然后复制到 `~/.local/share/applications/`。也可从应用菜单搜索“模拟打字助手”。

## Windows 构建

运行 Windows 版需要 Windows PowerShell 5.1+ 和 .NET Framework / WPF，目标机器无需安装 Python。

在 Linux 上构建需要 GNU binutils：

```bash
sudo apt install binutils
python3 windows/build_exe.py
```

产物输出到：

```text
dist/模拟打字助手-Windows.exe
```

`build_exe.py` 将 PowerShell 主程序、XAML 界面和原生 x86_64 启动器打包为单个 EXE。构建使用 `-STA` 启动 PowerShell，以支持剪贴板访问。

## 使用方法

1. 在编辑区手动输入文本，或点击“粘贴”。
2. 点击“5 秒后开始”，或按 `Ctrl+Enter`。
3. 在 5 秒内切换到目标窗口，并将光标放到开始位置。
4. 等待输入完成；需要中止时点击“停止输入”或按 `Esc`。

三个输入选项默认开启：

| 选项 | 作用 |
| --- | --- |
| 修正代码缩进 | 换行后清除编辑器自动缩进，再输入原始缩进 |
| 粘贴左大括号 | 结构 `{` 通过剪贴板粘贴，减少自动补全干扰 |
| 输入后检查 | 比对目标内容并提示差异，不自动删除或修改 |

程序会识别字符串、字符和注释中的大括号，避免误处理。检查失败时只显示提示，目标内容始终由用户决定如何处理。

## 使用注意

- 程序会向当前焦点窗口发送按键。开始前请确认目标窗口和光标位置正确。
- 某些网站、游戏、管理员权限窗口或安全输入框可能拒绝合成按键。
- 输入后检查依赖剪贴板；原剪贴板包含图片或其他非文本内容时，可能无法完整恢复。
- 结构大括号粘贴和输入后检查会临时使用剪贴板。
- `bin/` 中为预编译的 Linux x86_64 程序。若对二进制不放心，请从可信来源安装 `ydotool`，或自行审计并编译后替换。

## 相关文档

- [Linux 版详细说明](docs/linux.md)

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，可自由使用、修改和分发，保留版权声明即可。
