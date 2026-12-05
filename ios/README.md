# My Singing Monsters on iOS

The iOS build targets the main My Singing Monsters game, version 5.7.6, on ARM64 iPhones. The offline build and automatic sign-in were tested on iPhone 16 Pro with iOS 27.3.

## Offline IPA

The offline configuration starts NPS inside the game process on `127.0.0.1:18083`. The app uses a local anonymous profile and seeds it with the original `MaxedDefault.json` from NPS 15.2 on first launch. Later launches keep the existing save in the app's Application Support directory.

Use Python 3.12 or newer, [NPSRuntime.zip from Releases](https://github.com/ss1ned/Next-Private-Server-wIPA/releases/tag/v15.2-ios.1), [Python-3.13-iOS-support.b18.tar.gz](https://github.com/beeware/Python-Apple-support/releases/tag/3.13-b18), the [NPS 15.2 launcher APK](https://github.com/Next-Private-Server/Next-Private-Server/releases/tag/v15.2), and a local, already unencrypted MSM 5.7.6 ARM64 IPA that you have permission to modify. Run the following from the repository root.

```text
python -m pip download --no-deps --only-binary=:all: --platform any --python-version 3.13 -r ios/offline/requirements.txt -d wheels
python ios/offline/assemble_runtime.py --python Python-3.13-iOS-support.b18.tar.gz --native NPSRuntime.zip --wheels wheels --launcher NPS-Launcher-v15.2-android.apk offline-payload
python ios/configure_game_ipa.py MSM.ipa MSM-NPS-Offline.ipa --offline-runtime offline-payload
```

Install the IPA through SideStore. Install updates over the existing app to keep its save. Wi-Fi and cellular data can stay enabled during play.

## LAN test

The LAN configuration runs the bridge on a computer with its own test save. Use the actual address and subnet of the server on a trusted LAN. Install the configured IPA through SideStore and allow local network access on the iPhone. For email login, use the test address and generated password in the LAN test directory's `Accounts.json`.

```text
python ios/serve_lan_game.py --launcher NPS-Launcher-v15.2-android.apk --data-dir local-ios-save --host 192.168.0.3 --network 192.168.0.0/24 --port 18083
python ios/configure_game_ipa.py MSM.ipa MSM-NPS-LAN.ipa --server http://192.168.0.3:18083
```

Based on Next Private Server (NPS) by Nextstars and the NPS developers — [https://nextps.lol/](https://nextps.lol/)
