# MSM iOS LAN test

The scripts configure the two authentication URLs that the MSM 5.7.6 iOS executable reads from its application plist. The primary URL is also the base for `pregame_setup.php`. The NPS bridge returns the content and game socket addresses from that route.

The client input is a local, already unencrypted MSM ARM64 IPA that you have permission to modify. The NPS 15.2 launcher APK is a separate local input for its level-one save. Python 3.12 and the existing NPS bridge dependencies are required. The output IPA needs re-signing. The test uses a separate app identity and a dedicated NPS save.

```text
python ios/serve_lan_game.py --launcher NPS-Launcher-v15.2-android.apk --data-dir local-ios-save --host 192.168.0.3 --network 192.168.0.0/24 --port 18083
python ios/configure_game_ipa.py MSM.ipa MSM-NPS-LAN.ipa --server http://192.168.0.3:18083
```

Use the actual address and subnet of the server on a trusted LAN. Sign and install the output through SideStore, then allow local network access on the iPhone. On the MSM 5.7.6 login screen, choose email login and use the test email and generated password from the LAN test directory's `Accounts.json`.

The server test checks `pregame_setup.php`, the test account token, the download manifest, WebSocket login, and the starter player response. An iPhone run must also confirm that the client loads the island and that gameplay changes persist after reopening the app.

## Offline IPA

The offline configuration starts NPS inside the game process on `127.0.0.1:18083`. The IPA uses a separate app identity and stores its save in its own Application Support directory. On first launch the server seeds the original `MaxedDefault.json` from NPS 15.2. Later launches keep that profile.

GitHub Actions builds `NPSRuntime.zip` for iOS ARM64. Download it from the workflow artifact, and download `Python-3.13-iOS-support.b18.tar.gz` from the BeeWare release linked in the workflow. Assemble the IPA locally with the input MSM IPA and NPS launcher APK.

```text
python -m pip download --no-deps --only-binary=:all: --platform any --python-version 3.13 -r ios/offline/requirements.txt -d wheels
python ios/offline/assemble_runtime.py --python Python-3.13-iOS-support.b18.tar.gz --native NPSRuntime.zip --wheels wheels --launcher NPS-Launcher-v15.2-android.apk offline-payload
python ios/configure_game_ipa.py MSM.ipa MSM-NPS-Offline.ipa --offline-runtime offline-payload
```

Install the IPA through SideStore. The offline server advertises automatic anonymous login and uses the same local save for the initial registration and later launches. Install updates over the existing app to keep that save. To verify standalone operation, turn on airplane mode after installation, open the island, then close and reopen the game to check that progress persists.
