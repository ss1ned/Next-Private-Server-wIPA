# Next Private Server for iOS

Run **My Singing Monsters** or **Dawn of Fire** with NPS 16 on an ARM64 iPhone. Each app starts its own local server and keeps its save on the device. You can leave Wi-Fi and cellular data on. Playing requires no computer or jailbreak.

## Downloads

Choose your game in [NPS 16 for iOS · Releases](https://github.com/ss1ned/Next-Private-Server-wIPA/releases/tag/v16.0-ios.1). The release also includes SHA-256 checksums.

| Game | Version | Local profile |
| --- | --- | --- |
| My Singing Monsters | 5.8.0 | Automatic sign-in. New profiles start at level 100 with the NPS resource balances. |
| My Singing Monsters: Dawn of Fire | 4.3.2 | Local guest profile, Monster Wants and saved island progress. Includes all 469 DLC bundles from catalog 18594. |

Both versions were tested on an iPhone 16 Pro. The update from NPS 15.2 retained existing saves in both games.

## Install or update

1. Download the IPA for your game from the release assets.
2. Install it with SideStore or import it into LiveContainer. When updating, keep the same signing identity and app data container. In LiveContainer, update the existing guest with its current data container.
3. Close the other NPS game before launching. Both servers listen on `127.0.0.1:18083`.

Each game has a separate local profile. Progress stays in the app's data container. Deleting that container also deletes its save.

## Build from source

- [My Singing Monsters build and installation guide](ios/README.md#offline-ipa)
- [Dawn of Fire build, DLC and save synchronization](ios/dof/README.md)

## Android and PC

The [upstream releases](https://github.com/Next-Private-Server/Next-Private-Server/releases) provide the original NPS launchers. Community mods are available from the [NPS Marketplace](https://nextps.lol/marketplace.html).

## License and credit

Based on Next Private Server (NPS) by Nextstars and the NPS developers — [https://nextps.lol/](https://nextps.lol/)

The [NPS license](LICENSE.md) permits non-commercial use of NPS. My Singing Monsters and Dawn of Fire belong to Big Blue Bubble. This independent fan project is unaffiliated with Big Blue Bubble.
