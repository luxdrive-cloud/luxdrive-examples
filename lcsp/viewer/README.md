# Show a drawing with the Viewer SDK

Node 20.19 or later, or 22.12 or later (Vite 7 needs it).

1. Put `luxdrive-lcsp-viewer-0.2.0.tgz` from your delivery page in this folder, then `npm install`.
2. Put two files in `public/`:
   - `drawing.lcsp`: a converted drawing (see [cloud](../cloud) or [self-hosted](../self-hosted));
   - `viewer.luxdrive.license`: the license file from your delivery page. `localhost` is always allowed, so it works
     here before you register your domains.
3. `npm run dev` and open the address it prints.

On a domain the license does not list, `createViewer` rejects with `LcspLicenseError`. Options, events and the
`<lcsp-viewer>` web component are in the package README and the
[developer guide](https://app.luxdrive.cloud/developers/lcsp.html#viewer-sdk).
