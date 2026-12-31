using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace AetherSpark.Prices;

/// <summary>
/// One of the provider's tables the job fetches (prices.md, section 1): a fixed list, each with the
/// columns asked for (<c>fields</c>), in the provider's own column order (docs/stocks, docs/actions,
/// docs/tickers), so the answer's header is the same whether the API keeps the order asked or its
/// own. The pipeline's loader expects exactly these headers (pricefiles.py, HEADERS).
/// </summary>
/// <param name="Name">The contract's table name and the file's stem.</param>
/// <param name="Path">The table's name in the API's address.</param>
/// <param name="Fields">The columns asked for, in order.</param>
/// <param name="Extra">Fixed filters, the same for every request.</param>
/// <param name="UpdatedFilter">The increment's filter on the last update, or none (the actions have no such column).</param>
public sealed record PriceTable(string Name, string Path, IReadOnlyList<string> Fields,
    IReadOnlyList<KeyValuePair<string, string>> Extra, bool UpdatedFilter)
{
    /// <summary>The tickers of the stocks table only (its `table` column uses the modern names).</summary>
    public static readonly PriceTable Tickers = new("tickers", "tickers",
        ["table", "permaticker", "ticker", "name", "isdelisted", "category", "siccode", "lastupdated",
            "firstpricedate", "lastpricedate", "secfilings"],
        [new("table", "stocks")], UpdatedFilter: true);

    public static readonly PriceTable Actions = new("actions", "actions",
        ["date", "action", "ticker", "name", "value", "contraticker", "contraname"],
        [], UpdatedFilter: false);

    /// <summary>The daily prices (SEP): the close as traded and the provider's adjusted columns.</summary>
    public static readonly PriceTable Stocks = new("stocks", "stocks",
        ["ticker", "date", "close", "volume", "closeadj", "closeunadj", "lastupdated"],
        [], UpdatedFilter: true);

    /// <summary>In load order: the ticker list first, so a batch's own tickers resolve its rows.</summary>
    public static readonly IReadOnlyList<PriceTable> All = [Tickers, Actions, Stocks];

    /// <summary>The header line the answer must start with.</summary>
    public string Header => string.Join(',', Fields);

    /// <summary>The stored file's name (the contract's pattern).</summary>
    public string FileName => Name + ".csv";
}

/// <summary>The first trade date the provider has (docs: "End-of-day price history starts 1997-12-31").</summary>
public static class PriceDates
{
    public static readonly DateOnly First = new(1997, 12, 31);

    public static string Text(DateOnly date) => date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
}

/// <summary>
/// The provider's key (prices.md, section 1): read from its secret file, checked against the kind's
/// form, never printed. It travels in the address only (the one way documented).
/// </summary>
public sealed partial class ApiKey
{
    private ApiKey(string value) => Value = value;

    internal string Value { get; }

    public static ApiKey FromFile(string path) => Parse(SecretFile.Read(path));

    public static ApiKey Parse(string value) =>
        value is not null && KeyForm().IsMatch(value)
            ? new ApiKey(value)
            : throw new SettingsException("the price API key does not have the api-key form (docs/runbooks/secrets.md)");

    /// <summary>Never the value: an exception or a log line that prints the key prints this.</summary>
    public override string ToString() => "(the price API key)";

    [GeneratedRegex("^[A-Za-z0-9_-]{8,128}$", RegexOptions.CultureInvariant)]
    private static partial Regex KeyForm();
}

/// <summary>A secret file's value without its line end; the error names the file, never the value.</summary>
public static class SecretFile
{
    public static string Read(string path)
    {
        string value;
        try
        {
            value = File.ReadAllText(path, Encoding.UTF8).TrimEnd('\r', '\n');
        }
        catch (IOException e)
        {
            throw new SettingsException($"secret file {path} cannot be read", e);
        }
        catch (UnauthorizedAccessException e)
        {
            throw new SettingsException($"secret file {path} cannot be read", e);
        }

        return value.Length > 0 ? value : throw new SettingsException($"secret file {path} is empty");
    }
}
