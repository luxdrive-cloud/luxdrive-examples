# Convert a folder with lcspc (Self-Hosted)

`lcspc` comes in the Windows and Linux packages on your delivery page. Activate it once per machine:

```sh
lcspc license activate LXD-XXXX-XXXX-XXXX-XXXX
```

Then convert every drawing under a folder; each `.lcsp` is written next to its source, with the JSON report in
`<name>.lcsp.json`, and drawings already converted are skipped:

```sh
./convert-folder.sh /data/drawings          # Linux
.\Convert-Folder.ps1 D:\drawings            # Windows PowerShell
```

| Exit code | Meaning |
|---|---|
| 0 | Converted |
| 2 | Not a drawing this version reads, or a bad option |
| 3 | The file is damaged or not really a DWG |
| 4 | The time limit you set passed |
| 6 | No valid license on this machine |

Every option is in the package README and the
[developer guide](https://app.luxdrive.cloud/developers/lcsp.html#self-hosted).
