#!/usr/bin/env python3
import errno
import math
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango


TYPING_DELAY_MS = 10
START_DELAY_SECONDS = 5


class TypingWorker(threading.Thread):
    LETTER_KEYS = {
        "a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34,
        "h": 35, "i": 23, "j": 36, "k": 37, "l": 38, "m": 50, "n": 49,
        "o": 24, "p": 25, "q": 16, "r": 19, "s": 31, "t": 20, "u": 22,
        "v": 47, "w": 17, "x": 45, "y": 21, "z": 44,
    }
    NUMBER_KEYS = {char: key for key, char in enumerate("1234567890", 2)}
    SHIFTED_KEYS = {
        "!": 2, "@": 3, "#": 4, "$": 5, "%": 6, "^": 7, "&": 8, "*": 9,
        "(": 10, ")": 11, "_": 12, "+": 13, "{": 26, "}": 27, "|": 43,
        ":": 39, '"': 40, "<": 51, ">": 52, "?": 53, "~": 41,
    }
    SPECIAL_KEYS = {
        " ": 57, "\n": 28, "\r": 28, "\t": 15,
        "-": 12, "=": 13, "[": 26, "]": 27, ";": 39, "'": 40,
        "`": 41, "\\": 43, ",": 51, ".": 52, "/": 53,
    }

    def __init__(
        self, text, backend, delay, start_delay, code_mode, auto_close, post_check,
        on_countdown, on_progress, on_finish,
    ):
        super().__init__(daemon=True)
        self.text = text
        self.backend = backend
        self.delay = delay
        self.start_delay = start_delay
        self.code_mode = code_mode
        self.auto_close = auto_close
        self.post_check = post_check
        self.paste_braces = False
        self.paste_next = False
        self.on_countdown = on_countdown
        self.on_progress = on_progress
        self.on_finish = on_finish
        self.stop_event = threading.Event()
        self.previous_input_method = None
        self.in_string = False
        self.in_char = False
        self.in_line_comment = False
        self.in_block_comment = False
        self.escaped = False

    def prepare_input_method(self):
        if self.backend != "ydotool" or not shutil.which("ibus"):
            return
        current = subprocess.run(
            ["ibus", "engine"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
        if not current or current == "xkb:us::eng":
            return
        result = subprocess.run(
            ["ibus", "engine", "xkb:us::eng"], capture_output=True, text=True, timeout=3
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or "无法切换到英文键盘布局")
        self.previous_input_method = current

    def restore_input_method(self):
        if not self.previous_input_method:
            return
        current = subprocess.run(
            ["ibus", "engine"], capture_output=True, text=True, timeout=3
        ).stdout.strip()
        if current == "xkb:us::eng":
            subprocess.run(
                ["ibus", "engine", self.previous_input_method],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        self.previous_input_method = None

    def stop(self):
        self.stop_event.set()

    def command_for(self, char, next_char=None):
        if self.auto_close:
            if self.in_line_comment:
                if char == "\n":
                    self.in_line_comment = False
            elif self.in_block_comment:
                if char == "*" and next_char == "/":
                    self.in_block_comment = False
            elif self.in_string:
                if self.escaped:
                    self.escaped = False
                elif char == "\\":
                    self.escaped = True
                elif char == '"':
                    self.in_string = False
            elif self.in_char:
                if self.escaped:
                    self.escaped = False
                elif char == "\\":
                    self.escaped = True
                elif char == "'":
                    self.in_char = False
            elif char == '"':
                self.in_string = True
            elif char == "'":
                self.in_char = True
            elif char == "/" and next_char == "/":
                self.in_line_comment = True
            elif char == "/" and next_char == "*":
                self.in_block_comment = True
            elif char == "{":
                if self.paste_braces:
                    self.paste_next = True
                    return self.ctrl_command("v")
                return self.type_command(char)
            elif char == "}":
                return self.type_command(char)
        return self.type_command(char)

    def type_command(self, char):
        if self.backend == "wtype":
            return ["wtype", "--", char]
        if self.backend == "ydotool":
            return ["ydotool", "key", "-d", "12", *self.ydotool_keys(char)]
        return ["xdotool", "type", "--clearmodifiers", "--delay", "0", "--", char]

    def outdent_command(self):
        if self.backend == "wtype":
            return ["wtype", "-M", "shift", *(["-k", "Tab"] * 24)]
        if self.backend == "ydotool":
            keys = ["42:1"]
            for _ in range(24):
                keys.extend(["15:1", "15:0"])
            keys.append("42:0")
            return ["ydotool", "key", "-d", "1", *keys]
        return ["xdotool", "key", "--clearmodifiers", *(["shift+Tab"] * 24)]

    def ctrl_command(self, key):
        if self.backend == "wtype":
            return ["wtype", "-M", "ctrl", "-k", key]
        if self.backend == "ydotool":
            keycode = {"a": 30, "c": 46, "v": 47, "End": 102}[key]
            return ["ydotool", "key", "-d", "12", "29:1", f"{keycode}:1", f"{keycode}:0", "29:0"]
        return ["xdotool", "key", "--clearmodifiers", f"ctrl+{key}"]

    def right_command(self):
        if self.backend == "wtype":
            return ["wtype", "-k", "Right"]
        if self.backend == "ydotool":
            return ["ydotool", "key", "-d", "20", "106:1", "106:0"]
        return ["xdotool", "key", "--clearmodifiers", "Right"]

    def read_clipboard(self):
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            result = subprocess.run(
                ["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3
            )
            if result.returncode == 0:
                return result.stdout
        if shutil.which("xclip"):
            result = subprocess.run(
                ["xclip", "-selection", "clipboard", "-o"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0:
                return result.stdout
        if shutil.which("xsel"):
            result = subprocess.run(
                ["xsel", "--clipboard", "--output"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if result.returncode == 0:
                return result.stdout
        return None

    def write_clipboard(self, text):
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=text, text=True, timeout=3, check=True)
            return
        if shutil.which("xclip"):
            subprocess.run(
                ["xclip", "-selection", "clipboard"],
                input=text,
                text=True,
                timeout=3,
                check=True,
            )
            return
        if shutil.which("xsel"):
            subprocess.run(
                ["xsel", "--clipboard", "--input"],
                input=text,
                text=True,
                timeout=3,
                check=True,
            )
            return
        raise RuntimeError("没有可用的剪贴板工具")

    def copy_target_text(self, previous_clipboard):
        self.execute(self.ctrl_command("a"))
        self.execute(self.ctrl_command("c"))
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if self.stop_event.is_set():
                return None
            current = self.read_clipboard()
            if current is not None and current != previous_clipboard:
                return current
            time.sleep(0.05)
        return self.read_clipboard()

    def verify_input(self, expected):
        saved_clipboard = self.read_clipboard()
        if saved_clipboard is None:
            return "输入完成（无法读取剪贴板，跳过检查）"
        try:
            actual = self.copy_target_text(saved_clipboard)
            if actual is None:
                return "已取消"
            self.execute(self.ctrl_command("End"))
            self.execute(self.right_command())
            expected_normalized = expected.replace("\r\n", "\n").replace("\r", "\n")
            actual_normalized = actual.replace("\r\n", "\n").replace("\r", "\n")
            if actual_normalized == expected_normalized:
                return "输入完成，检查通过"

            if actual_normalized.startswith(expected_normalized):
                extra = actual_normalized[len(expected_normalized):]
                if (
                    "}" in extra
                    and len(extra) <= 200
                    and not extra.strip(" \t\r\n}")
                ):
                    return f"输入完成，检查发现末尾多余 {len(extra)} 个字符，未自动删除"
            return "输入完成，但检测到内容不一致，未自动修改"
        except Exception as exc:
            return f"输入完成，但检查失败：{exc}"
        finally:
            try:
                self.write_clipboard(saved_clipboard)
            except Exception:
                pass

    def execute(self, command):
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip()
            if not message:
                message = f"{self.backend} 返回错误 {result.returncode}"
            raise RuntimeError(message)

    def ydotool_keys(self, char):
        if char in self.LETTER_KEYS:
            key = self.LETTER_KEYS[char]
            return [f"{key}:1", f"{key}:0"]
        if char.lower() in self.LETTER_KEYS:
            key = self.LETTER_KEYS[char.lower()]
            return ["42:1", f"{key}:1", f"{key}:0", "42:0"]
        if char in self.NUMBER_KEYS:
            key = self.NUMBER_KEYS[char]
            return [f"{key}:1", f"{key}:0"]
        if char in self.SHIFTED_KEYS:
            key = self.SHIFTED_KEYS[char]
            return ["42:1", f"{key}:1", f"{key}:0", "42:0"]
        if char in self.SPECIAL_KEYS:
            key = self.SPECIAL_KEYS[char]
            return [f"{key}:1", f"{key}:0"]
        keys = ["29:1", "42:1", "22:1", "22:0", "42:0", "29:0"]
        for digit in f"{ord(char):x}":
            key = self.NUMBER_KEYS.get(digit)
            if key is None:
                key = self.LETTER_KEYS[digit]
            keys.extend([f"{key}:1", f"{key}:0"])
        keys.extend(["28:1", "28:0"])
        return keys

    def finish(self, message):
        try:
            self.restore_input_method()
        except Exception as exc:
            if message == "输入完成":
                message = f"输入完成，但输入法恢复失败：{exc}"
        GLib.idle_add(self.on_finish, message)

    def run(self):
        try:
            deadline = time.monotonic() + self.start_delay
            remaining = math.ceil(self.start_delay)
            GLib.idle_add(self.on_countdown, remaining)
            while time.monotonic() < deadline:
                if self.stop_event.is_set():
                    self.finish("已取消")
                    return
                next_remaining = math.ceil(deadline - time.monotonic())
                if next_remaining != remaining:
                    remaining = next_remaining
                    GLib.idle_add(self.on_countdown, remaining)
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))

            self.prepare_input_method()
            text = self.text.replace("\r\n", "\n").replace("\r", "\n")
            saved_clipboard = None
            if self.auto_close:
                try:
                    saved_clipboard = self.read_clipboard()
                except Exception:
                    saved_clipboard = None
                self.paste_braces = saved_clipboard is not None
            try:
                at_line_start = True
                pending_keys = []

                def flush_keys():
                    nonlocal pending_keys
                    if pending_keys:
                        self.execute([
                            "ydotool", "key", "-d", str(max(1, self.delay // 2)), *pending_keys
                        ])
                        pending_keys = []

                for index, char in enumerate(text):
                    if self.stop_event.is_set():
                        self.finish("已取消")
                        return
                    if self.code_mode and at_line_start:
                        flush_keys()
                        self.execute(self.outdent_command())
                        time.sleep(0.12)
                        at_line_start = False
                    next_char = text[index + 1] if index + 1 < len(text) else None
                    self.command_for(char, next_char)
                    if self.paste_next:
                        flush_keys()
                        self.write_clipboard("{")
                        time.sleep(0.1)
                        self.execute(self.ctrl_command("v"))
                        time.sleep(0.25)
                        self.paste_next = False
                    elif self.backend == "ydotool":
                        pending_keys.extend(self.ydotool_keys(char))
                    else:
                        self.execute(self.type_command(char))
                    if char == "\n":
                        flush_keys()
                        time.sleep(0.1)
                        at_line_start = True
                    GLib.idle_add(self.on_progress, index + 1, len(text))
                    if self.backend != "ydotool":
                        if self.stop_event.wait(max(0.001, self.delay / 1000)):
                            self.finish("已取消")
                            return
                    elif self.stop_event.wait(0.001):
                        self.finish("已取消")
                        return
                flush_keys()
                try:
                    self.restore_input_method()
                except Exception:
                    pass
                if self.post_check:
                    self.finish(self.verify_input(text))
                else:
                    self.finish("输入完成")
            finally:
                if saved_clipboard is not None:
                    try:
                        self.write_clipboard(saved_clipboard)
                    except Exception:
                        pass
        except Exception as exc:
            self.finish(f"输入失败：{exc}")
        finally:
            try:
                self.restore_input_method()
            except Exception:
                pass


def styled(widget, *classes):
    context = widget.get_style_context()
    for style in classes:
        context.add_class(style)
    return widget


def caption(text="", *classes):
    return styled(Gtk.Label(label=text, xalign=0), *classes)


def icon(name):
    return Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)


class ClipboardTyperWindow(Gtk.ApplicationWindow):
    PHASE_ICONS = {
        "idle": "input-keyboard-symbolic",
        "typing": "input-keyboard-symbolic",
        "done": "object-select-symbolic",
        "notice": "dialog-warning-symbolic",
        "error": "dialog-error-symbolic",
        "stopped": "media-playback-stop-symbolic",
    }

    def __init__(self, app):
        super().__init__(application=app, title="模拟打字助手")
        styled(self, "typer")
        self.set_default_size(784, 620)
        self.worker = None
        self.closing = False
        self.cleared_text = None
        self.phase = "idle"
        self.tick_id = 0
        self.progress_target = 0.0
        self.last_tick = 0
        self.countdown_end = 0.0
        self.last_percent = -1

        self.build_titlebar()
        self.backend_error = ""
        self.backend = self.detect_backend()

        body = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16), "workspace")
        self.add(body)

        intro = Gtk.Box(spacing=12)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        titles.pack_start(caption("模拟打字助手", "heading"), False, False, 0)
        hint = caption("准备好文本，开始后有 5 秒切换到目标输入框。", "muted")
        hint.set_line_wrap(True)
        titles.pack_start(hint, False, False, 0)
        intro.pack_start(titles, True, True, 0)
        self.backend_badge = styled(Gtk.Box(spacing=7, valign=Gtk.Align.CENTER), "backend")
        self.backend_dot = styled(Gtk.Label(valign=Gtk.Align.CENTER), "backend-dot")
        self.backend_label = caption()
        self.backend_badge.pack_start(self.backend_dot, False, False, 0)
        self.backend_badge.pack_start(self.backend_label, False, False, 0)
        self.update_backend_badge()
        intro.pack_end(self.backend_badge, False, False, 0)
        body.pack_start(intro, False, False, 0)

        body.pack_start(self.build_editor(), True, True, 0)
        body.pack_start(self.build_options(), False, False, 0)
        body.pack_start(self.build_status(), False, False, 0)

        self.update_count()
        self.connect("key-press-event", self.on_key_press)
        self.connect("delete-event", self.on_delete)
        self.set_focus(self.text_view)

    def build_titlebar(self):
        titlebar = styled(Gtk.HeaderBar(show_close_button=False, has_subtitle=False), "chrome")
        titlebar.set_custom_title(Gtk.Box())
        titlebar.set_decoration_layout(":")
        self.set_titlebar(titlebar)
        controls = Gtk.Box(spacing=7, valign=Gtk.Align.CENTER)
        for style, tooltip, symbol, action in (
            ("close-control", "关闭", "×", self.close),
            ("min-control", "最小化", "−", self.iconify),
            ("max-control", "最大化 / 还原", "+", self.toggle_maximize),
        ):
            button = styled(Gtk.Button(label=symbol), "traffic", style)
            button.set_tooltip_text(tooltip)
            button.get_accessible().set_name(tooltip)
            button.connect("clicked", lambda _button, callback=action: callback())
            controls.pack_start(button, False, False, 0)
        titlebar.pack_start(controls)

        self.theme_button = styled(Gtk.ToggleButton(image=icon("weather-clear-night-symbolic")), "theme")
        self.theme_button.set_tooltip_text("切换到深色外观")
        self.theme_button.get_accessible().set_name("深色外观")
        self.theme_button.connect("toggled", self.toggle_theme)
        titlebar.pack_end(self.theme_button)

    def toggle_maximize(self):
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def toggle_theme(self, button):
        dark = button.get_active()
        self.get_application().apply_appearance(dark)
        button.set_image(icon("weather-clear-symbolic" if dark else "weather-clear-night-symbolic"))
        button.set_tooltip_text("切换到浅色外观" if dark else "切换到深色外观")

    def build_editor(self):
        card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "glass", "editor")
        toolbar = styled(Gtk.Box(spacing=8), "editor-toolbar")
        toolbar.pack_start(caption("输入文本", "section-title"), True, True, 0)
        self.paste_button = styled(Gtk.Button(label="粘贴", image=icon("edit-paste-symbolic"),
                                              always_show_image=True), "quiet-button")
        self.paste_button.set_tooltip_text("用剪贴板文本替换编辑区")
        self.paste_button.connect("clicked", lambda _button: self.load_clipboard(True))
        self.clear_button = styled(Gtk.Button(label="清空"), "quiet-button", "clear-button")
        self.clear_button.connect("clicked", self.clear_or_restore)
        toolbar.pack_start(self.paste_button, False, False, 0)
        toolbar.pack_start(self.clear_button, False, False, 0)
        card.pack_start(toolbar, False, False, 0)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(105)
        self.text_view = styled(Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                            left_margin=17, right_margin=17,
                                            top_margin=15, bottom_margin=15,
                                            pixels_below_lines=2), "writing")
        self.text_view.get_accessible().set_name("输入文本")
        self.text_view.get_buffer().connect("changed", self.update_count)
        scrolled.add(self.text_view)
        canvas = styled(Gtk.Frame(shadow_type=Gtk.ShadowType.NONE), "canvas")
        overlay = Gtk.Overlay()
        overlay.add(scrolled)
        canvas.add(overlay)
        self.text_view.connect("notify::has-focus", self.update_editor_focus, canvas)
        self.placeholder = caption("输入或粘贴要发送的文本…", "placeholder")
        self.placeholder.set_halign(Gtk.Align.START)
        self.placeholder.set_valign(Gtk.Align.START)
        self.placeholder.set_margin_start(17)
        self.placeholder.set_margin_top(15)
        self.placeholder.set_no_show_all(True)
        overlay.add_overlay(self.placeholder)
        overlay.set_overlay_pass_through(self.placeholder, True)
        card.pack_start(canvas, True, True, 0)

        footer = styled(Gtk.Box(spacing=10), "editor-footer")
        self.count_label = caption("", "muted")
        self.cursor_label = caption("", "muted")
        footer.pack_start(self.count_label, False, False, 0)
        footer.pack_end(self.cursor_label, False, False, 0)
        self.text_view.get_buffer().connect("notify::cursor-position", self.update_cursor)
        card.pack_start(footer, False, False, 0)
        return card

    def update_editor_focus(self, view, _property, canvas):
        context = canvas.get_style_context()
        if view.has_focus():
            context.add_class("is-focused")
        else:
            context.remove_class("is-focused")

    def build_options(self):
        card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "glass", "options")
        self.options_button = styled(Gtk.ToggleButton(), "options-button")
        row = Gtk.Box(spacing=9)
        row.pack_start(icon("preferences-system-symbolic"), False, False, 0)
        row.pack_start(caption("输入选项", "section-title"), False, False, 0)
        self.options_summary = caption("", "muted")
        self.options_chevron = styled(icon("pan-down-symbolic"), "chevron")
        row.pack_end(self.options_chevron, False, False, 0)
        row.pack_end(self.options_summary, False, False, 0)
        self.options_button.add(row)
        card.pack_start(self.options_button, False, False, 0)

        self.options_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                             transition_duration=230)
        settings = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "settings")
        self.code_mode_check = self.add_option(settings, "修正代码缩进", "清除编辑器自动添加的缩进")
        self.auto_close_check = self.add_option(settings, "粘贴左大括号", "减少编辑器自动补全产生的多余括号")
        self.post_check_check = self.add_option(settings, "输入后检查", "比对目标内容并提示差异")
        self.options_revealer.add(settings)
        card.pack_start(self.options_revealer, False, False, 0)
        self.options_button.connect("toggled", self.toggle_options)
        self.update_options_summary()
        return card

    def add_option(self, settings, name, description):
        row = styled(Gtk.Box(spacing=10), "setting-row")
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        labels.pack_start(caption(name, "setting-name"), False, False, 0)
        labels.pack_start(caption(description, "muted"), False, False, 0)
        switch = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
        switch.get_accessible().set_name(name)
        switch.connect("notify::active", self.update_options_summary)
        row.pack_start(labels, True, True, 0)
        row.pack_end(switch, False, False, 0)
        settings.pack_start(row, False, False, 0)
        return switch

    def toggle_options(self, button):
        expanded = button.get_active()
        self.options_revealer.set_reveal_child(expanded)
        self.options_chevron.set_from_icon_name(
            "pan-up-symbolic" if expanded else "pan-down-symbolic", Gtk.IconSize.BUTTON
        )

    def update_options_summary(self, *_args):
        enabled = sum(switch.get_active() for switch in (
            self.code_mode_check, self.auto_close_check, self.post_check_check
        ))
        self.options_summary.set_text(f"{enabled} 项已启用")

    def build_status(self):
        card = styled(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12), "glass", "status")
        row = Gtk.Box(spacing=12)
        self.phase_badge = styled(Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                            transition_duration=130, valign=Gtk.Align.CENTER),
                                   "phase", "idle")
        self.phase_icon = icon(self.PHASE_ICONS["idle"])
        self.phase_number = styled(Gtk.Label(), "phase-number")
        self.phase_badge.add_named(self.phase_icon, "icon")
        self.phase_badge.add_named(self.phase_number, "number")
        row.pack_start(self.phase_badge, False, False, 0)

        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, valign=Gtk.Align.CENTER)
        self.status_label = caption("等待输入", "section-title")
        self.status_detail = caption("固定速度 · 10 毫秒/字", "muted")
        self.status_detail.set_line_wrap(True)
        self.status_detail.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        labels.pack_start(self.status_label, False, False, 0)
        labels.pack_start(self.status_detail, False, False, 0)
        row.pack_start(labels, True, True, 0)

        self.action_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                      transition_duration=170, valign=Gtk.Align.CENTER)
        self.start_button = self.action_button("5 秒后开始", "Ctrl ↵", "start")
        self.start_button.set_tooltip_text("5 秒后开始模拟打字（Ctrl+Enter）")
        self.start_button.connect("clicked", lambda _button: self.start_typing())
        self.stop_button = self.action_button("停止输入", "Esc", "stop")
        self.stop_button.set_tooltip_text("停止当前任务（Esc）")
        self.stop_button.connect("clicked", lambda _button: self.stop_typing())
        self.stop_button.set_sensitive(False)
        self.action_stack.add_named(self.start_button, "start")
        self.action_stack.add_named(self.stop_button, "stop")
        row.pack_end(self.action_stack, False, False, 0)

        self.progress = styled(Gtk.ProgressBar(), "track")
        card.pack_start(row, False, False, 0)
        card.pack_start(self.progress, False, False, 0)
        return card

    def action_button(self, title, shortcut, style):
        button = styled(Gtk.Button(), "action", style)
        box = Gtk.Box(spacing=12)
        box.pack_start(caption(title), True, True, 0)
        box.pack_end(styled(Gtk.Label(label=shortcut), "shortcut-chip"), False, False, 0)
        button.add(box)
        button.get_accessible().set_name(title)
        return button

    def update_backend_badge(self):
        self.backend_label.set_text(self.backend or "后端不可用")
        context = self.backend_dot.get_style_context()
        if self.backend:
            context.add_class("online")
        else:
            context.remove_class("online")
        self.backend_badge.set_tooltip_text(self.describe_backend())

    def describe_backend(self):
        if self.backend == "wtype":
            return "wtype（Wayland 虚拟键盘）"
        if self.backend == "ydotool":
            return "ydotool（虚拟输入设备）"
        if self.backend == "xdotool":
            return "xdotool（X11）"
        return self.backend_error or "未找到可用的 wtype、ydotool 或 xdotool"

    def detect_backend(self):
        self.backend_error = ""
        wtype = shutil.which("wtype")
        if os.environ.get("WAYLAND_DISPLAY") and wtype:
            try:
                result = subprocess.run(
                    [wtype, "--", ""], capture_output=True, text=True, timeout=3
                )
                if result.returncode == 0:
                    return "wtype"
                self.backend_error = result.stderr.strip()
            except (OSError, subprocess.TimeoutExpired) as exc:
                self.backend_error = str(exc)

        if shutil.which("ydotool"):
            try:
                self.ensure_ydotool()
                return "ydotool"
            except (OSError, RuntimeError) as exc:
                self.backend_error = str(exc)

        if os.environ.get("DISPLAY") and shutil.which("xdotool"):
            return "xdotool"
        return None

    @staticmethod
    def check_ydotool_socket(path):
        # connect() on a datagram socket sends no keyboard events.
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as connection:
                connection.connect(path)
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ECONNREFUSED):
                return False
            raise RuntimeError(f"无法连接 ydotoold：{exc.strerror}（{path}）") from exc
        return True

    def ensure_ydotool(self):
        path = os.environ.get("YDOTOOL_SOCKET")
        if path is None:
            path = f'{os.environ.get("XDG_RUNTIME_DIR", "/tmp")}/.ydotool_socket'
        if not path or len(os.fsencode(path)) > 106:
            raise RuntimeError("ydotool socket 路径无效，请检查 YDOTOOL_SOCKET")
        if self.check_ydotool_socket(path):
            return

        daemon = shutil.which("ydotoold")
        if not daemon:
            raise RuntimeError("无法连接 ydotoold，且找不到后台程序")
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISSOCK(mode):
                raise RuntimeError(f"ydotool socket 路径已被其他文件占用：{path}")

        # The bundled daemon checks the existing socket before replacing a stale entry.
        with tempfile.TemporaryFile(mode="w+b") as log:
            process = subprocess.Popen(
                [daemon, "-m", "-P", "0600", "-p", path],
                stdout=subprocess.DEVNULL,
                stderr=log,
                start_new_session=True,
            )
            deadline = time.monotonic() + 2
            while not self.check_ydotool_socket(path):
                if process.poll() is not None:
                    if self.check_ydotool_socket(path):
                        return
                    log.seek(0)
                    detail = log.read().decode(errors="replace").strip()
                    raise RuntimeError(f"ydotoold 启动失败：{detail or process.returncode}")
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"等待 ydotoold 连接超时（{path}）")
                time.sleep(0.05)

    def editor_text(self):
        buffer = self.text_view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def update_count(self, buffer=None):
        buffer = buffer if buffer is not None else self.text_view.get_buffer()
        count = buffer.get_char_count()
        lines = buffer.get_line_count() if count else 0
        if count:
            self.cleared_text = None
        self.placeholder.set_visible(count == 0)
        self.count_label.set_text(f"{count:,} 字符  ·  {lines:,} 行")
        self.clear_button.set_label("恢复" if self.cleared_text is not None else "清空")
        self.clear_button.set_sensitive(bool(count) or self.cleared_text is not None)
        self.start_button.set_sensitive(bool(count) and self.worker is None)
        self.update_cursor(buffer)
        if self.phase == "idle":
            self.status_label.set_text("准备就绪" if count else "等待输入")

    def update_cursor(self, buffer, _property=None):
        cursor = buffer.get_iter_at_mark(buffer.get_insert())
        self.cursor_label.set_text(f"第 {cursor.get_line() + 1} 行，第 {cursor.get_line_offset() + 1} 列")

    def clear_or_restore(self, _button):
        buffer = self.text_view.get_buffer()
        if self.cleared_text is not None:
            cleared_text = self.cleared_text
            self.cleared_text = None
            buffer.set_text(cleared_text)
        else:
            self.cleared_text = self.editor_text()
            buffer.set_text("")
        self.text_view.grab_focus()

    def load_clipboard(self, announce):
        text = None
        if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
            result = subprocess.run(
                ["wl-paste", "--no-newline"], capture_output=True, text=True, timeout=3
            )
            if result.returncode == 0:
                text = result.stdout
        if text is None:
            clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            text = clipboard.wait_for_text()
        if text:
            self.text_view.get_buffer().set_text(text)
            if announce:
                self.show_phase("idle", "已粘贴剪贴板", "固定速度 · 10 毫秒/字")
                self.animate_progress(0)
        elif announce:
            self.show_phase("notice", "剪贴板没有文本", "可直接在编辑区输入")
            self.animate_progress(0)

    def show_phase(self, phase, title, detail=""):
        context = self.phase_badge.get_style_context()
        context.remove_class(self.phase)
        context.add_class(phase)
        self.phase = phase
        self.status_label.set_text(title)
        self.status_detail.set_text(detail)
        if phase == "countdown":
            self.phase_badge.set_visible_child_name("number")
        else:
            self.phase_icon.set_from_icon_name(self.PHASE_ICONS[phase], Gtk.IconSize.BUTTON)
            self.phase_badge.set_visible_child_name("icon")

    def set_running(self, running):
        self.start_button.set_sensitive(not running
                                        and self.text_view.get_buffer().get_char_count() > 0)
        self.stop_button.set_sensitive(running)
        self.action_stack.set_visible_child_name("stop" if running else "start")
        for widget in (self.text_view, self.paste_button, self.code_mode_check,
                       self.auto_close_check, self.post_check_check):
            widget.set_sensitive(not running)
        self.clear_button.set_sensitive(not running and (
            self.text_view.get_buffer().get_char_count() > 0 or self.cleared_text is not None
        ))

    def animate_progress(self, target):
        self.progress_target = target
        if not Gtk.Settings.get_default().get_property("gtk-enable-animations"):
            if not self.countdown_end:
                self.progress.set_fraction(target)
            return
        if self.tick_id == 0:
            self.last_tick = 0
            self.tick_id = self.progress.add_tick_callback(self.tick_progress)

    def tick_progress(self, progress, clock):
        now = clock.get_frame_time()
        elapsed = (now - self.last_tick) / 1_000_000 if self.last_tick else 1 / 60
        self.last_tick = now
        if self.countdown_end:
            remaining = self.countdown_end - time.monotonic()
            progress.set_fraction(max(0.0, remaining / START_DELAY_SECONDS))
            if remaining > 0:
                return GLib.SOURCE_CONTINUE
        else:
            fraction = progress.get_fraction()
            distance = self.progress_target - fraction
            if abs(distance) > 0.001:
                progress.set_fraction(fraction + distance * (1 - math.exp(-elapsed * 19)))
                return GLib.SOURCE_CONTINUE
            progress.set_fraction(self.progress_target)
        self.tick_id = 0
        return GLib.SOURCE_REMOVE

    def start_typing(self):
        if self.worker is not None:
            return
        text = self.editor_text()
        if not text:
            self.text_view.grab_focus()
            return
        if self.backend in (None, "ydotool"):
            self.backend = self.detect_backend()
            self.update_backend_badge()
        if not self.backend:
            self.show_phase("error", "输入后端不可用", self.describe_backend())
            return
        self.countdown_end = time.monotonic() + START_DELAY_SECONDS
        self.last_percent = -1
        self.progress.set_fraction(1)
        self.set_running(True)
        self.update_countdown(START_DELAY_SECONDS)
        self.animate_progress(0)
        self.worker = TypingWorker(
            text,
            self.backend,
            TYPING_DELAY_MS,
            START_DELAY_SECONDS,
            self.code_mode_check.get_active(),
            self.auto_close_check.get_active(),
            self.post_check_check.get_active(),
            self.update_countdown,
            self.update_progress,
            self.finish_typing,
        )
        self.worker.start()

    def update_countdown(self, remaining):
        if not self.stop_button.get_sensitive():
            return
        self.phase_number.set_text(str(remaining))
        self.show_phase("countdown", f"{remaining} 秒后开始", "请切换到目标输入框")
        if not Gtk.Settings.get_default().get_property("gtk-enable-animations"):
            self.progress.set_fraction(remaining / START_DELAY_SECONDS)

    def update_progress(self, current, total):
        if not self.stop_button.get_sensitive():
            return
        if self.phase != "typing":
            self.countdown_end = 0
            self.progress.set_fraction(0)
            self.show_phase("typing", "正在输入")
        fraction = current / total
        percent = int(fraction * 100)
        if percent != self.last_percent:
            self.status_detail.set_text(f"{percent}%  ·  {current:,} / {total:,} 字符")
            self.last_percent = percent
        self.animate_progress(fraction)

    def finish_typing(self, message):
        was_counting_down = self.phase == "countdown" or self.countdown_end != 0
        self.countdown_end = 0
        if message.startswith("输入完成"):
            clean = message in ("输入完成", "输入完成，检查通过")
            detail = {
                "输入完成": "100%",
                "输入完成，检查通过": "检查通过",
            }.get(message, message)
            self.show_phase("done" if clean else "notice", "输入完成", detail)
            self.animate_progress(1)
        elif message == "已取消":
            self.show_phase("stopped", "已取消", "可重新开始")
            self.animate_progress(0 if was_counting_down else self.progress_target)
        else:
            self.show_phase("error", "输入失败", message.removeprefix("输入失败："))
            self.animate_progress(0 if was_counting_down else self.progress_target)
        self.worker = None
        self.set_running(False)
        if self.closing:
            self.destroy()

    def stop_typing(self):
        if self.worker is not None and self.stop_button.get_sensitive():
            self.worker.stop()
            self.stop_button.set_sensitive(False)
            self.show_phase("stopped", "正在停止", "正在结束当前任务")

    def on_delete(self, _widget, _event):
        if self.worker and self.worker.is_alive():
            self.closing = True
            self.stop_typing()
            return True
        return False

    def on_key_press(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.stop_typing()
            return True
        if event.state & Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.start_typing()
            return True
        return False


class ClipboardTyperApp(Gtk.Application):
    COLORS = {
        "base": ("#f0f4fd", "#191c2a"),
        "base_end": ("#e9edf9", "#202337"),
        "chrome_start": ("#e6eafa", "#202234"),
        "chrome_end": ("#c9c8f8", "#3b3461"),
        "bloom_a": ("#c3c2f7", "#3c3562"),
        "bloom_b": ("#b9dbf5", "#254463"),
        "ink": ("#202437", "#eff1ff"),
        "muted": ("#576379", "#aeb8d3"),
        "glass_top": ("rgba(255, 255, 255, .81)", "rgba(49, 54, 75, .88)"),
        "glass_bottom": ("rgba(249, 251, 255, .56)", "rgba(31, 36, 54, .81)"),
        "edge": ("rgba(83, 101, 147, .17)", "rgba(182, 194, 240, .18)"),
        "shine": ("rgba(255, 255, 255, .88)", "rgba(255, 255, 255, .10)"),
        "shadow": ("rgba(45, 57, 109, .08)", "rgba(5, 8, 22, .25)"),
        "film": ("rgba(255, 255, 255, .63)", "rgba(50, 55, 82, .72)"),
        "paper": ("rgba(255, 255, 255, .62)", "rgba(14, 18, 34, .56)"),
        "hover": ("rgba(71, 94, 153, .09)", "rgba(180, 194, 247, .12)"),
        "pressed": ("rgba(71, 94, 153, .17)", "rgba(180, 194, 247, .24)"),
        "focus": ("#3666d7", "#9ebaff"),
        "blue": ("#2d65e6", "#426fe2"),
        "green": ("#21865a", "#66d7a0"),
        "warning": ("#97620b", "#f2ba63"),
        "red": ("#b7374b", "#ff9ca8"),
        "selection": ("#c6d9ff", "#35548b"),
        "switch_track": ("#d0d7e8", "#515976"),
        "inactive_dot": ("#c4ccdd", "#535b72"),
    }

    def __init__(self):
        super().__init__(application_id="local.clipboardtyper.app")

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.settings = Gtk.Settings.get_default()
        self.settings.set_property("gtk-theme-name", "Adwaita")
        self.appearance_css = Path(__file__).with_name("appearance.css").read_text(encoding="utf-8")
        self.provider = Gtk.CssProvider()
        self.apply_appearance(False)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def apply_appearance(self, dark):
        palette = "\n".join(
            f"@define-color {name} {colors[dark]};" for name, colors in self.COLORS.items()
        )
        self.provider.load_from_data(f"{palette}\n{self.appearance_css}".encode("utf-8"))
        self.settings.set_property("gtk-application-prefer-dark-theme", dark)

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            window = ClipboardTyperWindow(self)
        window.show_all()
        window.present()


if __name__ == "__main__":
    app = ClipboardTyperApp()
    raise SystemExit(app.run())
