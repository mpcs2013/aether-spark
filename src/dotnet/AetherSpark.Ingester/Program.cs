using AetherSpark.Ingester;
using AetherSpark.Ingester.Persistence;
using AetherSpark.Ingester.Sec;
using AetherSpark.Ingester.Walk;
using AetherSpark.ServiceDefaults;
using JasperFx;
using Microsoft.EntityFrameworkCore;
using Wolverine;

var builder = Host.CreateApplicationBuilder(args);
builder.AddServiceDefaults();
// EF Core logs every command it sends at Information, two to six lines each: in the backfill of
// 2026-12-03 tens of thousands of lines buried the 4 that mattered. A failed command is still
// logged (an error); the SQL of the ones that worked is not needed in the log
builder.Logging.AddFilter("Microsoft.EntityFrameworkCore.Database.Command", LogLevel.Warning);

var settings = IngesterSettings.FromConfiguration(builder.Configuration);
builder.Services.AddSingleton(settings);
builder.Services.AddSingleton(TimeProvider.System);
builder.Services.AddSingleton(_ => DataConnection.Build(settings));
builder.Services.AddDbContextFactory<IngestDbContext>((services, options) =>
    options.UseNpgsql(services.GetRequiredService<Npgsql.NpgsqlDataSource>(), DesignTimeFactory.Configure));
builder.Services.AddSecClient(settings);
builder.Services.AddSingleton<IFilingRecorder, FilingRecorder>();
builder.Services.AddSingleton<WalkProgress>();
builder.Services.AddSingleton<CompanyFetcher>();
builder.Services.AddSingleton<FilersBackfill>();

builder.UseWolverine(opts => Messaging.Configure(opts, settings));

builder.Services.AddHostedService<Heartbeat>();
builder.Services.AddHostedService<WalkTimer>();

var host = builder.Build();

// The start's database check, tried again for about a minute while the server cannot be reached or
// its handshake fails, with the reason written each time (#188)
Task CheckDatabaseAsync() => StartCheck.RunAsync(
    ct => SchemaGuard.CheckAsync(host.Services, ct),
    async e => StartCheck.HandshakeRefused(e)
        ? await TlsDiagnosis.ProbeAsync(settings.DatabaseHost, settings.DatabasePort, settings.RootCertificateFile, TimeProvider.System, CancellationToken.None).ConfigureAwait(false)
        : null,
    Console.Error.WriteLine,
    (pause, ct) => Task.Delay(pause, ct),
    CancellationToken.None);

// `just filers-backfill` (data-plane.md, 4c1) runs this command in the running ingester's container:
// the same database login, SEC contact, proxy and pace; the host's services (walk, Wolverine) are
// never started, so it does its one job and ends
if (args is ["filers-backfill"])
{
    await CheckDatabaseAsync().ConfigureAwait(false);
    _ = host.Services.GetRequiredService<SecIdentity>();
    try
    {
        return await host.Services.GetRequiredService<FilersBackfill>().RunAsync(CancellationToken.None).ConfigureAwait(false);
    }
    catch (SecStoppedException e)
    {
        Console.Error.WriteLine($"filers backfill stopped: {e.Message}");
        return 2;
    }
}

// A plain start (no command) checks the database first; Wolverine's commands (`codegen write`,
// `db-dump`) run at build time without a server
if (args.Length == 0)
{
    await CheckDatabaseAsync().ConfigureAwait(false);

    // The SEC contact is read and checked now, so a bad one stops the start instead of a walk
    _ = host.Services.GetRequiredService<SecIdentity>();
}

return await host.RunJasperFxCommands(args).ConfigureAwait(false);
