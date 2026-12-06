using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;

namespace AetherSpark.Ingester.Tests;

/// <summary>
/// The refused-certificate report (#188), on certificates made here: a root, an intermediate and a
/// server certificate as the stack's CA issues them, then each way a check can fail.
/// </summary>
public sealed class TlsDiagnosisTests : IDisposable
{
    private const string Host = "postgres-data.svc.aether.localhost";
    private static readonly DateTimeOffset Now = DateTimeOffset.UtcNow;
    private readonly List<X509Certificate2> _made = [];

    public void Dispose()
    {
        foreach (var c in _made)
        {
            c.Dispose();
        }
    }

    private X509Certificate2 Authority(string name, X509Certificate2? issuer, DateTimeOffset from, DateTimeOffset to)
    {
        using var key = ECDsa.Create(ECCurve.NamedCurves.nistP256);
        var request = new CertificateRequest($"CN={name}", key, HashAlgorithmName.SHA256);
        request.CertificateExtensions.Add(new X509BasicConstraintsExtension(true, false, 0, true));
        request.CertificateExtensions.Add(new X509KeyUsageExtension(X509KeyUsageFlags.KeyCertSign | X509KeyUsageFlags.CrlSign, true));
        request.CertificateExtensions.Add(new X509SubjectKeyIdentifierExtension(request.PublicKey, false));
        var made = issuer is null
            ? request.CreateSelfSigned(from, to)
            : request.Create(issuer, from, to, RandomNumberGenerator.GetBytes(8)).CopyWithPrivateKey(key);
        _made.Add(made);
        return made;
    }

    private X509Certificate2 Server(string name, X509Certificate2 issuer, DateTimeOffset from, DateTimeOffset to)
    {
        using var key = ECDsa.Create(ECCurve.NamedCurves.nistP256);
        var request = new CertificateRequest($"CN={name}", key, HashAlgorithmName.SHA256);
        var names = new SubjectAlternativeNameBuilder();
        names.AddDnsName(name);
        request.CertificateExtensions.Add(names.Build());
        request.CertificateExtensions.Add(new X509BasicConstraintsExtension(false, false, 0, false));
        var made = request.Create(issuer, from, to, RandomNumberGenerator.GetBytes(8));
        _made.Add(made);
        return made;
    }

    private (X509Certificate2 Root, X509Certificate2 Intermediate) Ca(DateTimeOffset? intermediateEnds = null)
    {
        var root = Authority("Test Root", null, Now.AddDays(-1), Now.AddYears(10));
        var intermediate = Authority("Test Intermediate", root, Now.AddHours(-3), intermediateEnds ?? Now.AddYears(1));
        return (root, intermediate);
    }

    private static string Describe(X509Certificate2 root, params X509Certificate2[] presented) =>
        TlsDiagnosis.Describe(presented, new X509Certificate2Collection(root), Host, Now);

    [Fact]
    public void AGoodChainIsReportedAsSuch()
    {
        var (root, intermediate) = Ca();
        var text = Describe(root, Server(Host, intermediate, Now.AddMinutes(-1), Now.AddMinutes(3)), intermediate);
        Assert.Contains("2 certificate(s) presented", text, StringComparison.Ordinal);
        Assert.Contains($"name {Host}: matches", text, StringComparison.Ordinal);
        Assert.Contains("chain to the stack's root: ok", text, StringComparison.Ordinal);
        Assert.DoesNotContain("EXPIRED", text, StringComparison.Ordinal);
    }

    [Fact]
    public void AnExpiredIntermediateIsNamed()
    {
        // #188's suspicion: a server certificate under an intermediate that has run out (a
        // certificate never outlives its issuer, so it runs out with it, as step-ca issues it)
        var (root, intermediate) = Ca(intermediateEnds: Now.AddHours(-1));
        var text = Describe(root, Server(Host, intermediate, Now.AddHours(-2), Now.AddHours(-1)), intermediate);
        Assert.Contains(text.Split(Environment.NewLine),
            l => l.Contains("CN=Test Intermediate, issued by CN=Test Root", StringComparison.Ordinal) && l.EndsWith(" EXPIRED", StringComparison.Ordinal));
        Assert.Contains("chain to the stack's root: REFUSED", text, StringComparison.Ordinal);
        Assert.Contains("NotTimeValid", text, StringComparison.Ordinal);
    }

    [Fact]
    public void AnotherNameIsNamed()
    {
        var (root, intermediate) = Ca();
        var text = Describe(root, Server("clickhouse.svc.aether.localhost", intermediate, Now.AddMinutes(-1), Now.AddMinutes(3)), intermediate);
        Assert.Contains($"name {Host}: DOES NOT MATCH", text, StringComparison.Ordinal);
    }

    [Fact]
    public void AnotherRootIsRefused()
    {
        var (_, intermediate) = Ca();
        var (foreign, _) = Ca();
        var text = Describe(foreign, Server(Host, intermediate, Now.AddMinutes(-1), Now.AddMinutes(3)), intermediate);
        Assert.Contains("chain to the stack's root: REFUSED", text, StringComparison.Ordinal);
    }

    [Fact]
    public void NoCertificateIsSaidPlainly() =>
        Assert.Equal("tls diagnosis: the server presented no certificate",
            TlsDiagnosis.Describe([], [], Host, Now));

    [Fact]
    public async Task AServerWithoutTlsIsSaidPlainly()
    {
        var cancel = TestContext.Current.CancellationToken;
        var (root, _) = Ca();
        var rootFile = Path.Combine(Path.GetTempPath(), $"tls-diagnosis-root-{Guid.NewGuid():N}.crt");
        await File.WriteAllTextAsync(rootFile, root.ExportCertificatePem(), cancel);
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        var server = Task.Run(async () =>
        {
            using var client = await listener.AcceptTcpClientAsync(cancel);
            var stream = client.GetStream();
            var request = new byte[8];
            await stream.ReadExactlyAsync(request, cancel);
            await stream.WriteAsync("N"u8.ToArray(), cancel);
        }, cancel);
        try
        {
            var text = await TlsDiagnosis.ProbeAsync("127.0.0.1", port, rootFile, TimeProvider.System, cancel);
            Assert.Equal("tls diagnosis: the server offered no TLS", text);
            await server;
        }
        finally
        {
            File.Delete(rootFile);
        }
    }

    [Fact]
    public async Task AProbeThatCannotConnectSaysSo()
    {
        var cancel = TestContext.Current.CancellationToken;
        var (root, _) = Ca();
        var rootFile = Path.Combine(Path.GetTempPath(), $"tls-diagnosis-root-{Guid.NewGuid():N}.crt");
        await File.WriteAllTextAsync(rootFile, root.ExportCertificatePem(), cancel);
        int port;
        using (var closed = new TcpListener(IPAddress.Loopback, 0))
        {
            closed.Start();
            port = ((IPEndPoint)closed.LocalEndpoint).Port;
        }

        try
        {
            var text = await TlsDiagnosis.ProbeAsync("127.0.0.1", port, rootFile, TimeProvider.System, cancel);
            Assert.StartsWith("tls diagnosis: the probe itself failed: SocketException", text, StringComparison.Ordinal);
        }
        finally
        {
            File.Delete(rootFile);
        }
    }
}
