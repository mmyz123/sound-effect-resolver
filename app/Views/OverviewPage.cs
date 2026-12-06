using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using SfxConsole;

namespace SfxConsole.Views;

/// <summary>
/// Feature overview: KPI cards, a responsive domain grid, and a detail pane.
/// Cards are built in code so the column count can follow the window width.
/// </summary>
public sealed class OverviewPage : UserControl, IRefreshable
{
    private readonly Grid _kpiPanel = new();
    private readonly List<Border> _kpiCards = new();
    private readonly WrapPanel _domainPanel = new() { Orientation = Orientation.Horizontal };
    private readonly StackPanel _detailBody = new();
    private readonly TextBlock _detailTitle = new();
    private readonly Border _detailBadge;
    private readonly TextBlock _detailBadgeText = new();
    private readonly TextBlock _detailSummary = new() { TextWrapping = TextWrapping.Wrap };
    private readonly StackPanel _highlightList = new();
    private readonly TextBlock _scriptText = new()
    {
        FontFamily = new FontFamily("Consolas"),
        FontSize = 11.5,
        TextWrapping = TextWrapping.Wrap,
        LineHeight = 19,
        Foreground = Ui.Res("TextSecondary"),
    };

    private readonly Dictionary<string, Border> _cards = new();
    private FeatureDomain? _selected;

    public OverviewPage()
    {
        _detailTitle.FontSize = 19;
        _detailTitle.FontWeight = FontWeights.SemiBold;
        _detailTitle.TextWrapping = TextWrapping.Wrap;
        _detailTitle.Text = "选择一个功能域";

        _detailBadgeText.FontSize = 11;
        _detailBadgeText.FontWeight = FontWeights.SemiBold;
        _detailBadgeText.Foreground = Ui.Res("Brand");
        _detailBadge = new Border
        {
            Background = Ui.Res("BrandSoft"),
            CornerRadius = new CornerRadius(5),
            Padding = new Thickness(8, 2, 8, 2),
            HorizontalAlignment = HorizontalAlignment.Left,
            Margin = new Thickness(0, 8, 0, 0),
            Child = _detailBadgeText,
        };

        _detailSummary.FontSize = 12.5;
        _detailSummary.LineHeight = 20;
        _detailSummary.Foreground = Ui.Res("TextSecondary");
        _detailSummary.Margin = new Thickness(0, 10, 0, 0);

        Content = BuildLayout();
        Load();

        // Column count depends on the available width, so re-run on resize.
        _kpiPanel.SizeChanged += (_, _) => LayoutKpis();
    }

    public void Refresh() => Load();

    private UIElement BuildLayout()
    {
        var root = new Grid();
        root.ColumnDefinitions.Add(new ColumnDefinition());
        root.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var left = new StackPanel { Margin = new Thickness(0, 0, 14, 0) };
        _kpiPanel.Margin = new Thickness(0, 0, 0, 20);
        left.Children.Add(_kpiPanel);

        var gridHeader = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Margin = new Thickness(0, 0, 0, 10),
        };
        gridHeader.Children.Add(Ui.Text("功能域", 14, Ui.Res("TextPrimary"),
            FontWeights.SemiBold));
        var hint = Ui.Text("点击查看亮点与脚本", 11.5, Ui.Res("TextMuted"));
        hint.Margin = new Thickness(8, 0, 0, 0);
        gridHeader.Children.Add(hint);
        left.Children.Add(gridHeader);
        left.Children.Add(_domainPanel);

        root.Children.Add(Ui.Scroll(left));

        // ---- detail pane ----
        var detailHead = new StackPanel();
        detailHead.Children.Add(_detailTitle);
        detailHead.Children.Add(_detailBadge);

        _detailBody.Children.Add(_detailSummary);
        _detailBody.Children.Add(SectionLabel("亮点", 16, 6));
        _detailBody.Children.Add(_highlightList);
        _detailBody.Children.Add(SectionLabel("相关脚本", 16, 6));
        _detailBody.Children.Add(new Border
        {
            Background = Ui.Res("SurfaceAlt"),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(12, 10, 12, 10),
            Child = _scriptText,
        });

        var detailInner = new StackPanel();
        detailInner.Children.Add(detailHead);
        detailInner.Children.Add(_detailBody);

        var detail = new Border
        {
            Background = Ui.Res("Surface"),
            BorderBrush = Ui.Res("Border"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(18, 16, 18, 16),
            Width = 400,
            Child = Ui.Scroll(detailInner),
        };
        Grid.SetColumn(detail, 1);
        root.Children.Add(detail);

        return root;
    }

    private static TextBlock SectionLabel(string text, double topMargin, double bottomMargin)
    {
        var tb = Ui.Text(text, 11.5, Ui.Res("TextMuted"), FontWeights.SemiBold);
        tb.Margin = new Thickness(0, topMargin, 0, bottomMargin);
        return tb;
    }

    private void Load()
    {
        var state = AppState.Current;
        var stats = state.Catalog.Stats;

        _kpiCards.Clear();
        AddKpi("MCP 工具", stats.McpTools, "Agent 可直接调用");
        AddKpi("CLI 路由", stats.CliRoutes, "中英文意图匹配");
        AddKpi("回归检查", stats.RegressionChecks, "全链路冒烟");
        AddKpi("程序化设计", stats.ProceduralDesigns, "纯代码资产");
        LayoutKpis();

        _domainPanel.Children.Clear();
        _cards.Clear();
        int index = 1;
        foreach (var domain in state.Catalog.Domains)
        {
            var card = BuildDomainCard(domain, index++);
            _domainPanel.Children.Add(card);
            _cards[domain.Id] = card;
        }

        if (state.Catalog.Domains.Count > 0)
        {
            Select(state.Catalog.Domains[0]);
        }
    }

    private void AddKpi(string label, int value, string hint)
    {
        var stack = new StackPanel();
        stack.Children.Add(Ui.Text(value.ToString(), 27, Ui.Res("Brand"), FontWeights.Bold));
        stack.Children.Add(Ui.Text(label, 13, Ui.Res("TextPrimary"), FontWeights.SemiBold));
        var hintText = Ui.Text(hint, 11.5, Ui.Res("TextMuted"));
        hintText.Margin = new Thickness(0, 2, 0, 0);
        stack.Children.Add(hintText);

        var card = new Border
        {
            Background = Ui.Res("Surface"),
            BorderBrush = Ui.Res("Border"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(16, 13, 16, 13),
            Child = stack,
        };
        _kpiCards.Add(card);
    }

    /// <summary>
    /// Lay the KPI cards out on an even grid: as many columns as fit at the
    /// minimum card width, each star-sized so the row always fills the width.
    /// </summary>
    private void LayoutKpis()
    {
        _kpiPanel.Children.Clear();
        _kpiPanel.ColumnDefinitions.Clear();
        _kpiPanel.RowDefinitions.Clear();
        if (_kpiCards.Count == 0) return;

        // The grid is left-aligned so it reports its own (content) width; the
        // real budget is the page width minus the fixed 400px detail pane.
        double available = ActualWidth > 0 ? ActualWidth - 414 : 0;
        if (available <= 0)
        {
            available = _kpiPanel.ActualWidth > 0 ? _kpiPanel.ActualWidth : 640;
        }

        const double minCard = 120;
        const double gap = 12;
        int cols = Math.Max(1, Math.Min(_kpiCards.Count,
            (int)((available + gap) / (minCard + gap))));
        int rows = (int)Math.Ceiling(_kpiCards.Count / (double)cols);

        for (int c = 0; c < cols; c++)
            _kpiPanel.ColumnDefinitions.Add(new ColumnDefinition());
        for (int r = 0; r < rows; r++)
            _kpiPanel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

        for (int i = 0; i < _kpiCards.Count; i++)
        {
            var card = _kpiCards[i];
            card.Margin = new Thickness(0, 0, i % cols == cols - 1 ? 0 : gap, gap);
            Grid.SetRow(card, i / cols);
            Grid.SetColumn(card, i % cols);
            _kpiPanel.Children.Add(card);
        }
    }

    private Border BuildDomainCard(FeatureDomain domain, int index)
    {
        var head = new Grid();
        head.ColumnDefinitions.Add(new ColumnDefinition());
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var titleRow = new StackPanel { Orientation = Orientation.Horizontal };
        var badge = new Border
        {
            Background = Ui.Res("BrandSoft"),
            CornerRadius = new CornerRadius(5),
            Padding = new Thickness(5, 1, 5, 1),
            VerticalAlignment = VerticalAlignment.Center,
            Child = Ui.Text(index.ToString("00"), 10, Ui.Res("Brand"), FontWeights.Bold),
        };
        titleRow.Children.Add(badge);
        var name = Ui.Text(domain.Name, 13.5, Ui.Res("TextPrimary"), FontWeights.SemiBold);
        name.Margin = new Thickness(9, 0, 0, 0);
        titleRow.Children.Add(name);

        var count = Ui.Text($"{domain.Scripts.Count} 脚本", 11.5, Ui.Res("TextMuted"));
        count.HorizontalAlignment = HorizontalAlignment.Right;
        Grid.SetColumn(count, 1);

        head.Children.Add(titleRow);
        head.Children.Add(count);

        var summary = Ui.Text(domain.Summary, 12, Ui.Res("TextMuted"), null, wrap: true);
        summary.Margin = new Thickness(0, 7, 0, 0);
        summary.MaxHeight = 54;
        summary.TextTrimming = TextTrimming.CharacterEllipsis;

        var stack = new StackPanel();
        stack.Children.Add(head);
        stack.Children.Add(summary);

        var card = new Border
        {
            Background = Ui.Res("Surface"),
            BorderBrush = Ui.Res("Border"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(16, 14, 16, 14),
            Margin = new Thickness(0, 0, 12, 12),
            Width = 268,
            Cursor = System.Windows.Input.Cursors.Hand,
            Child = stack,
            Tag = domain,
        };
        card.MouseLeftButtonUp += (_, _) => Select(domain);
        card.MouseEnter += (_, _) =>
        {
            if (!ReferenceEquals(domain, _selected))
            {
                card.Background = Ui.Res("SurfaceAlt");
            }
        };
        card.MouseLeave += (_, _) =>
        {
            if (!ReferenceEquals(domain, _selected))
            {
                card.Background = Ui.Res("Surface");
            }
        };
        return card;
    }

    private void Select(FeatureDomain domain)
    {
        _selected = domain;

        _detailTitle.Text = domain.Name;
        _detailBadgeText.Text =
            $"{domain.Scripts.Count} 个脚本 · {domain.Highlights.Count} 条亮点";
        _detailSummary.Text = domain.Summary;

        _highlightList.Children.Clear();
        for (int i = 0; i < domain.Highlights.Count; i++)
        {
            var row = new Grid { Margin = new Thickness(0, 0, 0, 6) };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(20) });
            row.ColumnDefinitions.Add(new ColumnDefinition());

            var num = Ui.Text((i + 1).ToString(), 11, Ui.Res("Brand"), FontWeights.Bold);
            num.VerticalAlignment = VerticalAlignment.Top;
            num.Margin = new Thickness(0, 2, 0, 0);
            Grid.SetColumn(num, 0);

            var text = Ui.Text(domain.Highlights[i], 12.5, Ui.Res("TextPrimary"),
                null, wrap: true);
            text.LineHeight = 19;
            Grid.SetColumn(text, 1);

            row.Children.Add(num);
            row.Children.Add(text);
            _highlightList.Children.Add(row);
        }

        _scriptText.Text = domain.Scripts.Count > 0
            ? string.Join("\n", domain.Scripts)
            : "—";

        foreach (var (id, card) in _cards)
        {
            bool active = id == domain.Id;
            card.BorderBrush = active ? Ui.Res("Brand") : Ui.Res("Border");
            card.BorderThickness = new Thickness(active ? 2 : 1);
            card.Background = active ? Ui.Res("SurfaceAlt") : Ui.Res("Surface");
        }
    }
}
