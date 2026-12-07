using Microsoft.UI.Xaml;

namespace PoeDeck.Windows;

public partial class App : Application
{
    private const string InstanceMutex = @"Local\PoeDeck.Windows.MainDeck";
    private Mutex? instance;
    private MainWindow? window;

    public App() => InitializeComponent();

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        instance = new Mutex(initiallyOwned: true, InstanceMutex, out var firstInstance);
        if (!firstInstance)
        {
            instance.Dispose();
            Exit();
            return;
        }

        window = new MainWindow();
        window.Closed += (_, _) =>
        {
            instance.ReleaseMutex();
            instance.Dispose();
        };
        window.Activate();
    }
}
