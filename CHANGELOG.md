# Changelog

The notable changes of each release. The GitHub release of a version carries the same text.

## Unreleased

### Changed

- The package depends on `ebrains-storage` 0.9.0 in place of `ebrains-drive` 0.7.0. The library is the same one: its release 0.9.0 renamed the distribution to `ebrains-storage` and the import package to `ebrains_storage`. An upgrade with pip installs `ebrains-storage` and leaves an installed `ebrains-drive` in place, which the package no longer imports. Code that catches `ClientHttpError`, `Unauthorized` or `TokenExpired` from a sync has to import them from `ebrains_storage.exceptions`: next to `ebrains-drive` 0.8.0 or earlier, the classes of `ebrains_drive.exceptions` are other classes and no longer match. The package still needs one exact version of the library, and pip replaces another version of `ebrains-storage` in the same environment; pipx and uv avoid this (https://github.com/ehennestad/ebrains-bucket-sync/pull/60).
- `EbrainsDriveStorage` is renamed to `DataProxyStorage`, after the service it talks to. The former name was that of the library, which is now `ebrains-storage`, and the Drive is another EBRAINS service than the buckets of the Data Proxy (https://github.com/ehennestad/ebrains-bucket-sync/pull/61).

### Deprecated

- `EbrainsDriveStorage` can still be imported from `ebrains_bucket_sync` and from `ebrains_bucket_sync.storage`. It gives the class `DataProxyStorage` and raises a `DeprecationWarning`, and will be removed in a later release (https://github.com/ehennestad/ebrains-bucket-sync/pull/61).

### Fixed

- The upload of each part of a multipart upload waits at most the storage's timeout, 120 seconds, instead of forever on a stalled connection. The timeout limits each connect and each read or write, not the upload of a part as a whole. The upload of the file then fails with the timeout and is tried again as any upload that fails with a transient error, up to 3 times in all. For a file in a folder that can be written to, the next attempt goes on from the parts already sent. `ebrains-storage` passes the timeout of `Bucket.upload` on to the part uploads, which `ebrains-drive` 0.7.0 sent without one (https://github.com/ehennestad/ebrains-bucket-sync/pull/60).

## 0.3.0 (2026-12-05)

`push` and `pull` now show how far the listing of the bucket is and no longer end when one request of the listing fails, and on Windows an `--exclude` pattern reaches the command as it is typed. Existing commands keep working, except that on Windows the command no longer expands environment variables and wildcards in its arguments, as described under **Changed**.

### Added

- `push` and `pull` print to the error stream that the bucket is being listed, and the number of objects listed so far every 1,000 objects and at the end. `--quiet` leaves these lines out. `sync_to_bucket` and `sync_from_bucket` emit a `listing` event for them, before `planned`, so an `on_event` handler that takes the first event for `planned` has to check `kind` (https://github.com/ehennestad/ebrains-bucket-sync/issues/48, https://github.com/ehennestad/ebrains-bucket-sync/pull/49).

### Changed

- On Windows, the command no longer expands environment variables (`%NAME%`, `$NAME`) in its arguments, or wildcards in an argument that names a folder or file of the computer. They are left to the shell, so `%USERPROFILE%\data` typed in PowerShell is not found. A leading `~` in such an argument is still the home folder, where Windows PowerShell 5.1 and cmd pass it on as typed; a name that only starts with `~`, such as `~archive`, is no longer read as the profile folder of another user (https://github.com/ehennestad/ebrains-bucket-sync/pull/56).

### Fixed

- A failed request no longer ends the listing of a bucket in `push`, `pull` and `browse`. A page of the listing that fails with a server error, a timeout or a lost connection is requested again, up to 3 times in all, and the error after the last attempt names the bucket and the object the page follows. A token that expires during the listing is renewed each time, and the listing goes on from the last object instead of starting again from the first. A page answered without its `objects` is an error that names the request; `Bucket.ls` of `ebrains_drive` read such an answer as the end of the listing, which gave a partial list. `EbrainsDriveStorage` takes `attempts`, `retry_wait` and `sleep` for the attempts (https://github.com/ehennestad/ebrains-bucket-sync/issues/53, https://github.com/ehennestad/ebrains-bucket-sync/pull/54).
- On Windows, `EBRAINS_BUCKET_SYNC_CONFIG_DIR` is refused when it has no drive, such as `\config`, in every Python version. With Python 3.10 to 3.12 such a path was accepted and read against the current drive of each process (https://github.com/ehennestad/ebrains-bucket-sync/pull/55).
- On Windows, the arguments of a command reach it as they are typed. Click expanded them the way a POSIX shell does, quoted or not, against the files of the folder the command was run from: `--exclude "*.tmp"` became the names of the files there that end in `.tmp`, which left out only that name when there was one and stopped the command with `Got unexpected extra argument` when there were several, and `--exclude "~$*"` became a path below `C:\Users`. Patterns read with `--exclude-from` were not affected (https://github.com/ehennestad/ebrains-bucket-sync/pull/56).

### Documentation

- `docs/upload-a-dataset.md` goes through one upload of a dataset folder with `push`, from installing the program to checking that every file arrived, and the README links to it (https://github.com/ehennestad/ebrains-bucket-sync/issues/52, https://github.com/ehennestad/ebrains-bucket-sync/pull/57).
- The header of `templates/dataset.ignore` says which patterns are matched from the root of the synced folder: those with a `/` in front of them or inside them. A trailing `/` is ignored (https://github.com/ehennestad/ebrains-bucket-sync/pull/47).
- The README shows the virtual bucket browser (https://github.com/ehennestad/ebrains-bucket-sync/pull/50).

### Spec

- `spec/README.md` states that on Windows a path without a drive or a network share, such as `\config`, and a path relative to the folder of its drive, such as `C:config`, are relative paths, which `EBRAINS_BUCKET_SYNC_CONFIG_DIR` refuses (https://github.com/ehennestad/ebrains-bucket-sync/pull/55).

### Internal

- The unit tests run on Ubuntu, Windows and macOS, and the live tests on Ubuntu and Windows (https://github.com/ehennestad/ebrains-bucket-sync/pull/55).
- The workflows use releases of `actions/checkout` and `astral-sh/setup-uv` that run on Node.js 24 (https://github.com/ehennestad/ebrains-bucket-sync/pull/40).

## 0.2.0 (2026-11-03)

`ebrains-bucket-sync` now syncs in both directions and understands virtual buckets: `pull` makes a local folder match a bucket, `browse` opens a folder that stands for a bucket in a window and fetches files one by one, and `push` leaves the placeholders of such a folder alone. The contract in `spec/README.md` describes virtual buckets, and the EBRAINS MATLAB toolbox 0.12.0 follows the same contract, so a folder made with one tool can be synced or browsed with the other. Existing `push` commands keep working; the exclude patterns `**` and a leading `/` now have their `.gitignore` meaning, listed under **Changed**.

### Added

- `pull BUCKET LOCAL_FOLDER` makes a local folder match a bucket, or a subfolder of the bucket with `--prefix`, with the options of `push` read the other way. Each object is downloaded into a temporary file next to its target, which replaces the target only once the download is complete and has the size of the object, and the file gets the modification time of its object. A local file changed after its object was uploaded is kept. A download is refused, as a failed row, when its local path is a folder, lies below a symbolic link, or holds something the listing did not find, and a linked or unreadable folder holds back all deletions. A downloaded file gets the mode of a new file, or of the file it replaces, and so do the files of `.ebrains`. In a virtual bucket, a pull keeps the manifest entry of a placeholder it did not delete, because the deletions were held back, the deletion failed or an exclude pattern left it out, so the next push still knows the file for a placeholder. `sync_from_bucket` is the Python API (6b13540, 2a40a0a, 8853a81, https://github.com/ehennestad/ebrains-bucket-sync/pull/21, https://github.com/ehennestad/ebrains-bucket-sync/pull/28, https://github.com/ehennestad/ebrains-bucket-sync/pull/31).
- On a file system that ignores the case of names, a local file and an object whose names differ only in case are matched as one, and objects whose names differ from each other only in case are left out with a warning. A `push --delete` from such a folder does not delete an object whose name differs only in case from a local file, with a warning, since a pull keeps only one of the two (2a40a0a, https://github.com/ehennestad/ebrains-bucket-sync/pull/33).
- `browse FOLDER` opens a virtual bucket in a window, with a copy of the page shipped in the package. Files can be downloaded, made online only again and opened in the Collaboratory. A folder that is not a virtual bucket becomes one of `--bucket`, and a folder that does not exist is created and filled with placeholders from a listing of the bucket. The browser reads the selected files again before it downloads or empties them, and leaves a file that changed since it was read. A file whose time differs from its object's, or is unknown, is compared by its MD5 checksum where the manifest has one, so a file uploaded from the folder shows as downloaded until it is changed. The browser creates no placeholder through a symbolic link and refuses to make a link online only; an update skips an object whose placeholder a local file or folder is in the way of, names the path, and records the listing all the same. A folder that `browse` cannot create or write is reported as an error (0d88ff6, 2c9ab8d, 13bb35c, https://github.com/ehennestad/ebrains-bucket-sync/pull/18, https://github.com/ehennestad/ebrains-bucket-sync/pull/24, https://github.com/ehennestad/ebrains-bucket-sync/pull/32).
- `push` of a virtual bucket is refused unless the bucket and `--prefix` are the ones it stands for, leaves the placeholders alone, never uploads an empty placeholder as a new object, and records the listing it made, with the MD5 checksum of each uploaded file, as the manifest in `.ebrains` (8877c9e, 0b9664f, dc9e701, b9d3bb3).
- `--exclude-from FILE`, repeatable, reads exclude patterns from a file in the layout of a `.gitignore` file. A line that starts with `!` stops the sync with the file name and line number, since patterns cannot re-include paths. `templates/dataset.ignore` lists the files that do not belong in a published dataset (0e7e130, https://github.com/ehennestad/ebrains-bucket-sync/pull/15).
- A `.ebrains` file that does not follow the layout of the contract stops every command that uses the folder before it changes anything: a `bucket.json` that breaks its schema, or a `manifest.csv` row that is malformed, has an unsafe or repeated path, or is not UTF-8. The error names the file and, for the manifest, the line (https://github.com/ehennestad/ebrains-bucket-sync/pull/16).
- The storage reports the progress of a listing, which the browser shows for buckets of many objects (78f34d3).
- The contract gains a registry of virtual buckets, `virtual-buckets.json` in the configuration folder: the folders opened as virtual buckets, a label for each bucket the user has named, and the root folder where new virtual buckets are made, with the rules for listing them (`spec/README.md#virtual-bucket-registry`, `bucket-registry.schema.json` and the `registry` and `registry-list` fixtures). `ebrains_bucket_sync.registry` reads, writes and lists it.
- `browse` without a folder opens the list of your virtual buckets, with a filter, pinned folders first and a label per bucket, from which a virtual bucket is opened or a new one made from the name of its bucket once a root folder is set; a bucket view goes back to the list. Opening a folder, in the browser or with `browse FOLDER`, records it in the list. The `buckets` commands (`list`, `label BUCKET [LABEL]`, `pin`, `unpin`, `forget`, `root [FOLDER] [--clear]`) manage the list from the command line (https://github.com/ehennestad/ebrains-bucket-sync/pull/34, https://github.com/ehennestad/ebrains-bucket-sync/pull/35).

### Changed

- `**` next to a `/` and a leading `/` in an exclude pattern have their `.gitignore` meaning: `**/data` matches `data` at any depth, `logs/**/*.log` crosses folders, and `/build` is anchored to the root. The remaining differences from `.gitignore` are listed in `spec/README.md` (aabe3b0, c6a4f4e).
- The `.ebrains` folder of a virtual bucket is never synced, in any case of its name, and neither are the files of interrupted transfers, whose names end in `.sync-part` or `.multipart_manifest.json` (910eaad, 57fb6d2).
- The recommended install is `pipx install ebrains-bucket-sync`; the other ways are in `docs/install.md` (https://github.com/ehennestad/ebrains-bucket-sync/pull/13).
- The configuration folder that holds the login is the one the contract defines (`spec/README.md#configuration-folder`), so that the MATLAB toolbox can keep its files in the same place: `~/Library/Application Support/ebrains-bucket-sync` on macOS, `%LOCALAPPDATA%\ebrains-bucket-sync` on Windows and `$XDG_CONFIG_HOME/ebrains-bucket-sync` or `~/.config/ebrains-bucket-sync` elsewhere, or the folder `EBRAINS_BUCKET_SYNC_CONFIG_DIR` names. On Windows the login was kept one folder deeper, under a second `ebrains-bucket-sync`, and is asked for again. On macOS and Linux this is where v0.1.0 kept the login. The package no longer depends on platformdirs (https://github.com/ehennestad/ebrains-bucket-sync/pull/34).
- `pywebview` 6.2 or later is a dependency, for `browse` (https://github.com/ehennestad/ebrains-bucket-sync/pull/18).

### Fixed

- The listing of a bucket, the lookup of a bucket and the requests for signed URLs wait at most the storage's timeout, 120 seconds, instead of forever on a stalled connection (https://github.com/ehennestad/ebrains-bucket-sync/pull/28).
- A multipart upload whose manifest the store no longer knows, after a push of the same file to another bucket or prefix, is sent anew instead of failing on every run until the manifest is deleted by hand (https://github.com/ehennestad/ebrains-bucket-sync/pull/29).
- A request the Data Proxy refuses, such as one for a bucket that does not exist, is reported by `push` and `pull` as an error with the status and a hint, instead of a traceback (https://github.com/ehennestad/ebrains-bucket-sync/pull/32).
- A forced login that is refused, expires or is interrupted leaves the stored login in place (https://github.com/ehennestad/ebrains-bucket-sync/pull/14).
- Object names with a Windows drive as their first segment are left out of a sync, as names that leave the folder are (a74d7f2).
- An error of the local file system during a sync is reported as an error instead of a traceback (0a13c4a).
- The two implementations of the contract had drifted apart in a few rules; the package follows the toolbox where they had (222a789).

### Known limits

- The package needs `ebrains-drive` 0.7.0 exactly, and pip replaces another version in the same environment; pipx and uv avoid this.
- The part uploads of a multipart upload have no timeout, since the library sends them through a session of its own.

### Spec

- `spec/README.md` describes virtual buckets: the `.ebrains` folder, placeholders, the manifest, and the file states a browser shows. Both tools pass new fixtures for them in `spec/fixtures` (f60471d, 9ef7f64, ba3cedd, 70d498f, 7be819a).

### Internal

- Live tests of push, pull, virtual buckets and the browser host run against a real bucket once a week as a service account, and on demand (09e43dc, 3202e29, https://github.com/ehennestad/ebrains-bucket-sync/pull/26).
- `tools/update_browser_page.py` copies the browser page from a commit of EBRAINS-MATLAB and records the commit and the SHA-256 checksum in `browser-page-source.json`; a test checks the copy against the checksum. The page shipped is the one of EBRAINS-MATLAB at 547c41d (https://github.com/ehennestad/ebrains-bucket-sync/pull/20, https://github.com/ehennestad/ebrains-bucket-sync/pull/37, https://github.com/ehennestad/ebrains-bucket-sync/pull/38).
- Every test keeps the configuration folder in a folder of its own through `EBRAINS_BUCKET_SYNC_CONFIG_DIR`, so the suite never reads or changes the user's login or list of virtual buckets (https://github.com/ehennestad/ebrains-bucket-sync/pull/35).

## 0.1.0

The first release: `push` syncs a local folder to a bucket or a folder of one, with `--delete`, `--max-delete`, `--comparison`, `--exclude`, `--dry-run` and `--plan-file`; `login` and `logout` use the OAuth device flow with the OIDC client of the EBRAINS MATLAB toolbox; the plan rules are shared with the toolbox through `spec/README.md` and its fixtures.
