using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using AetherSpark.Contracts;
using Npgsql;

namespace AetherSpark.Prices;

/// <summary>
/// One batch's folder in the price raw folder (prices.md, section 1): <c>&lt;prices&gt;/&lt;batch_id&gt;/</c>,
/// made new by this run (mode 0700), its files made new too (mode 0600, never overwriting), so the
/// pipeline reads exactly what this run wrote. A run that fails removes its folder.
/// </summary>
public sealed class BatchFolder
{
    private BatchFolder(string path, string batchId, DateTimeOffset fetchedAt)
    {
        Path = path;
        BatchId = batchId;
        FetchedAt = fetchedAt;
    }

    public string Path { get; }

    public string BatchId { get; }

    public DateTimeOffset FetchedAt { get; }

    /// <summary>The batch's id: its fetch time in UTC to the second and 8 random hex digits.</summary>
    public static string NewId(DateTimeOffset now) =>
        now.UtcDateTime.ToString("yyyyMMdd'T'HHmmss'Z'", CultureInfo.InvariantCulture) + "-" +
        Convert.ToHexStringLower(RandomNumberGenerator.GetBytes(4));

    public static BatchFolder Create(PriceSettings settings, DateTimeOffset now)
    {
        ArgumentNullException.ThrowIfNull(settings);
        var root = System.IO.Path.GetFullPath(settings.PricesDirectory);
        if (!Directory.Exists(root))
        {
            throw PriceRefusedException.For("folder", "batch", "(the price folder is missing)");
        }

        if (new DriveInfo(root).AvailableFreeSpace < settings.MinFreeBytes)
        {
            throw PriceRefusedException.For("space", "batch");
        }

        // To the second, as the contract states the fetch time
        var atSecond = new DateTimeOffset(now.UtcDateTime.Ticks - (now.UtcDateTime.Ticks % TimeSpan.TicksPerSecond), TimeSpan.Zero);
        var id = NewId(atSecond);
        var path = System.IO.Path.Combine(root, id);
        if (Directory.Exists(path) || File.Exists(path))
        {
            throw PriceRefusedException.For("folder", "batch", "(it exists)");
        }

        if (OperatingSystem.IsWindows())
        {
            Directory.CreateDirectory(path);
        }
        else
        {
            Directory.CreateDirectory(path, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
        }

        return new BatchFolder(path, id, atSecond);
    }

    public BatchFile NewFile(PriceTable table, long maxBytes)
    {
        ArgumentNullException.ThrowIfNull(table);
        return new BatchFile(System.IO.Path.Combine(Path, table.FileName), table, maxBytes);
    }

    public void Remove()
    {
        if (Directory.Exists(Path))
        {
            Directory.Delete(Path, recursive: true);
        }
    }
}

/// <summary>One table's file: created new, one header, the rows appended, hashed while written.</summary>
public sealed class BatchFile : IDisposable
{
    private readonly FileStream stream;
    private readonly IncrementalHash hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
    private readonly long maxBytes;
    private bool headed;

    internal BatchFile(string path, PriceTable table, long maxBytes)
    {
        Path = path;
        Table = table;
        this.maxBytes = maxBytes;
        var options = new FileStreamOptions { Mode = FileMode.CreateNew, Access = FileAccess.Write, Share = FileShare.None, Options = FileOptions.Asynchronous };
        if (!OperatingSystem.IsWindows())
        {
            options.UnixCreateMode = UnixFileMode.UserRead | UnixFileMode.UserWrite;
        }

        stream = new FileStream(path, options);
    }

    public string Path { get; }

    public PriceTable Table { get; }

    public long Size { get; private set; }

    public async Task AppendAsync(string header, string rows, CancellationToken cancellationToken)
    {
        if (!headed)
        {
            await WriteAsync(header + "\n", cancellationToken).ConfigureAwait(false);
            headed = true;
        }

        await WriteAsync(rows, cancellationToken).ConfigureAwait(false);
    }

    private async Task WriteAsync(string text, CancellationToken cancellationToken)
    {
        var bytes = Encoding.UTF8.GetBytes(text);
        if (Size + bytes.Length > maxBytes)
        {
            throw PriceRefusedException.For("size", Table.Name);
        }

        hash.AppendData(bytes);
        await stream.WriteAsync(bytes, cancellationToken).ConfigureAwait(false);
        Size += bytes.Length;
    }

    /// <summary>The contract's line for this file, or none when no row was stored (the file is then removed).</summary>
    public async Task<PriceFile?> FinishAsync()
    {
        await stream.FlushAsync().ConfigureAwait(false);
        await stream.DisposeAsync().ConfigureAwait(false);
        if (Size == 0)
        {
            File.Delete(Path);
            return null;
        }

        return new PriceFile(Table.Name, Table.FileName, Convert.ToHexStringLower(hash.GetHashAndReset()), checked((int)Size));
    }

    public void Dispose()
    {
        stream.Dispose();
        hash.Dispose();
    }
}

/// <summary>
/// The batch's row in <c>price_ops.job_runs</c> (prices.md, section 1): the price job's role may add a
/// batch's id and contract and nothing else; the pipeline takes it from the queue. The password comes
/// from its secret file, the server's certificate is checked by name and against the stack's root.
/// </summary>
public static class JobRows
{
    public static NpgsqlConnectionStringBuilder ConnectionString(PriceSettings settings)
    {
        ArgumentNullException.ThrowIfNull(settings);
        return new NpgsqlConnectionStringBuilder
        {
            Host = settings.DatabaseHost,
            Port = settings.DatabasePort,
            Database = settings.DatabaseName,
            Username = settings.DatabaseUser,
            Password = SecretFile.Read(settings.DatabasePasswordFile),
            SslMode = SslMode.VerifyFull,
            RootCertificate = settings.RootCertificateFile,
            GssEncryptionMode = GssEncryptionMode.Disable,
            ApplicationName = "price-job",
            PersistSecurityInfo = false,
        };
    }

    public static async Task AddAsync(PriceSettings settings, PriceJob job, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(job);
        if (job.Validate() is { Count: > 0 } problems)
        {
            throw PriceRefusedException.For("contract", "batch", string.Join("; ", problems));
        }

        var contract = System.Text.Json.JsonSerializer.Serialize(job);
        var connection = new NpgsqlConnection(ConnectionString(settings).ConnectionString);
        await using (connection.ConfigureAwait(false))
        {
            try
            {
                await connection.OpenAsync(cancellationToken).ConfigureAwait(false);
                var command = new NpgsqlCommand("INSERT INTO price_ops.job_runs (batch_id, contract) VALUES ($1, $2::jsonb)", connection);
                await using (command.ConfigureAwait(false))
                {
                    command.Parameters.Add(new NpgsqlParameter { Value = job.BatchId });
                    command.Parameters.Add(new NpgsqlParameter { Value = contract });
                    await command.ExecuteNonQueryAsync(cancellationToken).ConfigureAwait(false);
                }
            }
            catch (NpgsqlException e)
            {
                // A database error may quote the row; its code alone is printed
                throw PriceRefusedException.For("store", "batch", (e as PostgresException)?.SqlState ?? "connection");
            }
        }
    }
}
