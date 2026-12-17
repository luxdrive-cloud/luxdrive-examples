# An app panel with sign-in and a viewer (browser)

A small LUXDrive **app panel**: it shows up in the LUXDrive web console under **Workspace > Apps**, signs the user in
with OAuth (PKCE), lists the projects they can open, browses folders and previews files with a LUXDrive viewer.
Plain HTML and ES modules on top of `@luxdrive/embed`: no framework, no build step.

| What | Where |
|---|---|
| Panel context (user, theme, language), `navigate('/content')` | `connectPanel` in `public/app.js` |
| Sign-in in a popup, token kept in memory | `signIn()` in `public/app.js` and `public/callback.js` |
| `GET /api/v1/projects`, `/projects/{id}/root`, `/nodes/{id}/children` | `api()` in `public/app.js` |
| File preview (PDF, images, Office, HWP, drawings) | `mountViewer` in `public/app.js` |

## 1. Run it

Node 18 or later. Put `luxdrive-embed-1.0.0.tgz` from your delivery page in this folder, then:

```sh
npm install
export LUXDRIVE_ORIGIN=https://app.luxdrive.cloud   # your LUXDrive, no path
npm start                                         # http://localhost:5310/
```

`serve.mjs` serves `public/`, the embed module as `/vendor/embed.js` and `/config.json`. Its Content Security Policy
lets only `LUXDRIVE_ORIGIN` frame the page.

## 2. Register it (organization administrator)

**Settings > Developer > Apps & service accounts > Register app**:

| Field | Value |
|---|---|
| Type | Public app (SPA / desktop, PKCE) |
| Redirect URIs | `http://localhost:5310/callback.html` |
| Allowed scopes | `projects.read`, `files.read`, `cad.read` |

Then **Edit** the app and set **Panel URL** to `http://localhost:5310/`. Its origin becomes an allowed browser
origin (CORS) automatically. `http` is accepted on localhost only; a real deployment needs `https`.

## 3. Use it

Open **Workspace > Apps > Project Browser > Open**, choose **Sign in with LUXDrive** and allow access in the popup.
Withdraw it later under **Settings > Developer > Authorized apps**.

To try it outside LUXDrive, also set `LUXDRIVE_CLIENT_ID` (from the registration) and open http://localhost:5310/
directly: there is no panel context then, so the client id comes from the config.

## Why a popup

The panel runs in a sandboxed frame inside LUXDrive. The consent page opens in a popup on LUXDrive's own origin,
where the user is already signed in. It redirects to `callback.html`, which posts the callback URL back to the
panel window (this origin only) and closes. The panel redeems the code with the PKCE verifier it kept in its own
`sessionStorage`. The token never leaves the panel's memory and lasts an hour; on a `401` the panel asks to sign
in again.

The panel context identifies the user **for display only**. It is not a credential: any page that frames the panel
could send one. Every API call uses the OAuth token. See
[Browser apps and panels](https://app.luxdrive.cloud/developers/apps.html).
