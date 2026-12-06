using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using SfxConsole.Audio;
using SfxConsole.Controls;

namespace SfxConsole.Views;

/// <summary>Sound library: searchable list of real clips and procedural designs.</summary>
public sealed class LibraryPage : UserControl, IRefreshable, ISelectable
{
    private readonly List<SoundRow> _all = new();
    private readonly ListBox _list = new();
    private readonly TextBox _search = new();
    private readonly TextBlock _countText = new();
    private readonly TextBlock _detailTitle = new();
    private readonly WrapPanel _chipRow = new() { Orientation = Orientation.Horizontal };
    private readonly TextBlock _detailMeta = new();
    private readonly WaveformView _wave = new();
    private readonly TextBlock _note = new();
    private readonly Button _playButton;
    private readonly Button _renderButton;
    private readonly Button _revealButton;

    private SoundRow? _selected;

    public LibraryPage()
    {
        _detailTitle.FontSize = 20;
        _detailTitle.FontWeight = FontWeights.SemiBold;
        _detailTitle.TextWrapping = TextWrapping.Wrap;
        _detailTitle.Text = "未选择音效";

        _detailMeta.FontSize = 11.5;
        _detailMeta.Foreground = Ui.Res("TextMuted");
        _detailMeta.TextWrapping = TextWrapping.Wrap;
        _detailMeta.LineHeight = 19;
        _detailMeta.Margin = new Thickness(0, 10, 0, 12);

        _note.FontSize = 11.5;
        _note.Foreground = Ui.Res("TextMuted");
        _note.TextWrapping = TextWrapping.Wrap;

        _playButton = MakeButton("▶  播放", primary: true, OnPlay);
        _renderButton = MakeButton("渲染并试听", primary: false, OnRender);
        _revealButton = MakeButton("在文件夹中显示", primary: false, OnReveal);
        _playButton.IsEnabled = false;
        _renderButton.IsEnabled = false;
        _revealButton.IsEnabled = false;

        Content = BuildLayout();
        Load();
    }

    public void Refresh() => Load();

    private static Button MakeButton(string text, bool primary, RoutedEventHandler handler)
    {
        var button = new Button
        {
            Content = text,
            Style = (Style)Application.Current.Resources[
                primary ? "PrimaryButton" : "SoftButton"],
            Margin = new Thickness(0, 0, 8, 0),
        };
        button.Click += handler;
        return button;
    }

    private UIElement BuildLayout()
    {
        var root = new Grid();
        root.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(452) });
        root.ColumnDefinitions.Add(new ColumnDefinition());

        // ---- list card ----
        var listStack = new StackPanel();

        var head = new Grid { Margin = new Thickness(0, 0, 0, 10) };
        head.ColumnDefinitions.Add(new ColumnDefinition());
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        head.Children.Add(Ui.Text("音效资产", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold));
        _countText.FontSize = 11.5;
        _countText.Foreground = Ui.Res("TextMuted");
        _countText.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(_countText, 1);
        head.Children.Add(_countText);
        listStack.Children.Add(head);

        _search.Height = 32;
        _search.Padding = new Thickness(9, 0, 9, 0);
        _search.FontSize = 12.5;
        _search.BorderBrush = Ui.Res("Border");
        _search.BorderThickness = new Thickness(1);
        _search.Background = Ui.Res("SurfaceAlt");
        _search.VerticalContentAlignment = VerticalAlignment.Center;
        _search.Margin = new Thickness(0, 0, 0, 10);
        _search.TextChanged += (_, _) => ApplyFilter(_search.Text);
        listStack.Children.Add(Placeholder(_search, "搜索音效 id、标签或描述"));

        _list.BorderThickness = new Thickness(0);
        _list.Background = Brushes.Transparent;
        _list.SelectionChanged += OnSelectionChanged;
        _list.ItemTemplate = BuildRowTemplate();
        _list.ItemContainerStyle = BuildRowStyle();
        listStack.Children.Add(_list);

        var listCard = Ui.Card(listStack, new Thickness(14));
        Grid.SetColumn(listCard, 0);
        root.Children.Add(listCard);

        // ---- detail card ----
        _wave.Height = 196;
        _wave.MinHeight = 196;

        var controls = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Margin = new Thickness(0, 14, 0, 0),
        };
        controls.Children.Add(_playButton);
        controls.Children.Add(MakeButton("停止", primary: false, OnStop));
        controls.Children.Add(_renderButton);
        controls.Children.Add(_revealButton);

        var noteWrap = new Border { Margin = new Thickness(0, 10, 0, 0), Child = _note };

        var detailStack = new StackPanel();
        detailStack.Children.Add(_detailTitle);
        detailStack.Children.Add(new Border { Margin = new Thickness(0, 8, 0, 0), Child = _chipRow });
        detailStack.Children.Add(_detailMeta);
        detailStack.Children.Add(new Border
        {
            CornerRadius = new CornerRadius(9),
            Height = 196,
            Child = _wave,
        });
        detailStack.Children.Add(controls);
        detailStack.Children.Add(noteWrap);

        var detailCard = Ui.Card(detailStack);
        Grid.SetColumn(detailCard, 1);
        detailCard.Margin = new Thickness(12, 0, 0, 0);
        root.Children.Add(detailCard);

        return root;
    }

    private static DataTemplate BuildRowTemplate()
    {
        var grid = new FrameworkElementFactory(typeof(Grid));
        grid.SetValue(FrameworkElement.MarginProperty, new Thickness(0, 6, 0, 6));

        var cols = new[]
        {
            new FrameworkElementFactory(typeof(ColumnDefinition)),
            new FrameworkElementFactory(typeof(ColumnDefinition)),
            new FrameworkElementFactory(typeof(ColumnDefinition)),
        };
        cols[1].SetValue(ColumnDefinition.WidthProperty, GridLength.Auto);
        cols[2].SetValue(ColumnDefinition.WidthProperty, GridLength.Auto);
        foreach (var c in cols)
        {
            var holder = new FrameworkElementFactory(typeof(Grid));
            // ColumnDefinition is not a UIElement; add via a helper below instead.
        }

        // Simpler: use a DockPanel with right-docked meta.
        var dock = new FrameworkElementFactory(typeof(DockPanel));
        dock.SetValue(FrameworkElement.MarginProperty, new Thickness(0, 6, 0, 6));

        var kind = new FrameworkElementFactory(typeof(Border));
        kind.SetValue(DockPanel.DockProperty, Dock.Right);
        kind.SetValue(FrameworkElement.MarginProperty, new Thickness(8, 0, 0, 0));
        kind.SetValue(Border.BackgroundProperty, Ui.Res("SurfaceAlt"));
        kind.SetValue(Border.CornerRadiusProperty, new CornerRadius(4));
        kind.SetValue(Border.PaddingProperty, new Thickness(6, 1, 6, 1));
        var kindText = new FrameworkElementFactory(typeof(TextBlock));
        kindText.SetValue(TextBlock.TextProperty,
            new System.Windows.Data.Binding("Kind"));
        kindText.SetValue(TextBlock.FontSizeProperty, 10.5);
        kindText.SetValue(TextBlock.ForegroundProperty, Ui.Res("TextMuted"));
        kindText.SetValue(TextBlock.VerticalAlignmentProperty, VerticalAlignment.Center);
        kind.AppendChild(kindText);

        var dur = new FrameworkElementFactory(typeof(TextBlock));
        dur.SetValue(DockPanel.DockProperty, Dock.Right);
        dur.SetValue(TextBlock.TextProperty, new System.Windows.Data.Binding("DurationLabel"));
        dur.SetValue(TextBlock.FontSizeProperty, 11.5);
        dur.SetValue(TextBlock.WidthProperty, 64.0);
        dur.SetValue(TextBlock.TextAlignmentProperty, TextAlignment.Right);
        dur.SetValue(TextBlock.ForegroundProperty, Ui.Res("TextMuted"));
        dur.SetValue(TextBlock.VerticalAlignmentProperty, VerticalAlignment.Center);

        var id = new FrameworkElementFactory(typeof(TextBlock));
        id.SetValue(TextBlock.TextProperty, new System.Windows.Data.Binding("Id"));
        id.SetValue(TextBlock.FontSizeProperty, 13.0);
        id.SetValue(TextBlock.TextTrimmingProperty, TextTrimming.CharacterEllipsis);
        id.SetValue(TextBlock.VerticalAlignmentProperty, VerticalAlignment.Center);

        dock.AppendChild(kind);
        dock.AppendChild(dur);
        dock.AppendChild(id);

        return new DataTemplate { VisualTree = dock };
    }

    private static Style BuildRowStyle()
    {
        var style = new Style(typeof(ListBoxItem));
        style.Setters.Add(new Setter(Control.PaddingProperty, new Thickness(8, 0, 8, 0)));
        style.Setters.Add(new Setter(Control.HorizontalContentAlignmentProperty,
            HorizontalAlignment.Stretch));
        style.Setters.Add(new Setter(FrameworkElement.MarginProperty, new Thickness(0, 1, 0, 1)));
        return style;
    }

    /// <summary>Grey hint text that disappears once the user types.</summary>
    private static UIElement Placeholder(TextBox box, string hint)
    {
        var layer = new Grid { Margin = new Thickness(0, 0, 0, 10) };
        var label = new TextBlock
        {
            Text = hint,
            FontSize = 12.5,
            Foreground = Ui.Res("TextMuted"),
            Margin = new Thickness(11, 0, 0, 0),
            VerticalAlignment = VerticalAlignment.Center,
            IsHitTestVisible = false,
        };
        box.Margin = new Thickness(0);
        box.TextChanged += (_, _) =>
            label.Visibility = string.IsNullOrEmpty(box.Text)
                ? Visibility.Visible : Visibility.Collapsed;

        layer.Children.Add(box);
        layer.Children.Add(label);
        return layer;
    }

    private void Load()
    {
        var state = AppState.Current;
        _all.Clear();
        _all.AddRange(state.Library);
        ApplyFilter(_search.Text);
    }

    private void ApplyFilter(string query)
    {
        var q = (query ?? "").Trim().ToLowerInvariant();
        var visible = _all.Where(row =>
            q.Length == 0 ||
            row.Id.ToLowerInvariant().Contains(q) ||
            row.Tags.ToLowerInvariant().Contains(q) ||
            row.Prompt.ToLowerInvariant().Contains(q)).ToList();

        _list.ItemsSource = null;
        _list.ItemsSource = visible;
        _countText.Text = $"{visible.Count} / {_all.Count} 条";

        if (visible.Count > 0 && _selected is null)
        {
            _list.SelectedIndex = 0;
            if (_list.SelectedItem is not SoundRow)
            {
                ShowRow(visible[0]);
            }
        }
    }

    private void OnSelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_list.SelectedItem is SoundRow row)
        {
            ShowRow(row);
        }
    }

    private void ShowRow(SoundRow row)
    {
        _selected = row;
        _detailTitle.Text = row.Id;

        _chipRow.Children.Clear();
        _chipRow.Children.Add(Ui.Chip(row.Kind, accent: row.IsLibrary));
        if (!string.IsNullOrEmpty(row.License))
        {
            _chipRow.Children.Add(Ui.Chip("许可 " + row.License));
        }

        var lines = new List<string>();
        if (!string.IsNullOrEmpty(row.Prompt)) lines.Add(row.Prompt);
        if (!string.IsNullOrEmpty(row.Tags)) lines.Add("标签：" + row.Tags);
        _detailMeta.Text = string.Join("\n", lines);

        if (row.HasFile)
        {
            _wave.SetPlaceholder("选择一条音效查看波形");
            _wave.SetWave(WaveReader.Read(row.FilePath));
            _note.Text = $"来源：{row.Source}\n文件：{row.FilePath}";
            _playButton.IsEnabled = true;
            _renderButton.IsEnabled = false;
            _revealButton.IsEnabled = true;
        }
        else
        {
            _wave.SetPlaceholder("程序化目录条目 · 渲染后可查看波形");
            _wave.Clear();
            _note.Text = "程序化目录（纯代码资产，无实体文件）。\n" +
                         "点「渲染并试听」会调用 scripts/procedural_bank.py 渲染到临时目录，" +
                         "不会写入 library/。";
            _playButton.IsEnabled = false;
            _renderButton.IsEnabled = true;
            _revealButton.IsEnabled = false;
        }
    }

    /// <summary>Select a sound by id (exact, then prefix, then substring).</summary>
    public void Select(string key)
    {
        if (string.IsNullOrWhiteSpace(key)) return;
        var low = key.Trim().ToLowerInvariant();

        var row = _all.FirstOrDefault(r => r.Id.ToLowerInvariant() == low)
                  ?? _all.FirstOrDefault(r => r.Id.ToLowerInvariant().StartsWith(low))
                  ?? _all.FirstOrDefault(r => r.Id.ToLowerInvariant().Contains(low));
        if (row is null) return;

        if (!_list.Items.Contains(row))
        {
            _search.Text = "";
            ApplyFilter("");
        }
        _list.SelectedItem = row;
        _list.ScrollIntoView(row);
        ShowRow(row);
    }

    private void OnPlay(object sender, RoutedEventArgs e)
    {
        if (_selected is { HasFile: true })
        {
            Player.Play(_selected.FilePath);
            _note.Text = "播放中：" + _selected.FilePath;
        }
    }

    private void OnStop(object sender, RoutedEventArgs e)
    {
        Player.Stop();
        _note.Text = "已停止";
    }

    private void OnReveal(object sender, RoutedEventArgs e)
    {
        if (_selected is { HasFile: true })
        {
            Player.RevealInExplorer(_selected.FilePath);
        }
    }

    private async void OnRender(object sender, RoutedEventArgs e)
    {
        if (_selected is not { IsLibrary: false } row)
        {
            return;
        }

        _renderButton.IsEnabled = false;
        _note.Text = $"渲染中：{row.Id} …";

        var root = AppState.Current.Root;
        var script = Path.Combine(root, "scripts", "procedural_bank.py");
        var outDir = Path.Combine(Path.GetTempPath(), "sfx_console_render");
        Directory.CreateDirectory(outDir);
        var outFile = Path.Combine(outDir, row.Id + ".wav");

        var (ok, detail) = await PythonRunner.RunAsync(
            script, $"render-one {row.Id} --out \"{outFile}\"");

        _renderButton.IsEnabled = true;

        if (!ok || !File.Exists(outFile))
        {
            _note.Text = "渲染失败：" + detail;
            return;
        }

        _wave.SetPlaceholder("选择一条音效查看波形");
        _wave.SetWave(WaveReader.Read(outFile));
        _note.Text = "已渲染（临时文件，不写入 library/）：\n" + outFile;
        Player.Play(outFile);
    }
}

/// <summary>Runs a project script with whichever Python has the project deps.</summary>
public static class PythonRunner
{
    public static async Task<(bool Ok, string Output)> RunAsync(string script, string args)
    {
        var candidates = new List<(string Exe, string Prefix)>();
        var env = Environment.GetEnvironmentVariable("SFX_PYTHON");
        if (!string.IsNullOrWhiteSpace(env)) candidates.Add((env, ""));
        candidates.Add(("python", ""));
        candidates.Add(("py", "-3"));

        string last = "未找到可用的 Python 解释器";
        foreach (var (exe, prefix) in candidates)
        {
            try
            {
                var psi = new System.Diagnostics.ProcessStartInfo(exe)
                {
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    WorkingDirectory = AppState.Current.Root,
                };
                if (!string.IsNullOrEmpty(prefix)) psi.ArgumentList.Add(prefix);
                psi.ArgumentList.Add(script);
                foreach (var a in SplitArgs(args)) psi.ArgumentList.Add(a);

                using var proc = System.Diagnostics.Process.Start(psi);
                if (proc is null)
                {
                    last = "无法启动 " + exe;
                    continue;
                }
                var stdoutTask = proc.StandardOutput.ReadToEndAsync();
                var stderrTask = proc.StandardError.ReadToEndAsync();
                await proc.WaitForExitAsync();
                var stdout = await stdoutTask;
                var stderr = await stderrTask;

                if (proc.ExitCode == 0) return (true, stdout.Trim());
                last = string.IsNullOrWhiteSpace(stderr) ? stdout.Trim() : stderr.Trim();
            }
            catch (Exception ex)
            {
                last = ex.Message;
            }
        }
        return (false, last);
    }

    private static IEnumerable<string> SplitArgs(string args)
    {
        var current = new System.Text.StringBuilder();
        bool inQuotes = false;
        foreach (var ch in args)
        {
            if (ch == '"') { inQuotes = !inQuotes; continue; }
            if (ch == ' ' && !inQuotes)
            {
                if (current.Length > 0) { yield return current.ToString(); current.Clear(); }
                continue;
            }
            current.Append(ch);
        }
        if (current.Length > 0) yield return current.ToString();
    }
}
