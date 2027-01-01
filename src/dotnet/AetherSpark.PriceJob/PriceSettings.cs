using System.Globalization;

namespace AetherSpark.Prices;

/// <summary>
/// Where the price job finds the provider, its key, the database and the price folder. The defaults
/// are the stack's container paths (deploy/compose/stack/compose.yaml); the stack test overrides
/// the API's address (a stand-in under .test, through the same proxy) and its root. Read from <c>Prices__*</c> environment variables only, so no
/// configuration file or package can add a setting.
/// </summary>
public sealed record PriceSettings
{
    public const string ProviderApi = "https://api.sharadar.com/v1.0/data/";

    /// <summary>The provider's data route, ending in a slash: each table is a path below it.</summary>
    public Uri ApiBase { get; init; } = new(ProviderApi);

    /// <summary>The runtime proxy (egress.md), always: it allows the price job's fixed address its own hosts only.</summary>
    public Uri? Proxy { get; init; }

    /// <summary>
    /// The stack test's stand-in API only: the root its certificate chains to, trusted for a host
    /// under the reserved <c>.test</c> name (RFC 6761) and for nothing else. The provider's
    /// certificate is always checked against the system's roots.
    /// </summary>
    public string? ApiRootCertificateFile { get; init; }

    /// <summary>The provider's key (an entered secret of kind api-key, prices.md section 1).</summary>
    public string ApiKeyFile { get; init; } = "/run/secrets/price-api-key";

    public required string DatabaseHost { get; init; }

    public int DatabasePort { get; init; } = 5432;

    public string DatabaseName { get; init; } = "research";

    public string DatabaseUser { get; init; } = "price_job";

    public string DatabasePasswordFile { get; init; } = "/run/secrets/postgres-data-price-job-password";

    /// <summary>The stack CA's root, the only trust anchor for the database's certificate.</summary>
    public string RootCertificateFile { get; init; } = "/ca-certs/root_ca.crt";

    /// <summary>The price raw folder (policy.json <c>price_dirs</c>); each batch gets a folder here.</summary>
    public string PricesDirectory { get; init; } = "/prices";

    /// <summary>
    /// Rows asked for per request, at most the provider's documented default of 10,000 (no maximum is
    /// stated, and a lower cap would hide rows): a window that returns this many is split in two.
    /// </summary>
    public int RowLimit { get; init; } = 10_000;

    /// <summary>The largest file stored, as the contract allows (1 GiB).</summary>
    public long MaxFileBytes { get; init; } = 1L << 30;

    /// <summary>
    /// The largest single answer read into memory (a window's rows; a real page of 10,000 rows is a
    /// few MB), kept well inside the container's 512 MB with the copies a page passes through.
    /// </summary>
    public long MaxAnswerBytes { get; init; } = 16L * 1024 * 1024;

    /// <summary>Free space the price folder must have before a batch starts: three files of up to 1 GiB and a margin.</summary>
    public long MinFreeBytes { get; init; } = 4L << 30;

    /// <summary>The least time between two requests; the provider states no limit.</summary>
    public TimeSpan RequestSpacing { get; init; } = TimeSpan.FromMilliseconds(500);

    /// <summary>The first retry's wait; it grows exponentially, with jitter.</summary>
    public TimeSpan RetryDelay { get; init; } = TimeSpan.FromSeconds(2);

    public static PriceSettings FromEnvironment(Func<string, string?> read)
    {
        ArgumentNullException.ThrowIfNull(read);
        string? Get(string name) => read("Prices__" + name) is { Length: > 0 } v ? v : null;
        var place = read("AETHERSPARK_PLACE") is { Length: > 0 } p ? p : "localhost";
        var defaults = new PriceSettings { DatabaseHost = $"postgres-data.svc.aether.{place}" };
        try
        {
            return Read(defaults, Get);
        }
        catch (Exception e) when (e is FormatException or OverflowException or UriFormatException)
        {
            // The value is not printed (the build's security review, finding 7)
            throw new SettingsException("Prices: a Prices__ setting does not have its form", e);
        }
    }

    private static PriceSettings Read(PriceSettings defaults, Func<string, string?> Get)
    {
        var settings = defaults with
        {
            ApiBase = Get("ApiBase") is { } api ? new Uri(api.EndsWith('/') ? api : api + "/", UriKind.Absolute) : defaults.ApiBase,
            Proxy = Get("Proxy") is { } proxy ? new Uri(proxy, UriKind.Absolute) : null,
            ApiRootCertificateFile = Get("ApiRootCertificateFile"),
            ApiKeyFile = Get("ApiKeyFile") ?? defaults.ApiKeyFile,
            DatabaseHost = Get("DatabaseHost") ?? defaults.DatabaseHost,
            DatabasePort = Get("DatabasePort") is { } port ? int.Parse(port, CultureInfo.InvariantCulture) : defaults.DatabasePort,
            DatabaseName = Get("DatabaseName") ?? defaults.DatabaseName,
            DatabaseUser = Get("DatabaseUser") ?? defaults.DatabaseUser,
            DatabasePasswordFile = Get("DatabasePasswordFile") ?? defaults.DatabasePasswordFile,
            RootCertificateFile = Get("RootCertificateFile") ?? defaults.RootCertificateFile,
            PricesDirectory = Get("PricesDirectory") ?? defaults.PricesDirectory,
            RowLimit = Get("RowLimit") is { } limit ? int.Parse(limit, CultureInfo.InvariantCulture) : defaults.RowLimit,
            MinFreeBytes = Get("MinFreeBytes") is { } free ? long.Parse(free, CultureInfo.InvariantCulture) : defaults.MinFreeBytes,
            RequestSpacing = Get("RequestSpacing") is { } spacing ? TimeSpan.Parse(spacing, CultureInfo.InvariantCulture) : defaults.RequestSpacing,
            RetryDelay = Get("RetryDelay") is { } delay ? TimeSpan.Parse(delay, CultureInfo.InvariantCulture) : defaults.RetryDelay,
        };
        settings.Check();
        return settings;
    }

    /// <summary>
    /// Refuses settings that would weaken the design: an address other than HTTPS, an address with
    /// a query, no proxy, a root of its own for any host but a <c>.test</c> stand-in, a row limit
    /// above the documented default.
    /// </summary>
    public void Check()
    {
        if (RowLimit is < 2 or > 10_000)
        {
            throw new SettingsException("Prices:RowLimit must be between 2 and 10000");
        }

        if (!string.IsNullOrEmpty(ApiBase.Query) || !string.IsNullOrEmpty(ApiBase.UserInfo) || !string.IsNullOrEmpty(ApiBase.Fragment))
        {
            throw new SettingsException("Prices:ApiBase must be a plain address, without a query or user");
        }

        // HTTPS only, the stack test's stand-in included (PR 3, second part): the key is in the
        // address, which only the API's end of the TLS connection reads
        if (ApiBase.Scheme != Uri.UriSchemeHttps)
        {
            throw new SettingsException("Prices:ApiBase must use https");
        }

        // Only through the runtime proxy, which allows the price job's fixed address its own hosts
        // (egress.md, per-client lists)
        if (Proxy is null)
        {
            throw new SettingsException("Prices:Proxy is required: the provider is reached only through the runtime proxy");
        }

        // A root of its own only for the stack test's stand-in, under the reserved .test name, which
        // no public host has and no real list holds; a .test host is never checked against the
        // system's roots, so it needs one
        var standIn = ApiBase.HostNameType == UriHostNameType.Dns && ApiBase.Host.EndsWith(".test", StringComparison.OrdinalIgnoreCase);
        if (ApiRootCertificateFile is not null && !standIn)
        {
            throw new SettingsException("Prices:ApiRootCertificateFile is only for a stand-in under the reserved .test name");
        }

        if (standIn && ApiRootCertificateFile is null)
        {
            throw new SettingsException("Prices:ApiBase under .test needs the stand-in's root (Prices:ApiRootCertificateFile)");
        }

        if (MinFreeBytes < 0 || MaxAnswerBytes <= 0 || RequestSpacing < TimeSpan.Zero || RetryDelay < TimeSpan.Zero)
        {
            throw new SettingsException("Prices: a limit is out of range");
        }
    }
}

/// <summary>A setting or an environment that the job refuses to start with.</summary>
public sealed class SettingsException : Exception
{
    public SettingsException()
    {
    }

    public SettingsException(string message)
        : base(message)
    {
    }

    public SettingsException(string message, Exception innerException)
        : base(message, innerException)
    {
    }
}
