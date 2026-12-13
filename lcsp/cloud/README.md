# Convert a drawing with the Conversion API

Node 18 or later, no packages needed.

```sh
export LCSP_API_KEY=lxd_cv_...      # from your delivery page
node convert.mjs A-101.dwg          # writes A-101.lcsp
```

The script uploads the drawing, waits as long as the API asks (`Retry-After`) and downloads the result. Show the
`.lcsp` with the [viewer example](../viewer). Limits, errors and the other endpoints are in the
[developer guide](https://app.luxdrive.cloud/developers/lcsp.html).
