# Releasing DummyDeck

Releases are built by GitHub Actions (`.github/workflows/release.yml`): pushing a version tag
tests everything, builds the Linux AppImage and the Android APK, and publishes both on the
repository's Releases page with checksums.

## Once: the APK signing key

The APK must always be signed with the same key, or Android refuses to install it over an
earlier version. The workflow reads the key from a repository secret:

1. GitHub → the repository → **Settings → Secrets and variables → Actions → New repository secret**.
2. Name: `ANDROID_KEYSTORE_B64`. Value: the keystore file, base64-encoded on one line
   (`base64 -w0 debug.keystore`).

The workflow checks that every APK it builds has the certificate fingerprint in
`EXPECTED_CERT_SHA256`, so a wrong key fails the build instead of shipping an APK that can't update.
Without the secret, nothing is published; add it and use **Re-run failed jobs** on that run.

Keep a copy of the keystore somewhere safe. If it's lost, every user has to uninstall the app once
to move to a new key.

## Each release

1. Set the same version in `desktop/dummydeck_server.py` (`SERVER_VERSION`) and
   `android/app/build.gradle.kts` (`versionName`; also increase `versionCode` by 1).
2. Optional: describe the changes in `packaging/release-notes/vX.Y.Z.md`. It's added under the download instructions.
3. Commit, then tag and push:

   ```bash
   git tag v1.7.1
   git push origin main v1.7.1
   ```

   Or publish a release with that new tag from GitHub's **Releases** page. Leave its description empty and
   the workflow fills it in; a description you write yourself is kept.

The workflow refuses a tag that doesn't match the version in the code.

The files are added once both are built, so a release made on GitHub's page has none for the first few minutes.
If they don't appear, a build failed: open the run under **Actions** and use **Re-run failed jobs**. Failed
downloads are tried again by themselves, up to three times in all.

To try the build without releasing: **Actions → Release → Run workflow** with **release_tag** left empty. The files are kept as the run's artifacts.

To fix a release whose build failed for a workflow reason (not a code one): fix the workflow on `main`, then **Run workflow** with **release_tag** set to the release's tag (e.g. `v1.7.0`). It builds that tag's code with the fixed workflow and attaches the files to the existing release. No new tag is needed.
