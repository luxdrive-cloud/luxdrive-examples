# Getting started with the LUXDrive SDK

This guide covers everything you need to build your own product on LUXDrive, in the order you need it. The examples
in this repository assume you have done the steps that apply to you.

## 1. Choose where your product runs

| You are building | You need | Server |
|---|---|---|
| An app or integration for a LUXDrive workspace hosted by us | A workspace on [luxdrive.cloud](https://luxdrive.cloud/pricing) and an API token. The REST API works from any language; the SDK packages come with a LUXDrive SDK subscription | `https://app.luxdrive.cloud` |
| A product that ships with its own LUXDrive server (on your servers or your customer's) | A **LUXDrive SDK** edition: Core, Collaboration, Connector or AI & Inference, with the optional CAFM add-on | Your own LUXDrive server ([step 4](#4-install-your-luxdrive-server)) |
| Drawings converted and shown in your own web app, outside LUXDrive | **DWG to LCSP Converter** (cloud or Self-Hosted) | None: see [`lcsp/`](lcsp) |
| A language model fine-tuned on your own documents | **LUXConnector LLM Fine-Tuning** | None: see [`llm-finetune/`](llm-finetune) |

What each edition includes, the named-user bands and the prices are in
[Pricing](https://app.luxdrive.cloud/developers/pricing.html).

## 2. Get a license

- **Buy** an edition and a user band at [luxdrive.cloud/pricing#sdk](https://luxdrive.cloud/pricing#sdk). It is a
  yearly subscription, charged at purchase.
- **Developer license (free):** every module, 5 users and 1 server, for development and evaluation, never for
  production. Ask for one at <admin@luxdrive.cloud> or on the [Enterprise](https://luxdrive.cloud/enterprise) page.

Each license activates **2 servers** (production and standby). A Developer license activates 1.

## 3. Take delivery

After the payment you receive the e-mail **Take delivery of LUXDrive SDK**. Open its link, tick the confirmation and
press **Receive the software**. The delivery page then shows:

- your **license key** (`LXD-XXXX-XXXX-XXXX-XXXX`) and the signed **license file**;
- the **packages**:

  | File | What it is |
  |---|---|
  | `luxdrive-sdk-<version>.tgz` | TypeScript / JavaScript client (`@luxdrive/sdk`) |
  | `luxdrive-embed-<version>.tgz` | Panels, embedded viewers and browser sign-in (`@luxdrive/embed`) |
  | `luxdrive_sdk-<version>-py3-none-any.whl` | Python client (`luxdrive-sdk`) |
  | `LuxDrive.Sdk.<version>.nupkg` | .NET client (`LuxDrive.Sdk`) |
  | `luxctl-<version>-windows-x64.zip`, `luxctl-<version>-linux-x64.tar.gz` | The `luxctl` command line for shells and CI |
  | `SHA256SUMS.txt` | Checksums of the files above |

Check each download before you use it:

```sh
sha256sum -c SHA256SUMS.txt                       # Linux / macOS
Get-FileHash <file> -Algorithm SHA256             # Windows PowerShell
```

The mail never carries the key. Every later mail (a renewal, a new link) carries a new link, and the earlier link
stops working.

## 4. Install your LUXDrive server

*Only for a product that ships with its own LUXDrive server.*

Download `luxdrive-server-<version>-win-x64.zip` from your delivery page, check it against `SHA256SUMS.txt`, and
follow [Install your own LUXDrive server](https://app.luxdrive.cloud/developers/help/server-install.html). In short:
Windows Server 2022 or later with IIS, the ASP.NET Core 9 Hosting Bundle, MySQL 8.0.32 or later, then one command:

```powershell
powershell -ExecutionPolicy Bypass -File .\Install-LuxDriveServer.ps1 `
  -PublicUrl https://drive.example.com -CertificateThumbprint <thumbprint> `
  -LicenseFile C:\Downloads\luxdrive.license `
  -TenantCode example -TenantName "Example Ltd" -AdminEmail it@example.com
```

The server verifies its license file at every start, offline. It refuses to start when the signature is wrong, the
license has expired, or the build is newer than the license's **maintenance until** date.

Then check it with [`server/Test-LuxDriveServer.ps1`](server) and point the examples at it with `LUXDRIVE_URL`.

## 5. Get a token

Every request sends `Authorization: Bearer <token>` to the `/api/v1` API of your server.

| Credential | Use it for | Where |
|---|---|---|
| Personal access token (`lxd_pat_...`) | Scripts, CI, your own tools, these examples | Web console: **Settings > Developer > Personal access tokens** |
| OAuth app (Authorization Code + PKCE) | Apps other people sign in to | **Settings > Developer > Apps & service accounts** (administrators) |
| Service account (Client Credentials) | Unattended integrations | Same screen; grant it project access like any user |

Give a token only the scopes it needs. The examples here need `projects.read` and `files.read`; uploads add
`files.write` and `versions.write`; the event feed needs `changes.read`. Every scope is listed in
[Authentication](https://app.luxdrive.cloud/developers/authentication.html). A token never sees more than the account
behind it.

Keep tokens out of your code and out of Git: the examples read them from environment variables.

## 6. Install an SDK

The packages are files, not registry downloads. Put the file next to your project and install it from there:

```sh
# TypeScript / JavaScript (Node 18 or later)
npm install ./luxdrive-sdk-1.1.0.tgz

# Python (3.11 or later; a virtual environment is recommended)
pip install ./luxdrive_sdk-1.1.0-py3-none-any.whl

# .NET (8 or later): add the folder holding the .nupkg as a package source
dotnet nuget add source ./packages --name luxdrive-local
dotnet add package LuxDrive.Sdk --version 1.1.0
```

Another language? Generate a client from the OpenAPI contract at `/openapi/v1.json` on your server; see
[SDKs](https://app.luxdrive.cloud/developers/sdks.html#any-other-language).

## 7. Run an example

| Goal | Example |
|---|---|
| Check your token and see your projects | [`api/typescript`](api/typescript), [`api/python`](api/python), [`api/dotnet`](api/dotnet) |
| Put files in and get them out | [`upload/typescript`](upload/typescript), [`upload/python`](upload/python), [`upload/dotnet`](upload/dotnet) |
| React to changes | [`webhooks/node`](webhooks/node) (pushed to you) or [`events/typescript`](events/typescript) (you poll) |
| Run without a person signed in | [`auth/service-account`](auth/service-account) |
| An app inside the LUXDrive web console | [`embed/panel`](embed/panel) |
| Shell scripts and CI | [`cli/luxctl`](cli/luxctl) |

Conversions, drawing comparison and everything else are described in
[SDKs](https://app.luxdrive.cloud/developers/sdks.html).

## 8. When something goes wrong

- Errors are JSON ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)) with a stable `code`, for example
  `insufficient_scope` (the token needs another scope) or `rate_limited` (wait for `Retry-After`).
- The SDKs retry safe requests and rate limits for you. Send `Idempotency-Key` when you create and `If-Match` when you
  change, so a retry never duplicates or overwrites; see
  [Conventions](https://app.luxdrive.cloud/developers/conventions.html).
- `404` also means "exists but this token may not see it".
- Quote the `traceId` (also in the `X-LuxDrive-Trace-Id` header) when you contact us.

## 9. Help

- A problem with an example: open an issue in this repository.
- Your account, license or delivery: <admin@luxdrive.cloud>.
- Everything else: the [developer portal](https://app.luxdrive.cloud/developers/) and its Help.
