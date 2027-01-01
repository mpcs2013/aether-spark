using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
using Microsoft.Extensions.Http.Resilience;
using Polly;

namespace AetherSpark.Prices;

/// <summary>
/// The provider's HTTP client (prices.md, section 1), built here rather than by a client factory, so
/// no logging handler sees an address (which holds the key). From the outside in: a total timeout,
/// retries with exponential backoff and jitter on 429, 408, 5xx and no answer (honouring Retry-After,
/// at most two minutes), a timeout per attempt, the pace before each attempt, then the network.
/// Redirects are never followed, cookies never kept; always through the configured proxy.
/// </summary>
public static class PriceHttp
{
    public const int MaxRetries = 4;

    public static HttpClient CreateClient(PriceSettings settings, TimeProvider time, HttpMessageHandler network)
    {
        ArgumentNullException.ThrowIfNull(settings);
        var pipeline = new ResiliencePipelineBuilder<HttpResponseMessage>()
            .AddTimeout(TimeSpan.FromMinutes(10))
            .AddRetry(new HttpRetryStrategyOptions
            {
                MaxRetryAttempts = MaxRetries,
                BackoffType = DelayBackoffType.Exponential,
                UseJitter = true,
                Delay = settings.RetryDelay,
                MaxDelay = TimeSpan.FromMinutes(2),
                ShouldRetryAfterHeader = true,
            })
            .AddTimeout(TimeSpan.FromSeconds(120))
            .Build();
#pragma warning disable CA2000 // The client owns and disposes the handler chain
        var client = new HttpClient(new ResilienceHandler(pipeline)
        {
            InnerHandler = new PacingHandler(time, settings.RequestSpacing) { InnerHandler = network },
        })
        {
            Timeout = Timeout.InfiniteTimeSpan,
        };
#pragma warning restore CA2000
        client.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "AetherSpark-price-job");
        client.DefaultRequestHeaders.TryAddWithoutValidation("Accept", "text/csv, */*;q=0.1");
        return client;
    }

    public static SocketsHttpHandler PrimaryHandler(PriceSettings settings)
    {
        ArgumentNullException.ThrowIfNull(settings);
        var handler = new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            UseProxy = settings.Proxy is not null,
            Proxy = settings.Proxy is null ? null : new WebProxy(settings.Proxy),
            UseCookies = false,
            AutomaticDecompression = DecompressionMethods.All,
            ConnectTimeout = TimeSpan.FromSeconds(15),
            PooledConnectionLifetime = TimeSpan.FromMinutes(5),
        };
        if (settings.ApiRootCertificateFile is { } rootFile)
        {
            handler.SslOptions = new SslClientAuthenticationOptions { CertificateChainPolicy = StandInChain(rootFile) };
        }

        return handler;
    }

    /// <summary>
    /// The stack test's stand-in (a <c>.test</c> host only, <see cref="PriceSettings.Check"/>): its
    /// chain must end in the given root and no other, the system's included; the host name is still
    /// checked against the certificate.
    /// </summary>
    public static X509ChainPolicy StandInChain(string rootFile)
    {
        var roots = new X509Certificate2Collection();
        roots.ImportFromPemFile(rootFile);
        if (roots.Count != 1)
        {
            throw new SettingsException("Prices:ApiRootCertificateFile must hold exactly one certificate");
        }

        var policy = new X509ChainPolicy
        {
            TrustMode = X509ChainTrustMode.CustomRootTrust,
            RevocationMode = X509RevocationMode.NoCheck,
        };
        policy.CustomTrustStore.AddRange(roots);
        return policy;
    }
}

/// <summary>Keeps at least the configured time between the starts of two requests.</summary>
public sealed class PacingHandler(TimeProvider time, TimeSpan spacing) : DelegatingHandler
{
    private readonly SemaphoreSlim gate = new(1, 1);
    private long nextStart;

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        await gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            var now = time.GetTimestamp();
            if (nextStart > now)
            {
                await Task.Delay(time.GetElapsedTime(now, nextStart), time, cancellationToken).ConfigureAwait(false);
            }

            nextStart = time.GetTimestamp() + (long)(spacing.TotalSeconds * time.TimestampFrequency);
        }
        finally
        {
            gate.Release();
        }

        return await base.SendAsync(request, cancellationToken).ConfigureAwait(false);
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            gate.Dispose();
        }

        base.Dispose(disposing);
    }
}

/// <summary>
/// A refusal by code (prices.md, section 1: "errors name the table and the status code only"): the
/// message never holds an address, a key, a header's value or a line of the answer.
/// </summary>
public sealed class PriceRefusedException : Exception
{
    public PriceRefusedException()
    {
    }

    public PriceRefusedException(string message)
        : base(message)
    {
    }

    public PriceRefusedException(string message, Exception innerException)
        : base(message, innerException)
    {
    }

    public static PriceRefusedException For(string code, string table, string? detail = null) =>
        new(detail is null ? $"{code} {table}" : $"{code} {table} {detail}");
}
