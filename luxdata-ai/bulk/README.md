# Bulk rendering on a rented GPU

`render_samples.sh` renders the two sample buildings with `luxdata render-views` on a Linux machine with an NVIDIA GPU. It fetches the
models and Blender itself, renders a few views first, and stops when the rest would take longer than `MAX_SECONDS`.

```bash
git clone https://github.com/luxdrive-cloud/luxdrive-examples.git /src
NVIDIA_DRIVER_CAPABILITIES=all OUT=/data/render-1 MAX_SECONDS=15000 bash /src/luxdata-ai/bulk/render_samples.sh
```

Run of 2026-12-21 on one NVIDIA L40S (image `python:3.12-bookworm`, 10 processor cores):

| Building | Split | Storeys | Views | Pixels that name another object than a separate ray |
|---|---|---|---|---|
| Digital Hub | train | 3 | 2,000 | 346 of 800,000 |
| Fantasy Office Building 1 | eval | 3 | 1,000 | 68 of 400,000 |

- 51 minutes, setup included, at US$1.80 an hour: **US$1.53**, the difference of the credit balance before and after.
- All six label files pass the OpenLABEL 1.0.0 schema.
- The graphics card was mostly idle: the processor, which removes the noise from the colour images and casts the lidar, set the pace.
- 1.2 GB in all. The views are not published here; a [selection](https://luxdrive.cloud/luxdata-ai/gallery) is on the web.
- Some storeys have no ceiling, because each one is rendered alone and the slab above belongs to the next.
