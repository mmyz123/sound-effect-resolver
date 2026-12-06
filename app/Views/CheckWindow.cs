using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace SfxConsole.Views;

/// <summary>
/// Runs project_check.py and shows its per-item PASS/FAIL report.
/// The check itself lives in Python; this window only drives and renders it.
/// </summary>
public sealed class CheckWindow : Window
{
    private readonly TextBlock _status = new();
    private readonly ProgressBar _bar = new() { IsIndeterminate = true, Height = 4 };
    private readonly StackPanel _rows = new();

    public CheckWindow()
    {
        Title = "一致性自检";
        Width = 620;
        Height = 560;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        Background = (Brush)Application.Current.Resources["AppBg"];
        FontFamily = (FontFamily)Application.Current.Resources["UiFont"];

        _status.FontSize = 12;
        _status.Foreground = (Brush)Application.Current.Resources["TextMuted"];
        _status.Text = "正在运行自检…";
        _status.Margin = new Thickness(0, 0, 0, 10);

        var scroll = new ScrollViewer
        {
            Content = _rows,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
        };

        var root = new Grid { Margin = new Thickness(20) };
        root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        root.RowDefinitions.Add(new RowDefinition());

        root.Children.Add(_status);
        Grid.SetRow(_bar, 1);
        _bar.Margin = new Thickness(0, 0, 0, 12);
        root.Children.Add(_bar);
        Grid.SetRow(scroll, 2);
        root.Children.Add(scroll);

        Content = root;
        Loaded += async (_, _) => await RunAsync();
    }

    private async System.Threading.Tasks.Task RunAsync()
    {
        var root = AppState.Current.Root;
        var script = System.IO.Path.Combine(root, "scripts", "project_check.py");
        if (!System.IO.File.Exists(script))
        {
            _status.Text = "找不到 scripts/project_check.py，项目根目录是：" + root;
            _bar.Visibility = Visibility.Collapsed;
            return;
        }

        var (_, output) = await PythonRunner.RunAsync(script, "");
        _bar.Visibility = Visibility.Collapsed;
        _rows.Children.Clear();

        bool allPass = true;
        int pass = 0, fail = 0;

        foreach (var raw in output.Split('\n'))
        {
            var line = raw.TrimEnd();
            if (!line.StartsWith("[PASS]") && !line.StartsWith("[FAIL]"))
            {
                continue;
            }
            bool isPass = line.StartsWith("[PASS]");
            if (isPass) pass++; else { fail++; allPass = false; }

            var row = new Grid { Margin = new Thickness(0, 0, 0, 5) };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(56) });
            row.ColumnDefinitions.Add(new ColumnDefinition());

            var badge = new Border
            {
                Background = (Brush)Application.Current.Resources[
                    isPass ? "OkSoft" : "DangerSoft"],
                CornerRadius = new CornerRadius(4),
                Padding = new Thickness(6, 1, 6, 1),
                HorizontalAlignment = HorizontalAlignment.Left,
                VerticalAlignment = VerticalAlignment.Top,
                Child = new TextBlock
                {
                    Text = isPass ? "PASS" : "FAIL",
                    FontSize = 10,
                    FontWeight = FontWeights.Bold,
                    Foreground = (Brush)Application.Current.Resources[
                        isPass ? "Ok" : "Danger"],
                },
            };
            Grid.SetColumn(badge, 0);

            var text = new TextBlock
            {
                Text = line.Substring(6).Trim(),
                FontSize = 12,
                TextWrapping = TextWrapping.Wrap,
                Foreground = (Brush)Application.Current.Resources["TextSecondary"],
            };
            Grid.SetColumn(text, 1);

            row.Children.Add(badge);
            row.Children.Add(text);
            _rows.Children.Add(row);
        }

        if (_rows.Children.Count == 0)
        {
            _status.Text = "自检未产生逐项输出：" + output.Trim();
            return;
        }

        _status.Text = allPass
            ? $"全部通过 · {pass} 项"
            : $"{pass} 项通过，{fail} 项失败";
        _status.Foreground = (Brush)Application.Current.Resources[
            allPass ? "Ok" : "Danger"];
    }
}
