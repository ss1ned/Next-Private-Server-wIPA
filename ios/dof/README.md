# Dawn of Fire 4.3.2 on iOS

This build runs the NPS 16 Dawn of Fire HTTP bridge inside the Unity app on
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

Use Dawn of Fire 4.3.2 with an already unencrypted iOS executable, the NPS
16 launcher APK for its DoF server data, the BeeWare Python 3.13 b18 iOS
support archive, UnityPy on the build host, and the standalone NPSRuntime with the three-argument server
ABI. The original NPS offline test uses that runtime. The MSM AutoLogin
runtime uses an incompatible ABI.

```text
python ios/dof/assemble_ipa.py DawnOfFire.ipa MSM-DoF-NPS-4.3.2-v16-SaveSync.ipa --python Python-3.13-iOS-support.b18.tar.gz --native NPSRuntime.zip --launcher NPS-Launcher-v16-android.apk --catalog publisher-dlc
```

Install through SideStore under the same app identity for future updates.
Before running this test, close the separate MSM NPS Offline app through the
iOS app switcher. Both use port 18083 on loopback.

## Content coverage

The 4.3.2 IPA (build 18588) contains 467 of 469 bundles. The publisher's
iOS catalog `00018594-68ffda96d1fa` supplies the remaining two bundles
and updates `static_data.unity3d` and `master.unity3d`. Use the catalog's
`Server`, `bundles.json`, the four bundles and a `version` file containing
`18594` in the publisher-dlc directory. The bridge reads the client build
from metadata packaged from Info.plist. Host tests exercised all 469 URLs
and migrated a copy of an existing LiveContainer profile. The update from
4.3.0 to 4.3.2 was also confirmed on iPhone 16 Pro with the existing save.

### Earlier 4.3.0 build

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
and save persistence across separate runtime launches.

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
guest auth and persistence when updating a test4 save. The user confirmed
that Dawn of Fire 4.3.0 with DLC 18563 runs on their iPhone 16 Pro after
installation through SideStore.

## Save sync and Monster Wants

Before a game login, the iOS runtime reads the existing profile's
`Documents/playerState` saves. It validates the profile identity and
decodes the game's SMPL/LZ4 JSON containers. The runtime imports changed
sections with the rest of the local NPS save. The spinner state, inventory,
quests, islands, structures and monster levels come from the native
snapshots. Missing or unreadable sections keep their previous data.
Existing Android and desktop saves continue through the original bridge.

When a Continent monster lacks an order, the local bridge adds a quest
with an eligible item from the installed DLC database and a player XP
reward. Existing native orders, goals and rewards are retained.
The host test used a copy of actual LiveContainer saves and verified
restored player level and XP, castle and fed-monster state, spinner data,
Monster Wants and a second login across separate runtime launches.
A LiveContainer update should use the existing guest data container.

During play, NPS imports new native island checkpoints and records the
game's placement and sale commands. Newly placed buildings survive a restart
even when the last island checkpoint predates the purchase. If the game
assigns a different instance ID, NPS matches the purchase to its native
placement by island, entity type, database ID and tile coordinates.

NPS loads building upgrade rules from the game's DLC data and records
upgrades on collection. It preserves building and monster levels and
unlocked crafting slots when a stale checkpoint arrives. The host regression
used two LiveContainer snapshots of the same profile and an actual local
bridge process. It verified Bakery placement, upgrades and extra slots,
Vault and castle upgrades, monster feeding, cancellation, repeated commands,
sale and persistence after restarting the process.
