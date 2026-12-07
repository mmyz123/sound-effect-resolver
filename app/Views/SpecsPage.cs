using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using SfxConsole.Audio;
using SfxConsole.Controls;

namespace SfxConsole.Views;

/// <summary>Generated packs: browse specs_output/ as a folder tree and audition.</summary>
public sealed class SpecsPage : UserControl, IRefreshable, ISelectable
{
    private readonly TreeView _tree = new();
    private readonly TextBlock _countText = new();
    private readonly TextBlock _detailTitle = new();
    private readonly Button _convertButton;
    private readonly WrapPanel _chipRow = new() { Orientation = Orientation.Horizontal };
    private readonly TextBlock _detailMeta = new();
    private readonly WaveformView _wave = new();
    private readonly TextBlock _note = new();
    private readonly Button _playButton;
    private readonly Button _revealButton;

    private SpecRow? _selected;

    public SpecsPage()
    {
        _detailTitle.FontSize = 20;
        _detailTitle.FontWeight = FontWeights.SemiBold;
        _detailTitle.TextWrapping = TextWrapping.Wrap;
        _detailTitle.Text = "未选择产物";

        _convertButton = new Button
        {
            Content = "转换格式",
            Style = (Style)Application.Current.Resources["SoftButton"],
            Margin = new Thickness(10, 0, 0, 0),
            Padding = new Thickness(10, 2, 10, 2),
            FontSize = 11.5,
            VerticalAlignment = VerticalAlignment.Center,
            IsEnabled = false,
        };
        _convertButton.Click += OnConvertFormat;

        _detailMeta.FontSize = 11.5;
        _detailMeta.Foreground = Ui.Res("TextMuted");
        _detailMeta.TextWrapping = TextWrapping.Wrap;
        _detailMeta.Margin = new Thickness(0, 10, 0, 12);

        _note.FontSize = 11.5;
        _note.Foreground = Ui.Res("TextMuted");
        _note.TextWrapping = TextWrapping.Wrap;

        _playButton = new Button
        {
            Content = "▶  播放",
            Style = (Style)Application.Current.Resources["PrimaryButton"],
            Margin = new Thickness(0, 0, 8, 0),
            IsEnabled = false,
        };
        _playButton.Click += OnPlay;

        _revealButton = new Button
        {
            Content = "在文件夹中显示",
            Style = (Style)Application.Current.Resources["SoftButton"],
            IsEnabled = false,
        };
        _revealButton.Click += OnReveal;

        Content = BuildLayout();
        Load();
    }

    public void Refresh() => Load();

    private UIElement BuildLayout()
    {
        var root = new Grid();
        root.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(452) });
        root.ColumnDefinitions.Add(new ColumnDefinition());

        var listStack = new StackPanel();

        var head = new Grid { Margin = new Thickness(0, 0, 0, 10) };
        head.ColumnDefinitions.Add(new ColumnDefinition());
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        head.Children.Add(Ui.Text("产物文件", 14, Ui.Res("TextPrimary"), FontWeights.SemiBold));
        _countText.FontSize = 11.5;
        _countText.Foreground = Ui.Res("TextMuted");
        _countText.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(_countText, 1);
        head.Children.Add(_countText);
        listStack.Children.Add(head);

        var folder = Ui.Text("specs_output/", 11, Ui.Res("TextMuted"));
        folder.Margin = new Thickness(0, 0, 0, 6);
        listStack.Children.Add(folder);

        _tree.BorderThickness = new Thickness(0);
        _tree.Background = Brushes.Transparent;
        _tree.SelectedItemChanged += OnTreeSelection;
        listStack.Children.Add(_tree);

        var listCard = Ui.Card(listStack, new Thickness(14));
        Grid.SetColumn(listCard, 0);
        root.Children.Add(listCard);

        _wave.Height = 206;
        _wave.MinHeight = 206;

        var controls = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            Margin = new Thickness(0, 14, 0, 0),
        };
        controls.Children.Add(_playButton);

        var stop = new Button
        {
            Content = "停止",
            Style = (Style)Application.Current.Resources["SoftButton"],
            Margin = new Thickness(0, 0, 8, 0),
        };
        stop.Click += (_, _) => { Player.Stop(); _note.Text = "已停止"; };
        controls.Children.Add(stop);
        controls.Children.Add(_revealButton);

        var detailStack = new StackPanel();

        // File name with its inline format-conversion action.
        var titleRow = new StackPanel
        {
            Orientation = Orientation.Horizontal,
            VerticalAlignment = VerticalAlignment.Center,
        };
        titleRow.Children.Add(_detailTitle);
        titleRow.Children.Add(_convertButton);
        detailStack.Children.Add(titleRow);

        detailStack.Children.Add(new Border { Margin = new Thickness(0, 8, 0, 0), Child = _chipRow });
        detailStack.Children.Add(_detailMeta);
        detailStack.Children.Add(new Border
        {
            CornerRadius = new CornerRadius(9),
            Height = 206,
            Child = _wave,
        });
        detailStack.Children.Add(controls);
        detailStack.Children.Add(new Border { Margin = new Thickness(0, 10, 0, 0), Child = _note });

        var detailCard = Ui.Card(detailStack);
        Grid.SetColumn(detailCard, 1);
        detailCard.Margin = new Thickness(12, 0, 0, 0);
        root.Children.Add(detailCard);

        return root;
    }

    private void Load()
    {
        var specs = AppState.Current.Specs;
        _countText.Text = $"{specs.Count} 个音频";

        _tree.Items.Clear();
        var folderNodes = new Dictionary<string, TreeViewItem>();

        foreach (var row in specs)
        {
            ItemsControl parent = _tree;
            if (!string.IsNullOrEmpty(row.Folder))
            {
                var acc = "";
                TreeViewItem? current = null;
                foreach (var part in row.Folder.Split('/'))
                {
                    acc = acc.Length == 0 ? part : acc + "/" + part;
                    if (!folderNodes.TryGetValue(acc, out var node))
                    {
                        node = new TreeViewItem
                        {
                            Header = FolderHeader(part),
                            IsExpanded = true,
                            Padding = new Thickness(2, 3, 2, 3),
                        };
                        folderNodes[acc] = node;
                        if (current is null) _tree.Items.Add(node);
                        else current.Items.Add(node);
                    }
                    current = node;
                }
                parent = current!;
            }

            var leaf = new TreeViewItem
            {
                Header = FileHeader(row.FileName),
                Tag = row,
                Padding = new Thickness(2, 3, 2, 3),
            };
            parent.Items.Add(leaf);
        }

        if (specs.Count > 0)
        {
            var first = specs.FirstOrDefault(s =>
                            s.FileName.EndsWith(".wav", StringComparison.OrdinalIgnoreCase))
                        ?? specs[0];
            Select(first);
        }
    }

    private static UIElement FolderHeader(string name)
    {
        var sp = new StackPanel { Orientation = Orientation.Horizontal };
        var icon = Ui.Text("\uE8B7", 12, Ui.Res("TextMuted"));
        icon.FontFamily = new FontFamily("Segoe MDL2 Assets");
        icon.Margin = new Thickness(0, 0, 7, 0);
        sp.Children.Add(icon);
        sp.Children.Add(Ui.Text(name, 12.5, Ui.Res("TextSecondary"), FontWeights.SemiBold));
        return sp;
    }

    private static UIElement FileHeader(string name)
    {
        var sp = new StackPanel { Orientation = Orientation.Horizontal };
        var icon = Ui.Text("\uE8D6", 11, Ui.Res("Brand"));
        icon.FontFamily = new FontFamily("Segoe MDL2 Assets");
        icon.Margin = new Thickness(0, 0, 7, 0);
        sp.Children.Add(icon);
        sp.Children.Add(Ui.Text(name, 12.5, Ui.Res("TextPrimary")));
        return sp;
    }

    private void OnTreeSelection(object sender, RoutedPropertyChangedEventArgs<object> e)
    {
        if (e.NewValue is TreeViewItem { Tag: SpecRow row })
        {
            Select(row);
        }
    }

    private void Select(SpecRow row)
    {
        _selected = row;
        _detailTitle.Text = row.FileName;

        _chipRow.Children.Clear();
        _chipRow.Children.Add(Ui.Chip(row.ExtLabel, accent: true));
        _chipRow.Children.Add(Ui.Chip(row.SizeLabel));

        _detailMeta.Text = "specs_output/" + row.RelativePath;

        var info = WaveReader.Read(row.FullPath);
        if (info is null)
        {
            _wave.SetPlaceholder("该格式需要 ffmpeg 才能解析波形");
            _wave.Clear();
            _note.Text = "非 WAV 格式：波形预览不可用，但仍可播放。";
        }
        else
        {
            _wave.SetWave(info);
            _note.Text = $"时长 {info.DurationSeconds:0.00} s · " +
                         $"{info.SampleRate} Hz · {info.Channels} ch · " +
                         $"峰值 {info.PeakDb:0.0} dBFS";
        }

        _playButton.IsEnabled = true;
        _revealButton.IsEnabled = true;
        _convertButton.IsEnabled = true;
    }

    private void OnConvertFormat(object sender, RoutedEventArgs e)
    {
        if (_selected is null) return;
        new ConvertDialog(_selected.FullPath, _selected.FileName)
        {
            Owner = Window.GetWindow(this),
        }.ShowDialog();
    }

    /// <summary>Select a product by full path, relative path, or file name.</summary>
    public void Select(string key)
    {
        if (string.IsNullOrWhiteSpace(key)) return;
        var norm = key.Replace('\\', '/').Trim();
        var specs = AppState.Current.Specs;

        var row = specs.FirstOrDefault(s =>
                      s.FullPath.Replace('\\', '/')
                          .EndsWith(norm, StringComparison.OrdinalIgnoreCase))
                  ?? specs.FirstOrDefault(s =>
                      string.Equals(s.RelativePath, norm,
                          StringComparison.OrdinalIgnoreCase))
                  ?? specs.FirstOrDefault(s =>
                      string.Equals(s.FileName, norm,
                          StringComparison.OrdinalIgnoreCase));
        if (row is null) return;

        Select(row);
    }

    private void OnPlay(object sender, RoutedEventArgs e)
    {
        if (_selected is not null)
        {
            Player.Play(_selected.FullPath);
            _note.Text = "播放中：" + _selected.FullPath;
        }
    }

    private void OnReveal(object sender, RoutedEventArgs e)
    {
        if (_selected is not null)
        {
            Player.RevealInExplorer(_selected.FullPath);
        }
    }
}
