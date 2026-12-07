using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Linq;
using SfxConsole.Views;

namespace SfxConsole;

public partial class MainWindow : Window
{
    /// <summary>Rail entry built from plain Borders: no control template, so it
    /// renders identically under software rasterisation.</summary>
    private sealed class NavEntry
    {
        public required string Tag { get; init; }
        public required Border Root { get; init; }
        public required TextBlock Label { get; init; }
    }

    private readonly List<NavEntry> _nav = new();
    private string _currentTab = "overview";
    private AgentBridge? _bridge;
    private string? _pendingSelect;

    private static readonly (string Tag, string Label, string Subtitle)[] Tabs =
    {
        ("overview", "功能总览", "10 个功能域 · 库优先 / 生成兜底 / 全程可测量"),
        ("library", "音效库", "真实音效资产与程序化设计目录，可搜索、试听"),
        ("specs", "生成产物", "specs_output/ 下的合成与交付产物，可就地转换格式"),
        ("system", "系统信息", "规模、依赖、自检命令与项目位置"),
    };

    public MainWindow()
    {
        InitializeComponent();
        BuildNav();

        var args = Environment.GetCommandLineArgs();
        int i = Array.IndexOf(args, "--tab");
        var start = i >= 0 && i + 1 < args.Length ? args[i + 1] : "overview";
        Navigate(start);

        _bridge = new AgentBridge(ApplyRequest, Close);

    }

    private void BuildNav()
    {
        foreach (var (tag, label, _) in Tabs)
        {
            var labelBlock = new TextBlock
            {
                Text = label,
                FontSize = 13,
                VerticalAlignment = VerticalAlignment.Center,
                Foreground = Ui.Res("TextPrimary"),
            };

            var content = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Margin = new Thickness(12, 9, 12, 9),
            };
            content.Children.Add(labelBlock);

            var border = new Border
            {
                Child = content,
                CornerRadius = new CornerRadius(8),
                Background = Brushes.Transparent,
                Margin = new Thickness(0, 1, 0, 1),
                Cursor = Cursors.Hand,
                Tag = tag,
            };

            var entry = new NavEntry { Tag = tag, Root = border, Label = labelBlock };
            border.MouseLeftButtonUp += (_, _) => Navigate(tag);
            border.MouseEnter += (_, _) =>
            {
                if (tag != _currentTab) border.Background = Ui.Res("RailHover");
            };
            border.MouseLeave += (_, _) =>
            {
                if (tag != _currentTab) border.Background = Brushes.Transparent;
            };

            _nav.Add(entry);
            NavPanel.Children.Add(border);
        }
    }

    private void Navigate(string tag)
    {
        _currentTab = tag;

        PageHost.Content = tag switch
        {
            "library" => new LibraryPage(),
            "specs" => new SpecsPage(),
            "system" => new SystemPage(),
            _ => new OverviewPage(),
        };

        var accent = Ui.Res("Brand");
        var soft = Ui.Res("BrandSoft");
        var primary = Ui.Res("TextPrimary");

        foreach (var entry in _nav)
        {
            bool active = entry.Tag == tag;
            entry.Root.Background = active ? soft : Brushes.Transparent;
            entry.Label.Foreground = active ? accent : primary;
            entry.Label.FontWeight = active ? FontWeights.SemiBold : FontWeights.Normal;
        }

        foreach (var (t, label, subtitle) in Tabs)
        {
            if (t != tag) continue;
            PageTitle.Text = label;
            PageSubtitle.Text = subtitle;
        }

        if (_pendingSelect is not null && PageHost.Content is ISelectable sel)
        {
            sel.Select(_pendingSelect);
            _pendingSelect = null;
        }

        var stats = AppState.Current.Catalog.Stats;
        StatChip.Text =
            $"{stats.McpTools} 工具 · {stats.CliRoutes} 路由 · {stats.RegressionChecks} 回归";
    }

    /// <summary>Apply a request from scripts/launch_ui.py (tab and/or selection).</summary>
    private void ApplyRequest(string tab, string? select)
    {
        var target = string.IsNullOrWhiteSpace(tab) ? _currentTab : tab;
        if (!Tabs.Any(x => x.Tag == target))
        {
            target = string.IsNullOrWhiteSpace(select) ? "overview" : "library";
        }

        Activate();
        Topmost = true;
        Topmost = false;

        // Set the pending selection BEFORE navigating: Navigate() builds the
        // page and applies it, so assigning afterwards would be too late.
        _pendingSelect = string.IsNullOrWhiteSpace(select) ? null : select;
        Navigate(target);
        _pendingSelect = null;
    }

    private void OnRefreshClick(object sender, RoutedEventArgs e)
    {
        AppState.Current.Reload();
        if (PageHost.Content is IRefreshable page)
        {
            page.Refresh();
        }
        else
        {
            Navigate(_currentTab);
        }
    }

    private void OnCheckClick(object sender, RoutedEventArgs e)
    {
        new CheckWindow { Owner = this }.ShowDialog();
    }

    protected override void OnClosed(EventArgs e)
    {
        _bridge?.Dispose();
        base.OnClosed(e);
    }
}
