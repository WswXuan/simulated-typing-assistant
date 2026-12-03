$ErrorActionPreference = 'Stop'
try {
Add-Type -AssemblyName System.Windows.Forms

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class NativeInput
{
    [StructLayout(LayoutKind.Sequential)]
    public struct INPUT
    {
        public uint type;
        public INPUTUNION U;
    }

    [StructLayout(LayoutKind.Explicit)]
    public struct INPUTUNION
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
        [FieldOffset(0)] public HARDWAREINPUT hi;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct MOUSEINPUT
    {
        public int dx;
        public int dy;
        public uint mouseData;
        public uint dwFlags;
        public uint time;
        public UIntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct KEYBDINPUT
    {
        public ushort wVk;
        public ushort wScan;
        public uint dwFlags;
        public uint time;
        public UIntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct HARDWAREINPUT
    {
        public uint uMsg;
        public ushort wParamL;
        public ushort wParamH;
    }

    private const uint INPUT_KEYBOARD = 1;
    private const uint KEYEVENTF_KEYUP = 0x0002;
    private const uint KEYEVENTF_UNICODE = 0x0004;

    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint nInputs, [In] INPUT[] pInputs, int cbSize);

    private static void Send(INPUT input)
    {
        INPUT[] inputs = new INPUT[] { input };
        SendBatch(inputs);
    }

    private static void SendBatch(INPUT[] inputs)
    {
        if (SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT))) != (uint)inputs.Length)
        {
            throw new InvalidOperationException(
                "Windows 拒绝发送按键。请检查目标窗口是否以管理员身份运行。");
        }
    }

    public static void Down(ushort virtualKey)
    {
        INPUT input = new INPUT();
        input.type = INPUT_KEYBOARD;
        input.U.ki.wVk = virtualKey;
        Send(input);
    }

    public static void Up(ushort virtualKey)
    {
        INPUT input = new INPUT();
        input.type = INPUT_KEYBOARD;
        input.U.ki.wVk = virtualKey;
        input.U.ki.dwFlags = KEYEVENTF_KEYUP;
        Send(input);
    }

    public static void Key(ushort virtualKey)
    {
        Down(virtualKey);
        Up(virtualKey);
    }

    public static void Text(string text)
    {
        foreach (char character in text)
        {
            INPUT[] inputs = new INPUT[2];
            inputs[0].type = INPUT_KEYBOARD;
            inputs[0].U.ki.wScan = character;
            inputs[0].U.ki.dwFlags = KEYEVENTF_UNICODE;
            inputs[1].type = INPUT_KEYBOARD;
            inputs[1].U.ki.wScan = character;
            inputs[1].U.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP;
            SendBatch(inputs);
        }
    }

    public static void Outdent(int count)
    {
        Down(0xA0);
        try
        {
            for (int index = 0; index < count; index++)
            {
                Key(0x09);
            }
        }
        finally
        {
            Up(0xA0);
        }
    }
}
'@

Add-Type -AssemblyName PresentationFramework

$xaml = '__EMBEDDED_XAML__'
if ($xaml -eq ('__EMBEDDED_' + 'XAML__')) {
    $xaml = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'appearance.xaml'))
}
$reader = [System.Xml.XmlReader]::Create([IO.StringReader]::new($xaml))
try {
    $script:window = [Windows.Markup.XamlReader]::Load($reader)
} finally {
    $reader.Dispose()
}

$script:ui = @{}
foreach ($name in @(
    'Editor', 'Placeholder', 'PasteButton', 'ClearButton', 'CountLabel', 'CursorLabel',
    'CloseButton', 'MinButton', 'MaxButton', 'ThemeButton', 'OptionsButton', 'OptionsSummary',
    'OptionsClip', 'Chevron', 'CodeSwitch', 'BraceSwitch', 'CheckSwitch', 'ActionArea',
    'StartButton', 'StopButton', 'PhaseTile', 'PhaseSymbol', 'StatusTitle', 'StatusDetail', 'Progress'
)) {
    $script:ui[$name] = $script:window.FindName($name)
    if ($null -eq $script:ui[$name]) { throw "找不到界面组件：$name" }
}

$script:running = $false
$script:stopRequested = $false
$script:dark = $false
$script:optionsExpanded = $false
$script:clearedText = $null
$script:timer = [Windows.Threading.DispatcherTimer]::new()
$script:timer.Interval = [TimeSpan]::FromMilliseconds(10)
$script:state = 'idle'
$script:clock = [Diagnostics.Stopwatch]::StartNew()
$script:deadline = 0
$script:nextTick = 0
$script:index = 0
$script:atLineStart = $true
$script:speed = 10
$script:countdown = 5000
$script:savedClipboard = $null
$script:clipboardChanged = $false
$script:pasteBraces = $false

function New-Brush([string]$color) {
    return [Windows.Media.BrushConverter]::new().ConvertFromString($color)
}

function New-Gradient([string]$from, [string]$to) {
    return [Windows.Media.LinearGradientBrush]::new(
        [Windows.Media.ColorConverter]::ConvertFromString($from),
        [Windows.Media.ColorConverter]::ConvertFromString($to), 135
    )
}

function New-Bloom([string]$color, [double]$x, [double]$y, [double]$radiusX, [double]$radiusY) {
    $gradient = [Windows.Media.RadialGradientBrush]::new()
    $gradient.Center = [Windows.Point]::new($x, $y)
    $gradient.GradientOrigin = $gradient.Center
    $gradient.RadiusX = $radiusX
    $gradient.RadiusY = $radiusY
    foreach ($sample in @(
        @{Offset=0; Alpha=255}, @{Offset=.17; Alpha=224}, @{Offset=.34; Alpha=155},
        @{Offset=.51; Alpha=82}, @{Offset=.68; Alpha=36}, @{Offset=.85; Alpha=10}, @{Offset=1; Alpha=0}
    )) {
        $shade = [Windows.Media.ColorConverter]::ConvertFromString($color)
        $shade.A = [byte]$sample.Alpha
        $gradient.GradientStops.Add([Windows.Media.GradientStop]::new($shade, $sample.Offset))
    }
    return $gradient
}

function Set-Appearance {
    $palette = [ordered]@{
        Base      = '#F0F4FD', '#191C2A'
        BaseEnd   = '#E9EDF9', '#202337'
        BloomOne  = '#C3C2F7', '#3C3562'
        BloomTwo  = '#B9DBF5', '#254463'
        Ink       = '#202437', '#EFF1FF'
        Muted     = '#576379', '#AEB8D3'
        GlassTop  = '#CFFFFFFF', '#E031364B'
        GlassEnd  = '#8FF9FBFF', '#CF1F2436'
        Edge      = '#2B536593', '#2EB6C2F0'
        Film      = '#A1FFFFFF', '#B8323752'
        Paper     = '#9EFFFFFF', '#8F0E1222'
        Hover     = '#17475E99', '#1FB4C2F7'
        Focus     = '#3666D7', '#9EBAFF'
        Blue      = '#2D65E6', '#426FE2'
        Green     = '#21865A', '#66D7A0'
        Warning   = '#97620B', '#F2BA63'
        Red       = '#B7374B', '#FF9CA8'
        SwitchOff = '#D0D7E8', '#515976'
        StopFill  = '#1CB7374B', '#1CFF9CA8'
        StopEdge  = '#36B7374B', '#36FF9CA8'
    }
    $index = [int]$script:dark
    foreach ($key in $palette.Keys) {
        $script:window.Resources[$key] = New-Brush $palette[$key][$index]
    }
    $script:window.Resources['BaseGradient'] = New-Gradient $palette.Base[$index] $palette.BaseEnd[$index]
    $script:window.Resources['Glass'] = New-Gradient $palette.GlassTop[$index] $palette.GlassEnd[$index]
    $script:window.Resources['BloomA'] = New-Bloom $palette.BloomOne[$index] .95 .05 .67 .94
    $script:window.Resources['BloomB'] = New-Bloom $palette.BloomTwo[$index] .04 .82 .73 .89
    $script:ui.ThemeButton.Content = if ($script:dark) { [string][char]0xE706 } else { [string][char]0xE708 }
    $script:ui.ThemeButton.ToolTip = if ($script:dark) { '切换到浅色外观' } else { '切换到深色外观' }
}

function Animate-Double($target, $property, [double]$to, [int]$milliseconds) {
    $from = [double]$target.GetValue($property)
    $target.BeginAnimation($property, $null)
    $target.SetValue($property, $to)
    if ([Windows.SystemParameters]::ClientAreaAnimation -and $from -ne $to) {
        $duration = [Windows.Duration]::new([TimeSpan]::FromMilliseconds($milliseconds))
        $animation = [Windows.Media.Animation.DoubleAnimation]::new($from, $to, $duration)
        $easing = [Windows.Media.Animation.CubicEase]::new()
        $easing.EasingMode = [Windows.Media.Animation.EasingMode]::EaseOut
        $animation.EasingFunction = $easing
        $animation.FillBehavior = [Windows.Media.Animation.FillBehavior]::Stop
        $target.BeginAnimation($property, $animation)
    }
}

function Set-Phase([string]$phase, [string]$title, [string]$detail, [int]$remaining = 0) {
    $visual = switch ($phase) {
        'countdown' { @{ Symbol = [string]$remaining; Ink = 'Focus'; Size = 21 } }
        'typing'    { @{ Symbol = [string][char]0xE765; Ink = 'Focus'; Size = 16 } }
        'done'      { @{ Symbol = [string][char]0xE73E; Ink = 'Green'; Size = 17 } }
        'notice'    { @{ Symbol = [string][char]0xE7BA; Ink = 'Warning'; Size = 17 } }
        'error'     { @{ Symbol = [string][char]0xEA39; Ink = 'Red'; Size = 17 } }
        'stopped'   { @{ Symbol = [string][char]0xE71A; Ink = 'Muted'; Size = 15 } }
        default     { @{ Symbol = [string][char]0xE765; Ink = 'Muted'; Size = 16 } }
    }
    $script:ui.PhaseSymbol.FontFamily = if ($phase -eq 'countdown') {
        [Windows.Media.FontFamily]::new('Segoe UI')
    } else {
        [Windows.Media.FontFamily]::new('Segoe MDL2 Assets')
    }
    $script:ui.PhaseSymbol.FontSize = $visual.Size
    $script:ui.PhaseSymbol.Text = $visual.Symbol
    $script:ui.PhaseSymbol.SetResourceReference([Windows.Controls.TextBlock]::ForegroundProperty, $visual.Ink)
    $script:ui.PhaseTile.SetResourceReference([Windows.Controls.Border]::BackgroundProperty, 'Hover')
    if ($phase -in @('countdown', 'typing', 'done', 'notice', 'error')) {
        $wash = [Windows.Media.SolidColorBrush]::new($script:window.Resources[$visual.Ink].Color)
        $wash.Opacity = 0.14
        $script:ui.PhaseTile.Background = $wash
    }
    $script:ui.StatusTitle.Text = $title
    $script:ui.StatusDetail.Text = $detail
    $script:phase = @($phase, $title, $detail, $remaining)
    if ($phase -eq 'countdown') {
        $script:ui.PhaseTile.Opacity = .62
        Animate-Double $script:ui.PhaseTile ([Windows.UIElement]::OpacityProperty) 1 380
    }
}

function Update-Cursor {
    $text = $script:ui.Editor.Text
    $prefix = $text.Substring(0, [Math]::Min($text.Length, $script:ui.Editor.CaretIndex))
    $lines = [regex]::Split($prefix, '\r\n|\n|\r')
    $column = [Globalization.StringInfo]::new($lines[-1]).LengthInTextElements + 1
    $script:ui.CursorLabel.Text = '第 {0} 行，第 {1} 列' -f $lines.Count, $column
}

function Update-TextCount {
    $text = $script:ui.Editor.Text
    $hasText = $text.Length -gt 0
    if ($hasText) { $script:clearedText = $null }
    $lines = if ($hasText) { [regex]::Matches($text, '\r\n|\n|\r').Count + 1 } else { 0 }
    $characters = [Globalization.StringInfo]::new($text).LengthInTextElements
    $script:ui.CountLabel.Text = '{0:N0} 字符  ·  {1:N0} 行' -f $characters, $lines
    $script:ui.Placeholder.Visibility = if ($hasText) { 'Collapsed' } else { 'Visible' }
    $script:ui.ClearButton.Content = if ($null -eq $script:clearedText) { '清空' } else { '恢复' }
    $script:ui.ClearButton.IsEnabled = -not $script:running -and ($hasText -or $null -ne $script:clearedText)
    $script:ui.StartButton.IsEnabled = -not $script:running -and $hasText
    if ($script:phase[0] -eq 'idle') {
        $title = if ($hasText) { '准备就绪' } else { '等待输入' }
        Set-Phase 'idle' $title '固定速度 · 10 毫秒/字'
    }
    Update-Cursor
}

function Set-Running([bool]$value) {
    $script:running = $value
    foreach ($name in @('Editor', 'PasteButton', 'CodeSwitch', 'BraceSwitch', 'CheckSwitch')) {
        $script:ui[$name].IsEnabled = -not $value
    }
    $script:ui.ClearButton.IsEnabled = -not $value -and ($script:ui.Editor.Text.Length -gt 0 -or $null -ne $script:clearedText)
    $script:ui.StartButton.IsEnabled = -not $value -and $script:ui.Editor.Text.Length -gt 0
    $script:ui.StartButton.Visibility = if ($value) { 'Collapsed' } else { 'Visible' }
    $script:ui.StopButton.Visibility = if ($value) { 'Visible' } else { 'Collapsed' }
    $script:ui.StopButton.IsEnabled = $value
    $script:ui.ActionArea.Opacity = .50
    Animate-Double $script:ui.ActionArea ([Windows.UIElement]::OpacityProperty) 1 170
}

function Update-OptionsSummary {
    $enabled = 0
    foreach ($name in @('CodeSwitch', 'BraceSwitch', 'CheckSwitch')) {
        if ($script:ui[$name].IsChecked) { $enabled++ }
    }
    $script:ui.OptionsSummary.Text = "$enabled 项已启用"
}

function Reset-Parser {
    $script:inString = $false
    $script:inChar = $false
    $script:inLineComment = $false
    $script:inBlockComment = $false
    $script:escaped = $false
}

function Test-StructuralOpenBrace([string]$character, [string]$nextCharacter) {
    if ($script:inLineComment) {
        if ($character -eq "`n") { $script:inLineComment = $false }
        return $false
    }
    if ($script:inBlockComment) {
        if ($character -eq "*" -and $nextCharacter -eq "/") { $script:inBlockComment = $false }
        return $false
    }
    if ($script:inString) {
        if ($script:escaped) { $script:escaped = $false }
        elseif ($character -eq "\") { $script:escaped = $true }
        elseif ($character -eq '"') { $script:inString = $false }
        return $false
    }
    if ($script:inChar) {
        if ($script:escaped) { $script:escaped = $false }
        elseif ($character -eq "\") { $script:escaped = $true }
        elseif ($character -eq "'") { $script:inChar = $false }
        return $false
    }
    if ($character -eq '"') { $script:inString = $true; return $false }
    if ($character -eq "'") { $script:inChar = $true; return $false }
    if ($character -eq "/" -and $nextCharacter -eq "/") { $script:inLineComment = $true; return $false }
    if ($character -eq "/" -and $nextCharacter -eq "*") { $script:inBlockComment = $true; return $false }
    return $character -eq "{"
}

$script:plainKeys = @{
    "-" = 0xBD; "=" = 0xBB; "[" = 0xDB; "]" = 0xDD; ";" = 0xBA
    "'" = 0xDE; "``" = 0xC0; "\" = 0xDC; "," = 0xBC; "." = 0xBE; "/" = 0xBF
}
$script:shiftedKeys = @{
    "!" = 0x31; "@" = 0x32; "#" = 0x33; "$" = 0x34; "%" = 0x35; "^" = 0x36
    "&" = 0x37; "*" = 0x38; "(" = 0x39; ")" = 0x30; "_" = 0xBD; "+" = 0xBB
    "{" = 0xDB; "}" = 0xDD; "|" = 0xDC; ":" = 0xBA; '"' = 0xDE; "<" = 0xBC
    ">" = 0xBE; "?" = 0xBF; "~" = 0xC0
}

function Send-ControlKey([uint16]$key) {
    [NativeInput]::Down(0xA2)
    try { [NativeInput]::Key($key) } finally { [NativeInput]::Up(0xA2) }
}

function Send-Character([string]$character) {
    if ($script:plainKeys.ContainsKey($character)) {
        [NativeInput]::Key([uint16]$script:plainKeys[$character])
        return
    }
    if ($script:shiftedKeys.ContainsKey($character)) {
        [NativeInput]::Down(0xA0)
        try { [NativeInput]::Key([uint16]$script:shiftedKeys[$character]) } finally { [NativeInput]::Up(0xA0) }
        return
    }
    [NativeInput]::Text($character)
}

function Restore-ClipboardText([string]$text) {
    if ($text.Length -eq 0) {
        [System.Windows.Forms.Clipboard]::Clear()
    } else {
        [System.Windows.Forms.Clipboard]::SetText($text)
    }
}

function Restore-SavedClipboard {
    if ($null -ne $script:savedClipboard) {
        if ($script:clipboardChanged) {
            try { Restore-ClipboardText $script:savedClipboard } catch {}
        }
        $script:savedClipboard = $null
    }
}

function Verify-Input([string]$expected) {
    $previous = $null
    try { $previous = [System.Windows.Forms.Clipboard]::GetText() } catch {}
    if ($null -eq $previous) { return "输入完成（无法读取剪贴板，跳过检查）" }
    try {
        Send-ControlKey 0x41
        Send-ControlKey 0x43
        Start-Sleep -Milliseconds 150
        $actual = [System.Windows.Forms.Clipboard]::GetText()
        Send-ControlKey 0x23
        [NativeInput]::Key(0x27)
        $expected = $expected.Replace("`r`n", "`n").Replace("`r", "`n")
        $actual = $actual.Replace("`r`n", "`n").Replace("`r", "`n")
        if ($actual -ceq $expected) { return "输入完成，检查通过" }
        if ($actual.StartsWith($expected, [StringComparison]::Ordinal)) {
            $extra = $actual.Substring($expected.Length)
            if ($extra.Contains("}") -and $extra.Length -le 200 -and $extra.Trim(" `t`r`n}").Length -eq 0) {
                return "输入完成，检查发现末尾多余 $($extra.Length) 个字符，未自动删除"
            }
        }
        return "输入完成，但检测到内容不一致，未自动修改"
    } catch {
        return "输入完成，但检查失败：$($_.Exception.Message)"
    } finally {
        try { Restore-ClipboardText $previous } catch {}
    }
}

function Stop-Typing {
    if (-not $script:running -or $script:stopRequested) { return }
    $script:stopRequested = $true
    $script:ui.StopButton.IsEnabled = $false
    Set-Phase 'stopped' '正在停止' '正在结束当前任务'
}

function Finish-Typing([string]$message) {
    $script:timer.Stop()
    $wasCountingDown = $script:state -eq 'countdown'
    $script:state = 'idle'
    $visibleProgress = $script:ui.Progress.Value
    $script:ui.Progress.BeginAnimation([Windows.Controls.Primitives.RangeBase]::ValueProperty, $null)
    $script:ui.Progress.Value = $visibleProgress
    Restore-SavedClipboard
    Set-Running $false
    if ($message.StartsWith('输入完成')) {
        $script:ui.Progress.Value = 100
        if ($message -eq '输入完成，检查通过') {
            Set-Phase 'done' '输入完成' '检查通过'
        } elseif ($message -eq '输入完成') {
            Set-Phase 'done' '输入完成' '100%'
        } else {
            Set-Phase 'notice' '输入完成' $message
        }
    } else {
        if ($wasCountingDown) { $script:ui.Progress.Value = 0 }
        if ($message -eq '已取消') {
            Set-Phase 'stopped' '已取消' '可重新开始'
        } else {
            Set-Phase 'error' '输入失败' $message
        }
    }
}

function Start-Typing {
    if ($script:running) { return }
    $text = $script:ui.Editor.Text
    if ($text.Length -eq 0) {
        [void]$script:ui.Editor.Focus()
        return
    }

    $script:text = $text.Replace("`r`n", "`n").Replace("`r", "`n")
    $script:index = 0
    $script:atLineStart = $true
    $script:stopRequested = $false
    $script:savedClipboard = $null
    $script:clipboardChanged = $false
    $script:pasteBraces = $false
    Reset-Parser
    $script:state = 'countdown'
    $script:deadline = $script:clock.ElapsedMilliseconds + $script:countdown
    $script:ui.Progress.Value = 100
    Set-Phase 'countdown' '5 秒后开始' '请切换到目标输入框' 5
    Set-Running $true
    $script:timer.Start()
}

function Invoke-TypingTick {
    if ($script:stopRequested) {
        Finish-Typing '已取消'
        return
    }
    $now = $script:clock.ElapsedMilliseconds
    if ($script:state -eq 'countdown') {
        $left = [Math]::Max(0, $script:deadline - $now)
        $remaining = [int][Math]::Ceiling($left / 1000.0)
        $script:ui.Progress.Value = 100 * $left / $script:countdown
        if ($remaining -gt 0) {
            if ($script:phase[3] -ne $remaining) {
                Set-Phase 'countdown' "$remaining 秒后开始" '请切换到目标输入框' $remaining
            }
            return
        }
        if ($script:window.IsActive) {
            Finish-Typing '倒计时结束时，焦点仍在打字助手。请切换到目标输入框后重试。'
            return
        }
        if ($script:ui.BraceSwitch.IsChecked) {
            try {
                $script:savedClipboard = [System.Windows.Forms.Clipboard]::GetText()
                $script:pasteBraces = $null -ne $script:savedClipboard
            } catch {}
        }
        $script:state = 'typing'
        $script:nextTick = $now
        Set-Phase 'typing' '正在输入' ('0%  ·  0 / {0:N0} 字符' -f $script:text.Length)
        return
    }
    if ($script:state -ne 'typing' -or $now -lt $script:nextTick) { return }
    if ($script:window.IsActive) {
        Finish-Typing '焦点回到了打字助手。请切换到目标输入框后重试。'
        return
    }

    if ($script:ui.CodeSwitch.IsChecked -and $script:atLineStart) {
        [NativeInput]::Outdent(24)
        $script:atLineStart = $false
        $script:nextTick = $script:clock.ElapsedMilliseconds + 120
        return
    }

    $character = $script:text[$script:index]
    $nextCharacter = if ($script:index + 1 -lt $script:text.Length) { [string]$script:text[$script:index + 1] } else { '' }
    $structuralOpenBrace = $script:ui.BraceSwitch.IsChecked -and (Test-StructuralOpenBrace ([string]$character) $nextCharacter)

    if ($structuralOpenBrace -and $script:pasteBraces) {
        [System.Windows.Forms.Clipboard]::SetText('{')
        $script:clipboardChanged = $true
        Start-Sleep -Milliseconds 100
        Send-ControlKey 0x56
        Start-Sleep -Milliseconds 250
    } elseif ($character -eq "`n") {
        [NativeInput]::Key(0x0D)
        Start-Sleep -Milliseconds 100
    } elseif ($character -eq "`t") {
        [NativeInput]::Key(0x09)
    } else {
        Send-Character ([string]$character)
    }

    if ($character -eq "`n") { $script:atLineStart = $true }
    $script:index++
    $percent = 100.0 * $script:index / $script:text.Length
    if ([Windows.SystemParameters]::ClientAreaAnimation) {
        Animate-Double $script:ui.Progress ([Windows.Controls.Primitives.RangeBase]::ValueProperty) $percent 85
    } else {
        $script:ui.Progress.Value = $percent
    }
    $detail = '{0:0}%  ·  {1:N0} / {2:N0} 字符' -f $percent, $script:index, $script:text.Length
    $script:ui.StatusDetail.Text = $detail
    $script:phase[2] = $detail
    $script:nextTick = $script:clock.ElapsedMilliseconds + $script:speed

    if ($script:index -ge $script:text.Length) {
        Restore-SavedClipboard
        $message = '输入完成'
        if ($script:ui.CheckSwitch.IsChecked) { $message = Verify-Input $script:text }
        Finish-Typing $message
    }
}

$script:ui.Editor.Add_TextChanged({ Update-TextCount })
$script:ui.Editor.Add_SelectionChanged({ Update-Cursor })
$script:ui.PasteButton.Add_Click({
    try {
        $text = [System.Windows.Forms.Clipboard]::GetText()
        if ($text.Length -gt 0) {
            $script:ui.Editor.Text = $text
            $script:ui.Editor.CaretIndex = $text.Length
            $script:ui.Progress.Value = 0
            Set-Phase 'idle' '已粘贴剪贴板' '固定速度 · 10 毫秒/字'
            [void]$script:ui.Editor.Focus()
        } else {
            Set-Phase 'notice' '剪贴板没有文本' '可直接在编辑区输入'
        }
    } catch {
        Set-Phase 'notice' '无法读取剪贴板' $_.Exception.Message
    }
})
$script:ui.ClearButton.Add_Click({
    if ($null -ne $script:clearedText) {
        $script:ui.Editor.Text = $script:clearedText
        $script:ui.Editor.CaretIndex = $script:ui.Editor.Text.Length
    } else {
        $script:clearedText = $script:ui.Editor.Text
        $script:ui.Editor.Clear()
    }
    [void]$script:ui.Editor.Focus()
})
$script:ui.OptionsButton.Add_Click({
    $script:optionsExpanded = -not $script:optionsExpanded
    $script:ui.Chevron.Text = if ($script:optionsExpanded) { '⌃' } else { '⌄' }
    $script:ui.OptionsClip.Visibility = 'Visible'
    $script:ui.OptionsClip.IsEnabled = $script:optionsExpanded
    $height = if ($script:optionsExpanded) { 132 } else { 0 }
    Animate-Double $script:ui.OptionsClip ([Windows.FrameworkElement]::HeightProperty) $height 225
})
foreach ($name in @('CodeSwitch', 'BraceSwitch', 'CheckSwitch')) {
    $script:ui[$name].Add_Checked({ Update-OptionsSummary })
    $script:ui[$name].Add_Unchecked({ Update-OptionsSummary })
}
$script:ui.ThemeButton.Add_Click({
    $script:dark = -not $script:dark
    Set-Appearance
    Set-Phase $script:phase[0] $script:phase[1] $script:phase[2] $script:phase[3]
})
$script:ui.CloseButton.Add_Click({ $script:window.Close() })
$script:ui.MinButton.Add_Click({ $script:window.WindowState = 'Minimized' })
$script:ui.MaxButton.Add_Click({
    $script:window.WindowState = if ($script:window.WindowState -eq 'Maximized') { 'Normal' } else { 'Maximized' }
})
$script:ui.StartButton.Add_Click({ Start-Typing })
$script:ui.StopButton.Add_Click({ Stop-Typing })
$script:window.Add_PreviewKeyDown({
    param($sender, $eventArgs)
    if ($eventArgs.Key -eq 'Escape' -and $script:running) {
        Stop-Typing
        $eventArgs.Handled = $true
    } elseif ($eventArgs.Key -eq 'Return' -and ([Windows.Input.Keyboard]::Modifiers -band [Windows.Input.ModifierKeys]::Control)) {
        Start-Typing
        $eventArgs.Handled = $true
    }
})
$script:timer.Add_Tick({
    try { Invoke-TypingTick } catch { Finish-Typing ($_.Exception.GetBaseException().Message) }
})
$script:window.Add_Closed({
    $script:timer.Stop()
    Restore-SavedClipboard
})
$script:window.Add_Loaded({ [void]$script:ui.Editor.Focus() })

Set-Appearance
Set-Phase 'idle' '等待输入' '固定速度 · 10 毫秒/字'
Update-OptionsSummary
Update-TextCount
[void]$script:window.ShowDialog()
} catch {
    $message = $_.Exception.GetBaseException().Message
    try {
        Add-Type -AssemblyName PresentationFramework
        [void][Windows.MessageBox]::Show($message, '模拟打字助手无法启动')
    } catch {
        Write-Error -ErrorAction Continue $message
    }
    exit 1
}
