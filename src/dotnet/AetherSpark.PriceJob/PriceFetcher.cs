using System.Net;
using System.Text;

namespace AetherSpark.Prices;

/// <summary>What one table's fetch stored: its rows and requests, for the job's count line.</summary>
public sealed record TableResult(PriceTable Table, long Rows, int Requests);

/// <summary>
/// Fetches one table into one CSV file by date windows (prices.md, section 1). The provider documents
/// no end-of-page signal and applies only the first sort field, so paging by <c>skip</c> could miss
/// or repeat rows; instead each request asks for a window with an explicit <c>from</c> and
/// <c>to</c>, and a window that returns a full page (the row limit) is split in two and asked again,
/// down to one day. Every answer must start with exactly the header asked for; its rows are appended
/// to the file under one header. Nothing of an answer is ever printed.
/// </summary>
public sealed class PriceFetcher(HttpClient client, PriceSettings settings, ApiKey key)
{
    private static readonly UTF8Encoding StrictUtf8 = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    public async Task<TableResult> FetchAsync(PriceTable table, PriceWindow window, BatchFile file, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(table);
        ArgumentNullException.ThrowIfNull(file);
        long rows = 0;
        var requests = 0;
        var pending = new Stack<PriceWindow>();
        pending.Push(window);
        while (pending.Count > 0)
        {
            var next = pending.Pop();
            requests++;
            var data = await WindowAsync(table, next, cancellationToken).ConfigureAwait(false);
            if (data.AtMost >= settings.RowLimit)
            {
                if (next.Days < 2)
                {
                    throw PriceRefusedException.For("window", table.Name, "(a full page for one day)");
                }

                // The later half is pushed first, so the file's rows stay in date order
                var (first, second) = next.Split();
                pending.Push(second);
                pending.Push(first);
                continue;
            }

            if (data.Rows > 0)
            {
                await file.AppendAsync(table.Header, data.Text, cancellationToken).ConfigureAwait(false);
                rows += data.Rows;
            }
        }

        return new TableResult(table, rows, requests);
    }

    private async Task<PricePage> WindowAsync(PriceTable table, PriceWindow window, CancellationToken cancellationToken)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, PriceRequests.Window(settings.ApiBase, table, window, settings.RowLimit, key));
        HttpResponseMessage response;
        try
        {
            response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, cancellationToken).ConfigureAwait(false);
        }
        catch (HttpRequestException e)
        {
            // Its message may name the host and port; the code alone is printed
            throw PriceRefusedException.For("network", table.Name, e.HttpRequestError.ToString());
        }

        using (response)
        {
            var status = (int)response.StatusCode;
            if (status is >= 300 and < 400)
            {
                throw PriceRefusedException.For("redirect", table.Name, status.ToString(System.Globalization.CultureInfo.InvariantCulture));
            }

            if (response.StatusCode != HttpStatusCode.OK)
            {
                throw PriceRefusedException.For("answer", table.Name, status.ToString(System.Globalization.CultureInfo.InvariantCulture));
            }

            var bytes = await ReadCappedAsync(response.Content, table, cancellationToken).ConfigureAwait(false);
            return PriceCsv.Rows(table, Decode(bytes, table));
        }
    }

    private async Task<byte[]> ReadCappedAsync(HttpContent content, PriceTable table, CancellationToken cancellationToken)
    {
        if (content.Headers.ContentLength is { } announced && announced > settings.MaxAnswerBytes)
        {
            throw PriceRefusedException.For("size", table.Name);
        }

        var stream = await content.ReadAsStreamAsync(cancellationToken).ConfigureAwait(false);
        await using (stream.ConfigureAwait(false))
        {
            using var buffer = new MemoryStream();
            var chunk = new byte[81920];
            int read;
            while ((read = await stream.ReadAsync(chunk, cancellationToken).ConfigureAwait(false)) > 0)
            {
                if (buffer.Length + read > settings.MaxAnswerBytes)
                {
                    throw PriceRefusedException.For("size", table.Name);
                }

                buffer.Write(chunk, 0, read);
            }

            return buffer.ToArray();
        }
    }

    private static string Decode(byte[] bytes, PriceTable table)
    {
        try
        {
            return StrictUtf8.GetString(bytes);
        }
        catch (DecoderFallbackException)
        {
            throw PriceRefusedException.For("text", table.Name);
        }
    }
}

/// <summary>
/// One answer's rows: its records (quoted line ends are not ends), the most rows it could hold (the
/// larger of the records and the line ends, which decides whether the window was full), and its text
/// without the header.
/// </summary>
public sealed record PricePage(long Rows, long AtMost, string Text);

/// <summary>The answer's CSV: its header checked, its records counted.</summary>
public static class PriceCsv
{
    public static PricePage Rows(PriceTable table, string answer)
    {
        ArgumentNullException.ThrowIfNull(table);
        ArgumentNullException.ThrowIfNull(answer);
        var text = answer.StartsWith('\uFEFF') ? answer[1..] : answer;
        if (text.Trim().Length == 0)
        {
            return new PricePage(0, 0, "");
        }

        var headerEnd = RecordEnd(text, 0);
        var header = text[..headerEnd].TrimEnd('\r', '\n');
        if (!string.Equals(header, table.Header, StringComparison.Ordinal))
        {
            // Any other answer (an error text such as "Exceeds free tier", another layout) is refused
            // whole, and none of it is printed
            throw PriceRefusedException.For("header", table.Name);
        }

        var body = text[headerEnd..];
        long records = 0;
        var at = 0;
        while (at < body.Length)
        {
            var end = RecordEnd(body, at);
            if (body.AsSpan(at, end - at).Trim().Length > 0)
            {
                records++;
            }

            at = end;
        }

        if (QuoteOpenAtEnd(body))
        {
            // A quote never closed: the answer is not the CSV asked for, and its rows cannot be counted
            throw PriceRefusedException.For("text", table.Name, "(an open quote)");
        }

        if (body.Length > 0 && !body.EndsWith('\n'))
        {
            body += "\n";
        }

        // The larger of the two counts decides whether the window was full: a quote in the middle of
        // a field (not RFC 4180, but Python's csv reader takes it as a character) would make the
        // quote-aware count too small, and a full page would then be taken as complete (the build's
        // security review, finding 1)
        long lines = body.Count(c => c == '\n');
        return new PricePage(records, Math.Max(records, lines), body);
    }

    private static bool QuoteOpenAtEnd(string text)
    {
        var quoted = false;
        foreach (var c in text)
        {
            if (c == '"')
            {
                quoted = !quoted;
            }
        }

        return quoted;
    }

    /// <summary>The index just after the record that starts at <paramref name="start"/> (its line end included).</summary>
    private static int RecordEnd(string text, int start)
    {
        var quoted = false;
        for (var i = start; i < text.Length; i++)
        {
            var c = text[i];
            if (c == '"')
            {
                quoted = !quoted;
            }
            else if (c == '\n' && !quoted)
            {
                return i + 1;
            }
        }

        return text.Length;
    }
}
