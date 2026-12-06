using System.Security.Authentication;
using AetherSpark.Ingester.Persistence;
using Npgsql;

namespace AetherSpark.Ingester.Tests;

/// <summary>The start's database check is tried again only while the server cannot be reached (#188).</summary>
public sealed class StartCheckTests
{
    private readonly List<string> _log = [];
    private readonly List<TimeSpan> _waits = [];
    private int _diagnosed;

    private Task Run(Func<int, Exception?> failureOnTry, int attempts = StartCheck.Attempts)
    {
        var tried = 0;
        return StartCheck.RunAsync(
            _ =>
            {
                var failure = failureOnTry(++tried);
                return failure is null ? Task.CompletedTask : Task.FromException(failure);
            },
            e =>
            {
                _diagnosed++;
                return Task.FromResult<string?>(StartCheck.HandshakeRefused(e) ? "tls diagnosis: stand-in" : null);
            },
            _log.Add,
            (pause, _) =>
            {
                _waits.Add(pause);
                return Task.CompletedTask;
            },
            TestContext.Current.CancellationToken,
            attempts);
    }

    private static NpgsqlException Refused() =>
        new("Exception while performing SSL handshake",
            new AuthenticationException("The remote certificate was rejected by the provided RemoteCertificateValidationCallback."));

    [Fact]
    public async Task AFirstAnswerIsAllItTakes()
    {
        await Run(_ => null);
        Assert.Empty(_log);
        Assert.Empty(_waits);
    }

    [Fact]
    public async Task ARefusedHandshakeIsTriedAgainWithItsReasonAndDiagnosis()
    {
        await Run(t => t <= 2 ? Refused() : null);
        Assert.Equal([StartCheck.Pause, StartCheck.Pause], _waits);
        Assert.Equal(2, _diagnosed);
        Assert.Contains(_log, l => l.StartsWith("start check: try 1 of 12 failed: NpgsqlException: Exception while performing SSL handshake <- AuthenticationException: The remote certificate was rejected", StringComparison.Ordinal));
        Assert.Equal(2, _log.Count(l => l == "tls diagnosis: stand-in"));
        Assert.Equal("start check: the database answered on try 3 of 12", _log[^1]);
    }

    [Fact]
    public async Task AfterTheLastTryTheStartStillStops()
    {
        var e = await Assert.ThrowsAsync<NpgsqlException>(() => Run(_ => Refused(), attempts: 3));
        Assert.Contains("SSL handshake", e.Message, StringComparison.Ordinal);
        Assert.Equal(2, _waits.Count);
        Assert.Equal(3, _log.Count(l => l.StartsWith("start check: try ", StringComparison.Ordinal)));
    }

    [Fact]
    public async Task AServerStillStartingUpIsTriedAgain()
    {
        var starting = new PostgresException("the database system is starting up", "FATAL", "FATAL", PostgresErrorCodes.CannotConnectNow);
        await Run(t => t == 1 ? starting : null);
        Assert.Single(_waits);
        Assert.Equal(1, _diagnosed);
    }

    public static TheoryData<Exception> Final => new()
    {
        new InvalidOperationException("the data Postgres lacks the ingester's migrations 0001: add their SQL file"),
        new PostgresException("password authentication failed for user \"ingester\"", "FATAL", "FATAL", PostgresErrorCodes.InvalidPassword),
        new PostgresException("relation \"ref.filings\" does not exist", "ERROR", "ERROR", PostgresErrorCodes.UndefinedTable),
    };

    [Theory]
    [MemberData(nameof(Final))]
    public async Task AServerThatAnswersOtherwiseStopsTheStartAtOnce(Exception failure)
    {
        var thrown = await Assert.ThrowsAnyAsync<Exception>(() => Run(_ => failure));
        Assert.Same(failure, thrown);
        Assert.Empty(_waits);
        Assert.Empty(_log);
        Assert.Equal(0, _diagnosed);
    }

    [Fact]
    public void OnlyARefusedCertificateCallsForTheTlsDiagnosis()
    {
        Assert.True(StartCheck.HandshakeRefused(Refused()));
        Assert.False(StartCheck.HandshakeRefused(new NpgsqlException("Failed to connect", new System.Net.Sockets.SocketException(111))));
    }
}
