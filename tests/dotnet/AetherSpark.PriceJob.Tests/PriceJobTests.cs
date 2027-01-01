using System.Globalization;
using System.Net;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Text.RegularExpressions;
using System.Web;
using AetherSpark.Prices;
using ContractJob = AetherSpark.Contracts.PriceJob;

namespace AetherSpark.Prices.Tests;

/// <summary>
/// The price job (docs/architecture/prices.md, section 1) against a scripted stand-in of the
/// provider's API: made-up rows only. Every test that sees a failure also checks that the made-up key
/// is in no message.
/// </summary>
public sealed partial class PriceJobTests : IDisposable
{
    private const string Key = "made-up-key-0001";
    private static readonly DateOnly Today = new(2027, 1, 4);
    private static readonly string[] TickersAndStocks = ["tickers", "stocks"];
    private static readonly string[] ThreeTickers = ["AAA", "BBB", "CCC"];
    private readonly string folder = Directory.CreateTempSubdirectory("price-job-tests-").FullName;

    public void Dispose()
    {
        Directory.Delete(folder, recursive: true);
    }

    private PriceSettings Settings(int rowLimit = 10_000) => new PriceSettings
    {
        DatabaseHost = "unused",
        ApiBase = new Uri("https://api.prices.test/v1.0/data/"),
        PricesDirectory = folder,
        RowLimit = rowLimit,
        MinFreeBytes = 0,
        RequestSpacing = TimeSpan.Zero,
        RetryDelay = TimeSpan.Zero,
    };

    // ---- the key -------------------------------------------------------------------------------

    [Theory]
    [InlineData("test-api-key")]
    [InlineData("Abc_123-xyzXYZ00")]
    public void AKeyOfTheApiKeyFormIsAccepted(string value) => Assert.Equal("(the price API key)", ApiKey.Parse(value).ToString());

    [Theory]
    [InlineData("short")]
    [InlineData("has a space in it")]
    [InlineData("amp&ersand-0001")]
    [InlineData("line\nbreak-00001")]
    [InlineData("percent%20key-01")]
    public void AnyOtherKeyIsRefusedWithoutQuotingIt(string value)
    {
        var e = Assert.Throws<SettingsException>(() => ApiKey.Parse(value));
        Assert.DoesNotContain(value, e.Message, StringComparison.Ordinal);
    }

    // ---- the addresses -------------------------------------------------------------------------

    [Fact]
    public void AWindowAsksForItsColumnsDatesAndLimitWithTheKeyLast()
    {
        var uri = PriceRequests.Window(new Uri(PriceSettings.ProviderApi), PriceTable.Stocks,
            new PriceWindow(PriceDates.First, Today, new DateOnly(2027, 1, 2)), 10_000, ApiKey.Parse(Key));
        Assert.Equal("https://api.sharadar.com/v1.0/data/stocks", uri.GetLeftPart(UriPartial.Path));
        var query = HttpUtility.ParseQueryString(uri.Query);
        Assert.Equal("csv", query["format"]);
        Assert.Equal("ticker,date,close,volume,closeadj,closeunadj,lastupdated", query["fields"]);
        Assert.Equal("1997-12-31", query["from"]);
        Assert.Equal("2027-01-04", query["to"]);
        Assert.Equal("10000", query["limit"]);
        Assert.Equal("2027-01-02", query["lastupdated.gte"]);
        Assert.EndsWith("&api_key=" + Key, uri.Query, StringComparison.Ordinal);
    }

    [Fact]
    public void TheTickersAreThoseOfTheStocksTableInTheProvidersColumnOrder()
    {
        var uri = PriceRequests.Window(new Uri(PriceSettings.ProviderApi), PriceTable.Tickers,
            new PriceWindow(PriceDates.First, Today, null), 10_000, ApiKey.Parse(Key));
        var query = HttpUtility.ParseQueryString(uri.Query);
        Assert.Equal("stocks", query["table"]);
        Assert.Equal("table,permaticker,ticker,name,isdelisted,category,siccode,lastupdated,firstpricedate,lastpricedate,secfilings", query["fields"]);
        Assert.Null(query["lastupdated.gte"]);
    }

    [Fact]
    public void TheActionsHaveNoLastUpdateFilter() =>
        Assert.Throws<InvalidOperationException>(() => PriceRequests.Window(new Uri(PriceSettings.ProviderApi), PriceTable.Actions,
            new PriceWindow(PriceDates.First, Today, Today), 10_000, ApiKey.Parse(Key)));

    [Fact]
    public void AWindowSplitsIntoTwoHalvesThatMeetWithoutAGap()
    {
        var (first, second) = new PriceWindow(new DateOnly(2027, 1, 1), new DateOnly(2027, 1, 4), null).Split();
        Assert.Equal((new DateOnly(2027, 1, 1), new DateOnly(2027, 1, 2)), (first.From, first.To));
        Assert.Equal((new DateOnly(2027, 1, 3), new DateOnly(2027, 1, 4)), (second.From, second.To));
        Assert.Throws<InvalidOperationException>(() => new PriceWindow(Today, Today, null).Split());
    }

    // ---- the answer ------------------------------------------------------------------------------

    [Fact]
    public void AnAnswerThatIsNotTheHeaderAskedForIsRefusedWithoutQuotingIt()
    {
        var e = Assert.Throws<PriceRefusedException>(() => PriceCsv.Rows(PriceTable.Stocks, "Exceeds free tier\n"));
        Assert.Equal("header stocks", e.Message);
        Assert.Throws<PriceRefusedException>(() => PriceCsv.Rows(PriceTable.Stocks, "ticker,date,open,close\nAAA,2027-01-04,1,2\n"));
    }

    [Fact]
    public void RowsAreCountedAsRecordsAQuotedLineEndIncluded()
    {
        var header = PriceTable.Actions.Header;
        var page = PriceCsv.Rows(PriceTable.Actions,
            "\uFEFF" + header + "\r\n2027-01-04,split,AAA,\"Made-up\nCo\",2,,\r\n2027-01-03,dividend,AAA,Made-up Co,0.5,,");
        Assert.Equal(2, page.Rows);
        Assert.Equal(3, page.AtMost); // the line ends: an upper bound, for the split only
        Assert.EndsWith("\n", page.Text, StringComparison.Ordinal);
        Assert.Equal(new PricePage(0, 0, ""), PriceCsv.Rows(PriceTable.Actions, ""));
        Assert.Equal(0, PriceCsv.Rows(PriceTable.Actions, header + "\n").Rows);
    }

    [Fact]
    public void AQuoteInTheMiddleOfAFieldCannotHideAFullPage()
    {
        // Two quotes mid-field pair up across lines: quote-aware, the four lines read as fewer records
        var header = PriceTable.Actions.Header;
        var answer = header + "\n2027-01-04,split,AAA,Made 5\" Co,2,,\n2027-01-03,split,BBB,x,2,,\n"
            + "2027-01-02,split,CCC,Made 6\" Co,2,,\n2027-01-01,split,DDD,y,2,,\n";
        var page = PriceCsv.Rows(PriceTable.Actions, answer);
        Assert.True(page.Rows < 4);
        Assert.Equal(4, page.AtMost);
    }

    [Fact]
    public async Task APageMadeShortByAQuoteMidFieldIsNeverTakenAsComplete()
    {
        // Four rows, a limit of 4: the quote-aware count alone would see fewer and stop there. The
        // line count splits the window; each half then holds one quote never closed and is refused,
        // so the run ends without a batch instead of with rows missing
        var api = new StandIn();
        api.Stocks.AddRange([
            $"AAA,{PriceDates.Text(Today)},1,1,1,1,2027-01-04", $"BB\"B,{PriceDates.Text(Today.AddDays(-1))},1,1,1,1,2027-01-04",
            $"CCC,{PriceDates.Text(Today.AddDays(-2))},1,1,1,1,2027-01-04", $"DD\"D,{PriceDates.Text(Today.AddDays(-3))},1,1,1,1,2027-01-04",
        ]);
        var e = await Assert.ThrowsAsync<PriceRefusedException>(() => RunAsync(api, PricePlan.FullHistory, 4, _ => Assert.Fail("queued")));
        Assert.Equal("text stocks (an open quote)", e.Message);
        Assert.True(api.Requests.Count(r => r.Table == "stocks") > 1, "the full page was split");
        Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
    }

    [Fact]
    public void AnAnswerEndingInsideAQuoteIsRefused()
    {
        var e = Assert.Throws<PriceRefusedException>(() =>
            PriceCsv.Rows(PriceTable.Actions, PriceTable.Actions.Header + "\n2027-01-04,split,AAA,\"Made Co,2,,\n"));
        Assert.Equal("text actions (an open quote)", e.Message);
    }

    // ---- the run against the stand-in ------------------------------------------------------------

    [Fact]
    public async Task AFullRunStoresEachTableUnderOneHeaderSplittingFullWindows()
    {
        var api = new StandIn();
        api.Stocks.AddRange(Enumerable.Range(0, 9).Select(i => $"AAA,{PriceDates.Text(Today.AddDays(-i))},10.{i},100,10.{i},10.{i},2027-01-04"));
        api.Tickers.Add("stocks,901001,AAA,Made-up Co,N,Domestic Common Stock,3571,2027-01-04,2020-01-02,2027-01-04,https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000901001");
        ContractJob? queued = null;
        var (code, output) = await RunAsync(api, PricePlan.FullHistory, 4, job => queued = job);
        Assert.Equal(0, code);
        Assert.NotNull(queued);
        Assert.Empty(queued!.Validate());
        Assert.Equal(TickersAndStocks, queued.Files.Select(f => f.Table).ToArray());
        var stocks = await File.ReadAllLinesAsync(Path.Combine(folder, queued.BatchId, "stocks.csv"), TestContext.Current.CancellationToken);
        Assert.Equal(PriceTable.Stocks.Header, stocks[0]);
        Assert.Equal(10, stocks.Length);
        Assert.Single(stocks, l => l == PriceTable.Stocks.Header);
        Assert.Contains("stocks 9 rows", output, StringComparison.Ordinal);
        Assert.True(api.Requests.Count(r => r.Table == "stocks") > 1, "a full window is split");
        Assert.All(api.Requests, r => Assert.True(r.KeyMatched && r.From is not null && r.To is not null));
        Assert.DoesNotContain(Key, output, StringComparison.Ordinal);
    }

    [Fact]
    public async Task AnIncrementAsksFromTheStoresDates()
    {
        var api = new StandIn();
        api.Stocks.Add($"AAA,{PriceDates.Text(Today)},10.5,100,10.5,10.5,2027-01-04");
        var plan = PricePlan.Parse(["fetch", "since", "2027-01-02", "2027-01-03", "2027-01-01"], Today);
        var (code, _) = await RunAsync(api, plan, 10_000, _ => { });
        Assert.Equal(0, code);
        Assert.Contains(api.Requests, r => r.Table == "stocks" && r.Updated == "2027-01-03" && r.From == "1997-12-31");
        Assert.Contains(api.Requests, r => r.Table == "tickers" && r.Updated == "2027-01-02");
        Assert.Contains(api.Requests, r => r.Table == "actions" && r.From == "2026-12-01" && r.Updated is null);
    }

    [Fact]
    public async Task NothingNewMakesNoBatchAndLeavesNoFolder()
    {
        var (code, output) = await RunAsync(new StandIn(), PricePlan.FullHistory, 10_000, _ => Assert.Fail("queued"));
        Assert.Equal(0, code);
        Assert.Contains("nothing new", output, StringComparison.Ordinal);
        Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
    }

    [Theory]
    [InlineData(HttpStatusCode.Found, "redirect stocks 302")]
    [InlineData(HttpStatusCode.Forbidden, "answer stocks 403")]
    [InlineData(HttpStatusCode.InternalServerError, "answer stocks 500")]
    public async Task AnAnswerOtherThanOkRefusesTheRunAndRemovesItsFolder(HttpStatusCode status, string message)
    {
        var api = new StandIn { StocksStatus = status };
        var e = await Assert.ThrowsAsync<PriceRefusedException>(() => RunAsync(api, PricePlan.FullHistory, 10_000, _ => Assert.Fail("queued")));
        Assert.Equal(message, e.Message);
        Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
    }

    [Fact]
    public async Task AFullPageForOneDayIsRefused()
    {
        var api = new StandIn();
        api.Stocks.AddRange(ThreeTickers.Select(t => $"{t},{PriceDates.Text(Today)},1,1,1,1,2027-01-04"));
        var e = await Assert.ThrowsAsync<PriceRefusedException>(() => RunAsync(api, PricePlan.FullHistory, 3, _ => { }));
        Assert.StartsWith("window stocks", e.Message, StringComparison.Ordinal);
        Assert.Empty(Directory.EnumerateFileSystemEntries(folder));
    }

    [Fact]
    public async Task TheObserveRunPrintsTheRedirectsHostOnly()
    {
        var api = new StandIn { BulkLocation = new Uri("https://bulk.example.test/files/stocks.zip?signature=made-up-secret") };
        var output = new StringWriter(CultureInfo.InvariantCulture);
        using var client = PriceHttp.CreateClient(Settings(), TimeProvider.System, api);
        var code = await new PriceRun(Settings(), client, ApiKey.Parse(Key), TimeProvider.System, output, (_, _) => Task.CompletedTask)
            .ObserveBulkAsync(CancellationToken.None);
        Assert.Equal(0, code);
        Assert.Contains("host bulk.example.test", output.ToString(), StringComparison.Ordinal);
        Assert.DoesNotContain("signature", output.ToString(), StringComparison.Ordinal);
        Assert.DoesNotContain("/files/", output.ToString(), StringComparison.Ordinal);
        Assert.Single(api.Requests);
    }

    // ---- the plan, the settings, the environment -------------------------------------------------

    [Fact]
    public void ThePlanTakesFullOrThreeCheckedDates()
    {
        Assert.True(PricePlan.Parse(["fetch", "full"], Today).Full);
        Assert.Equal(PriceDates.First, PricePlan.Parse(["fetch", "since", "2027-01-01", "2027-01-01", "1998-01-10"], Today).ActionsFrom);
        Assert.Throws<SettingsException>(() => PricePlan.Parse(["fetch"], Today));
        Assert.Throws<SettingsException>(() => PricePlan.Parse(["fetch", "since", "2027-01-05", "2027-01-01", "2027-01-01"], Today));
        Assert.Throws<SettingsException>(() => PricePlan.Parse(["fetch", "since", "1997-12-30", "2027-01-01", "2027-01-01"], Today));
        Assert.Throws<SettingsException>(() => PricePlan.Parse(["fetch", "since", "2027-1-1", "2027-01-01", "2027-01-01"], Today));
    }

    private const string RuntimeProxy = "http://172.30.10.2:3128";

    [Theory]
    [InlineData("http://api.sharadar.com/v1.0/data/", RuntimeProxy, null)]
    // The plain-HTTP stand-in without the proxy, allowed before PR 3's second part
    [InlineData("http://price-stub:8080/v1.0/data/", null, null)]
    [InlineData("http://price-stub:8080/v1.0/data/", RuntimeProxy, null)]
    [InlineData("https://api.sharadar.com/v1.0/data/?api_key=x", RuntimeProxy, null)]
    [InlineData("ftp://price-stub/v1.0/data/", RuntimeProxy, null)]
    // No proxy: the runtime proxy's per-client list is the only way out
    [InlineData("https://api.sharadar.com/v1.0/data/", null, null)]
    // A root of its own for the provider, an address, or a name that only contains .test
    [InlineData("https://api.sharadar.com/v1.0/data/", RuntimeProxy, "/stand-in/root.crt")]
    [InlineData("https://172.30.30.9/v1.0/data/", RuntimeProxy, "/stand-in/root.crt")]
    [InlineData("https://api.prices.test.example.org/v1.0/data/", RuntimeProxy, "/stand-in/root.crt")]
    [InlineData("https://api.sharadar.com.test.example/v1.0/data/", RuntimeProxy, "/stand-in/root.crt")]
    // A .test stand-in without its root: it would be checked against nothing it chains to
    [InlineData("https://api.prices.test/v1.0/data/", RuntimeProxy, null)]
    [InlineData("https://api.prices.test/v1.0/data/", null, "/stand-in/root.crt")]
    public void SettingsThatWeakenTheDesignAreRefused(string api, string? proxy, string? root)
    {
        var settings = Settings() with { ApiBase = new Uri(api), Proxy = proxy is null ? null : new Uri(proxy), ApiRootCertificateFile = root };
        Assert.Throws<SettingsException>(settings.Check);
    }

    [Theory]
    [InlineData("https://api.sharadar.com/v1.0/data/", null)]
    [InlineData("https://api.prices.test/v1.0/data/", "/stand-in/root.crt")]
    [InlineData("https://API.Prices.TEST/v1.0/data/", "/stand-in/root.crt")]
    public void TheProviderAndATestStandInThroughTheProxyAreAccepted(string api, string? root) =>
        (Settings() with { ApiBase = new Uri(api), Proxy = new Uri(RuntimeProxy), ApiRootCertificateFile = root }).Check();

    [Fact]
    public void FromTheEnvironmentTheProxyIsRequired()
    {
        var env = new Dictionary<string, string> { ["Prices__DatabaseHost"] = "db" };
        Assert.Throws<SettingsException>(() => PriceSettings.FromEnvironment(n => env.GetValueOrDefault(n)));
        env["Prices__Proxy"] = RuntimeProxy;
        Assert.Null(PriceSettings.FromEnvironment(n => env.GetValueOrDefault(n)).ApiRootCertificateFile);
    }

    [Fact]
    public void AStandInsRootIsTheOnlyTrustAnchor()
    {
        var file = Path.Combine(folder, "root.crt");
        using var key = ECDsa.Create();
        var request = new CertificateRequest("CN=stand-in root", key, HashAlgorithmName.SHA256);
        using var root = request.CreateSelfSigned(DateTimeOffset.UtcNow.AddMinutes(-1), DateTimeOffset.UtcNow.AddHours(1));
        File.WriteAllText(file, root.ExportCertificatePem());
        var policy = PriceHttp.StandInChain(file);
        Assert.Equal(X509ChainTrustMode.CustomRootTrust, policy.TrustMode);
        Assert.Equal(root.Thumbprint, Assert.Single(policy.CustomTrustStore).Thumbprint);

        // Two certificates in the file: refused, so no second root comes in beside it
        File.AppendAllText(file, root.ExportCertificatePem());
        Assert.Throws<SettingsException>(() => PriceHttp.StandInChain(file));
    }

    [Fact]
    public void WithoutAStandInsRootTheSystemsRootsCheckTheProvider()
    {
        using var handler = PriceHttp.PrimaryHandler(Settings() with { ApiBase = new Uri(PriceSettings.ProviderApi), Proxy = new Uri(RuntimeProxy) });
        Assert.Null(handler.SslOptions.CertificateChainPolicy);
        Assert.True(handler.UseProxy);
    }

    [Fact]
    public void ARowLimitAboveTheDocumentedDefaultIsRefused() =>
        Assert.Throws<SettingsException>((Settings() with { RowLimit = 10_001 }).Check);

    [Theory]
    [InlineData("DOTNET_SYSTEM_NET_HTTP_DISABLEURIREDACTION")]
    [InlineData("DOTNET_DbgEnableMiniDump")]
    public void TheJobRefusesAnEnvironmentThatWouldExposeTheKey(string name)
    {
        Assert.Throws<SettingsException>(() => EnvironmentGuard.Check(n => n == name ? "0" : null));
        EnvironmentGuard.Check(_ => null);
    }

    [Fact]
    public void ABatchIdHasTheContractsForm() =>
        Assert.Matches("^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$", BatchFolder.NewId(DateTimeOffset.UtcNow));

    private async Task<(int Code, string Output)> RunAsync(StandIn api, PricePlan plan, int rowLimit, Action<ContractJob> queued)
    {
        var settings = Settings(rowLimit);
        var output = new StringWriter(CultureInfo.InvariantCulture);
        using var client = PriceHttp.CreateClient(settings, TimeProvider.System, api);
        var run = new PriceRun(settings, client, ApiKey.Parse(Key), new FixedTime(Today), output, (job, _) =>
        {
            queued(job);
            return Task.CompletedTask;
        });
        var code = await run.FetchAsync(plan, CancellationToken.None);
        return (code, output.ToString());
    }

    private sealed class FixedTime(DateOnly day) : TimeProvider
    {
        public override DateTimeOffset GetUtcNow() => new(day.ToDateTime(new TimeOnly(5, 0, 12)), TimeSpan.Zero);
    }

    private sealed record Seen(string Table, string? From, string? To, string? Updated, bool KeyMatched);

    /// <summary>A scripted API: each table's made-up rows, filtered by the window's dates and the row limit.</summary>
    private sealed class StandIn : HttpMessageHandler
    {
        public List<string> Tickers { get; } = [];

        public List<string> Actions { get; } = [];

        public List<string> Stocks { get; } = [];

        public List<Seen> Requests { get; } = [];

        public HttpStatusCode StocksStatus { get; init; } = HttpStatusCode.OK;

        public Uri? BulkLocation { get; init; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var uri = request.RequestUri!;
            var table = uri.AbsolutePath.Split('/')[^1];
            var query = HttpUtility.ParseQueryString(uri.Query);
            Requests.Add(new Seen(table, query["from"], query["to"], query["lastupdated.gte"], query["api_key"] == Key));
            if (query["years"] is not null)
            {
                var redirect = new HttpResponseMessage(HttpStatusCode.Found);
                redirect.Headers.Location = BulkLocation;
                return Task.FromResult(redirect);
            }

            if (table == "stocks" && StocksStatus != HttpStatusCode.OK)
            {
                return Task.FromResult(new HttpResponseMessage(StocksStatus));
            }

            var (rows, header, dateColumn) = table switch
            {
                "tickers" => (Tickers, PriceTable.Tickers.Header, 9),
                "actions" => (Actions, PriceTable.Actions.Header, 0),
                _ => (Stocks, PriceTable.Stocks.Header, 1),
            };
            var from = DateOnly.Parse(query["from"]!, CultureInfo.InvariantCulture);
            var to = DateOnly.Parse(query["to"]!, CultureInfo.InvariantCulture);
            var limit = int.Parse(query["limit"]!, CultureInfo.InvariantCulture);
            // A plain split: no made-up row holds a comma inside quotes
            var chosen = rows.Where(r => DateOnly.Parse(r.Split(',')[dateColumn], CultureInfo.InvariantCulture) is var d && d >= from && d <= to)
                .Take(limit);
            var body = header + "\n" + string.Concat(chosen.Select(r => r + "\n"));
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(body, Encoding.UTF8, "text/csv") });
        }
    }
}
