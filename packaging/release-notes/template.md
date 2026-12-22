## Downloads

| File | For |
|---|---|
| `DummyDeck-{{VERSION}}-x86_64.AppImage` | **Linux PC**: the DummyDeck server with its control window. Bundles Python and Nest Hub support; nothing else to install. |
| `DummyDeck-{{VERSION}}.apk` | **Android 8.0+** phones and tablets. Installs over earlier releases. |
| `SHA256SUMS.txt` | Checksums. |

**Linux:** `chmod +x DummyDeck-{{VERSION}}-x86_64.AppImage`, then run it. A window shows the pairing PIN and the address phones connect to; closing it stops DummyDeck. Settings live in `~/.local/share/dummydeck`. If it fails with a FUSE error, run it with `--appimage-extract-and-run`.

**Android:** open the APK on the device and allow installs from your browser or file manager when asked. This is a test build (debug-signed).

**No phone?** Open `http://localhost:8790/deck` on the PC, or the same address on any browser in your network.
