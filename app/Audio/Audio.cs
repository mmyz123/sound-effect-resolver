using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

namespace SfxConsole.Audio;

/// <summary>Locates ffmpeg on PATH or in a WinGet install.</summary>
public static class FfmpegLocator
{
    public static string? Find()
    {
        var onPath = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (var dir in onPath.Split(Path.PathSeparator))
        {
            try
            {
                if (string.IsNullOrWhiteSpace(dir)) continue;
                var exe = Path.Combine(dir, "ffmpeg.exe");
                if (File.Exists(exe)) return exe;
            }
            catch { /* malformed PATH entry */ }
        }

        var local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if (!string.IsNullOrEmpty(local))
        {
            var winget = Path.Combine(local, "Microsoft", "WinGet", "Packages");
            if (Directory.Exists(winget))
            {
                foreach (var pkg in Directory.EnumerateDirectories(winget, "*ffmpeg*"))
                {
                    var hit = Search(pkg, 0);
                    if (hit is not null) return hit;
                }
            }
        }
        return null;
    }

    private static string? Search(string dir, int depth)
    {
        if (depth > 6) return null;
        try
        {
            var exe = Path.Combine(dir, "ffmpeg.exe");
            if (File.Exists(exe)) return exe;
            foreach (var sub in Directory.EnumerateDirectories(dir))
            {
                var hit = Search(sub, depth + 1);
                if (hit is not null) return hit;
            }
        }
        catch { /* access denied */ }
        return null;
    }
}

public sealed class WaveInfo
{
    public int SampleRate { get; init; }
    public int Channels { get; init; }
    public long Frames { get; init; }
    public float Peak { get; init; }
    public float Rms { get; init; }

    /// <summary>Downsampled envelope as consecutive min/max pairs.</summary>
    public float[] Envelope { get; init; } = Array.Empty<float>();

    public double DurationSeconds => SampleRate > 0 ? (double)Frames / SampleRate : 0;
    public double PeakDb => Peak > 0 ? 20 * Math.Log10(Peak) : -96;
}

public static class WaveReader
{
    /// <summary>
    /// Read a PCM WAV and build a display envelope. Returns null for anything
    /// this reader does not handle (compressed formats need ffmpeg).
    /// </summary>
    public static WaveInfo? Read(string path, int buckets = 1200)
    {
        try
        {
            using var fs = File.OpenRead(path);
            using var br = new BinaryReader(fs);

            // Read raw bytes: BinaryReader.ReadChars decodes as UTF-8 and can
            // consume more bytes than the chunk id actually occupies.
            if (FourCC(br) != "RIFF") return null;
            br.ReadUInt32();
            if (FourCC(br) != "WAVE") return null;

            int channels = 0, bits = 0, rate = 0;
            byte[]? data = null;

            while (fs.Position + 8 <= fs.Length)
            {
                var id = FourCC(br);
                if (id.Length < 4) break;
                var size = br.ReadUInt32();
                long bodyStart = fs.Position;
                long next = bodyStart + size + (size % 2);

                if (id == "fmt " && size >= 16)
                {
                    br.ReadUInt16();                    // format tag
                    channels = br.ReadUInt16();
                    rate = br.ReadInt32();
                    br.ReadInt32();                     // byte rate
                    br.ReadUInt16();                    // block align
                    bits = br.ReadUInt16();
                }
                else if (id == "data")
                {
                    var take = (int)Math.Min(size,
                        (uint)Math.Max(0, fs.Length - bodyStart));
                    data = br.ReadBytes(take);
                    break;                              // nothing else needed
                }

                // Always seek to the next chunk: reading a chunk body does not
                // guarantee we land on its end (fmt has extra fields, padding).
                if (next <= bodyStart || next > fs.Length) break;
                fs.Position = next;
            }

            if (data is null || channels <= 0 || rate <= 0 || bits == 0) return null;

            int bytesPerSample = bits / 8;
            int frameSize = bytesPerSample * channels;
            if (frameSize <= 0) return null;
            long frames = data.Length / frameSize;
            if (frames <= 0) return null;

            var env = new float[Math.Max(2, buckets * 2)];
            float peak = 0f;
            double sumSq = 0;
            long counted = 0;
            long perBucket = Math.Max(1, frames / buckets);
            int bucket = 0;
            float bMin = 0f, bMax = 0f;

            for (long f = 0; f < frames; f++)
            {
                double acc = 0;
                for (int c = 0; c < channels; c++)
                {
                    acc += Sample(data, (int)(f * frameSize + c * bytesPerSample), bits);
                }
                float v = (float)(acc / channels);

                float abs = Math.Abs(v);
                if (abs > peak) peak = abs;
                sumSq += v * (double)v;
                counted++;

                if (v < bMin) bMin = v;
                if (v > bMax) bMax = v;

                if ((f + 1) % perBucket == 0 || f == frames - 1)
                {
                    if (bucket * 2 + 1 < env.Length)
                    {
                        env[bucket * 2] = bMin;
                        env[bucket * 2 + 1] = bMax;
                        bucket++;
                    }
                    bMin = 0f;
                    bMax = 0f;
                }
            }

            var trimmed = new float[bucket * 2];
            Array.Copy(env, trimmed, trimmed.Length);

            return new WaveInfo
            {
                SampleRate = rate,
                Channels = channels,
                Frames = frames,
                Peak = peak,
                Rms = counted > 0 ? (float)Math.Sqrt(sumSq / counted) : 0f,
                Envelope = trimmed,
            };
        }
        catch
        {
            return null;
        }
    }

    private static string FourCC(BinaryReader br)
    {
        var raw = br.ReadBytes(4);
        if (raw.Length < 4) return "";
        var chars = new char[4];
        for (int i = 0; i < 4; i++) chars[i] = (char)raw[i];
        return new string(chars);
    }

    private static float Sample(byte[] data, int offset, int bits)
    {
        switch (bits)
        {
            case 8:
                return (data[offset] - 128) / 128f;
            case 16:
                return BitConverter.ToInt16(data, offset) / 32768f;
            case 24:
                int v = data[offset] | (data[offset + 1] << 8) | (data[offset + 2] << 16);
                if ((v & 0x800000) != 0) v |= unchecked((int)0xFF000000);
                return v / 8388608f;
            case 32:
                return BitConverter.ToInt32(data, offset) / 2147483648f;
            default:
                return 0f;
        }
    }
}

/// <summary>Plays WAV through winmm: no console window, no temp files.</summary>
public static class Player
{
    [DllImport("winmm.dll", CharSet = CharSet.Unicode)]
    private static extern bool PlaySound(string? sound, IntPtr hmod, uint flags);

    private const uint SND_ASYNC = 0x0001;
    private const uint SND_FILENAME = 0x0002;
    private const uint SND_NODEFAULT = 0x0002;
    private const uint SND_PURGE = 0x0040;

    public static bool Play(string path)
    {
        if (!File.Exists(path)) return false;
        try
        {
            return PlaySound(path, IntPtr.Zero,
                SND_FILENAME | SND_ASYNC | SND_NODEFAULT);
        }
        catch
        {
            return false;
        }
    }

    public static void Stop()
    {
        try
        {
            PlaySound(null, IntPtr.Zero, SND_PURGE);
        }
        catch { /* nothing playing */ }
    }

    public static void RevealInExplorer(string path)
    {
        try
        {
            Process.Start(new ProcessStartInfo("explorer.exe", $"/select,\"{path}\"")
            {
                UseShellExecute = true,
            });
        }
        catch { /* ignore */ }
    }

    public static void OpenFolder(string folder)
    {
        try
        {
            Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true });
        }
        catch { /* ignore */ }
    }
}
