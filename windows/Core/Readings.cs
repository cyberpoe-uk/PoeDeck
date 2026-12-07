namespace PoeDeck.Core;

public readonly record struct CpuTimes(ulong Idle, ulong Kernel, ulong User)
{
    public double? UtilizationSince(CpuTimes previous)
    {
        if (Idle < previous.Idle || Kernel < previous.Kernel || User < previous.User)
            return null;

        var total = (double)(Kernel - previous.Kernel) + (User - previous.User);
        if (total == 0)
            return null;

        // GetSystemTimes includes idle time in the kernel counter.
        return Math.Clamp((total - (Idle - previous.Idle)) * 100 / total, 0, 100);
    }
}

public static class ReadingFormat
{
    public static string Capacity(ulong bytes) => $"{bytes / 1073741824d:0.0} GiB";
}
