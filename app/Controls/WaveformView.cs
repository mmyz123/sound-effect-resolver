using System;
using System.Windows;
using System.Windows.Media;

namespace SfxConsole.Controls;

/// <summary>
/// Waveform display drawn from a min/max envelope. Redraws on resize so the
/// shape always fills the available width.
/// </summary>
public sealed class WaveformView : FrameworkElement
{
    private float[] _envelope = Array.Empty<float>();
    private float _peak = 1f;
    private double _duration;
    private string _placeholder = "选择一条音效查看波形";

    public WaveformView()
    {
        ClipToBounds = true;
    }

    public void SetPlaceholder(string text)
    {
        _placeholder = text;
        InvalidateVisual();
    }

    public void SetWave(Audio.WaveInfo? info)
    {
        if (info is null)
        {
            Clear();
            return;
        }
        _envelope = info.Envelope;
        _peak = Math.Max(info.Peak, 1e-4f);
        _duration = info.DurationSeconds;
        InvalidateVisual();
    }

    public void Clear()
    {
        _envelope = Array.Empty<float>();
        _peak = 1f;
        _duration = 0;
        InvalidateVisual();
    }

    protected override void OnRenderSizeChanged(SizeChangedInfo info)
    {
        base.OnRenderSizeChanged(info);
        InvalidateVisual();
    }

    protected override void OnRender(DrawingContext dc)
    {
        double w = ActualWidth;
        double h = ActualHeight;
        if (w < 8 || h < 8)
        {
            return;
        }

        var bg = new SolidColorBrush(Color.FromRgb(0xF7, 0xF9, 0xFD));
        dc.DrawRoundedRectangle(bg, null, new Rect(0, 0, w, h), 9, 9);

        // guide lines at 1/4, 1/2, 3/4
        var guide = new Pen(new SolidColorBrush(Color.FromRgb(0xEA, 0xEF, 0xF8)), 1);
        double[] fracs = { 0.25, 0.5, 0.75 };
        foreach (var f in fracs)
        {
            double y = h * f;
            dc.DrawLine(guide, new Point(0, y), new Point(w, y));
        }

        int pairs = _envelope.Length / 2;
        if (pairs == 0)
        {
            var text = MakeText(_placeholder, 12, Color.FromRgb(0x8A, 0x93, 0xA6));
            dc.DrawText(text, new Point((w - text.Width) / 2, (h - text.Height) / 2));
            return;
        }

        double mid = h / 2.0;
        double scale = (h / 2.0) * 0.88 / _peak;
        var brush = new SolidColorBrush(Color.FromRgb(0x2B, 0x59, 0xE8));
        brush.Freeze();

        double colW = Math.Max(1.0, w / pairs);
        int step = colW < 1.4 ? (int)Math.Ceiling(1.4 / colW) : 1;
        double barW = Math.Max(1.0, colW * Math.Min(1.0, step) * 0.9);

        for (int i = 0; i < pairs; i += step)
        {
            float lo = 0f, hi = 0f;
            int end = Math.Min(i + step, pairs);
            for (int k = i; k < end; k++)
            {
                lo = Math.Min(lo, _envelope[k * 2]);
                hi = Math.Max(hi, _envelope[k * 2 + 1]);
            }
            double x = i * colW + (colW * step - barW) / 2;
            double y1 = mid - hi * scale;
            double y2 = mid - lo * scale;
            if (y2 - y1 < 1.5) y2 = y1 + 1.5;
            dc.DrawRectangle(brush, null,
                new Rect(x, y1, Math.Max(1.0, barW), y2 - y1));
        }

        // duration ruler
        if (_duration > 0)
        {
            double[] marks = { 0, 0.25, 0.5, 0.75, 1 };
            foreach (var f in marks)
            {
                var label = MakeText($"{_duration * f:0.00}s", 9.5,
                    Color.FromRgb(0x9A, 0xA6, 0xBE));
                double x = Math.Clamp(w * f - label.Width / 2, 2, Math.Max(2, w - label.Width - 2));
                dc.DrawText(label, new Point(x, h - label.Height - 3));
            }
        }
    }

    private static FormattedText MakeText(string text, double size, Color color)
    {
        return new FormattedText(
            text,
            System.Globalization.CultureInfo.CurrentUICulture,
            FlowDirection.LeftToRight,
            new Typeface(new FontFamily("Microsoft YaHei UI"), FontStyles.Normal,
                FontWeights.Normal, FontStretches.Normal),
            size,
            new SolidColorBrush(color),
            VisualTreeHelper.GetDpi(new DrawingVisual()).PixelsPerDip);
    }
}
