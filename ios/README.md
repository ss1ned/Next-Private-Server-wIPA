# MSM iOS LAN test

The scripts configure the two authentication URLs that the MSM 5.7.6 iOS executable reads from its application plist. The primary URL is also the base for `pregame_setup.php`. The NPS bridge returns the content and game socket addresses from that route.

The client input is a local, already unencrypted MSM ARM64 IPA that you have permission to modify. The NPS 15.2 launcher APK is a separate local input for its level-one save. Python 3.12 and the existing NPS bridge dependencies are required. The output IPA needs re-signing. The test uses a separate app identity and a dedicated NPS save.

```text
python ios/serve_lan_game.py --launcher NPS-Launcher-v15.2-android.apk --data-dir local-ios-save --host 192.168.0.3 --network 192.168.0.0/24 --port 18083
python ios/configure_game_ipa.py MSM.ipa MSM-NPS-LAN.ipa --server http://192.168.0.3:18083
```

Use the actual address and subnet of the server on a trusted LAN. Sign and install the output through SideStore, then allow local network access on the iPhone. On the MSM 5.7.6 login screen, choose email login and use the test email and generated password from the LAN test directory's `Accounts.json`.

The server test checks `pregame_setup.php`, the test account token, the download manifest, WebSocket login, and the starter player response. An iPhone run must also confirm that the client loads the island and that gameplay changes persist after reopening the app.
