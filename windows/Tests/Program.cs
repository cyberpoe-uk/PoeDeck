using PoeDeck.Core;

var directory = Path.Combine(Path.GetTempPath(), $"poedeck-tests-{Guid.NewGuid():N}");
try
{
    var original = new SettingsStore(directory);
    Check(original.Load() == new SettingsRead(new()), "Missing settings load defaults");

    var changed = new MainDeckSettings(10, false);
    original.Save(changed);
    var afterUpgrade = new SettingsStore(directory);
    Check(afterUpgrade.Load().Settings == changed, "Settings survive reopening the same user directory");

    afterUpgrade.Save(new(19, true));
    Check(original.Load().Settings == new MainDeckSettings(), "Unsupported intervals use defaults");
    Check(Directory.EnumerateFiles(directory).Count() == 1, "Atomic saves remove staging files");

    File.WriteAllText(Path.Combine(directory, "MainDeck.json"), "{bad json");
    Check(original.Load() is { Settings.RefreshSeconds: 3, Warning: not null }, "Malformed settings recover with a warning");

    var previous = new CpuTimes(100, 200, 100);
    Check(new CpuTimes(150, 275, 125).UtilizationSince(previous) == 50, "CPU excludes kernel idle time");
    Check(previous.UtilizationSince(previous) is null, "CPU requires a time delta");
    Check(new CpuTimes(1, 2, 3).UtilizationSince(previous) is null, "CPU handles counter resets");
    Check(new CpuTimes(100, 200, 301).UtilizationSince(previous) == 100, "CPU reports full utilisation");
    Console.WriteLine("9 portable Main deck checks passed.");
}
finally
{
    if (Directory.Exists(directory))
        Directory.Delete(directory, recursive: true);
}

static void Check(bool condition, string description)
{
    if (!condition)
        throw new InvalidOperationException(description);
}
