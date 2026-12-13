# List projects (Python)

Python 3.11 or later.

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install ./luxdrive_sdk-1.0.0-py3-none-any.whl   # the wheel from your delivery page

export LUXDRIVE_URL=https://app.luxdrive.cloud
export LUXDRIVE_TOKEN=lxd_pat_...                   # Settings > Developer; projects.read, content.read
python list_projects.py
```

See [SDKs](https://app.luxdrive.cloud/developers/sdks.html) for everything else, including the `asyncio` variants.
