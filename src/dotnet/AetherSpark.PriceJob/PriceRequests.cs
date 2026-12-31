using System.Text;

namespace AetherSpark.Prices;

/// <summary>
/// The window of one request: the dates asked for (the table's documented <c>from</c> and
/// <c>to</c>, both always given, so the API's one-year default never applies) and, for an
/// increment, the last update asked from.
/// </summary>
public sealed record PriceWindow(DateOnly From, DateOnly To, DateOnly? UpdatedFrom)
{
    public int Days => To.DayNumber - From.DayNumber + 1;

    /// <summary>The two halves of a window that returned a full page; a single day cannot be split.</summary>
    public (PriceWindow First, PriceWindow Second) Split()
    {
        if (Days < 2)
        {
            throw new InvalidOperationException("a one-day window cannot be split");
        }

        var middle = From.AddDays((Days / 2) - 1);
        return (this with { To = middle }, this with { From = middle.AddDays(1) });
    }
}

/// <summary>
/// Builds the provider's addresses (prices.md, section 1): every value escaped, the key last, nothing
/// taken from outside the fixed table list and checked dates. The address is a secret (it holds the
/// key): it is given to the HTTP client only and never printed.
/// </summary>
public static class PriceRequests
{
    public static Uri Window(Uri apiBase, PriceTable table, PriceWindow window, int rowLimit, ApiKey key)
    {
        ArgumentNullException.ThrowIfNull(apiBase);
        ArgumentNullException.ThrowIfNull(table);
        ArgumentNullException.ThrowIfNull(window);
        ArgumentNullException.ThrowIfNull(key);
        var query = new List<KeyValuePair<string, string>>
        {
            new("format", "csv"),
            new("fields", string.Join(',', table.Fields)),
            new("from", PriceDates.Text(window.From)),
            new("to", PriceDates.Text(window.To)),
            new("limit", rowLimit.ToString(System.Globalization.CultureInfo.InvariantCulture)),
        };
        query.AddRange(table.Extra);
        if (window.UpdatedFrom is { } updated)
        {
            if (!table.UpdatedFilter)
            {
                throw new InvalidOperationException($"{table.Name} has no last-update filter");
            }

            query.Add(new("lastupdated.gte", PriceDates.Text(updated)));
        }

        query.Add(new("api_key", key.Value));
        return Build(apiBase, table.Path, query);
    }

    /// <summary>The bulk file's address, for the observe run only: its redirect is read, never followed.</summary>
    public static Uri Bulk(Uri apiBase, PriceTable table, ApiKey key)
    {
        ArgumentNullException.ThrowIfNull(table);
        ArgumentNullException.ThrowIfNull(key);
        return Build(apiBase, table.Path, [new("years", "5"), new("api_key", key.Value)]);
    }

    private static Uri Build(Uri apiBase, string path, IEnumerable<KeyValuePair<string, string>> query)
    {
        var text = new StringBuilder();
        foreach (var (name, value) in query)
        {
            text.Append(text.Length == 0 ? '?' : '&')
                .Append(Uri.EscapeDataString(name)).Append('=').Append(Uri.EscapeDataString(value));
        }

        return new Uri(new Uri(apiBase, Uri.EscapeDataString(path)) + text.ToString(), UriKind.Absolute);
    }
}
