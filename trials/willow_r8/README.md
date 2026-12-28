# Willow R8 offline review

Review the [five-case protocol](protocol.md) and [profile](trial-profile.json). This folder is independent of production and contains no live launcher. All dispatches use a test double. Do not activate services, invoke a model or use account credentials.

## Reproduce on Linux with Python 3.12

Use a full Git clone with LF checkout and local history containing the source commit in the profile. From this directory, use a fresh output path. No package installation or network is needed to reproduce the archive.

```sh
set -eu
d=$(mktemp -d)
python3 -B freeze.py "$d/willow-r8.zip" --reproduce
python3 -B freeze.py "$d/willow-r8.zip" --verify 0b56d59429833b329c948947307e32a5f1d999c39e2b7614a18f6e0ff09bb45a
python3 -B -m zipfile -e "$d/willow-r8.zip" "$d/check"
cd "$d/check"
python3 -B -m unittest discover
```

The last step needs the test dependencies in offline-environment.json. Keep networking disabled. Reproduction uses the recorded environment inventory and retrieves work.py and librarian.py by pinned Git blob content from local history. It checks all 21 inputs against sha256.json. A fresh --build from the extracted directory instead measures the current interpreter and installed package versions. Those may differ on a review host.

Review series.py, connector.py and test_series.py first. The audit revision records interrupted denials before grading, preserves cancellation, yields during buffered reads, and holds on SQLite errors including InterfaceError during either tool. To repeat the focused checks in the extracted directory, run the following command.

```sh
python3 -B -m unittest test_series.SeriesTests.test_runtime_denial test_series.SeriesTests.test_cancel_denial test_series.SeriesTests.test_fragment_fairness test_series.SeriesTests.test_db_brief test_series.SeriesTests.test_db_closeout test_series.SeriesTests.test_interface_brief test_series.SeriesTests.test_interface_closeout
```

R8 covers early and held denials, watcherless recovery, SQLite contention and the provisional block completion cutoff. Deadline tests use both a virtual clock and seven real-clock phases near expiry with 20 ms added to file sync. Another 60 phases run the watcher alongside the scripted monitor, with 20 ms sync delays and the last fraction of the clock aligned to the first vendor write. These tests shorten the initial wait. To repeat the monitor probe from the extracted package, run python3 -B -m unittest test_series.SeriesTests.test_real_clock_monitor_and_watcher_with_delayed_sync. A separate watcher must observe expiry. Replay proves the local boundary only. The observer and ticket rotation use scripted ports. Historical HTTP errors cannot be attributed from these synthetic examples.
