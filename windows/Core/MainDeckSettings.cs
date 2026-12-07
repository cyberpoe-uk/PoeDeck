using System.Text.Json;

namespace PoeDeck.Core;

public sealed record MainDeckSettings(int RefreshSeconds = 3, bool ShowClockSeconds = true)
{
    public static IReadOnlyList<int> RefreshOptions { get; } = Array.AsReadOnly(new[] { 2, 3, 5, 10, 30 });

    public MainDeckSettings Normalize() =>
        RefreshOptions.Contains(RefreshSeconds) ? this : this with { RefreshSeconds = 3 };
}

public sealed record SettingsRead(MainDeckSettings Settings, string? Warning = null);

public sealed class SettingsStore(string directory)
{
    private readonly string path = Path.Combine(directory, "MainDeck.json");
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web) { WriteIndented = true };

    public SettingsRead Load()
    {
        try
        {
            using var stream = File.OpenRead(path);
            var settings = JsonSerializer.Deserialize<MainDeckSettings>(stream, JsonOptions);
            return settings is null
                ? new(new(), "Deck settings are empty. Defaults are in use.")
                : new(settings.Normalize());
        }
        catch (FileNotFoundException) { return new(new()); }
        catch (DirectoryNotFoundException) { return new(new()); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            return new(new(), "Deck settings could not be read. Defaults are in use.");
        }
    }

    public void Save(MainDeckSettings settings)
    {
        Directory.CreateDirectory(directory);
        var temporary = Path.Combine(directory, $".main-deck-{Guid.NewGuid():N}.tmp");
        try
        {
            using (var stream = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(stream, settings.Normalize(), JsonOptions);
                stream.Flush(flushToDisk: true);
            }
            File.Move(temporary, path, overwrite: true);
        }
        finally
        {
            File.Delete(temporary);
        }
    }
}
