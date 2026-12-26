# Willow R3 offline acceptance review

Review the [five-case protocol](protocol.md) and [profile](trial-profile.json). This folder is independent of production and contains no live launcher. All dispatches use a test double. Do not activate services, invoke a model or use account credentials.

## Reproduce on Linux with Python 3.12

Use a full Git clone with LF checkout and local history containing the source commit in the profile. From this directory, use a fresh output path. No package installation or network is needed to reproduce the archive.

```sh
set -eu
d=$(mktemp -d)
python3 -B freeze.py "$d/willow-r3.zip" --reproduce
python3 -B freeze.py "$d/willow-r3.zip" --verify 431a13bc67fa6618dcca26e8f1c300626650f5cb7ffd420534f490ce5d2eb0b9
python3 -B -m zipfile -e "$d/willow-r3.zip" "$d/check"
cd "$d/check"
python3 -B -m unittest discover
```

The last step needs the test dependencies in offline-environment.json. Keep networking disabled. Reproduction uses the recorded environment inventory and retrieves work.py and librarian.py by pinned Git blob content from local history. It checks all 21 inputs against sha256.json. A fresh --build from the extracted directory instead measures the current interpreter and installed package versions. Those may differ on a review host.

Review series.py and test_series.py first. The deadline test uses virtual elapsed time and a separately scheduled watcher. Replay proves the local boundary only. The observer and ticket rotation use scripted ports. Historical HTTP errors cannot be attributed from these synthetic examples.
