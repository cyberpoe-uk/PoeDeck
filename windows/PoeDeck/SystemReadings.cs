using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using PoeDeck.Core;

namespace PoeDeck.Windows;

internal sealed class SystemReadings
{
    private CpuTimes? previousCpu;

    public static SystemSnapshot ReadSystem()
    {
        string? processor = null;
        try
        {
            using var key = Registry.LocalMachine.OpenSubKey(@"HARDWARE\DESCRIPTION\System\CentralProcessor\0");
            processor = (key?.GetValue("ProcessorNameString") as string)?.Trim();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.Security.SecurityException) { }

        var os = Environment.OSVersion.Version;
        return new(Environment.MachineName, $"Windows 11 · Build {os.Build:N0}",
            string.IsNullOrWhiteSpace(processor) ? "Processor model unavailable" : processor,
            $"{Environment.ProcessorCount} logical processors", RuntimeInformation.OSArchitecture.ToString());
    }

    public PerformanceSnapshot ReadPerformance()
    {
        double? cpu = null;
        var cpuStatus = "CPU reading unavailable";
        if (GetSystemTimes(out var idle, out var kernel, out var user))
        {
            var current = new CpuTimes(idle.Ticks, kernel.Ticks, user.Ticks);
            cpu = previousCpu is { } previous ? current.UtilizationSince(previous) : null;
            previousCpu = current;
            cpuStatus = cpu.HasValue ? $"{cpu:0}% in use" : "Collecting CPU samples…";
        }
        else
        {
            previousCpu = null;
        }

        var memory = new MemoryStatus { Length = (uint)Marshal.SizeOf<MemoryStatus>() };
        var hasMemory = GlobalMemoryStatusEx(ref memory) && memory.TotalPhysical > 0;
        return new(cpu, cpuStatus,
            hasMemory ? Math.Min(memory.MemoryLoad, 100) : null,
            hasMemory ? $"{ReadingFormat.Capacity(memory.TotalPhysical - Math.Min(memory.TotalPhysical, memory.AvailablePhysical))} / {ReadingFormat.Capacity(memory.TotalPhysical)}"
                      : "Memory reading unavailable");
    }

    public static ConnectivitySnapshot ReadConnectivity()
    {
        var connected = NetworkInterface.GetAllNetworkInterfaces()
            .Where(adapter => adapter.OperationalStatus == OperationalStatus.Up)
            .Where(adapter => adapter.NetworkInterfaceType is NetworkInterfaceType.Wireless80211
                                                             or NetworkInterfaceType.Ethernet
                                                             or NetworkInterfaceType.GigabitEthernet)
            .OrderBy(adapter => adapter.NetworkInterfaceType == NetworkInterfaceType.Wireless80211 ? 0 : 1)
            .ToArray();
        if (connected.Length == 0)
            return new("No active Wi-Fi or Ethernet adapter", "Check your network in Windows Settings.");

        var adapter = connected[0];
        var type = adapter.NetworkInterfaceType == NetworkInterfaceType.Wireless80211 ? "Wi-Fi" : "Ethernet";
        return new($"{type} adapter active", adapter.Name);
    }

    public static PowerSnapshot ReadPower()
    {
        if (!GetSystemPowerStatus(out var status))
            return new("Power reading unavailable", string.Empty);

        var source = status.AcLineStatus switch
        {
            0 => "On battery",
            1 => "Plugged in",
            _ => "Power source unknown"
        };
        var battery = status.BatteryFlag switch
        {
            255 => "Battery status unavailable",
            var flags when (flags & 128) != 0 => "No battery detected",
            var flags when status.BatteryLifePercent <= 100 =>
                (flags & 8) != 0 ? $"{status.BatteryLifePercent}% · Charging" : $"{status.BatteryLifePercent}% remaining",
            _ => "Battery percentage unavailable"
        };
        return new(source, battery);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct FileTime
    {
        public uint Low;
        public uint High;
        public readonly ulong Ticks => ((ulong)High << 32) | Low;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatus
    {
        public uint Length;
        public uint MemoryLoad;
        public ulong TotalPhysical;
        public ulong AvailablePhysical;
        public ulong TotalPageFile;
        public ulong AvailablePageFile;
        public ulong TotalVirtual;
        public ulong AvailableVirtual;
        public ulong AvailableExtendedVirtual;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PowerStatus
    {
        public byte AcLineStatus;
        public byte BatteryFlag;
        public byte BatteryLifePercent;
        public byte SystemStatusFlag;
        public uint BatteryLifeTime;
        public uint BatteryFullLifeTime;
    }

    [DllImport("kernel32.dll", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetSystemTimes(out FileTime idle, out FileTime kernel, out FileTime user);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GlobalMemoryStatusEx(ref MemoryStatus status);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetSystemPowerStatus(out PowerStatus status);
}

internal sealed record SystemSnapshot(string Device, string Version, string Processor, string Cores, string Architecture);
internal sealed record PerformanceSnapshot(double? Cpu, string CpuText, double? Memory, string MemoryText);
internal sealed record ConnectivitySnapshot(string Status, string Detail);
internal sealed record PowerSnapshot(string Status, string Detail);
