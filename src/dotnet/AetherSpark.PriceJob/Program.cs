using AetherSpark.Prices;

// The price job (docs/architecture/prices.md, section 1): one run, then the end. Exit codes: 0 done
// (or nothing new), 1 refused (a code is printed), 2 a setting or the command line refused.
try
{
    EnvironmentGuard.Check(Environment.GetEnvironmentVariable);
    var settings = PriceSettings.FromEnvironment(Environment.GetEnvironmentVariable);
    var time = TimeProvider.System;
    var observe = args is ["observe-bulk"];
    var plan = observe ? null : PricePlan.Parse(args, DateOnly.FromDateTime(time.GetUtcNow().UtcDateTime));
    var key = ApiKey.FromFile(settings.ApiKeyFile);
    using var client = PriceHttp.CreateClient(settings, time, PriceHttp.PrimaryHandler(settings));
    var run = new PriceRun(settings, client, key, time, Console.Out, (job, ct) => JobRows.AddAsync(settings, job, ct));
    try
    {
        return observe
            ? await run.ObserveBulkAsync(CancellationToken.None).ConfigureAwait(false)
            : await run.FetchAsync(plan!, CancellationToken.None).ConfigureAwait(false);
    }
    catch (PriceRefusedException e)
    {
        await Console.Error.WriteLineAsync($"price job: refused: {e.Message}").ConfigureAwait(false);
        return 1;
    }
    catch (SettingsException e)
    {
        await Console.Error.WriteLineAsync($"price job: {e.Message}").ConfigureAwait(false);
        return 2;
    }
#pragma warning disable CA1031 // Every other failure ends the run the same way, by its type alone
    catch (Exception e)
    {
        // The exception's text may name a path, a host or an address; its type alone is printed,
        // and no stack trace (an unhandled exception would print both)
        await Console.Error.WriteLineAsync($"price job: refused: {e.GetType().Name}").ConfigureAwait(false);
        return 1;
    }
#pragma warning restore CA1031
}
catch (SettingsException e)
{
    await Console.Error.WriteLineAsync($"price job: {e.Message}").ConfigureAwait(false);
    return 2;
}
