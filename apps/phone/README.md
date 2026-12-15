# Nymrax phone app

A small Flutter app that talks to your own Nymrax server. It has five tabs:

- **Chat**: type or hold the mic button to talk. Replies can be read aloud.
- **Approvals**: see what is waiting for your yes, then approve or reject with a reason.
- **Status**: model, today's spend, departments and which integrations are on.
- **Avatar**: start a live talking avatar, join its room, and stop it.
- **Settings**: server address, API token, and a "Test connection" button.

The app has no accounts and no cloud of its own. It only talks to the address you give it.
The address and token are kept in the phone's secure storage (Android Keystore, iOS Keychain).

## What you need

- A running Nymrax server (`nymrax serve`) and its API token (`NYMRAX_API_TOKEN` in your `.env`;
  `nymrax setup` creates one).
- [Flutter](https://docs.flutter.dev/get-started/install) 3.24 or newer (Dart 3.5+).
- Android: Android Studio or just the Android SDK command-line tools, a phone with USB debugging on.
  Minimum Android 5.0 (API 21), Android 6+ recommended.
- iOS: a Mac with Xcode, iOS 13 or newer. A free Apple ID is enough to run it on your own phone.
- For the Avatar tab: the `avatar` integration set up on the server (see `docs/integrations/avatar.md`).

## 1. Create the platform folders

This folder holds only the Dart code. Generate the Android and iOS projects next to it:

```bash
cd apps/phone
flutter create --project-name nymrax_phone --org com.example.nymrax .
flutter pub get
```

`flutter create .` keeps the existing `lib/` and `pubspec.yaml` and adds `android/` and `ios/`.
Change `com.example.nymrax` to an id of your own if you plan to publish.

## 2. Add the permissions

Open the snippet files in `platform/` and copy their contents in:

| Platform | Snippet file | Goes into |
|---|---|---|
| Android | `platform/AndroidManifest-snippets.xml` | `android/app/src/main/AndroidManifest.xml` |
| iOS | `platform/Info-plist-snippets.xml` | `ios/Runner/Info.plist` |

What they grant and why:

- **Internet**: talk to your server.
- **Microphone** (and speech recognition on iOS): push-to-talk in Chat and your voice in the Avatar room.
- **Bluetooth connect** (Android): lets WebRTC use a Bluetooth headset.
- **Cleartext / local networking**: only if your server uses plain `http://`. Skip these lines if you
  use `https://`. Turn the matching switch on in the app's Settings as well.

Android also needs `minSdkVersion 21` or higher. If the build complains, set it in
`android/app/build.gradle` (`minSdk = 23` is a safe choice). On iOS set the deployment target to 13.0
(Xcode: Runner > General > Minimum Deployments).

## 3. Run and build

Run on a connected phone:

```bash
flutter run
```

**Android APK to sideload**

```bash
flutter build apk --release
# file: build/app/outputs/flutter-apk/app-release.apk
```

Copy the APK to the phone (USB, a cloud drive, or `adb install build/app/outputs/flutter-apk/app-release.apk`)
and open it. Android will ask you to allow installs from that source once. The default release build is
signed with a debug key, which is fine for your own phone. To publish, follow
[Flutter's signing guide](https://docs.flutter.dev/deployment/android#sign-the-app).

**iOS through Xcode**

```bash
open ios/Runner.xcworkspace
```

In Xcode: select the Runner target > Signing & Capabilities > pick your Apple ID team and set a unique
bundle identifier. Plug in the phone, choose it as the run target and press Run. On the phone, trust
the developer under Settings > General > VPN & Device Management. With a free Apple ID the app
expires after 7 days and must be re-run from Xcode.

## 4. First start

1. Open **Settings**.
2. Enter the server address, for example `https://nymrax.example.net:9101`, and the API token.
3. Press **Test connection**. It calls `GET /health` and then a protected route, so a wrong token is
   caught here. Press **Save**.

## Reaching your server safely

The server listens on `127.0.0.1` by default, so nothing outside the computer can reach it. Pick
one of these ways to let your phone in. In all cases keep the API token set.

1. **Same Wi-Fi.** Set `server.host: 0.0.0.0` in `config.yaml` (or use your computer's LAN address),
   find the computer's LAN address (for example `192.168.1.20`), allow the port in the computer's
   firewall for the private network only, and use `http://192.168.1.20:9101` in the app. Plain http
   is not encrypted, so only do this on a network you trust, and turn on "Allow http on my home
   network" in Settings plus the cleartext snippet above.
2. **A private VPN (recommended for use away from home).** Install a mesh VPN such as Tailscale or
   WireGuard on the computer and the phone. The server then gets a private address that only your own
   devices can reach, and the VPN encrypts the traffic. Use that private address or name in Settings.
   Do not forward a port on your router to the server.
3. **An HTTPS reverse proxy** in front of the server (Caddy, nginx) with a real certificate. Only
   expose it if you are comfortable running a public service. The token is then the only protection.

Never put the token in a link, a screenshot or a chat message.

## Troubleshooting

- **"Could not reach the server"**: wrong address or port, the server is not running, a firewall is
  blocking the port, or the phone is not on the same network or VPN. Open the address plus `/health`
  in the phone's browser; you should see `{"ok": true, ...}`.
- **"The server refused the token"**: the token in Settings must match `NYMRAX_API_TOKEN` on the
  server exactly, with no spaces. Restart the server after changing it.
- **"Plain http:// is off"**: use https, or switch on "Allow http on my home network".
- **http works in the browser but not in the app (Android)**: the cleartext attribute is missing from
  `<application>` in the manifest. Rebuild after adding it.
- **http fails on iOS**: add the `NSAppTransportSecurity` and `NSLocalNetworkUsageDescription` keys,
  then accept the "local network" prompt the first time.
- **Mic button does nothing**: allow Microphone (and Speech Recognition on iOS) for the app in the
  phone's settings. Android also needs a speech service installed (Google app or Samsung voice).
- **Replies are silent**: turn on "Speak replies" in Chat and check the phone volume. Android needs a
  text-to-speech engine (Settings > System > Languages > Text-to-speech).
- **Avatar: "the avatar integration is off"**: enable and configure it on the server first.
- **Avatar joins but no video**: wait a few seconds for the avatar to appear. If it never does, check the
  server log (`avatar_*.log` in the logs folder) for LiveKit or LiveAvatar key errors.
- **A session is still running after the app crashed**: it stops by itself at the time limit set in
  `config.yaml` (`max_session_minutes`). To stop it now, open the app and press Stop, or call
  `POST /avatar/stop` with the session id.
- **Build errors after upgrading Flutter**: run `flutter pub upgrade --major-versions` and
  `flutter clean`, then build again.
