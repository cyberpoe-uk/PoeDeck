using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using PoeDeck.Core;
using Windows.Graphics;

namespace PoeDeck.Windows;

public sealed partial class MainWindow : Window
{
    private readonly SettingsStore store = new(Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PoeDeck", "Windows"));
    private readonly CancellationTokenSource lifetime = new();
    private readonly SystemReadings readings = new();
    private readonly DispatcherQueueTimer clockTimer;
    private MainDeckSettings settings = new();
    private bool initialized;
    private bool? wideLayout;

    public MainWindow()
    {
        InitializeComponent();
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "PoeDeck.ico"));
        AppWindow.Resize(new SizeInt32(1120, 760));

        var loaded = store.Load();
        settings = loaded.Settings;
        SettingsNotice.Text = loaded.Warning ?? "";
        foreach (var interval in MainDeckSettings.RefreshOptions)
            RefreshOptions.Items.Add(new ComboBoxItem { Content = $"{interval} seconds", Tag = interval });
        RefreshOptions.SelectedIndex = MainDeckSettings.RefreshOptions.ToList().IndexOf(settings.RefreshSeconds);
        SecondsSetting.IsOn = settings.ShowClockSeconds;
        initialized = true;

        clockTimer = DispatcherQueue.CreateTimer();
        clockTimer.Interval = TimeSpan.FromSeconds(1);
        clockTimer.Tick += (_, _) => RenderClock();
        clockTimer.Start();
        RenderClock();

        Closed += (_, _) =>
        {
            lifetime.Cancel();
            clockTimer.Stop();
        };
        _ = Refresh(SystemReadings.ReadSystem, RenderSystem, () => Device.Text = "System reading unavailable", repeat: false);
        _ = Refresh(readings.ReadPerformance, RenderPerformance, () => RenderPerformance(new(null, "CPU unavailable", null, "Memory unavailable")));
        _ = Refresh(SystemReadings.ReadConnectivity, RenderNetwork, () => RenderNetwork(new("Network reading unavailable", "")));
        _ = Refresh(SystemReadings.ReadPower, RenderPower, () => RenderPower(new("Power reading unavailable", "")));
    }

    private async Task Refresh<T>(Func<T> read, Action<T> render, Action unavailable, bool repeat = true)
    {
        var cancellation = lifetime.Token;
        do
        {
            try
            {
                var value = await Task.Run(read, cancellation);
                if (cancellation.IsCancellationRequested)
                    return;
                render(value);
            }
            catch (OperationCanceledException) when (cancellation.IsCancellationRequested)
            {
                return;
            }
            catch (Exception ex) when (ex is not OutOfMemoryException)
            {
                if (cancellation.IsCancellationRequested)
                    return;
                unavailable();
            }

            if (!repeat)
                return;
            try
            {
                await Task.Delay(TimeSpan.FromSeconds(settings.RefreshSeconds), cancellation);
            }
            catch (OperationCanceledException) when (cancellation.IsCancellationRequested)
            {
                return;
            }
        } while (!cancellation.IsCancellationRequested);
    }

    private void RenderClock()
    {
        var now = DateTime.Now;
        Clock.Text = now.ToString(settings.ShowClockSeconds ? "T" : "t", CultureInfo.CurrentCulture);
        Today.Text = now.ToString("ddd, d MMM", CultureInfo.CurrentCulture);
    }

    private void RenderSystem(SystemSnapshot value)
    {
        Device.Text = value.Device;
        OperatingSystem.Text = value.Version;
        Processor.Text = value.Processor;
        Architecture.Text = $"{value.Cores} · {value.Architecture}";
    }

    private void RenderPerformance(PerformanceSnapshot value)
    {
        CpuValue.Text = value.CpuText;
        CpuMeter.Visibility = value.Cpu.HasValue ? Visibility.Visible : Visibility.Collapsed;
        CpuMeter.Value = value.Cpu ?? 0;
        MemoryValue.Text = value.MemoryText;
        MemoryMeter.Visibility = value.Memory.HasValue ? Visibility.Visible : Visibility.Collapsed;
        MemoryMeter.Value = value.Memory ?? 0;
    }

    private void RenderNetwork(ConnectivitySnapshot value)
    {
        NetworkValue.Text = value.Status;
        NetworkDetail.Text = value.Detail;
    }

    private void RenderPower(PowerSnapshot value)
    {
        PowerValue.Text = value.Status;
        PowerDetail.Text = value.Detail;
    }

    private void ArrangeDeck(object sender, SizeChangedEventArgs args)
    {
        var wide = args.NewSize.Width >= 845;
        if (wide == wideLayout)
            return;
        wideLayout = wide;
        FirstColumn.Width = wide ? new GridLength(190) : new GridLength(1, GridUnitType.Star);
        SecondColumn.Width = wide ? new GridLength(1, GridUnitType.Star) : new GridLength(0);
        ThirdColumn.Width = SecondColumn.Width;
        Deck.ColumnSpacing = wide ? 14 : 0;
        Grid.SetRowSpan(ShortcutsCard, wide ? 2 : 1);
        Place(SystemCard, wide ? 0 : 1, wide ? 1 : 0);
        Place(PerformanceCard, wide ? 0 : 2, wide ? 2 : 0);
        Place(NetworkCard, wide ? 1 : 3, wide ? 1 : 0);
        Place(PowerCard, wide ? 1 : 4, wide ? 2 : 0);
    }

    private static void Place(FrameworkElement element, int row, int column)
    {
        Grid.SetRow(element, row);
        Grid.SetColumn(element, column);
    }

    private void ChangeRefreshInterval(object sender, SelectionChangedEventArgs args)
    {
        if (initialized && RefreshOptions.SelectedItem is ComboBoxItem { Tag: int seconds })
            SaveSettings(settings with { RefreshSeconds = seconds });
    }

    private void ChangeClockSeconds(object sender, RoutedEventArgs args)
    {
        if (initialized)
        {
            SaveSettings(settings with { ShowClockSeconds = SecondsSetting.IsOn });
            RenderClock();
        }
    }

    private void SaveSettings(MainDeckSettings value)
    {
        settings = value;
        try
        {
            store.Save(settings);
            SettingsNotice.Text = "";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            SettingsNotice.Text = "This change is active for this session. Windows could not save it.";
        }
    }

    private async void LaunchShortcut(object sender, RoutedEventArgs args)
    {
        if (sender is not Button { Tag: string action } button)
            return;

        var (target, status) = action switch
        {
            "Explorer" => (Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe"), ShortcutNotice),
            "Notepad" => (Path.Combine(Environment.SystemDirectory, "notepad.exe"), ShortcutNotice),
            "Calculator" => ("calculator:", ShortcutNotice),
            "TaskManager" => (Path.Combine(Environment.SystemDirectory, "taskmgr.exe"), ShortcutNotice),
            "Settings" => ("ms-settings:", ShortcutNotice),
            "Updates" => ("ms-settings:windowsupdate", SystemNotice),
            "Network" => ("ms-settings:network-status", NetworkNotice),
            "Power" => ("ms-settings:powersleep", PowerNotice),
            _ => (string.Empty, ShortcutNotice)
        };
        if (target.Length == 0)
            return;

        button.IsEnabled = false;
        status.Text = "";
        try
        {
            await Task.Run(() =>
            {
                using var process = Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });
            });
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException or UnauthorizedAccessException)
        {
            if (!lifetime.IsCancellationRequested)
                status.Text = "Windows could not open this shortcut.";
        }
        finally
        {
            if (!lifetime.IsCancellationRequested)
                button.IsEnabled = true;
        }
    }
}
