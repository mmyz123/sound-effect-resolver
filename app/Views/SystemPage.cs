using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using SfxConsole.Audio;

namespace SfxConsole.Views;

/// <summary>System info: scale, environment, self-check commands, project path.</summary>
public sealed class SystemPage : UserControl, IRefreshable
{
    private readonly WrapPanel _stats = new() { Orientation = Orientation.Horizontal };
    private readonly StackPanel _env = new();
    private readonly TextBlock _rootText = new();

    public SystemPage()
    {
        _rootText.FontSize = 11.5;
        _rootText.Foreground = Ui.Res("TextMuted");
        _rootText.TextWrapping = TextWrapping.Wrap;
        _rootText.Text = AppState.Current.Root;

        Content = Ui.Scroll(BuildLayout());
        Load();
    }

    public void Refresh() => Load();

    private UIElement BuildLayout()
    {
        var stack = new StackPanel();

        // ---- scale ----
        var scaleCard = new Border
        {
            Style = (Style)Application.Current.Resources["Card"],
            Margin = new Thickness(0, 0, 0, 12),
            Child = new StackPanel
            {
                Children =
                {
                    Ui.Text("规模", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold),
                    new Border { Margin = new Thickness(0, 10, 0, 0), Child = _stats },
                },
            },
        };
        stack.Children.Add(scaleCard);

        // ---- environment ----
        var envCard = new Border
        {
            Style = (Style)Application.Current.Resources["Card"],
            Margin = new Thickness(0, 0, 0, 12),
            Child = new StackPanel
            {
                Children =
                {
                    Ui.Text("环境", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold),
                    new Border { Margin = new Thickness(0, 10, 0, 0), Child = _env },
                },
            },
        };
        stack.Children.Add(envCard);

        // ---- self check ----
        var cmdBlock = new Border
        {
            Background = Ui.Res("SurfaceAlt"),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(14, 12, 14, 12),
            Child = new TextBlock
            {
                FontFamily = new FontFamily("Consolas"),
                FontSize = 11.5,
                LineHeight = 19,
                Foreground = Ui.Res("TextSecondary"),
                Text = "python scripts/project_check.py\npython scripts/smoke_test.py",
            },
        };
        var checkHint = Ui.Text(
            "点右上角「自检」按钮运行一致性检查，结果会弹窗显示。",
            11.5, Ui.Res("TextMuted"), null, wrap: true);
        checkHint.Margin = new Thickness(0, 0, 0, 10);

        var checkCard = new Border
        {
            Style = (Style)Application.Current.Resources["Card"],
            Margin = new Thickness(0, 0, 0, 12),
            Child = new StackPanel
            {
                Children =
                {
                    Ui.Text("自检", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold),
                    new Border { Margin = new Thickness(0, 8, 0, 0), Child = checkHint },
                    cmdBlock,
                },
            },
        };
        stack.Children.Add(checkCard);

        // ---- project location ----
        var openButton = new Button
        {
            Content = "打开项目文件夹",
            Style = (Style)Application.Current.Resources["SoftButton"],
            HorizontalAlignment = HorizontalAlignment.Left,
            Margin = new Thickness(0, 10, 0, 0),
        };
        openButton.Click += (_, _) => Player.OpenFolder(AppState.Current.Root);

        var pathCard = new Border
        {
            Style = (Style)Application.Current.Resources["Card"],
            Child = new StackPanel
            {
                Children =
                {
                    Ui.Text("项目位置", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold),
                    new Border { Margin = new Thickness(0, 8, 0, 0), Child = _rootText },
                    openButton,
                },
            },
        };
        stack.Children.Add(pathCard);

        return stack;
    }

    private void Load()
    {
        var state = AppState.Current;
        var stats = state.Catalog.Stats;

        _stats.Children.Clear();
        AddStat("MCP 工具", stats.McpTools.ToString());
        AddStat("CLI 路由", stats.CliRoutes.ToString());
        AddStat("回归检查", stats.RegressionChecks.ToString());
        AddStat("一致性检查", stats.ConsistencyChecks.ToString());
        AddStat("程序化设计", stats.ProceduralDesigns.ToString());
        AddStat("库内音频", state.LibraryClipCount.ToString());
        AddStat("生成产物", state.Specs.Count.ToString());
        AddStat("功能域", state.Catalog.Domains.Count.ToString());

        _env.Children.Clear();
        AddEnv("应用运行时", ".NET " + Environment.Version);
        AddEnv("UI 框架", "WPF (software rendered)");
        AddEnv("ffmpeg", string.IsNullOrEmpty(state.FfmpegPath) ? "未找到" : "已找到");
        AddEnv("数据源", state.Root);
    }

    private void AddStat(string label, string value)
    {
        var stack = new StackPanel();
        stack.Children.Add(Ui.Text(value, 22, Ui.Res("TextPrimary"), FontWeights.Bold));
        stack.Children.Add(Ui.Text(label, 11.5, Ui.Res("TextMuted")));

        _stats.Children.Add(new Border
        {
            Background = Ui.Res("SurfaceAlt"),
            CornerRadius = new CornerRadius(9),
            Padding = new Thickness(14, 10, 14, 10),
            Margin = new Thickness(0, 0, 10, 10),
            Width = 132,
            Child = stack,
        });
    }

    private void AddEnv(string label, string value)
    {
        var row = new Grid { Margin = new Thickness(0, 0, 0, 6) };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(96) });
        row.ColumnDefinitions.Add(new ColumnDefinition());

        var l = Ui.Text(label, 11.5, Ui.Res("TextMuted"));
        l.VerticalAlignment = VerticalAlignment.Top;
        Grid.SetColumn(l, 0);

        var v = Ui.Text(value, 11.5, Ui.Res("TextSecondary"), null, wrap: true);
        v.VerticalAlignment = VerticalAlignment.Top;
        Grid.SetColumn(v, 1);

        row.Children.Add(l);
        row.Children.Add(v);
        _env.Children.Add(row);
    }
}
