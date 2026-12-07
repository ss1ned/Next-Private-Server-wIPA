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
python ios/dof/assemble_ipa.py DawnOfFire.ipa MSM-DoF-NPS-4.3.0-DLC18563.ipa --python Python-3.13-iOS-support.b18.tar.gz --native NPSRuntime.zip --launcher NPS-Launcher-v15.2-android.apk --dlc-dir matching-dlc --catalog publisher-dlc
```

Install through SideStore under the same app identity for future updates.
Before running this test, close the separate MSM NPS Offline app through the
iOS app switcher. Both use port 18083 on loopback.

## Content coverage

The base 4.3.0 IPA has build `4.3.0.18537.44`. It contains 25 of 469
Unity bundles. Test4 provided 436 additional bundles whose Unity
AssetBundleManifest hashes and advertised sizes matched the IPA. The
iPhone diagnostic confirmed all 436 were served. It recorded HTTP 404
for eight bundles totalling 39,130,533 bytes, including `icons.unity3d`.

The original 4.3.0 app on the paired iPhone requested publisher iOS DLC
catalog `00018563-3db5c440ccd1`. Compared with the IPA's manifest, this
catalog has five updated bundles, including `icons.unity3d`. The seven
missing monster bundles are identical to the IPA's original catalog.
The complete build uses the publisher's unchanged `Server` and
`bundles.json`, all five updated bundles and 464 matching bundles.

For local assembly, `--dlc-dir` adds bundles compatible with the original
IPA. `ios/dof/download_dlc.py` can fill that directory using a public
publisher iOS catalog. It compares both Unity hashes and bundle sizes.
`--catalog` then takes the publisher's `Server`, `bundles.json`, a
numeric `version` file and the catalog's changed bundles. The build
checks that every listed file is available before it writes the IPA.
The game reads its original built-in manifest. NPS serves catalog 18563
on loopback and advertises game build 18537 as the minimum.

`NPS-DoF-Diagnostics.txt` records DLC filenames and HTTP statuses. It
excludes query strings and auth data.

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
The full 18563 build passed a host-side HTTP check for all 469 bundle
addresses, including retrieval of the publisher's updated icons,
guest auth and persistence when updating a test4 save. Island startup
with the full catalog still requires a device test.
