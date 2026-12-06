using System;
using System.IO;
using System.Windows;
using System.Windows.Threading;

namespace SfxConsole;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        // This machine's GPU composition renders D3D surfaces blank, so force
        // WPF onto the software rasteriser. Costs nothing noticeable for a UI
        // this size and guarantees the window is actually visible.
        System.Windows.Media.RenderOptions.ProcessRenderMode =
            System.Windows.Interop.RenderMode.SoftwareOnly;

        DispatcherUnhandledException += OnDispatcherException;
        base.OnStartup(e);
    }

    private void OnDispatcherException(object sender, DispatcherUnhandledExceptionEventArgs e)
    {
        Log(e.Exception);
        e.Handled = true;
    }

    public static void Log(Exception? ex)
    {
        if (ex is null) return;
        try
        {
            var path = Path.Combine(Path.GetTempPath(), "sfx_console_crash.log");
            File.AppendAllText(path,
                $"[{DateTime.Now:HH:mm:ss}] {ex.GetType().Name}: {ex.Message}\n{ex.StackTrace}\n\n");
        }
        catch { /* logging must never throw */ }
    }
}
