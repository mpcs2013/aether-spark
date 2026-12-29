// The early check of Ostium.ServiceAccounts 0.8.0 against our own Keycloak (exchange O-060). The
// stack test (tests/stack/run.sh) runs it on both architectures, on the auth-edge network, in the
// ingester's runtime image, with test clients and audiences it made through the admin API:
//
//   AetherSpark.ServiceAccounts.Check works|wrong-secret|unreachable|paused CONFIG-DIR [SIGNAL-DIR]
//
// CONFIG-DIR holds <mode>.json and the folder secrets-<mode> (key per file, as a service's secrets
// will be). The requests to the two resource servers never leave the process: a primary handler
// records them, so the check sees exactly what the block would send, and no resource server is
// needed. It prints one line per check, never a token or a secret, and exits 0 only when all passed.

using System.Buffers.Text;
using System.Diagnostics;
using System.Diagnostics.Metrics;
using System.Net;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Ostium.ServiceAccounts;

if (args.Length < 2 || args[0] is not ("works" or "wrong-secret" or "unreachable" or "paused"))
{
    Console.Error.WriteLine("usage: AetherSpark.ServiceAccounts.Check works|wrong-secret|unreachable|paused CONFIG-DIR [SIGNAL-DIR]");
    return 2;
}
var (mode, configDir) = (args[0], Path.GetFullPath(args[1]));
var signalDir = args.Length > 2 ? args[2] : null;

var capture = new LogCapture();
var clock = new ShiftedClock();
var recorders = new Dictionary<string, Recorder>(StringComparer.Ordinal);
var builder = Host.CreateApplicationBuilder(new HostApplicationBuilderSettings
{
    DisableDefaults = true,
    EnvironmentName = Environments.Production,
    ContentRootPath = AppContext.BaseDirectory,
});
builder.Configuration
    .AddJsonFile(Path.Combine(configDir, mode + ".json"), optional: false, reloadOnChange: false)
    .AddKeyPerFile(Path.Combine(configDir, "secrets-" + mode), optional: false);
builder.Logging.ClearProviders().SetMinimumLevel(LogLevel.Trace).AddProvider(capture);
builder.Services.AddSingleton<TimeProvider>(clock);
builder.AddOstiumServiceAccounts();
foreach (var (client, server) in new[] { ("agent1", "a"), ("agent1", "b"), ("agent2", "a"), ("agent2", "b") })
{
    var name = $"{client}-{server}";
    var recorder = recorders[name] = new Recorder();
    builder.Services.AddHttpClient(name)
        .ConfigurePrimaryHttpMessageHandler(() => recorder)
        .SetHandlerLifetime(Timeout.InfiniteTimeSpan)
        .AddServiceAccountToken(clientName: client, resourceServerName: server);
}

using var meters = new Meters();
using var host = builder.Build();
await host.StartAsync();
var config = host.Services.GetRequiredService<IConfiguration>();
var factory = host.Services.GetRequiredService<IHttpClientFactory>();
var checks = new Checks();

Uri Resource(string server) => new(config[$"ServiceAccounts:ResourceServers:{server}:Resource"]!);
string Audience(string server) => config[$"Check:Audiences:{server}"]!;
string ClientId(string client) => config[$"ServiceAccounts:Clients:{client}:ClientId"]!;
int EventId(string name) => int.Parse(config[$"ServiceAccounts:Events:{name}:Id"]!, System.Globalization.CultureInfo.InvariantCulture);
int RenewBefore() => int.Parse(config["ServiceAccounts:RenewBeforeExpirySeconds"] ?? "30", System.Globalization.CultureInfo.InvariantCulture);

async Task<string?> Send(string name, Uri uri)
{
    using var request = new HttpRequestMessage(HttpMethod.Get, uri);
    using var response = await factory.CreateClient(name).SendAsync(request);
    return recorders[name].LastBearer;
}

async Task<ServiceAccountTokenFailureReason?> Refusal(string name, Uri uri)
{
    try
    {
        await Send(name, uri);
        return null;
    }
    catch (ServiceAccountTokenException e)
    {
        return e.Reason;
    }
}

void Token(string what, string? token, string server, string client)
{
    if (token is null)
    {
        checks.Fail(what, "no Authorization: Bearer on the request");
        return;
    }
    var claims = Jwt.Payload(token);
    var audiences = Jwt.Audiences(claims);
    checks.That($"{what}: its one audience is {Audience(server)}",
        audiences.Length == 1 && audiences[0] == Audience(server), $"audiences: {string.Join(", ", audiences)}");
    checks.That($"{what}: issued to {ClientId(client)} (azp)",
        claims.TryGetProperty("azp", out var azp) && azp.GetString() == ClientId(client), "another azp");
    checks.That($"{what}: it has a subject (sub)",
        claims.TryGetProperty("sub", out var sub) && !string.IsNullOrEmpty(sub.GetString()), "no sub");
    var life = claims.GetProperty("exp").GetInt64() - claims.GetProperty("iat").GetInt64();
    checks.That($"{what}: it lives at most 300 s", life is > 0 and <= 300, $"{life} s");
    checks.That($"{what}: resource is ignored (the server's Resource is not an audience)",
        !audiences.Contains(Resource(server).AbsoluteUri) && !audiences.Contains(Resource(server).GetLeftPart(UriPartial.Authority)),
        "the Resource is an audience");
}

TimeSpan Lifetime(string token)
{
    var claims = Jwt.Payload(token);
    return TimeSpan.FromSeconds(claims.GetProperty("exp").GetInt64() - claims.GetProperty("iat").GetInt64());
}

var started = Stopwatch.StartNew();
var tokens = new List<string>();
switch (mode)
{
    case "works":
    {
        var a1 = await Send("agent1-a", new Uri(Resource("a"), "mcp/tools"));
        Token("agent1 for a", a1, "a", "agent1");
        var again = await Send("agent1-a", new Uri(Resource("a"), "mcp/tools"));
        checks.That("agent1 for a again: the cached token, no second request",
            again == a1 && meters.Count("CacheHits") >= 1, $"same token: {again == a1}, cache hits: {meters.Count("CacheHits")}");
        var b1 = await Send("agent1-b", Resource("b"));
        Token("agent1 for b", b1, "b", "agent1");
        checks.That("agent1 has one token for each resource server", b1 is not null && b1 != a1, "the same token");
        var a2 = await Send("agent2-a", Resource("a"));
        Token("agent2 for a", a2, "a", "agent2");
        var seenB2 = recorders["agent2-b"].Count;
        checks.That("agent2 for b (its audience scope not assigned): ScopeRefused, nothing sent",
            await Refusal("agent2-b", Resource("b")) == ServiceAccountTokenFailureReason.ScopeRefused && recorders["agent2-b"].Count == seenB2,
            "another outcome");
        var seenA1 = recorders["agent1-a"].Count;
        foreach (var (what, uri) in new[]
        {
            ("the other server's Resource", Resource("b")),
            ("a path outside a's Resource", new Uri(Resource("a"), "/other")),
            ("an encoded dot segment", new Uri(Resource("a").AbsoluteUri + "/%2e%2e/other")),
            ("an encoded slash", new Uri(Resource("a").AbsoluteUri + "%2Fother")),
            ("http instead of https", new UriBuilder(Resource("a")) { Scheme = "http", Port = 80 }.Uri),
        })
        {
            checks.That($"agent1's client for a refuses {what}: RequestOriginMismatch",
                await Refusal("agent1-a", uri) == ServiceAccountTokenFailureReason.RequestOriginMismatch, "another outcome");
        }
        checks.That("... and none of those requests was sent", recorders["agent1-a"].Count == seenA1, "a request was sent");
        // Renewal: the block's clock moves into the renewal window of agent1's token for a
        clock.Advance(Lifetime(a1!) - TimeSpan.FromSeconds(RenewBefore()) + TimeSpan.FromSeconds(5));
        var renewed = await Send("agent1-a", Resource("a"));
        checks.That("renewal: a new token for agent1 and a before the old one expires", renewed is not null && renewed != a1, "the old token");
        Token("the renewed token", renewed, "a", "agent1");
        checks.That("events: TokenAcquired for each of the three pairs, TokenRenewed, TokenFailed",
            capture.Events(EventId("TokenAcquired")) >= 3 && capture.Events(EventId("TokenRenewed")) >= 1 && capture.Events(EventId("TokenFailed")) >= 1,
            $"acquired {capture.Events(EventId("TokenAcquired"))}, renewed {capture.Events(EventId("TokenRenewed"))}, failed {capture.Events(EventId("TokenFailed"))}");
        tokens.AddRange(new[] { a1, b1, a2, renewed }.OfType<string>());
        break;
    }
    case "wrong-secret":
    {
        checks.That("agent1 with a wrong secret: InvalidClient",
            await Refusal("agent1-a", Resource("a")) == ServiceAccountTokenFailureReason.InvalidClient, "another outcome");
        checks.That("... after one attempt (a refusal is final)", meters.Count("TokenRequests") == 1, $"{meters.Count("TokenRequests")} attempts");
        checks.That("... with the event TokenFailed", capture.Events(EventId("TokenFailed")) >= 1, "no event");
        checks.That("... and nothing was sent", recorders["agent1-a"].Count == 0, "a request was sent");
        break;
    }
    case "unreachable":
    {
        var reason = await Refusal("agent1-a", Resource("a"));
        var bound = Bound(config);
        checks.That("a token endpoint nothing listens on: IdentityProviderUnreachable", reason == ServiceAccountTokenFailureReason.IdentityProviderUnreachable, $"{reason}");
        checks.That($"... retried, and within the retry bound ({bound.TotalSeconds:0} s)",
            meters.Count("TokenRequests") > 1 && started.Elapsed <= bound + TimeSpan.FromSeconds(3),
            $"{meters.Count("TokenRequests")} attempts in {started.Elapsed.TotalSeconds:0.0} s");
        checks.That("... with the events IdentityProviderUnreachable, then TokenFailed",
            capture.Order(EventId("IdentityProviderUnreachable"), EventId("TokenFailed")), "missing or in another order");
        checks.That("... and nothing was sent", recorders["agent1-a"].Count == 0, "a request was sent");
        break;
    }
    case "paused":
    {
        // Keycloak is running: a token first. The stack test then pauses Keycloak and says so.
        // Paused, not stopped: a stopped Keycloak's name is unknown to Docker's resolver, which
        // asks upstream from Traefik's network, and the egress rules drop that (E14). Paused, it
        // keeps its name and address and answers nothing, as a hung identity provider would.
        var first = await Send("agent1-a", Resource("a"));
        checks.That("before Keycloak pauses: a token for agent1 and a", first is not null, "no token");
        if (first is null || signalDir is null)
        {
            break;
        }
        await File.WriteAllTextAsync(Path.Combine(signalDir, "ready"), "ready\n");
        var paused = Path.Combine(signalDir, "paused");
        for (var i = 0; i < 240 && !File.Exists(paused); i++)
        {
            await Task.Delay(TimeSpan.FromSeconds(1));
        }
        checks.That("the stack test paused Keycloak", File.Exists(paused), "no signal within 240 s");
        clock.Advance(Lifetime(first) - TimeSpan.FromSeconds(RenewBefore()) + TimeSpan.FromSeconds(5));
        var during = await Send("agent1-a", Resource("a"));
        // The renewal may end after the call that started it was served
        for (var i = 0; i < 40 && meters.Count("RenewalFailures") == 0; i++)
        {
            await Task.Delay(TimeSpan.FromMilliseconds(500));
        }
        checks.That("Keycloak paused, in the renewal window: the old token is still sent",
            during == first && meters.Count("RenewalFailures") >= 1, $"same token: {during == first}, renewal failures: {meters.Count("RenewalFailures")}");
        clock.Advance(TimeSpan.FromSeconds(RenewBefore()));
        var sent = recorders["agent1-a"].Count;
        var watch = Stopwatch.StartNew();
        var reason = await Refusal("agent1-a", Resource("a"));
        checks.That("after it expired: no token is sent, the call fails with Timeout",
            reason == ServiceAccountTokenFailureReason.Timeout && recorders["agent1-a"].Count == sent,
            $"{reason?.ToString() ?? "no failure"}, requests sent: {recorders["agent1-a"].Count - sent}");
        checks.That($"... within the retry bound ({Bound(config).TotalSeconds:0} s)",
            watch.Elapsed <= Bound(config) + TimeSpan.FromSeconds(3), $"{watch.Elapsed.TotalSeconds:0.0} s");
        tokens.Add(first);
        break;
    }
}

// The log, at Trace for every category, the HttpClient loggers' structured state included: no
// secret and no token, and records from the block and from the clients, so the scan saw them
var secrets = config.GetSection("ServiceAccounts:Clients").GetChildren()
    .Select(c => c["ClientSecret"]).OfType<string>().Where(s => s.Length > 0).ToList();
var leaks = capture.Containing(secrets.Concat(tokens).Concat(tokens.SelectMany(t => t.Split('.'))).Where(s => s.Length >= 16));
checks.That($"log scan: {capture.Count} records at Trace, from the block and the clients, hold no secret or token",
    leaks == 0 && capture.FromCategory("Ostium.ServiceAccounts") && capture.FromCategory("System.Net.Http.HttpClient."),
    $"{leaks} records with a secret or token; block records: {capture.FromCategory("Ostium.ServiceAccounts")}, client records: {capture.FromCategory("System.Net.Http.HttpClient.")}");

await host.StopAsync();
return checks.Report();

static TimeSpan Bound(IConfiguration config)
{
    int Get(string key, int fallback) =>
        int.TryParse(config[$"ServiceAccounts:Retry:{key}"], System.Globalization.CultureInfo.InvariantCulture, out var v) ? v : fallback;
    var (attempts, timeout, backoff) = (Get("Attempts", 3), Get("AttemptTimeoutSeconds", 5), Get("FirstBackoffSeconds", 1));
    return TimeSpan.FromSeconds(attempts * timeout + backoff * ((1 << (attempts - 1)) - 1));
}

/// <summary>The checks' lines: PASS or FAIL, a name and, on a failure, a detail without values.</summary>
internal sealed class Checks
{
    private int _failed;

    public void That(string name, bool ok, string detail)
    {
        if (ok)
        {
            Console.WriteLine($"PASS  {name}");
        }
        else
        {
            Fail(name, detail);
        }
    }

    public void Fail(string name, string detail)
    {
        _failed++;
        Console.WriteLine($"FAIL  {name}: {detail}");
    }

    public int Report()
    {
        Console.WriteLine(_failed == 0 ? "service accounts check: all passed" : $"service accounts check: {_failed} failed");
        return _failed == 0 ? 0 : 1;
    }
}

/// <summary>The primary handler of each resource server client: records what would be sent, answers 200.</summary>
internal sealed class Recorder : HttpMessageHandler
{
    private readonly Lock _gate = new();
    private int _count;
    private string? _lastBearer;

    public int Count
    {
        get
        {
            lock (_gate)
            {
                return _count;
            }
        }
    }

    public string? LastBearer
    {
        get
        {
            lock (_gate)
            {
                return _lastBearer;
            }
        }
    }

    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var authorization = request.Headers.Authorization;
        lock (_gate)
        {
            _count++;
            _lastBearer = authorization?.Scheme == "Bearer" ? authorization.Parameter : null;
        }
        return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { RequestMessage = request });
    }
}

/// <summary>The block's clock, moved forward by the check; timers and delays keep real time.</summary>
internal sealed class ShiftedClock : TimeProvider
{
    private long _shift;

    public void Advance(TimeSpan by) => Interlocked.Add(ref _shift, by.Ticks);

    public override DateTimeOffset GetUtcNow() => base.GetUtcNow().AddTicks(Interlocked.Read(ref _shift));

    public override long GetTimestamp() =>
        base.GetTimestamp() + (long)(Interlocked.Read(ref _shift) * ((double)TimestampFrequency / TimeSpan.TicksPerSecond));
}

/// <summary>Every log record of every category: its message, structured state, scopes and exception.</summary>
internal sealed class LogCapture : ILoggerProvider, ISupportExternalScope
{
    private readonly Lock _gate = new();
    private readonly List<(string Category, int EventId, string Text)> _records = [];
    private IExternalScopeProvider _scopes = new LoggerExternalScopeProvider();

    public int Count
    {
        get
        {
            lock (_gate)
            {
                return _records.Count;
            }
        }
    }

    public ILogger CreateLogger(string categoryName) => new Logger(this, categoryName);

    public void SetScopeProvider(IExternalScopeProvider scopeProvider) => _scopes = scopeProvider;

    public void Dispose()
    {
    }

    public int Events(int id)
    {
        lock (_gate)
        {
            return _records.Count(r => r.EventId == id);
        }
    }

    public bool Order(int first, int then)
    {
        lock (_gate)
        {
            var i = _records.FindIndex(r => r.EventId == first);
            return i >= 0 && _records.FindIndex(i + 1, r => r.EventId == then) > i;
        }
    }

    public bool FromCategory(string prefix)
    {
        lock (_gate)
        {
            return _records.Any(r => r.Category.StartsWith(prefix, StringComparison.Ordinal));
        }
    }

    public int Containing(IEnumerable<string> values)
    {
        var list = values.ToList();
        lock (_gate)
        {
            return _records.Count(r => list.Any(v => r.Text.Contains(v, StringComparison.Ordinal)));
        }
    }

    private void Add(string category, EventId id, string text)
    {
        lock (_gate)
        {
            _records.Add((category, id.Id, text));
        }
    }

    private static void Append(System.Text.StringBuilder text, object? state)
    {
        text.Append('\n').Append(state);
        if (state is IEnumerable<KeyValuePair<string, object?>> pairs)
        {
            foreach (var (key, value) in pairs)
            {
                text.Append('\n').Append(key).Append('=').Append(value is System.Collections.IEnumerable e and not string
                    ? string.Join(",", e.Cast<object?>())
                    : value);
            }
        }
    }

    private sealed class Logger(LogCapture owner, string category) : ILogger
    {
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => owner._scopes.Push(state);

        public bool IsEnabled(LogLevel logLevel) => logLevel != LogLevel.None;

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception, Func<TState, Exception?, string> formatter)
        {
            var text = new System.Text.StringBuilder(formatter(state, exception));
            Append(text, state);
            owner._scopes.ForEachScope((scope, sb) => Append(sb, scope), text);
            text.Append('\n').Append(exception);
            owner.Add(category, eventId, text.ToString());
        }
    }
}

/// <summary>The block's instruments, counted by name (its configured names end with the option's).</summary>
internal sealed class Meters : IDisposable
{
    private readonly MeterListener _listener = new();
    private readonly Lock _gate = new();
    private readonly Dictionary<string, long> _counts = new(StringComparer.Ordinal);

    public Meters()
    {
        _listener.InstrumentPublished = (instrument, listener) =>
        {
            if (instrument.Meter.Name == ServiceAccountsTelemetryNames.MeterName)
            {
                listener.EnableMeasurementEvents(instrument);
            }
        };
        _listener.SetMeasurementEventCallback<long>((i, m, _, _) => Add(i, m));
        _listener.SetMeasurementEventCallback<int>((i, m, _, _) => Add(i, m));
        _listener.SetMeasurementEventCallback<double>((i, _, _, _) => Add(i, 1));
        _listener.Start();
    }

    /// <summary>The sum for the instrument whose configured name is aetherspark.check.&lt;option&gt;.</summary>
    public long Count(string option)
    {
        lock (_gate)
        {
            return _counts.GetValueOrDefault("aetherspark.check." + option.ToLowerInvariant());
        }
    }

    public void Dispose() => _listener.Dispose();

    private void Add(Instrument instrument, long value)
    {
        lock (_gate)
        {
            _counts[instrument.Name] = _counts.GetValueOrDefault(instrument.Name) + value;
        }
    }
}

/// <summary>An access token's claims, read without validation: the check looks, the server validates.</summary>
internal static class Jwt
{
    public static JsonElement Payload(string token)
    {
        var parts = token.Split('.');
        if (parts.Length != 3)
        {
            throw new FormatException("not a compact JWS");
        }
        using var document = JsonDocument.Parse(Base64Url.DecodeFromChars(parts[1]));
        return document.RootElement.Clone();
    }

    public static string[] Audiences(JsonElement claims) =>
        !claims.TryGetProperty("aud", out var aud) ? []
        : aud.ValueKind == JsonValueKind.Array ? [.. aud.EnumerateArray().Select(a => a.GetString() ?? "")]
        : [aud.GetString() ?? ""];
}
