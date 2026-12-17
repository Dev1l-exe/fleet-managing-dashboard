import type { QuickCommand } from "../types";

export const DEFAULT_QUICK_COMMANDS: QuickCommand[] = [
  {
    id: "builtin-popup",
    label: "Popup",
    shell: "powershell",
    pinned: true,
    placeholder: "TYPE YOUR MESSAGE",
    script: String.raw`$text = @'
TYPE YOUR MESSAGE
'@
msg * /time:60 $text`,
  },
  {
    id: "builtin-rickroll",
    label: "Rickroll",
    shell: "powershell",
    pinned: true,
    script: String.raw`$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { Write-Output 'No interactive user is logged on.'; exit 1 }
$payload = @'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class VolumeControl
{
    [DllImport("user32.dll")]
    private static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);

    public static void SetMax()
    {
        for (int i = 0; i < 100; i++)
        {
            keybd_event(0xAF, 0, 0, UIntPtr.Zero);
            keybd_event(0xAF, 0, 2, UIntPtr.Zero);
            System.Threading.Thread.Sleep(5);
        }
    }
}
"@
[VolumeControl]::SetMax()
Start-Process "https://www.youtube.com/watch?v=xvFZjo5PgG0&autoplay=1"
'@
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($payload))
$task = "FleetRickroll-$PID"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -EncodedCommand $encoded"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 3
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Write-Output "Rickroll launched for $user."`,
  },
  {
    id: "builtin-restart",
    label: "Restart",
    shell: "inherit",
    pinned: true,
    danger: true,
    script: String.raw`shutdown /r /t 60 /c "Restarting in 60 seconds. Run 'shutdown /a' to cancel."`,
  },
  {
    id: "builtin-shutdown",
    label: "Shutdown",
    shell: "inherit",
    pinned: true,
    danger: true,
    script: String.raw`shutdown /s /t 60 /c "Shutting down in 60 seconds. Run 'shutdown /a' to cancel."`,
  },
  {
    id: "builtin-lock",
    label: "Lock",
    shell: "powershell",
    pinned: true,
    script: String.raw`$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { Write-Output 'No interactive user is logged on.'; exit 1 }
$task = "FleetLock-$PID"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\rundll32.exe" -Argument "user32.dll,LockWorkStation"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 2
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Write-Output "Locked the session for $user."`,
  },
  {
    id: "builtin-abort-shutdown",
    label: "Abort shutdown",
    shell: "inherit",
    pinned: false,
    script: "shutdown /a",
  },
  {
    id: "builtin-logoff",
    label: "Log off",
    shell: "powershell",
    pinned: false,
    danger: true,
    script: String.raw`$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { Write-Output 'No interactive user is logged on.'; exit 1 }
$task = "FleetLogoff-$PID"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\shutdown.exe" -Argument "/l"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 2
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Write-Output "Logged off $user."`,
  },
  {
    id: "builtin-close-tab",
    label: "Close tab",
    shell: "powershell",
    pinned: true,
    script: String.raw`$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { Write-Output 'No interactive user is logged on.'; exit 1 }
$dir = Join-Path $env:ProgramData 'FleetDashboard'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$ps1 = Join-Path $dir "close-tab-$PID.ps1"
$vbs = Join-Path $dir "close-tab-$PID.vbs"
$payload = @'
try {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class FleetForeground
{
    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

    public static uint ProcessId()
    {
        uint pid;
        GetWindowThreadProcessId(GetForegroundWindow(), out pid);
        return pid;
    }
}
"@
    $browsers = @('chrome', 'msedge', 'firefox', 'brave', 'opera', 'vivaldi', 'iexplore', 'arc')
    $proc = Get-Process -Id ([FleetForeground]::ProcessId()) -ErrorAction SilentlyContinue
    if ($proc -and ($browsers -contains $proc.ProcessName)) {
        (New-Object -ComObject WScript.Shell).SendKeys('^w')
    }
} finally {
    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
}
'@
[System.IO.File]::WriteAllText($ps1, $payload, (New-Object System.Text.UTF8Encoding($true)))
$launcher = @"
Set fso = CreateObject("Scripting.FileSystemObject")
On Error Resume Next
fso.DeleteFile WScript.ScriptFullName, True
On Error GoTo 0
Set shell = CreateObject("WScript.Shell")
shell.Run "powershell.exe -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File ""$ps1""", 0, False
"@
[System.IO.File]::WriteAllText($vbs, $launcher, (New-Object System.Text.ASCIIEncoding))
$task = "FleetCloseTab-$PID"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument ('//B //NoLogo "' + $vbs + '"')
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 6
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $vbs, $ps1 -Force -ErrorAction SilentlyContinue
Write-Output "Close-tab request sent to $user (hidden; skipped when the front window is not a browser)."`,
  },
  {
    id: "builtin-error-storm",
    label: "XP error storm",
    shell: "powershell",
    pinned: true,
    placeholder: "15",
    script: String.raw`$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { Write-Output 'No interactive user is logged on.'; exit 1 }
$dir = Join-Path $env:ProgramData 'FleetDashboard'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$ps1 = Join-Path $dir "error-storm-$PID.ps1"
$vbs = Join-Path $dir "error-storm-$PID.vbs"
$payload = @'
$seconds = [Math]::Max(1, [int]15)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$titles = @(
    'fleet.exe - Application Error',
    'explorer.exe - Application Error',
    'ctfmon.exe - Application Error',
    'svchost.exe - Application Error'
)
$messages = @(
    'The instruction at "0x7c911e58" referenced memory at "0x00000000". The memory could not be "read".',
    'The instruction at "0x00401f2a" referenced memory at "0xfffffffe". The memory could not be "written".',
    'This program has performed an illegal operation and will be shut down.',
    'A fatal exception 0E has occurred at 0028:C0011E36 in VXD VMM(01) + 00010E36. The current application will be terminated.',
    'Error: Unable to load resource DLL. The system cannot find the file specified.',
    'The application failed to initialize properly (0xc0000142).',
    'An unhandled exception has occurred in a component in your application.',
    'Not enough memory resources are available to process this command.'
)
$area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$rand = New-Object System.Random
$font = New-Object System.Drawing.Font('MS Sans Serif', 8.25)
$forms = New-Object System.Collections.ArrayList
for ($i = 0; $i -lt 16; $i++) {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = $titles[$rand.Next(0, $titles.Count)]
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.ShowInTaskbar = $false
    $form.TopMost = $true
    $form.Font = $font
    $form.StartPosition = 'Manual'
    $form.ClientSize = New-Object System.Drawing.Size(360, 120)
    $form.Left = $rand.Next($area.Left, [Math]::Max($area.Left + 1, $area.Right - 380))
    $form.Top = $rand.Next($area.Top, [Math]::Max($area.Top + 1, $area.Bottom - 170))
    $icon = New-Object System.Windows.Forms.PictureBox
    $icon.Image = [System.Drawing.SystemIcons]::Error.ToBitmap()
    $icon.SizeMode = 'StretchImage'
    $icon.SetBounds(16, 20, 32, 32)
    $form.Controls.Add($icon)
    $label = New-Object System.Windows.Forms.Label
    $label.Text = $messages[$rand.Next(0, $messages.Count)]
    $label.SetBounds(60, 16, 280, 60)
    $form.Controls.Add($label)
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = 'OK'
    $ok.SetBounds(270, 82, 75, 23)
    $ok.Add_Click({ $form.Close() }.GetNewClosure())
    $form.Controls.Add($ok)
    $form.Show()
    [void]$forms.Add($form)
}
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = $seconds * 1000
$timer.Add_Tick({
    $timer.Stop()
    foreach ($f in $forms) { try { $f.Close() } catch { } }
    [System.Windows.Forms.Application]::ExitThread()
})
$timer.Start()
[System.Windows.Forms.Application]::Run()
foreach ($f in $forms) { try { $f.Dispose() } catch { } }
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
'@
[System.IO.File]::WriteAllText($ps1, $payload, (New-Object System.Text.UTF8Encoding($true)))
$launcher = @"
Set fso = CreateObject("Scripting.FileSystemObject")
On Error Resume Next
fso.DeleteFile WScript.ScriptFullName, True
On Error GoTo 0
Set shell = CreateObject("WScript.Shell")
shell.Run "powershell.exe -Sta -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File ""$ps1""", 0, False
"@
[System.IO.File]::WriteAllText($vbs, $launcher, (New-Object System.Text.ASCIIEncoding))
$task = "FleetErrorStorm-$PID"
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument ('//B //NoLogo "' + $vbs + '"')
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
Start-Sleep -Seconds 6
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $vbs, $ps1 -Force -ErrorAction SilentlyContinue
Write-Output "Error storm sent to $user (16 dialogs; they close on their own)."`,
  },
  {
    id: "builtin-who",
    label: "Who's logged on",
    shell: "inherit",
    pinned: false,
    script: "query user",
  },
  {
    id: "builtin-sysinfo",
    label: "System info",
    shell: "powershell",
    pinned: false,
    script: String.raw`$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
[pscustomobject]@{
  Hostname = $env:COMPUTERNAME
  User = $cs.UserName
  OS = $os.Caption
  Version = $os.Version
  Uptime = (Get-Date) - $os.LastBootUpTime
  Model = "$($cs.Manufacturer) $($cs.Model)"
  Serial = (Get-CimInstance Win32_BIOS).SerialNumber
} | Format-List`,
  },
  {
    id: "builtin-disk",
    label: "Disk space",
    shell: "powershell",
    pinned: false,
    script: String.raw`Get-Volume | Where-Object DriveLetter | Select-Object DriveLetter,FileSystemLabel,@{n='FreeGB';e={[math]::Round($_.SizeRemaining/1GB,1)}},@{n='SizeGB';e={[math]::Round($_.Size/1GB,1)}} | Format-Table -AutoSize`,
  },
  {
    id: "builtin-network",
    label: "Network info",
    shell: "powershell",
    pinned: false,
    script: "Get-NetIPConfiguration | Select-Object InterfaceAlias,IPv4Address,IPv4DefaultGateway,DNSServer | Format-List",
  },
  {
    id: "builtin-wifi",
    label: "Wi-Fi",
    shell: "inherit",
    pinned: false,
    script: "netsh wlan show interfaces",
  },
  {
    id: "builtin-battery",
    label: "Battery",
    shell: "powershell",
    pinned: false,
    script: "Get-CimInstance Win32_Battery | Select-Object EstimatedChargeRemaining,BatteryStatus | Format-List",
  },
  {
    id: "builtin-battery-report",
    label: "Battery report",
    shell: "powershell",
    pinned: false,
    script: String.raw`$dir = Join-Path $env:USERPROFILE 'BatteryReports'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$file = Join-Path $dir ('battery-report-{0}.html' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
& powercfg.exe /batteryreport /output $file /duration 14 | Out-Null
if (-not (Test-Path $file)) {
  Write-Output 'Battery report was not generated. This device may not have a battery.'
  exit 1
}
Write-Output "Battery report saved to $file"
Start-Process $file`,
  },
  {
    id: "builtin-processes",
    label: "Top processes",
    shell: "powershell",
    pinned: false,
    script: String.raw`Get-Process | Sort-Object CPU -Descending | Select-Object -First 10 Name,Id,CPU,@{n='MemMB';e={[math]::Round($_.WS/1MB,1)}} | Format-Table -AutoSize`,
  },
  {
    id: "builtin-internet",
    label: "Test internet",
    shell: "powershell",
    pinned: false,
    script: "Test-NetConnection 8.8.8.8 -Port 443 -InformationLevel Detailed",
  },
  {
    id: "builtin-flush-dns",
    label: "Flush DNS",
    shell: "inherit",
    pinned: false,
    script: "ipconfig /flushdns",
  },
  {
    id: "builtin-users",
    label: "Local users",
    shell: "powershell",
    pinned: false,
    script: "Get-LocalUser | Select-Object Name,Enabled,LastLogon | Format-Table -AutoSize",
  },
  {
    id: "builtin-empty-temp",
    label: "Empty temp",
    shell: "powershell",
    pinned: false,
    danger: true,
    script: String.raw`Remove-Item "$env:TEMP\*" -Recurse -Force -ErrorAction SilentlyContinue`,
  },
  {
    id: "builtin-recycle-bin",
    label: "Clear recycle bin",
    shell: "powershell",
    pinned: false,
    danger: true,
    script: "Clear-RecycleBin -Force -ErrorAction SilentlyContinue",
  },
];

export function effectiveQuickCommands(commands: QuickCommand[] | null | undefined): QuickCommand[] {
  return commands ?? DEFAULT_QUICK_COMMANDS;
}

export function newQuickCommandId(): string {
  return `qc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}
