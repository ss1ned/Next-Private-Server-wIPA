# Dawn of Fire 4.3.0 on iOS

This build runs the NPS 15.2 Dawn of Fire HTTP bridge inside the Unity app on
iOS ARM64. It routes game and authentication requests through
`Data/Raw/server.txt` to the embedded loopback listener. The auth overlay runs
in an embedded browser. Its cross-origin requests use a randomly generated
path scoped to the local IPA. The server accepts the `overlay://` scheme
registered by `CWebViewPlugin` through WKWebView's `setURLSchemeHandler:forURLScheme:`
and supports file and opaque origins. Saves live under
`Library/Application Support/NPS/DoF` in the installed app's container. The
bridge advertises an automatically created anonymous account. A new profile
starts with the original NPS DoF defaults, including 1,999,999,999 coins and
diamonds. It retains the upstream starter level and tutorial state.

## Local assembly

Use Dawn of Fire 4.3.0 with an already unencrypted iOS executable, the NPS
15.2 launcher APK for its DoF server data, the BeeWare Python 3.13 b18 iOS
support archive, and the standalone NPSRuntime with the three-argument server
ABI. The original NPS offline test uses that runtime. The MSM AutoLogin
runtime uses an incompatible ABI.

```text
python ios/dof/assemble_ipa.py DawnOfFire.ipa MSM-DoF-NPS-4.3.0-test4.ipa --python Python-3.13-iOS-support.b18.tar.gz --native NPSRuntime.zip --launcher NPS-Launcher-v15.2-android.apk
```

Install through SideStore under the same app identity for future updates.
Before running this test, close the separate MSM NPS Offline app through the
iOS app switcher. Both use port 18083 on loopback.

## Content coverage

The supplied 4.3.0 IPA has build `4.3.0.18537.44`. Its `bundles.json`
declares 469 entries and 25 are present in `Data/Raw/DLC`. The client loads
a Unity AssetBundleManifest from `Server` in the remote DLC catalog. The
local endpoint returns the unchanged iOS `Local` manifest for that path.
Both use the same Unity container and object types.

Use `--dlc-dir` with a directory of compatible iOS Unity bundles to include
additional packages at assembly time. Test4 added 436 packages from the
publisher's public 18437 iOS catalog. Every added file matched the expected
Unity asset hash from the original IPA's `Local` manifest and the byte
count in `bundles.json`. The other eight still need compatible files.
These are `icons.unity3d` and seven `staticinfo_p01_*` through
`staticinfo_p07_*` monster packages. The 18241 catalog had no further
hash matches for those files.

A missing package returns an HTTP 404 and its path appears in
`NPS-DoF-Diagnostics.txt`. The journal in the app's Files directory records
the request routes, status codes, and game response types. It excludes
request bodies, the generated auth path, passwords, and tokens. Auth
requests record a sanitized Origin so a rejected request can be diagnosed.

A host-side test exercised actual NPS guest account creation and lookup,
game authentication, serving bundled content, a tutorial completion command,
and save persistence across separate runtime launches. Unity startup,
on-device auto-login, and the availability of the full island experience
require an iPhone test and the compatible DLC.

The first iPhone test reached `GET game_config 200` and displayed
"Unable to contact Auth Server." The bundled overlay maps failed browser
requests to that message. A Chromium test with an opaque sandboxed origin
verified configuration, guest creation, account lookup, and token requests,
including preflight. The second iPhone test logged `GET game_config 403
origin=other`. Inspection of the shipped iOS framework confirmed that the
game registers its own `overlay` scheme. The third build accepts that scheme.
HTTP tests exercised configuration, guest registration, token exchange and
preflight using the overlay origin, plus rejection of external web origins.
The third iPhone test registered a local guest, obtained a token on retry,
and received the DLC version response. The next DLC request returned 404.
The test4 runtime was verified with `/dlc/Server`, the same path with an
extra separator, an added bundle, and a missing bundle. Island startup in
test4 still needs device verification.
