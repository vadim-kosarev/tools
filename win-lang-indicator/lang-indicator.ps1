# Keyboard layout tray indicator (replacement for the missing Windows 11 input indicator).
# Shows the layout (EN/RU/...) of the last active window, polls ~5 times per second.
# Left click on the icon -> switch to the next layout. Right click -> Exit.

Add-Type -AssemblyName System.Windows.Forms, System.Drawing

# Single instance per user session
$created = $false
$mutex = New-Object System.Threading.Mutex($true, 'Local\LangIndicatorTray', [ref]$created)
if (-not $created) { exit }

Add-Type -Namespace LangInd -Name Native -MemberDefinition @'
[DllImport("user32.dll")] public static extern System.IntPtr GetForegroundWindow();
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(System.IntPtr hWnd, System.IntPtr pid);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(System.IntPtr hWnd, out uint pid);
[DllImport("user32.dll")] public static extern System.IntPtr GetKeyboardLayout(uint threadId);
[DllImport("user32.dll")] public static extern int GetKeyboardLayoutList(int n, System.IntPtr[] list);
[DllImport("user32.dll")] public static extern bool DestroyIcon(System.IntPtr hIcon);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(System.IntPtr hWnd, System.Text.StringBuilder sb, int max);
[DllImport("user32.dll")] public static extern bool IsWindow(System.IntPtr hWnd);
[DllImport("user32.dll")] public static extern bool PostMessage(System.IntPtr hWnd, uint msg, System.IntPtr wParam, System.IntPtr lParam);
'@

$WM_INPUTLANGCHANGEREQUEST = 0x0050

# Shell windows that are not treated as "work" windows (taskbar, tray, overflow, menus)
$script:shellClasses = @(
    'Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'NotifyIconOverflowWindow',
    'TopLevelWindowForOverflowXamlIsland', '#32768', 'XamlExplorerHostIslandWindow',
    'Windows.UI.Core.CoreWindow'
)
$script:workHwnd = [IntPtr]::Zero

function Update-WorkWindow {
    $hwnd = [LangInd.Native]::GetForegroundWindow()
    if ($hwnd -eq [IntPtr]::Zero) { return }
    $procId = 0
    [void][LangInd.Native]::GetWindowThreadProcessId($hwnd, [ref]$procId)
    if ($procId -eq $PID) { return }
    $sb = New-Object System.Text.StringBuilder 256
    [void][LangInd.Native]::GetClassName($hwnd, $sb, 256)
    if ($script:shellClasses -contains $sb.ToString()) { return }
    $script:workHwnd = $hwnd
}

function Switch-Layout {
    $hwnd = $script:workHwnd
    if ($hwnd -eq [IntPtr]::Zero -or -not [LangInd.Native]::IsWindow($hwnd)) { return }
    $count = [LangInd.Native]::GetKeyboardLayoutList(0, $null)
    if ($count -lt 2) { return }
    $layouts = New-Object IntPtr[] $count
    [void][LangInd.Native]::GetKeyboardLayoutList($count, $layouts)
    $threadId = [LangInd.Native]::GetWindowThreadProcessId($hwnd, [IntPtr]::Zero)
    $current = [LangInd.Native]::GetKeyboardLayout($threadId)
    $next = $layouts[([Array]::IndexOf($layouts, $current) + 1) % $count]
    # Ask the window to change its layout without activating it
    [void][LangInd.Native]::PostMessage($hwnd, $WM_INPUTLANGCHANGEREQUEST, [IntPtr]::Zero, $next)
}

function Test-LightTaskbar {
    try {
        (Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize' -ErrorAction Stop).SystemUsesLightTheme -eq 1
    } catch { $false }
}

function New-TextIcon([string]$text) {
    $size = 32
    $bmp = New-Object System.Drawing.Bitmap $size, $size
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'
    $g.TextRenderingHint = 'AntiAliasGridFit'
    $color = if (Test-LightTaskbar) { [System.Drawing.Color]::Black } else { [System.Drawing.Color]::White }
    $fmt = [System.Drawing.StringFormat]::GenericTypographic.Clone()
    $fmt.Alignment = 'Center'; $fmt.LineAlignment = 'Center'
    # Pick the largest font size that fits the icon width
    $px = 30
    do {
        $font = New-Object System.Drawing.Font('Segoe UI', $px, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
        $width = $g.MeasureString($text, $font, 1000, $fmt).Width
        if ($width -le $size) { break }
        $font.Dispose(); $px--
    } while ($px -gt 8)
    $brush = New-Object System.Drawing.SolidBrush $color
    $g.DrawString($text, $font, $brush, (New-Object System.Drawing.RectangleF(0, 1, $size, $size)), $fmt)
    $g.Dispose(); $font.Dispose(); $brush.Dispose()
    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon).Clone()
    [void][LangInd.Native]::DestroyIcon($hIcon)
    $bmp.Dispose()
    return $icon
}

function Get-CurrentLcid {
    Update-WorkWindow
    $hwnd = $script:workHwnd
    if ($hwnd -eq [IntPtr]::Zero) { $hwnd = [LangInd.Native]::GetForegroundWindow() }
    $threadId = [LangInd.Native]::GetWindowThreadProcessId($hwnd, [IntPtr]::Zero)
    $hkl = [LangInd.Native]::GetKeyboardLayout($threadId).ToInt64()
    return [int]($hkl -band 0xFFFF)
}

$tray = New-Object System.Windows.Forms.NotifyIcon
$menu = New-Object System.Windows.Forms.ContextMenuStrip
$exitItem = $menu.Items.Add('Exit')
$exitItem.add_Click({ $timer.Stop(); $tray.Visible = $false; $tray.Dispose(); [System.Windows.Forms.Application]::Exit() })
$tray.ContextMenuStrip = $menu
$tray.add_MouseClick({ param($s, $e) if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) { Switch-Layout } })
$tray.Visible = $true

$script:lastLcid = -1
$script:lastLight = $null
$script:icons = @{}

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 200
$timer.add_Tick({
    try {
        $lcid = Get-CurrentLcid
        $light = Test-LightTaskbar
        if ($lcid -eq $script:lastLcid -and $light -eq $script:lastLight) { return }
        if ($light -ne $script:lastLight) { $script:icons.Values | ForEach-Object { $_.Dispose() }; $script:icons = @{} }
        $script:lastLcid = $lcid; $script:lastLight = $light
        try { $culture = [System.Globalization.CultureInfo]::GetCultureInfo($lcid) } catch { $culture = $null }
        $code = if ($culture) { $culture.TwoLetterISOLanguageName.ToUpper() } else { '??' }
        if (-not $script:icons.ContainsKey($code)) { $script:icons[$code] = New-TextIcon $code }
        $tray.Icon = $script:icons[$code]
        $tray.Text = if ($culture) { $culture.EnglishName } else { "LCID $lcid" }
    } catch { }
})
$timer.Start()

[System.Windows.Forms.Application]::Run()
$mutex.ReleaseMutex()
