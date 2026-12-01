# The EDGAR ingester (docs/architecture/data-plane.md, section 3), built from the repository root
# (the shared Directory.*.props and ServiceDefaults; .dockerignore lets in only those). Pinned like
# the other images (ADR-0005): both stages by digest, packages from the lock files (--locked-mode).
# No compiler at run time: Wolverine's handler code is generated into the project beforehand
# (`codegen write`, TypeLoadMode.Static) and the runtime image is ASP.NET's, without the SDK.
FROM mcr.microsoft.com/dotnet/sdk:11.0.100-alpine3.24@sha256:52556c0fb9d0f609ae9aeab9efeeba96f4acc2f7038f7696f2235ccbdbb8e290 AS build
WORKDIR /src
COPY global.json nuget.config Directory.Build.props Directory.Packages.props ./
COPY src/dotnet/AetherSpark.ServiceDefaults/AetherSpark.ServiceDefaults.csproj src/dotnet/AetherSpark.ServiceDefaults/packages.lock.json src/dotnet/AetherSpark.ServiceDefaults/
COPY src/dotnet/AetherSpark.Ingester/AetherSpark.Ingester.csproj src/dotnet/AetherSpark.Ingester/packages.lock.json src/dotnet/AetherSpark.Ingester/
RUN dotnet restore src/dotnet/AetherSpark.Ingester --locked-mode
COPY src/dotnet/AetherSpark.ServiceDefaults/ src/dotnet/AetherSpark.ServiceDefaults/
COPY src/dotnet/AetherSpark.Ingester/ src/dotnet/AetherSpark.Ingester/
RUN dotnet publish src/dotnet/AetherSpark.Ingester --no-restore -c Release -o /app

FROM mcr.microsoft.com/dotnet/aspnet:11.0.0-alpine3.24@sha256:d39b72ad1534fa0faf52b488bffb0762df7ba269d120f0338713d4dda2a41bf5
# The base carries OpenSSL 3.5.9-r0 with High findings fixed in Alpine (the scan of 2026-11-20;
# 3.5.10-r0 since 2026-12-01; the same fix as postgres-auth's, the owner's decision); drop this
# once the base carries 3.5.10-r0 or newer
ARG OPENSSL_VERSION=3.5.10-r0
# The time-zone database, which the base lacks: the SEC's header states the acceptance time in US
# Eastern time, converted to UTC with daylight-saving rules (data-plane.md, section 2)
ARG TZDATA_VERSION=2026f-r0
RUN apk add --no-cache "libssl3=${OPENSSL_VERSION}" "libcrypto3=${OPENSSL_VERSION}" "tzdata=${TZDATA_VERSION}"
# No diagnostics socket in /tmp: the ingester has no listener of any kind (D10)
ENV DOTNET_EnableDiagnostics=0
COPY --from=build /app /app
WORKDIR /app
ENTRYPOINT ["dotnet", "/app/AetherSpark.Ingester.dll"]
