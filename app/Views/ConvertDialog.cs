using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using SfxConsole.Audio;

namespace SfxConsole.Views;

/// <summary>Builds the command line handed to scripts/convert_format.py.
/// Kept separate from the window so the argument order stays testable.</summary>
public static class ConvertCommand
{
    /// <summary>--ffmpeg is a GLOBAL option, so it must precede the subcommand.</summary>
    private static string Ff(string ffmpeg) =>
        string.IsNullOrWhiteSpace(ffmpeg) ? "" : "--ffmpeg \"" + ffmpeg + "\" ";

    public static string ListArgs(string ffmpeg) => Ff(ffmpeg) + "list --json";

    public static string ConvertArgs(string ffmpeg, string src, string to, string outFile) =>
        string.Join(" ", new[]
        {
            Ff(ffmpeg).TrimEnd(),
            "convert", "\"" + src + "\"",
            "--to", to,
            "--out", "\"" + outFile + "\"",
            "--overwrite",
        }.Where(p => p.Length > 0));
}

/// <summary>Ask for one target format and convert the selected clip.
/// Only the format is chosen here; every other parameter uses engine defaults
/// and the result lands in ~/sfx-converted, never inside the repository.</summary>
public sealed class ConvertDialog : Window
{
    public sealed class FormatInfo
    {
        public string Ext { get; set; } = "";
        public string Category { get; set; } = "";
        public string Note { get; set; } = "";
        public bool Available { get; set; }
        public string Display => Ext + "  ·  " + Note;
    }

    private readonly string _sourcePath;
    private readonly string _sourceLabel;
    private readonly ComboBox _formats = new();
    private readonly TextBlock _status = new();
    private readonly Button _convertButton;
    private readonly Button _playButton;
    private readonly Button _revealButton;
    private string? _output;

    public ConvertDialog(string sourcePath, string sourceLabel)
    {
        _sourcePath = sourcePath;
        _sourceLabel = sourceLabel;

        Title = "转换格式";
        Width = 520;
        SizeToContent = SizeToContent.Height;
        ResizeMode = ResizeMode.NoResize;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        Background = Ui.Res("Surface");
        FontFamily = (FontFamily)Application.Current.Resources["UiFont"];

        _status.FontSize = 12;
        _status.Foreground = Ui.Res("TextMuted");
        _status.TextWrapping = TextWrapping.Wrap;
        _status.LineHeight = 19;
        _status.Text = "选择目标格式后开始转换";

        _convertButton = Button("开始转换", primary: true, OnConvert);
        _playButton = Button("试听", primary: false, OnPlay);
        _revealButton = Button("打开所在文件夹", primary: false, OnReveal);
        _convertButton.IsEnabled = false;
        _playButton.IsEnabled = false;
        _revealButton.IsEnabled = false;

        Content = BuildLayout();
        Loaded += async (_, _) => await LoadFormatsAsync();
    }

    private static Button Button(string text, bool primary, RoutedEventHandler handler)
    {
        var button = new Button
        {
            Content = text,
            Style = (Style)Application.Current.Resources[
                primary ? "PrimaryButton" : "SoftButton"],
            Margin = new Thickness(0, 0, 8, 0),
            MinWidth = primary ? 104 : 0,
        };
        button.Click += handler;
        return button;
    }

    private UIElement BuildLayout()
    {
        var root = new StackPanel { Margin = new Thickness(22, 20, 22, 20) };

        root.Children.Add(Ui.Text("转换格式", 18, Ui.Res("TextPrimary"),
            FontWeights.SemiBold));

        var ext = Path.GetExtension(_sourcePath).TrimStart('.').ToUpperInvariant();
        var file = new StackPanel { Margin = new Thickness(0, 8, 0, 0) };
        file.Children.Add(Ui.Text(_sourceLabel, 13, Ui.Res("TextPrimary")));
        var meta = Ui.Text("当前格式 " + ext, 11.5, Ui.Res("TextMuted"));
        meta.Margin = new Thickness(0, 3, 0, 0);
        file.Children.Add(meta);
        root.Children.Add(file);

        var pickLabel = Ui.Text("转换为", 12.5, Ui.Res("TextSecondary"));
        pickLabel.Margin = new Thickness(0, 16, 0, 6);
        root.Children.Add(pickLabel);

        _formats.Height = 30;
        _formats.FontSize = 12.5;
        _formats.VerticalContentAlignment = VerticalAlignment.Center;
        _formats.DisplayMemberPath = "Display";
        _formats.SelectionChanged += (_, _) => UpdateHint();
        root.Children.Add(_formats);

        var hint = Ui.Text("输出到 ~/sfx-converted/，同名文件直接覆盖。", 11,
            Ui.Res("TextMuted"));
        hint.Margin = new Thickness(0, 7, 0, 0);
        root.Children.Add(hint);

        var buttons = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Margin = new Thickness(0, 18, 0, 0),
        };
        buttons.Children.Add(_convertButton);
        buttons.Children.Add(_playButton);
        buttons.Children.Add(_revealButton);
        var close = Button("关闭", primary: false, (_, _) => Close());
        close.Margin = new Thickness(0);
        buttons.Children.Add(close);
        root.Children.Add(buttons);

        var statusWrap = new Border { Margin = new Thickness(0, 14, 0, 0), Child = _status };
        root.Children.Add(statusWrap);

        return root;
    }

    private async Task LoadFormatsAsync()
    {
        var script = Path.Combine(AppState.Current.Root, "scripts", "convert_format.py");
        var (ok, output) = await PythonRunner.RunAsync(
            script, ConvertCommand.ListArgs(AppState.Current.FfmpegPath));
        if (!ok)
        {
            _status.Foreground = Ui.Res("Danger");
            _status.Text = "格式清单加载失败：" + output;
            return;
        }

        try
        {
            using var doc = JsonDocument.Parse(output);
            if (!doc.RootElement.TryGetProperty("formats", out var map) ||
                map.ValueKind != JsonValueKind.Object)
            {
                _status.Text = "格式清单为空";
                return;
            }

            var available = new List<FormatInfo>();
            foreach (var property in map.EnumerateObject())
            {
                var v = property.Value;
                bool usable = v.TryGetProperty("available", out var a) &&
                              a.ValueKind == JsonValueKind.True;
                if (!usable) continue;
                available.Add(new FormatInfo
                {
                    Ext = property.Name,
                    Category = Get(v, "category"),
                    Note = Get(v, "note"),
                    Available = true,
                });
            }
            available.Sort((a, b) => string.Compare(a.Ext, b.Ext,
                StringComparison.OrdinalIgnoreCase));
            if (available.Count == 0)
            {
                _status.Text = "本机没有可用的编码格式";
                return;
            }

            foreach (var f in available) _formats.Items.Add(f);

            var current = Path.GetExtension(_sourcePath).TrimStart('.');
            var preferred = available.FirstOrDefault(f =>
                                f.Ext.Equals("mp3", StringComparison.OrdinalIgnoreCase))
                            ?? available.FirstOrDefault(f =>
                                !f.Ext.Equals(current, StringComparison.OrdinalIgnoreCase))
                            ?? available[0];
            _formats.SelectedItem = preferred;
            _convertButton.IsEnabled = true;
            UpdateHint();
        }
        catch (Exception ex)
        {
            _status.Foreground = Ui.Res("Danger");
            _status.Text = "格式清单解析失败：" + ex.Message;
        }
    }

    private static string Get(JsonElement obj, string name) =>
        obj.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() ?? "" : "";

    private void UpdateHint()
    {
        if (_formats.SelectedItem is not FormatInfo format) return;
        _status.Foreground = Ui.Res("TextMuted");
        _status.Text = "将输出 " + SuggestOutput(format.Ext);
    }

    private string SuggestOutput(string ext)
    {
        var dir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
            "sfx-converted");
        return Path.Combine(dir, Path.GetFileNameWithoutExtension(_sourceLabel) + "." + ext);
    }

    private async void OnConvert(object sender, RoutedEventArgs e)
    {
        if (_formats.SelectedItem is not FormatInfo format) return;

        _convertButton.IsEnabled = false;
        _status.Foreground = Ui.Res("TextMuted");
        _status.Text = "转换中：" + format.Ext + " …";

        var target = SuggestOutput(format.Ext);
        var script = Path.Combine(AppState.Current.Root, "scripts", "convert_format.py");
        var args = ConvertCommand.ConvertArgs(
            AppState.Current.FfmpegPath, _sourcePath, format.Ext, target);

        var (ok, output) = await PythonRunner.RunAsync(script, args);
        _convertButton.IsEnabled = true;

        if (!ok)
        {
            _status.Foreground = Ui.Res("Danger");
            _status.Text = "转换失败：" + output;
            return;
        }

        try
        {
            using var doc = JsonDocument.Parse(output);
            if (doc.RootElement.TryGetProperty("files", out var files) &&
                files.ValueKind == JsonValueKind.Array && files.GetArrayLength() > 0)
            {
                _output = Get(files[0], "dst");
            }
        }
        catch
        {
            _output = target;
        }

        if (string.IsNullOrEmpty(_output) || !File.Exists(_output))
        {
            _status.Foreground = Ui.Res("Danger");
            _status.Text = "转换未产出文件：" + output;
            return;
        }

        var size = new FileInfo(_output).Length / 1024.0;
        _status.Foreground = Ui.Res("Ok");
        _status.Text = $"✓ 转换完成 · {format.Ext.ToUpperInvariant()} · {size:0.0} KB\n{_output}";
        _playButton.IsEnabled = true;
        _revealButton.IsEnabled = true;
    }

    private void OnPlay(object sender, RoutedEventArgs e)
    {
        if (_output is not null && File.Exists(_output))
        {
            Player.Play(_output);
            _status.Text += "\n播放中…";
        }
    }

    private void OnReveal(object sender, RoutedEventArgs e)
    {
        if (_output is not null) Player.RevealInExplorer(_output);
    }
}
