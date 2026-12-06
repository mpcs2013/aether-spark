using System.Buffers.Binary;
using System.Globalization;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Security.Cryptography.X509Certificates;
using System.Text;

namespace AetherSpark.Ingester;

/// <summary>
/// Why the data Postgres's certificate was refused, for the log only (#188): Npgsql says just "the
/// remote certificate was rejected", not whether the chain, the name or a date failed. After a refused
/// handshake, a second connection sends Postgres' SSLRequest and nothing else, records the
/// certificates the server presents, and always refuses them, so no login and no data ever follow.
/// They are then checked as Npgsql's VerifyFull with a root file checks them (the stack's root only,
/// the host's name, no revocation), and every reason is written. This never decides whether a
/// connection is trusted: Npgsql's own check does, unchanged.
/// </summary>
public static class TlsDiagnosis
{
    private static readonly TimeSpan Timeout = TimeSpan.FromSeconds(5);

    /// <summary>The presented certificates (the server's first) against the roots, the host's name and the moment.</summary>
    public static string Describe(IReadOnlyList<X509Certificate2> presented, X509Certificate2Collection roots, string host, DateTimeOffset now)
    {
        ArgumentNullException.ThrowIfNull(presented);
        ArgumentNullException.ThrowIfNull(roots);
        if (presented.Count == 0)
        {
            return "tls diagnosis: the server presented no certificate";
        }

        var text = new StringBuilder();
        text.Append(CultureInfo.InvariantCulture, $"tls diagnosis: {host}, {presented.Count} certificate(s) presented, at {Stamp(now)}");
        foreach (var c in presented)
        {
            var when = now.UtcDateTime < c.NotBefore.ToUniversalTime() ? " NOT YET VALID"
                : now.UtcDateTime > c.NotAfter.ToUniversalTime() ? " EXPIRED" : "";
            text.Append(CultureInfo.InvariantCulture,
                $"{Environment.NewLine}  {c.Subject}, issued by {c.Issuer}, serial {c.SerialNumber}, {Stamp(c.NotBefore)} to {Stamp(c.NotAfter)}{when}");
        }

        var leaf = presented[0];
        text.Append(CultureInfo.InvariantCulture, $"{Environment.NewLine}  name {host}: {(leaf.MatchesHostname(host) ? "matches" : "DOES NOT MATCH")}");

        using var chain = new X509Chain();
        chain.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust;
        chain.ChainPolicy.CustomTrustStore.AddRange(roots);
        chain.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck;
        chain.ChainPolicy.VerificationTime = now.UtcDateTime;
        chain.ChainPolicy.VerificationTimeIgnored = false;
        foreach (var c in presented.Skip(1))
        {
            chain.ChainPolicy.ExtraStore.Add(c);
        }

        var built = chain.Build(leaf);
        text.Append(CultureInfo.InvariantCulture, $"{Environment.NewLine}  chain to the stack's root: {(built ? "ok" : "REFUSED")}");
        foreach (var element in chain.ChainElements)
        {
            var problems = string.Join("; ", element.ChainElementStatus.Select(s => $"{s.Status} ({s.StatusInformation.Trim()})"));
            text.Append(CultureInfo.InvariantCulture,
                $"{Environment.NewLine}    {element.Certificate.Subject}, serial {element.Certificate.SerialNumber}{(problems.Length > 0 ? ": " + problems : "")}");
        }

        return text.ToString();
    }

    /// <summary>Connects once more and describes what the server presents; a failure of the probe itself is described too.</summary>
    public static async Task<string> ProbeAsync(string host, int port, string rootFile, TimeProvider clock, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(clock);
        try
        {
            var roots = new X509Certificate2Collection();
            roots.ImportFromPemFile(rootFile);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            timeout.CancelAfter(Timeout);
            using var tcp = new TcpClient();
            await tcp.ConnectAsync(host, port, timeout.Token).ConfigureAwait(false);
            var stream = tcp.GetStream();
            var request = new byte[8];
            BinaryPrimitives.WriteInt32BigEndian(request, 8);
            BinaryPrimitives.WriteInt32BigEndian(request.AsSpan(4), 80877103); // SSLRequest
            await stream.WriteAsync(request, timeout.Token).ConfigureAwait(false);
            var answer = new byte[1];
            if (await stream.ReadAsync(answer, timeout.Token).ConfigureAwait(false) != 1 || answer[0] != (byte)'S')
            {
                return "tls diagnosis: the server offered no TLS";
            }

            var presented = new List<X509Certificate2>();
            using var tls = new SslStream(stream, leaveInnerStreamOpen: false, (_, certificate, chain, _) =>
            {
                if (certificate is not null)
                {
                    presented.Add(new X509Certificate2(certificate));
                }

                if (chain is not null)
                {
                    // The server's other certificates; where the platform keeps none there, what it
                    // built from them
                    var others = chain.ChainPolicy.ExtraStore.Count > 0
                        ? chain.ChainPolicy.ExtraStore.Cast<X509Certificate2>()
                        : chain.ChainElements.Select(e => e.Certificate).Skip(1);
                    presented.AddRange(others.Where(c => presented.All(p => p.Thumbprint != c.Thumbprint)).Select(c => new X509Certificate2(c)));
                }

                return false; // never trusted: only recorded
            });
            try
            {
                await tls.AuthenticateAsClientAsync(new SslClientAuthenticationOptions { TargetHost = host }, timeout.Token).ConfigureAwait(false);
            }
            catch (AuthenticationException)
            {
                // expected: the callback refuses every certificate
            }

            return Describe(presented, roots, host, clock.GetUtcNow());
        }
        catch (Exception e) when (e is IOException or SocketException or OperationCanceledException or System.Security.Cryptography.CryptographicException)
        {
            return $"tls diagnosis: the probe itself failed: {e.GetType().Name}: {e.Message}";
        }
    }

    private static string Stamp(DateTime t) => t.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ", CultureInfo.InvariantCulture);

    private static string Stamp(DateTimeOffset t) => t.UtcDateTime.ToString("yyyy-MM-ddTHH:mm:ssZ", CultureInfo.InvariantCulture);
}
