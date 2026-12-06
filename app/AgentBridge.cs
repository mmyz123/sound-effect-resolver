using System;
using System.IO;
using System.Text.Json;
using System.Windows.Threading;

namespace SfxConsole;

/// <summary>
/// Temp-file channel shared with scripts/launch_ui.py: the launcher writes a
/// command (with an increasing sequence number), this side polls and applies it,
/// and publishes its pid so a second launch reuses this window.
/// </summary>
public sealed class AgentBridge : IDisposable
{
    private static readonly string StatePath =
        Path.Combine(Path.GetTempPath(), "sfx_console_state.json");

    private static readonly string CmdPath =
        Path.Combine(Path.GetTempPath(), "sfx_console_cmd.json");

    private readonly DispatcherTimer _timer;
    private readonly Action<string, string?> _apply;
    private readonly Action _quit;
    private int _seenSeq;

    public AgentBridge(Action<string, string?> apply, Action quit)
    {
        _apply = apply;
        _quit = quit;
        _seenSeq = ReadCmdSeq();

        _timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(700) };
        _timer.Tick += (_, _) => Poll();
        _timer.Start();

        PublishState();
    }

    private static int ReadCmdSeq()
    {
        try
        {
            if (!File.Exists(CmdPath)) return 0;
            using var doc = JsonDocument.Parse(File.ReadAllText(CmdPath));
            return doc.RootElement.TryGetProperty("seq", out var seq)
                ? seq.GetInt32()
                : 0;
        }
        catch
        {
            return 0;
        }
    }

    private void Poll()
    {
        try
        {
            if (!File.Exists(CmdPath)) return;
            using var doc = JsonDocument.Parse(File.ReadAllText(CmdPath));
            var root = doc.RootElement;

            int seq = root.TryGetProperty("seq", out var s) ? s.GetInt32() : 0;
            if (seq <= _seenSeq) return;
            _seenSeq = seq;

            string tab = root.TryGetProperty("tab", out var t) ? t.GetString() ?? "" : "";
            string? select = root.TryGetProperty("select", out var sel)
                ? sel.GetString()
                : null;

            if (tab == "__quit__")
            {
                _quit();
                return;
            }
            _apply(tab, select);
        }
        catch
        {
            // A malformed command file must never take the UI down.
        }
    }

    private void PublishState()
    {
        try
        {
            var payload = JsonSerializer.Serialize(new
            {
                pid = Environment.ProcessId,
                started = DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
                root = AppState.Current.Root,
            });
            File.WriteAllText(StatePath, payload);
        }
        catch { /* best effort */ }
    }

    public void Dispose()
    {
        _timer.Stop();
        try
        {
            if (!File.Exists(StatePath)) return;
            using var doc = JsonDocument.Parse(File.ReadAllText(StatePath));
            if (doc.RootElement.TryGetProperty("pid", out var pid) &&
                pid.GetInt32() == Environment.ProcessId)
            {
                File.Delete(StatePath);
            }
        }
        catch { /* best effort */ }
    }
}
