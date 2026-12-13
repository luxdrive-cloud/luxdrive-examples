# List projects (.NET)

.NET 8 or later.

1. Put `LuxDrive.Sdk.1.0.0.nupkg` from your delivery page in a `packages` folder next to this README.
2. Create a personal access token in LUXDrive under Settings > Developer, with `projects.read` and `content.read`.
3. Run it:

```sh
export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...
dotnet run
```

See [SDKs](https://app.luxdrive.cloud/developers/sdks.html) for everything else.
