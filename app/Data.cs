using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace SfxConsole;

// ---------------------------------------------------------------- models
public sealed class FeatureCatalog
{
    [JsonPropertyName("stats")] public Stats Stats { get; set; } = new();
    [JsonPropertyName("domains")] public List<FeatureDomain> Domains { get; set; } = new();
}

public sealed class Stats
{
    [JsonPropertyName("mcp_tools")] public int McpTools { get; set; }
    [JsonPropertyName("cli_routes")] public int CliRoutes { get; set; }
    [JsonPropertyName("regression_checks")] public int RegressionChecks { get; set; }
    [JsonPropertyName("consistency_checks")] public int ConsistencyChecks { get; set; }
    [JsonPropertyName("procedural_designs")] public int ProceduralDesigns { get; set; }
    [JsonPropertyName("library_clips")] public int LibraryClips { get; set; }
}

public sealed class FeatureDomain
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("summary")] public string Summary { get; set; } = "";
    [JsonPropertyName("scripts")] public List<string> Scripts { get; set; } = new();
    [JsonPropertyName("highlights")] public List<string> Highlights { get; set; } = new();
}

public sealed class LibraryIndex
{
    [JsonPropertyName("sounds")] public List<LibrarySound> Sounds { get; set; } = new();
}

public sealed class LibrarySound
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("file")] public string File { get; set; } = "";
    [JsonPropertyName("sceneTags")] public List<string> SceneTags { get; set; } = new();
    [JsonPropertyName("keywords")] public List<string> Keywords { get; set; } = new();
    [JsonPropertyName("prompt")] public string Prompt { get; set; } = "";
    [JsonPropertyName("license")] public string License { get; set; } = "";
    [JsonPropertyName("duration")] public double Duration { get; set; }
    [JsonPropertyName("source")] public string Source { get; set; } = "";
}

public sealed class ProceduralBank
{
    [JsonPropertyName("entries")] public List<BankEntry> Entries { get; set; } = new();
}

public sealed class BankEntry
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("family")] public string Family { get; set; } = "";
    [JsonPropertyName("recipe")] public string Recipe { get; set; } = "";
    [JsonPropertyName("sceneTags")] public List<string> SceneTags { get; set; } = new();
    [JsonPropertyName("keywords")] public List<string> Keywords { get; set; } = new();
    [JsonPropertyName("prompt")] public string Prompt { get; set; } = "";
    [JsonPropertyName("license")] public string License { get; set; } = "";
    [JsonPropertyName("duration_ms")] public double DurationMs { get; set; }
}

// ---------------------------------------------------------------- state
/// <summary>
/// Locates the repository root and loads every data file the console shows.
/// Read-only: the app never writes into the project.
/// </summary>
public sealed class AppState
{
    private static readonly string[] AudioExt =
        { ".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff" };

    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNameCaseInsensitive = true,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };

    private static AppState? _current;
    public static AppState Current => _current ??= new AppState();

    public string Root { get; private set; } = "";
    public FeatureCatalog Catalog { get; private set; } = new();
    public List<SoundRow> Library { get; private set; } = new();
    public List<SpecRow> Specs { get; private set; } = new();
    public string? LoadError { get; private set; }

    public string SoundsDir => Path.Combine(Root, "library", "sounds");
    public string SpecsDir => Path.Combine(Root, "specs_output");

    private AppState()
    {
        Root = FindRoot();
        Reload();
    }

    private static string FindRoot()
    {
        var env = Environment.GetEnvironmentVariable("SFX_ROOT");
        if (!string.IsNullOrWhiteSpace(env) && IsRoot(env))
        {
            return Path.GetFullPath(env);
        }

        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        for (int i = 0; i < 8 && dir is not null; i++)
        {
            if (IsRoot(dir.FullName))
            {
                return dir.FullName;
            }
            dir = dir.Parent;
        }
        return AppContext.BaseDirectory;
    }

    private static bool IsRoot(string path) =>
        File.Exists(Path.Combine(path, "library", "index.json")) ||
        File.Exists(Path.Combine(path, "references", "feature-catalog.json"));

    public void Reload()
    {
        LoadError = null;
        var problems = new List<string>();

        Catalog = ReadJson<FeatureCatalog>(
                      Path.Combine(Root, "references", "feature-catalog.json"),
                      problems)
                  ?? new FeatureCatalog();

        try
        {
            var index = ReadJson<LibraryIndex>(
                Path.Combine(Root, "library", "index.json"), problems);
            var bank = ReadJson<ProceduralBank>(
                Path.Combine(Root, "library", "procedural_bank.json"), problems);

            var rows = new List<SoundRow>();
            foreach (var s in index?.Sounds ?? new List<LibrarySound>())
            {
                var file = string.IsNullOrEmpty(s.File)
                    ? ""
                    : Path.Combine(SoundsDir, Path.GetFileName(s.File));
                rows.Add(new SoundRow
                {
                    Id = s.Id,
                    Kind = "库",
                    IsLibrary = true,
                    Duration = s.Duration,
                    FilePath = file,
                    Prompt = s.Prompt,
                    Tags = string.Join(" ", s.SceneTags.Concat(s.Keywords).Distinct()),
                    License = s.License,
                    Source = s.Source,
                });
            }
            foreach (var b in bank?.Entries ?? new List<BankEntry>())
            {
                rows.Add(new SoundRow
                {
                    Id = b.Id,
                    Kind = "程序化",
                    IsLibrary = false,
                    Duration = b.DurationMs / 1000.0,
                    Prompt = b.Prompt,
                    Tags = string.Join(" ", b.SceneTags.Concat(b.Keywords).Distinct()),
                    License = b.License,
                    Source = b.Recipe,
                    Family = b.Family,
                });
            }
            Library = rows;

            var specs = new List<SpecRow>();
            if (Directory.Exists(SpecsDir))
            {
                foreach (var path in Directory.EnumerateFiles(
                             SpecsDir, "*", SearchOption.AllDirectories))
                {
                    if (!AudioExt.Contains(Path.GetExtension(path).ToLowerInvariant()))
                    {
                        continue;
                    }
                    var rel = Path.GetRelativePath(SpecsDir, path).Replace('\\', '/');
                    specs.Add(new SpecRow
                    {
                        RelativePath = rel,
                        FileName = Path.GetFileName(path),
                        Folder = Path.GetDirectoryName(rel)?.Replace('\\', '/') ?? "",
                        FullPath = path,
                        SizeBytes = new FileInfo(path).Length,
                    });
                }
            }
            Specs = specs.OrderBy(s => s.RelativePath, StringComparer.OrdinalIgnoreCase)
                         .ToList();
        }
        catch (Exception ex)
        {
            problems.Add("扫描产物失败: " + ex.Message);
        }

        LoadError = problems.Count > 0 ? string.Join(" | ", problems) : null;
    }

    private static T? ReadJson<T>(string path, List<string> problems) where T : class
    {
        if (!File.Exists(path))
        {
            problems.Add("缺少 " + Path.GetFileName(path));
            return null;
        }
        try
        {
            return JsonSerializer.Deserialize<T>(File.ReadAllText(path), JsonOpts);
        }
        catch (Exception ex)
        {
            problems.Add(Path.GetFileName(path) + ": " + ex.Message);
            return null;
        }
    }

    public int LibraryClipCount =>
        Directory.Exists(SoundsDir)
            ? Directory.EnumerateFiles(SoundsDir)
                .Count(f => AudioExt.Contains(Path.GetExtension(f).ToLowerInvariant()))
            : 0;

    public string FfmpegPath => Audio.FfmpegLocator.Find() ?? "";
}

public sealed class SoundRow
{
    public string Id { get; set; } = "";
    public string Kind { get; set; } = "";
    public bool IsLibrary { get; set; }
    public double Duration { get; set; }
    public string FilePath { get; set; } = "";
    public string Prompt { get; set; } = "";
    public string Tags { get; set; } = "";
    public string License { get; set; } = "";
    public string Source { get; set; } = "";
    public string Family { get; set; } = "";

    public bool HasFile => !string.IsNullOrEmpty(FilePath) && File.Exists(FilePath);

    public string DurationLabel => Duration <= 0
        ? "—"
        : Duration < 1
            ? $"{Math.Round(Duration * 1000)} ms"
            : $"{Duration:0.00} s";
}

public sealed class SpecRow
{
    public string RelativePath { get; set; } = "";
    public string FileName { get; set; } = "";
    public string Folder { get; set; } = "";
    public string FullPath { get; set; } = "";
    public long SizeBytes { get; set; }

    public string SizeLabel => SizeBytes < 1024
        ? $"{SizeBytes} B"
        : $"{SizeBytes / 1024.0:0.0} KB";

    public string ExtLabel =>
        Path.GetExtension(FileName).TrimStart('.').ToUpperInvariant();
}
