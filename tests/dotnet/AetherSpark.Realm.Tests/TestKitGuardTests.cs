using System.Xml.Linq;

namespace AetherSpark.Realm.Tests;

/// <summary>
/// Ostium's test-kit guard (OSTIUM0100, Ostium 0.7.0, exchange O-053) stays a failing build: its
/// warning comes from a package's build targets, which TreatWarningsAsErrors does not reach, so
/// Directory.Build.props raises it to an error, and no project silences it. The realm tests are
/// the only project with an Ostium test kit, and they say they are tests.
/// </summary>
public sealed class TestKitGuardTests
{
    private static readonly string[] SharedFiles = ["Directory.Build.props", "Directory.Packages.props"];
    private static readonly string[] Silencers = ["OstiumTestKitReason", "NoWarn", "MSBuildWarningsAsMessages"];

    private static IEnumerable<string> ProjectFiles() =>
        SharedFiles
            .Select(f => Path.Combine(Realm.RepositoryRoot, f))
            .Concat(Directory.EnumerateFiles(Path.Combine(Realm.RepositoryRoot, "src"), "*.csproj", SearchOption.AllDirectories))
            .Concat(Directory.EnumerateFiles(Path.Combine(Realm.RepositoryRoot, "tests"), "*.csproj", SearchOption.AllDirectories));

    private static IEnumerable<XElement> Properties(string file, string name) =>
        XDocument.Load(file).Descendants().Where(e => e.Name.LocalName == name);

    [Fact]
    public void TheGuardsWarningIsAnErrorForEveryProject()
    {
        var raised = Properties(Path.Combine(Realm.RepositoryRoot, "Directory.Build.props"), "MSBuildWarningsAsErrors")
            .Any(e => e.Value.Split(';').Contains("OSTIUM0100"));
        Assert.True(raised, "Directory.Build.props must list OSTIUM0100 in MSBuildWarningsAsErrors");
    }

    [Fact]
    public void NoProjectSilencesTheGuard()
    {
        var silenced = ProjectFiles()
            .SelectMany(f => Silencers
                .SelectMany(p => Properties(f, p))
                .Where(e => e.Name.LocalName == "OstiumTestKitReason" || e.Value.Contains("OSTIUM0100", StringComparison.Ordinal))
                .Select(e => $"{Path.GetRelativePath(Realm.RepositoryRoot, f)}: {e.Name.LocalName}"))
            .ToList();
        Assert.True(silenced.Count == 0, string.Join(Environment.NewLine, silenced));
    }

    [Fact]
    public void TheRealmTestsSayTheyAreTests()
    {
        var project = Path.Combine(Realm.RepositoryRoot, "tests", "dotnet", "AetherSpark.Realm.Tests", "AetherSpark.Realm.Tests.csproj");
        Assert.Contains(Properties(project, "IsTestProject"), e => e.Value.Trim() == "true");
    }
}
