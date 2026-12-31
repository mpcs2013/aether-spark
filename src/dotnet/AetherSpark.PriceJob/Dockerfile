# The price job (docs/architecture/prices.md, section 1), built from the repository root (the shared
# Directory.*.props; .dockerignore lets in only what the .NET images need). Pinned like the other
# images (ADR-0005): both stages by digest, the same as the ingester's, packages from the lock files
# (--locked-mode). One-shot: no listener, no telemetry, no diagnostics socket.
FROM mcr.microsoft.com/dotnet/sdk:10.0.405-alpine3.24@sha256:044eb0d119adb0b9f8a2a9ad039742d61aa70ff17a8e9d67648464250da0193e AS build
WORKDIR /src
# As the ingester's build: no SDK telemetry, NuGet's revocation checks offline (the ops proxy takes
# tunnels only); the packages stay checked by their signatures and the lock files' content hashes
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 NUGET_CERT_REVOCATION_MODE=offline
COPY global.json nuget.config Directory.Build.props Directory.Packages.props ./
COPY src/dotnet/AetherSpark.PriceJob/AetherSpark.PriceJob.csproj src/dotnet/AetherSpark.PriceJob/packages.lock.json src/dotnet/AetherSpark.PriceJob/
RUN dotnet restore src/dotnet/AetherSpark.PriceJob --locked-mode
COPY src/dotnet/AetherSpark.PriceJob/ src/dotnet/AetherSpark.PriceJob/
RUN dotnet publish src/dotnet/AetherSpark.PriceJob --no-restore -c Release -o /app

FROM mcr.microsoft.com/dotnet/aspnet:10.0.16-alpine3.24@sha256:9dd98219c969bce690111b002347724bbcb903c4604ec3bd09b452ed640b816a
# BusyBox, its /bin/sh and ssl_client at least Alpine's 1.37.0-r35, as the ingester's image (issue
# #31); a floor, not an exact version (ADR-0005 amendment 5). Drop it once the base carries it
ARG BUSYBOX_FLOOR=1.37.0-r35
RUN apk add --no-cache "busybox>=${BUSYBOX_FLOOR}" "busybox-binsh>=${BUSYBOX_FLOOR}" "ssl_client>=${BUSYBOX_FLOOR}"
# No diagnostics socket; no crash dump (it would hold the key; the job also refuses to start with
# DOTNET_DbgEnableMiniDump set) and .NET's redaction of query strings left on (the address holds the
# key; DOTNET_SYSTEM_NET_HTTP_DISABLEURIREDACTION is never set)
ENV DOTNET_EnableDiagnostics=0
COPY --from=build /app /app
WORKDIR /app
ENTRYPOINT ["dotnet", "/app/AetherSpark.PriceJob.dll"]
