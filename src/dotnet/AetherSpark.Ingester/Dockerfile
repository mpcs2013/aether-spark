# The EDGAR ingester (docs/architecture/data-plane.md, section 3), built from the repository root
# (the shared Directory.*.props and ServiceDefaults; .dockerignore lets in only those). Pinned like
# the other images (ADR-0005): both stages by digest, packages from the lock files (--locked-mode).
# No compiler at run time: Wolverine's handler code is generated into the project beforehand
# (`codegen write`, TypeLoadMode.Static) and the runtime image is ASP.NET's, without the SDK.
FROM mcr.microsoft.com/dotnet/sdk:10.0.405-alpine3.24@sha256:044eb0d119adb0b9f8a2a9ad039742d61aa70ff17a8e9d67648464250da0193e AS build
WORKDIR /src
# No SDK telemetry, and NuGet's certificate revocation checks offline: they are plain-HTTP requests
# to the signers' CRL and OCSP hosts, which the Spark's ops proxy refuses (it takes tunnels only).
# The packages stay checked by their signatures and by the lock files' content hashes
# (--locked-mode); seen in the session's build through the ops proxy (cutover.md, 2026-12-04)
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 NUGET_CERT_REVOCATION_MODE=offline
COPY global.json nuget.config Directory.Build.props Directory.Packages.props ./
COPY src/dotnet/AetherSpark.ServiceDefaults/AetherSpark.ServiceDefaults.csproj src/dotnet/AetherSpark.ServiceDefaults/packages.lock.json src/dotnet/AetherSpark.ServiceDefaults/
COPY src/dotnet/AetherSpark.Ingester/AetherSpark.Ingester.csproj src/dotnet/AetherSpark.Ingester/packages.lock.json src/dotnet/AetherSpark.Ingester/
RUN dotnet restore src/dotnet/AetherSpark.Ingester --locked-mode
COPY src/dotnet/AetherSpark.ServiceDefaults/ src/dotnet/AetherSpark.ServiceDefaults/
COPY src/dotnet/AetherSpark.Ingester/ src/dotnet/AetherSpark.Ingester/
RUN dotnet publish src/dotnet/AetherSpark.Ingester --no-restore -c Release -o /app

FROM mcr.microsoft.com/dotnet/aspnet:10.0.16-alpine3.24@sha256:9dd98219c969bce690111b002347724bbcb903c4604ec3bd09b452ed640b816a
# The time-zone database, which the base lacks: the SEC's header states the acceptance time in US
# Eastern time, converted to UTC with daylight-saving rules (data-plane.md, section 2). The base
# carries OpenSSL 3.5.10-r0 since 10.0.16, so the OpenSSL pin of 2026-11-20 is gone
ARG TZDATA_VERSION=2026f-r0
# busybox, busybox-binsh and ssl_client 1.37.0-r35 for CVE-2026-124747 and CVE-2026-38753/-38754/
# -38755 (High; Alpine, 2026-12-17; the owner's cooldown exception of 2026-12-18); drop once the
# base carries it
ARG BUSYBOX_VERSION=1.37.0-r35
RUN apk add --no-cache "tzdata=${TZDATA_VERSION}" \
    "busybox=${BUSYBOX_VERSION}" "busybox-binsh=${BUSYBOX_VERSION}" "ssl_client=${BUSYBOX_VERSION}"
# No diagnostics socket in /tmp: the ingester has no listener of any kind (D10)
ENV DOTNET_EnableDiagnostics=0
COPY --from=build /app /app
WORKDIR /app
ENTRYPOINT ["dotnet", "/app/AetherSpark.Ingester.dll"]
