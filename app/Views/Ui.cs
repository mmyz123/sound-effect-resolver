using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace SfxConsole.Views;

/// <summary>Implemented by pages that can reload their data in place.</summary>
public interface IRefreshable
{
    void Refresh();
}

/// <summary>Pages that can jump to a specific item (agent-driven selection).</summary>
public interface ISelectable
{
    void Select(string key);
}

public static class Ui
{
    public static Brush Res(string key) => (Brush)Application.Current.Resources[key];

    public static TextBlock Text(string text, double size, Brush brush,
        FontWeight? weight = null, bool wrap = false)
    {
        return new TextBlock
        {
            Text = text,
            FontSize = size,
            Foreground = brush,
            FontWeight = weight ?? FontWeights.Normal,
            TextWrapping = wrap ? TextWrapping.Wrap : TextWrapping.NoWrap,
            VerticalAlignment = VerticalAlignment.Center,
        };
    }

    public static Border Chip(string text, bool accent = false)
    {
        return new Border
        {
            Background = accent ? Res("BrandSoft") : Res("SurfaceAlt"),
            BorderBrush = accent ? null : Res("Border"),
            BorderThickness = accent ? new Thickness(0) : new Thickness(1),
            CornerRadius = new CornerRadius(5),
            Padding = new Thickness(8, 2, 8, 2),
            Margin = new Thickness(0, 0, 6, 0),
            Child = Text(text, 11,
                accent ? Res("Brand") : Res("TextSecondary"),
                accent ? FontWeights.SemiBold : FontWeights.Normal),
        };
    }

    public static Border Card(UIElement child, Thickness? padding = null)
    {
        return new Border
        {
            Background = Res("Surface"),
            BorderBrush = Res("Border"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(12),
            Padding = padding ?? new Thickness(18, 16, 18, 16),
            Child = child,
        };
    }

    public static ScrollViewer Scroll(UIElement child)
    {
        return new ScrollViewer
        {
            Content = child,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
            Padding = new Thickness(0, 0, 6, 0),
        };
    }
}
