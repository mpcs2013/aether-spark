using System.Globalization;
using System.Text;

namespace AetherSpark.Ingester.Sec;

/// <summary>
/// The SEC's header of one filing (`{accession}.hdr.sgml`, about 1 KB, more for a combined filing): its
/// top lines before the first `&lt;FILER&gt;` block, one `&lt;TAG&gt;value` per line, and the CIK of
/// every `&lt;FILER&gt;` block (data-plane.md, 4c): the SEC's own list of the companies that filed it.
/// </summary>
/// <param name="AccessionNo">`ACCESSION-NUMBER`.</param>
/// <param name="Type">`TYPE`, the form.</param>
/// <param name="AcceptanceDateTime">`ACCEPTANCE-DATETIME`, Eastern local time (AcceptanceTime).</param>
/// <param name="FilingDate">`FILING-DATE`.</param>
/// <param name="Filers">The first `&lt;CIK&gt;` of each `&lt;FILER&gt;` block, in the header's order, each once.</param>
public sealed record FilingHeader(
    string AccessionNo, string Type, string AcceptanceDateTime, DateOnly FilingDate, IReadOnlyList<long> Filers)
{
    public const int MaxBytes = 256 * 1024;

    /// <summary>The job contract's limit (contracts/filing-job.schema.json).</summary>
    public const int MaxFilers = 1000;

    public static FilingHeader Parse(ReadOnlySpan<byte> bytes)
    {
        if (bytes.Length > MaxBytes)
        {
            throw new FormatException("the header is larger than 256 KiB");
        }

        var tags = new Dictionary<string, string>(StringComparer.Ordinal);
        var filers = new List<long>();
        var inTop = true;
        var inFiler = false;
        var filerHasCik = false;
        foreach (var raw in Encoding.Latin1.GetString(bytes).Split('\n'))
        {
            var line = raw.TrimEnd('\r');
            if (line.StartsWith("<FILER>", StringComparison.Ordinal))
            {
                if (inFiler && !filerHasCik)
                {
                    throw new FormatException("a FILER block of the header has no CIK");
                }

                inTop = false;
                inFiler = true;
                filerHasCik = false;
                continue;
            }

            if (line.StartsWith("</FILER>", StringComparison.Ordinal))
            {
                if (inFiler && !filerHasCik)
                {
                    throw new FormatException("a FILER block of the header has no CIK");
                }

                inFiler = false;
                continue;
            }

            if (inFiler && !filerHasCik && line.StartsWith("<CIK>", StringComparison.Ordinal))
            {
                var cik = ParseCik(line["<CIK>".Length..].Trim());
                if (!filers.Contains(cik))
                {
                    filers.Add(cik);
                }

                filerHasCik = true;
                continue;
            }

            var close = line.IndexOf('>', StringComparison.Ordinal);
            if (inTop && line.StartsWith('<') && close > 1)
            {
                tags.TryAdd(line[1..close], line[(close + 1)..].Trim());
            }
        }

        if (inFiler && !filerHasCik)
        {
            throw new FormatException("a FILER block of the header has no CIK");
        }

        if (filers.Count == 0)
        {
            throw new FormatException("the header lists no FILER");
        }

        if (filers.Count > MaxFilers)
        {
            throw new FormatException($"the header lists more than {MaxFilers} filers");
        }

        string Tag(string name) =>
            tags.TryGetValue(name, out var value) && value.Length > 0
                ? value
                : throw new FormatException($"the header has no {name}");

        if (!DateOnly.TryParseExact(Tag("FILING-DATE"), "yyyyMMdd", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var filed))
        {
            throw new FormatException("the header's FILING-DATE is not yyyyMMdd");
        }

        return new FilingHeader(Tag("ACCESSION-NUMBER"), Tag("TYPE"), Tag("ACCEPTANCE-DATETIME"), filed, filers);
    }

    // 1 to 10 ASCII digits, not 0 (the contract's range; leading zeros as the SEC writes them)
    private static long ParseCik(string text)
    {
        if (text.Length is < 1 or > 10 || !text.All(char.IsAsciiDigit)
            || !long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var cik) || cik < 1)
        {
            throw new FormatException("a FILER's CIK in the header is not 1 to 10 digits above 0");
        }

        return cik;
    }
}
