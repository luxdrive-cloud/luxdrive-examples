// The OAuth redirect URI. It runs in the sign-in popup and hands the callback URL (?code=&state=) back to the panel
// that opened it - only to a window on this same origin. The panel redeems the code: it holds the PKCE verifier.
const message = document.getElementById('message')

if (window.opener) {
  window.opener.postMessage({ type: 'panel-sample.sign-in-callback', url: location.href }, location.origin)
  window.close()
} else {
  message.textContent = 'Sign-in finished. Close this window and go back to the panel.'
}
