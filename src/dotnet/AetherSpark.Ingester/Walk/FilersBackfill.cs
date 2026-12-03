using System.Text.Json;
using AetherSpark.Contracts;
using AetherSpark.Ingester.Persistence;
using AetherSpark.Ingester.Sec;
using Microsoft.EntityFrameworkCore;
using Npgsql;

namespace AetherSpark.Ingester.Walk;

/// <summary>
/// `just filers-backfill` (data-plane.md, 4c1), run once after 4c1: for every stored filing without a
/// row in `ref.filing_filers`, the SEC's header is fetched again (about 1 KB, with the walk's pace,
/// User-Agent, proxy and stop rule) and its filers recorded; the filing's job contract becomes
/// version 2 with them, done jobs included, since `just reload` (4c2) queues done jobs again.
/// Safe to run again: it takes only filings still without filers. A header that cannot be fetched,
/// or that names another filing or not the company the filing is stored under, is listed and the
/// filing keeps its version-1 contract.
/// </summary>
public sealed partial class FilersBackfill(IDbContextFactory<IngestDbContext> contexts, SecClient sec, ILogger<FilersBackfill> log)
{
    private const int ProgressEvery = 250;

    [LoggerMessage(Level = LogLevel.Information, Message = "filers backfill: {Count} filings without filers")]
    private static partial void LogStart(ILogger logger, int count);

    [LoggerMessage(Level = LogLevel.Warning, Message = "filers backfill: {AccessionNo} left at version 1: {Problem}")]
    private static partial void LogLeft(ILogger logger, string accessionNo, string problem);

    [LoggerMessage(Level = LogLevel.Information, Message = "filers backfill: {Seen} of {Count}")]
    private static partial void LogProgress(ILogger logger, int seen, int count);

    // Repeated together just before the end line, so that a long run's few failures are the last
    // lines on the screen, not lost among its progress (2026-12-03: 4 of 3,879, reasons not found)
    [LoggerMessage(Level = LogLevel.Warning, Message = "filers backfill: left at version 1, again with a second run: {Failure}")]
    private static partial void LogLeftAgain(ILogger logger, string failure);

    [LoggerMessage(Level = LogLevel.Information,
        Message = "filers backfill done: {Recorded} of {Count} filings recorded ({Combined} combined, more than one filer), {Failed} left at version 1, in {Minutes} min")]
    private static partial void LogDone(ILogger logger, int recorded, int count, int combined, int failed, double minutes);

    public async Task<int> RunAsync(CancellationToken cancellationToken)
    {
        List<(string AccessionNo, long Cik)> todo;
        var db = await contexts.CreateDbContextAsync(cancellationToken).ConfigureAwait(false);
        await using (db.ConfigureAwait(false))
        {
            var rows = await db.Filings
                .Where(f => !db.FilingFilers.Any(x => x.AccessionNo == f.AccessionNo))
                .OrderBy(f => f.KnownAt).ThenBy(f => f.AccessionNo)
                .Select(f => new { f.AccessionNo, f.Cik })
                .ToListAsync(cancellationToken).ConfigureAwait(false);
            todo = [.. rows.Select(r => (r.AccessionNo, r.Cik))];
        }

        LogStart(log, todo.Count);
        var started = DateTimeOffset.UtcNow;
        int recorded = 0, combined = 0;
        var failed = new List<string>();
        foreach (var (accession, cik) in todo)
        {
            string? problem;
            try
            {
                var header = FilingHeader.Parse(
                    await sec.HeaderAsync(cik, accession, cancellationToken).ConfigureAwait(false));
                problem = header.AccessionNo != accession
                    ? $"the header names {header.AccessionNo}"
                    : !header.Filers.Contains(cik)
                        ? $"the header does not list {cik}, the company it is stored under"
                        : null;
                if (problem is null)
                {
                    await RecordAsync(accession, header.Filers, cancellationToken).ConfigureAwait(false);
                    recorded++;
                    combined += header.Filers.Count > 1 ? 1 : 0;
                }
            }
            catch (Exception e) when (e is SecRequestException or FormatException)
            {
                problem = e.Message;
            }

            if (problem is not null)
            {
                failed.Add($"{accession}: {problem}");
                LogLeft(log, accession, problem);
            }

            var seen = recorded + failed.Count;
            if (seen % ProgressEvery == 0)
            {
                LogProgress(log, seen, todo.Count);
            }
        }

        foreach (var failure in failed)
        {
            LogLeftAgain(log, failure);
        }

        var minutes = Math.Round((DateTimeOffset.UtcNow - started).TotalMinutes, 1);
        LogDone(log, recorded, todo.Count, combined, failed.Count, minutes);
        return failed.Count == 0 ? 0 : 1;
    }

    // The filers and the contract's upgrade in one transaction; a walk that recorded the filing's
    // filers meanwhile wins (its rows and its version-2 contract stay)
    private async Task RecordAsync(string accession, IReadOnlyList<long> filers, CancellationToken cancellationToken)
    {
        var db = await contexts.CreateDbContextAsync(cancellationToken).ConfigureAwait(false);
        await using (db.ConfigureAwait(false))
        {
            var transaction = await db.Database.BeginTransactionAsync(cancellationToken).ConfigureAwait(false);
            await using (transaction.ConfigureAwait(false))
            {
                db.FilingFilers.AddRange(filers.Select(c => new FilingFiler { AccessionNo = accession, Cik = c }));
                try
                {
                    await db.SaveChangesAsync(cancellationToken).ConfigureAwait(false);
                }
                catch (DbUpdateException e) when (e.InnerException is PostgresException { SqlState: PostgresErrorCodes.UniqueViolation })
                {
                    return;
                }

                var filersJson = JsonSerializer.Serialize(filers.Select(c => new Filer(c)).ToList());
                await db.Database.ExecuteSqlInterpolatedAsync(
                    $"UPDATE ingest_ops.job_runs SET contract = contract || jsonb_build_object('version', 2, 'filers', {filersJson}::jsonb) WHERE accession_no = {accession} AND contract->>'version' = '1'",
                    cancellationToken).ConfigureAwait(false);
                await transaction.CommitAsync(cancellationToken).ConfigureAwait(false);
            }
        }
    }
}
