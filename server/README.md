# Check your LUXDrive server

For a product that ships with its own LUXDrive server. Install the server first with the package from your
delivery page: see [Install your own LUXDrive server](https://app.luxdrive.cloud/developers/help/server-install.html).

`Test-LuxDriveServer.ps1` then checks it, read-only (GET requests only):

- the server and its database answer (`/health/ready`), the Web Admin is served, the API description loads;
- with a token, the public API accepts it (`/api/v1/me`), shows the server's license, and lists your projects.

```powershell
$env:LUXDRIVE_URL = 'https://drive.example.com'
$env:LUXDRIVE_TOKEN = 'lxd_pat_...'   # optional: Settings > Developer on your server, scope projects.read
./Test-LuxDriveServer.ps1
```

When every check passes, run the other examples with the same `LUXDRIVE_URL`: they talk to your server exactly
as they talk to `https://app.luxdrive.cloud`.
