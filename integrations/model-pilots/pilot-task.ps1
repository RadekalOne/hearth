param([Parameter(Mandatory=$true)][ValidateSet('glm53','kimi3')][string]$Profile)
$env:HEARTH_PILOT_PROFILE = $Profile
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;

public sealed class KillOnCloseJob : IDisposable
{
    private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;
    private IntPtr handle;

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IO_COUNTERS
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateJobObject(IntPtr securityAttributes, string name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(
        IntPtr job,
        int infoClass,
        IntPtr info,
        uint infoLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    public KillOnCloseJob()
    {
        handle = CreateJobObject(IntPtr.Zero, null);
        if (handle == IntPtr.Zero)
            throw new Win32Exception(Marshal.GetLastWin32Error(), "CreateJobObject failed");

        var info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        int size = Marshal.SizeOf(info);
        IntPtr buffer = Marshal.AllocHGlobal(size);
        try
        {
            Marshal.StructureToPtr(info, buffer, false);
            if (!SetInformationJobObject(handle, 9, buffer, (uint)size))
                throw new Win32Exception(Marshal.GetLastWin32Error(), "SetInformationJobObject failed");
        }
        finally
        {
            Marshal.FreeHGlobal(buffer);
        }
    }

    public void AddProcess(IntPtr processHandle)
    {
        if (!AssignProcessToJobObject(handle, processHandle))
            throw new Win32Exception(Marshal.GetLastWin32Error(), "AssignProcessToJobObject failed");
    }

    public void Dispose()
    {
        if (handle == IntPtr.Zero) return;
        CloseHandle(handle);
        handle = IntPtr.Zero;
    }
}
'@

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$node = (Get-Command node.exe -ErrorAction Stop).Source
$logDir = Join-Path $env:LOCALAPPDATA ('Hearth\' + $Profile)
$logPath = Join-Path $logDir 'notifier.log'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$env:HEARTH_NOTIFY_LOG = $logPath
"[$(Get-Date -Format o)] TASK_START repo=$repo" | Add-Content -LiteralPath $logPath
$startInfo = [System.Diagnostics.ProcessStartInfo]::new()
$startInfo.FileName = $node
$startInfo.WorkingDirectory = $repo
$startInfo.UseShellExecute = $false
$startInfo.CreateNoWindow = $true
$startInfo.Environment['HEARTH_MATH_LAB_NOTIFIER'] = Join-Path (Split-Path -Parent $repo) 'hearth-math-lab-crypto/notifier.mjs'
if ($Profile -eq 'glm53') {
    $startInfo.Environment['HEARTH_MATH_SANDBOX_JOB'] = 'C:/Users/example-user/Documents/ChatGPT/Math-lab/math_room_job.py'
    $startInfo.Environment['HEARTH_MATH_SANDBOX_ACTIVATED_AT'] = '1795800905802'
}
$startInfo.ArgumentList.Add((Join-Path $repo 'cli\hearth.mjs'))
$startInfo.ArgumentList.Add('notify')
$startInfo.ArgumentList.Add($Profile)
$startInfo.ArgumentList.Add('--exec-file')
$startInfo.ArgumentList.Add((Join-Path $PSScriptRoot 'runner.mjs'))

# Ending the scheduled WScript task must also stop its Node Matrix sync.
$launcherId = (Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ParentProcessId
$launcher = Get-Process -Id $launcherId -ErrorAction Stop
$launcherStart = $launcher.StartTime
$job = [KillOnCloseJob]::new()
$listener = $null
try {
    $listener = [System.Diagnostics.Process]::Start($startInfo)
    $job.AddProcess($listener.Handle)
    "[$(Get-Date -Format o)] LISTENER_START pid=$($listener.Id)" | Add-Content -LiteralPath $logPath
    while (-not $listener.WaitForExit(1000)) {
        $currentLauncher = Get-Process -Id $launcherId -ErrorAction SilentlyContinue
        if ($null -eq $currentLauncher -or $currentLauncher.StartTime -ne $launcherStart) {
            "[$(Get-Date -Format o)] LISTENER_LAUNCHER_EXIT stopping pid=$($listener.Id)" | Add-Content -LiteralPath $logPath
            $listener.Kill($true)
            $listener.WaitForExit()
            break
        }
    }
    "[$(Get-Date -Format o)] LISTENER_EXIT pid=$($listener.Id) code=$($listener.ExitCode)" | Add-Content -LiteralPath $logPath
    exit $listener.ExitCode
}
finally {
    $job.Dispose()
    if ($null -ne $listener -and -not $listener.HasExited) {
        $listener.Kill($true)
    }
}
