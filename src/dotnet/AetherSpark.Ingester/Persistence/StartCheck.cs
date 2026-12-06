using System.Security.Authentication;
using Npgsql;

namespace AetherSpark.Ingester.Persistence;

/// <summary>
/// The start's database check (SchemaGuard), tried again for a short while when the server cannot be
/// reached or its handshake fails (#188). The ingester has no restart policy: one failed first
/// connection while the stack starts left it down until the next `just up`. Twelve tries five seconds
/// apart cover about a minute; each failure is written with its full reason (for a refused
/// certificate, also why: <see cref="TlsDiagnosis"/>), and after the last one the start still stops.
/// A database that answers but is not what this build expects is never retried.
/// </summary>
public static class StartCheck
{
    public const int Attempts = 12;
    public static readonly TimeSpan Pause = TimeSpan.FromSeconds(5);

    public static async Task RunAsync(
        Func<CancellationToken, Task> check,
        Func<Exception, Task<string?>> diagnose,
        Action<string> log,
        Func<TimeSpan, CancellationToken, Task> wait,
        CancellationToken cancellationToken,
        int attempts = Attempts)
    {
        ArgumentNullException.ThrowIfNull(check);
        ArgumentNullException.ThrowIfNull(diagnose);
        ArgumentNullException.ThrowIfNull(log);
        ArgumentNullException.ThrowIfNull(wait);
        ArgumentOutOfRangeException.ThrowIfLessThan(attempts, 1);

        for (var attempt = 1; ; attempt++)
        {
            try
            {
                await check(cancellationToken).ConfigureAwait(false);
                if (attempt > 1)
                {
                    log($"start check: the database answered on try {attempt} of {attempts}");
                }

                return;
            }
            catch (Exception e) when (Transient(e))
            {
                log($"start check: try {attempt} of {attempts} failed: {Reason(e)}");
                var why = await diagnose(e).ConfigureAwait(false);
                if (why is not null)
                {
                    log(why);
                }

                if (attempt == attempts)
                {
                    throw;
                }

                await wait(Pause, cancellationToken).ConfigureAwait(false);
            }
        }
    }

    /// <summary>
    /// The server could not be reached or its handshake failed; also Postgres' "the database system
    /// is starting up" (57P03). Not a server that answered with any other error (a wrong password, a
    /// missing table) and not the schema check's own findings, which no retry changes.
    /// </summary>
    public static bool Transient(Exception e) => e switch
    {
        PostgresException p => p.SqlState == PostgresErrorCodes.CannotConnectNow,
        NpgsqlException => true,
        _ => false,
    };

    /// <summary>The exception's messages, outermost first ("a: b: c").</summary>
    public static string Reason(Exception e)
    {
        ArgumentNullException.ThrowIfNull(e);
        var parts = new List<string>();
        for (Exception? x = e; x is not null; x = x.InnerException)
        {
            parts.Add($"{x.GetType().Name}: {x.Message}");
        }

        return string.Join(" <- ", parts);
    }

    /// <summary>A refused certificate somewhere in the exception's chain.</summary>
    public static bool HandshakeRefused(Exception e)
    {
        for (Exception? x = e; x is not null; x = x.InnerException)
        {
            if (x is AuthenticationException)
            {
                return true;
            }
        }

        return false;
    }
}
