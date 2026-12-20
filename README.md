# LUXDrive examples

Small, runnable examples for the developer products of [LUXDrive](https://luxdrive.cloud) by Lucas Systems.
Each folder stands on its own and has its own README.

New here? **[Getting started](GETTING-STARTED.md)** walks you through choosing a product, the license, delivery,
tokens and SDK installation, in the order you need them.

| Folder | Product | What it shows |
|---|---|---|
| [`api/typescript`](api/typescript) | LUXDrive SDK | List your projects and the files in each, with `@luxdrive/sdk` |
| [`api/python`](api/python) | LUXDrive SDK | The same with `luxdrive-sdk` |
| [`api/dotnet`](api/dotnet) | LUXDrive SDK | The same with `LuxDrive.Sdk` |
| [`upload/typescript`](upload/typescript) | LUXDrive SDK | Upload a file in parts, commit the version, download and compare it |
| [`upload/python`](upload/python) | LUXDrive SDK | The same with `luxdrive-sdk` |
| [`upload/dotnet`](upload/dotnet) | LUXDrive SDK | The same with `LuxDrive.Sdk` |
| [`events/typescript`](events/typescript) | LUXDrive SDK | Follow the event feed from a saved cursor |
| [`webhooks/node`](webhooks/node) | LUXDrive SDK | Receive webhook deliveries and verify their signature |
| [`auth/service-account`](auth/service-account) | LUXDrive SDK | An unattended integration signed in with Client Credentials |
| [`embed/panel`](embed/panel) | LUXDrive SDK | A browser app panel with OAuth (PKCE) sign-in and a LUXDrive viewer, with `@luxdrive/embed` |
| [`cli/luxctl`](cli/luxctl) | LUXDrive SDK | Publish a build output from CI with the `luxctl` command line |
| [`server`](server) | LUXDrive SDK | Check your own LUXDrive server after installing it, and that the examples reach it |
| [`lcsp/cloud`](lcsp/cloud) | DWG to LCSP Converter | Convert a DWG with the Conversion API, wait, download the `.lcsp` |
| [`lcsp/viewer`](lcsp/viewer) | DWG to LCSP Converter | Show an `.lcsp` drawing in a web page with the Viewer SDK |
| [`lcsp/self-hosted`](lcsp/self-hosted) | DWG to LCSP Converter Self-Hosted | Convert a folder of drawings with `lcspc` |
| [`llm-finetune`](llm-finetune) | LUXConnector LLM Fine-Tuning | A dataset folder in the format LUXConnector trains on |
| [`luxdata-ai`](luxdata-ai) | LUXData AI (open source) | The digital twin toolset (a Revit add-in, the import pipeline, a Blender batch worker, a telemetry backend, the 3D viewer), and `luxdata`: IFC models to datasets a robot can read, with the dataset specification |

## What you need

- **Documentation:** the developer portal at <https://app.luxdrive.cloud/developers/>, with guides, the API reference
  and Help.
- **Packages:** the SDKs, the Viewer SDK, `lcspc` and LUXConnector are delivered with your purchase, as files, from
  your delivery page. They are not on a public registry. Each README says which file goes where.
- **Credentials:** these examples read them from environment variables and never contain one. Do not commit yours.

## Products and pricing

See <https://luxdrive.cloud/pricing>. The code in this repository is MIT-licensed. The LUXDrive products it calls
are licensed separately under the [Terms of Service](https://luxdrive.cloud/legal/terms).

## Questions and problems

Open an issue in this repository for a problem with an example. For anything about your account or license, write
to <admin@luxdrive.cloud>.
