using System.Globalization;

namespace AetherSpark.Prices;

/// <summary>
/// What a run fetches (prices.md, section 1): the full history, or an increment from the dates the
/// owner's command read in the price store (<c>prices.sh fetch</c>: the newest stored last update of
/// the tickers and the prices, and the newest action's date). The job itself has no login to the
/// store and does not read its job rows, so full or increment follows the store's contents only.
/// </summary>
public sealed record PricePlan(bool Full, DateOnly? TickersUpdated, DateOnly? StocksUpdated, DateOnly? ActionsFrom)
{
    /// <summary>
    /// The actions have no last-update column, so an increment asks again for the last 31 days of
    /// action dates before the newest stored one, for actions the provider adds late (accepted
    /// residual: one added later than that waits for the next full fetch, after a purge).
    /// </summary>
    public const int ActionsLookbackDays = 31;

    public static PricePlan FullHistory { get; } = new(true, null, null, null);

    /// <summary>`fetch full`, or `fetch since TICKERS STOCKS ACTIONS` (three dates); anything else is refused.</summary>
    public static PricePlan Parse(IReadOnlyList<string> args, DateOnly today)
    {
        ArgumentNullException.ThrowIfNull(args);
        if (args is ["fetch", "full"])
        {
            return FullHistory;
        }

        if (args is ["fetch", "since", var tickers, var stocks, var actions])
        {
            var from = Date(actions, today).AddDays(-ActionsLookbackDays);
            return new PricePlan(false, Date(tickers, today), Date(stocks, today), from < PriceDates.First ? PriceDates.First : from);
        }

        throw new SettingsException("usage: fetch full | fetch since <tickers YYYY-MM-DD> <stocks YYYY-MM-DD> <actions YYYY-MM-DD> | observe-bulk");
    }

    /// <summary>The window each table is asked for: from the first trade date (or the actions' lookback) to today.</summary>
    public PriceWindow WindowFor(PriceTable table, DateOnly today)
    {
        ArgumentNullException.ThrowIfNull(table);
        if (Full)
        {
            return new PriceWindow(PriceDates.First, today, null);
        }

        return table.Name switch
        {
            "tickers" => new PriceWindow(PriceDates.First, today, TickersUpdated),
            "stocks" => new PriceWindow(PriceDates.First, today, StocksUpdated),
            "actions" => new PriceWindow(ActionsFrom ?? PriceDates.First, today, null),
            _ => throw new ArgumentException("not a price table", nameof(table)),
        };
    }

    private static DateOnly Date(string text, DateOnly today) =>
        DateOnly.TryParseExact(text, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var date)
            && date >= PriceDates.First && date <= today
            ? date
            : throw new SettingsException("a date must be YYYY-MM-DD, from 1997-12-31 to today");
}

/// <summary>
/// The process's own environment, checked at the start (prices.md, section 1): .NET's redaction of
/// query strings stays on (the address holds the key) and no crash dump is written (a dump would
/// hold the key and the rows). Either variable set, whatever its value, stops the job.
/// </summary>
public static class EnvironmentGuard
{
    public static readonly IReadOnlyList<string> Forbidden =
        ["DOTNET_SYSTEM_NET_HTTP_DISABLEURIREDACTION", "DOTNET_DbgEnableMiniDump", "COMPlus_DbgEnableMiniDump"];

    public static void Check(Func<string, string?> read)
    {
        ArgumentNullException.ThrowIfNull(read);
        foreach (var name in Forbidden)
        {
            if (read(name) is not null)
            {
                throw new SettingsException($"{name} must not be set for the price job");
            }
        }
    }
}
