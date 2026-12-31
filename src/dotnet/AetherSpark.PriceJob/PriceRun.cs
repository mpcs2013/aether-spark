using System.Net;
using AetherSpark.Contracts;

namespace AetherSpark.Prices;

/// <summary>
/// One run of the price job (prices.md, section 1): the batch folder, the three tables in load order,
/// the contract, the queue's row. It prints counts and codes only: never an address, the key, a
/// header's value or a line of an answer.
/// </summary>
public sealed class PriceRun(PriceSettings settings, HttpClient client, ApiKey key, TimeProvider time, TextWriter output,
    Func<PriceJob, CancellationToken, Task> enqueue)
{
    public async Task<int> FetchAsync(PricePlan plan, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(plan);
        var now = time.GetUtcNow();
        var today = DateOnly.FromDateTime(now.UtcDateTime);
        var folder = BatchFolder.Create(settings, now);
        var done = false;
        try
        {
            var fetcher = new PriceFetcher(client, settings, key);
            var files = new List<PriceFile>();
            var counts = new List<string>();
            foreach (var table in PriceTables())
            {
                using var file = folder.NewFile(table, settings.MaxFileBytes);
                var result = await fetcher.FetchAsync(table, plan.WindowFor(table, today), file, cancellationToken).ConfigureAwait(false);
                if (await file.FinishAsync().ConfigureAwait(false) is { } stored)
                {
                    files.Add(stored);
                }

                counts.Add($"{table.Name} {result.Rows} rows in {result.Requests} requests");
            }

            if (files.Count == 0)
            {
                await output.WriteLineAsync($"price job: nothing new ({string.Join(", ", counts)}); no batch").ConfigureAwait(false);
                return 0;
            }

            var job = new PriceJob(1, folder.BatchId, "sharadar",
                folder.FetchedAt.UtcDateTime.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", System.Globalization.CultureInfo.InvariantCulture), files);
            if (job.Validate() is { Count: > 0 } problems)
            {
                throw PriceRefusedException.For("contract", "batch", string.Join("; ", problems));
            }

            await enqueue(job, cancellationToken).ConfigureAwait(false);
            done = true;
            await output.WriteLineAsync($"price job: batch {folder.BatchId} queued, {(plan.Full ? "full history" : "increment")}: {string.Join(", ", counts)}").ConfigureAwait(false);
            return 0;
        }
        finally
        {
            if (!done)
            {
                folder.Remove();
            }
        }
    }

    /// <summary>
    /// The observe run (prices.md, decision 9): asks for one bulk file and reads only where its answer
    /// points, without following it or downloading anything, and prints the host's name alone (the
    /// time-limited address is itself a key to the file). The owner decides from it whether the host
    /// is the provider's own.
    /// </summary>
    public async Task<int> ObserveBulkAsync(CancellationToken cancellationToken)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, PriceRequests.Bulk(settings.ApiBase, PriceTable.Stocks, key));
        HttpResponseMessage response;
        try
        {
            response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken).ConfigureAwait(false);
        }
        catch (HttpRequestException e)
        {
            throw PriceRefusedException.For("network", "bulk", e.HttpRequestError.ToString());
        }

        using (response)
        {
            var status = (int)response.StatusCode;
            if (status is >= 300 and < 400 && response.Headers.Location is { IsAbsoluteUri: true } target)
            {
                await output.WriteLineAsync(
                    $"price job: the bulk file redirects ({status}) to host {target.IdnHost}, scheme {target.Scheme}, port {target.Port}; nothing downloaded").ConfigureAwait(false);
                return 0;
            }

            await output.WriteLineAsync($"price job: the bulk request answered {status} without an absolute redirect; nothing downloaded").ConfigureAwait(false);
            return status == (int)HttpStatusCode.OK ? 0 : 1;
        }
    }

    private static IEnumerable<PriceTable> PriceTables() => PriceTable.All;
}
