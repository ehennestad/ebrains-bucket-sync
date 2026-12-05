# Uploading a dataset to a bucket

This page goes through one upload of a dataset folder to an EBRAINS Data Proxy bucket with `ebrains-bucket-sync push`, from installing the program to checking that every file arrived. The README describes [every option of `push`](../README.md#use); this page uses the few that an upload needs, in the order to use them.

The commands in short, with `my-dataset` for your dataset folder and `my-bucket` for the name of your bucket:

```bash
ebrains-bucket-sync login
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore --dry-run
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore
```

The commands are the same in PowerShell on Windows, in Terminal on macOS and in a Linux shell. [On Windows](#on-windows) has the notes for PowerShell.

## 1. Install and log in

Install the program as [Installing ebrains-bucket-sync](install.md) describes, then log in:

```bash
ebrains-bucket-sync login
```

A link opens the EBRAINS login in the browser. The login is kept, so later commands do not ask for it again. The account must be a member of the collab of the bucket and be allowed to write to it.

## 2. Choose the folder and the place in the bucket

`push LOCAL_FOLDER BUCKET` uploads the files inside `LOCAL_FOLDER`. The name of an object is the path of its file below `LOCAL_FOLDER`, so the name of the folder itself is not part of it:

| File | Command | Object in the bucket |
| --- | --- | --- |
| `my-dataset/sub-01/ses-01/imaging.tif` | `push my-dataset my-bucket` | `sub-01/ses-01/imaging.tif` |
| `my-dataset/sub-01/ses-01/imaging.tif` | `push my-dataset my-bucket --prefix v2` | `v2/sub-01/ses-01/imaging.tif` |

Give `--prefix` when the dataset belongs in a folder of the bucket and not at its root. `--prefix v2` puts every file below `v2/`, and `--prefix data/v2` below `data/v2/`. The folder is written with `/`, on Windows too.

Open the terminal in the folder that holds the dataset folder, so that `my-dataset` in the command is found there. With the dataset in `D:\upload\my-dataset`, run the commands from `D:\upload`. A full path such as `D:\upload\my-dataset` works from any folder.

Keep the files that steer the upload next to the dataset folder, not inside it:

```text
upload/
├── dataset.ignore    patterns of the files to leave out (step 3)
├── plan.json         written by --plan-file, if you use it
└── my-dataset/       the folder to upload
    ├── README.md
    ├── sub-01/
    └── sub-02/
```

Every file inside `my-dataset` is uploaded unless a pattern leaves it out. That holds for the file given to `--exclude-from` and for the file written by `--plan-file` too: placed inside `my-dataset`, `dataset.ignore` is uploaded with the data, and `plan.json` is uploaded by the next run.

## 3. Leave out the files that are not data

A dataset folder often holds files that do not belong in a published dataset: `.DS_Store` and `._*` files written by macOS, `Thumbs.db` and `desktop.ini` written by Windows, `.git/`, `__pycache__/`, lock files of Office documents. [templates/dataset.ignore](../templates/dataset.ignore) lists patterns for these, one per line. Download it from that page, save it next to the dataset folder, and add a line for each further file or folder to leave out:

```text
# Notes that are not part of the dataset
notes/
*.tmp
```

A pattern without `/` leaves out the files and folders of that name in every folder. A pattern with `/` in front of it or inside it, such as `sub-01/scratch`, is matched from the root of the dataset folder. A `/` at the end is ignored, so `notes/` leaves out every folder named `notes`, and a file of that name too. Pass the file to every command with `--exclude-from dataset.ignore`.

`--exclude PATTERN` gives one pattern on the command line and may be repeated. Quote a pattern that holds `*` or `?`, so that the shell passes it on as it is typed:

```bash
ebrains-bucket-sync push my-dataset my-bucket --exclude ".DS_Store" --exclude "._*" --dry-run
```

## 4. Make a dry run

`--dry-run` lists the bucket and prints what an upload would do. It uploads nothing.

```bash
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore --dry-run
```

```text
Listing bucket "my-bucket".
Syncing "my-dataset" to bucket "my-bucket".
4 file(s) to upload (10.5 MB), 0 to delete, 0 unchanged.
  [dry-run] Upload README.md (new)
  [dry-run] Upload sub-01/ses-01/behavior.csv (new)
  [dry-run] Upload sub-01/ses-01/imaging.tif (new)
  [dry-run] Upload sub-02/ses-01/imaging.tif (new)
```

The line that starts with `Syncing` names the folder, the bucket and, with `--prefix`, the folder of the bucket. The line after it is the summary: the number and total size of the files to upload, the number of objects to delete, which is 0 without `--delete`, and the number of files the bucket already has unchanged. Each line below it names one object as it will be called in the bucket, with the reason for its upload in parentheses:

| Reason | Meaning |
| --- | --- |
| `new` | The bucket has no object of this name. |
| `size` | The bucket has an object of this name with another size. |
| `newer` | The bucket has an object of this name and the same size, and the local file was changed more than 2 seconds after the object was uploaded. |

### When to stop

Read the object names before uploading. Do not run the upload when:

- **Nearly every file is `new`, and the bucket already holds most of the dataset.** The folder or the prefix is wrong, and the upload would put a second copy of every file in another place in the bucket. With the folder above the dataset folder as `LOCAL_FOLDER`, every object name starts with `my-dataset/`. With a missing or mistyped `--prefix`, the `Syncing` line does not name the folder of the bucket that the dataset is in.
- **The object names do not have the folders you expect in front of them**, for example `ses-01/imaging.tif` in place of `sub-01/ses-01/imaging.tif`. `LOCAL_FOLDER` is then a folder inside the dataset.
- **The list holds files that are not data**, such as `.DS_Store` or `dataset.ignore`. Add a pattern for them, or move the file out of the dataset folder.

A line such as `4 object(s) of the bucket are not in the folder and are kept. Use --delete to delete them.` says that the bucket holds objects that no file of the folder corresponds to. That is expected when the bucket holds other data below the same prefix, and a sign of a wrong folder or prefix when it should hold this dataset alone. The objects are left as they are. [Do not use `--delete` for an upload](#do-not-use---delete-for-an-upload) says what the option the line names does.

On a first upload to an empty bucket, or to a prefix nothing has been uploaded to, every file is `new`.

### The listing takes time in a large bucket

The plan is printed once the bucket is listed, and the listing of a bucket with many objects is slow: one bucket of 22,700 objects took 16 minutes to list on one occasion and 63 minutes on another. While it runs, the command prints the number of objects listed so far, every 1,000 objects and at the end:

```text
Listing bucket "my-bucket".
Listed 1,000 of about 22,700 objects.
Listed 2,000 of about 22,700 objects.
```

The upload in step 5 lists the bucket again before it starts.

## 5. Upload

Run the same command without `--dry-run`:

```bash
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore
```

```text
Listing bucket "my-bucket".
Syncing "my-dataset" to bucket "my-bucket".
4 file(s) to upload (10.5 MB), 0 to delete, 0 unchanged.
[1/4] Upload README.md (2.0 KB)
[2/4] Upload sub-01/ses-01/behavior.csv (29.3 KB)
[3/4] Upload sub-01/ses-01/imaging.tif (4.8 MB)
[4/4] Upload sub-02/ses-01/imaging.tif (5.7 MB)
Done: 4 uploaded, 0 deleted, 0 failed.
```

A line is printed when the upload of a file starts, and 4 files are uploaded at the same time. The closing line `Done: N uploaded, 0 deleted, K failed.` counts the files that were uploaded and the files that failed.

A file that fails does not stop the others. It is reported as it fails, and again after the closing line:

```text
  Failed: sub-01/ses-01/behavior.csv: Connection reset by peer
Done: 3 uploaded, 0 deleted, 1 failed.
The sync is incomplete: 1 file(s) failed, for example "sub-01/ses-01/behavior.csv". Run the sync again to retry them.
```

The exit status of the command says the same to a script. It is `$?` in a POSIX shell and `$LASTEXITCODE` in PowerShell:

| Exit status | Meaning |
| --- | --- |
| 0 | Every planned file was uploaded. |
| 1 | The upload is incomplete. At least one file failed while the others were uploaded, or the command stopped with an error, such as a bucket that does not exist. |
| 2 | The command stopped before it changed anything, for example because an option was mistyped, the folder does not exist, or the planned deletions of a run with `--delete` look like a mistake. |

### Run the command again

Run the same command once more, after a failure and after a run without one. Files the bucket already has are not sent again, so the second run uploads only what failed or was interrupted. The upload is complete when the summary line says `0 file(s) to upload` and counts every file of the dataset as unchanged:

```text
0 file(s) to upload (0 B), 0 to delete, 4 unchanged.
Done: 0 uploaded, 0 deleted, 0 failed.
```

The same holds for an upload that was stopped, by Ctrl+C, a closed laptop or a lost connection: the next run uploads the files that are not yet in the bucket. While a large file is uploaded in parts, a file named after it with `.multipart_manifest.json` added is kept next to it, from which an interrupted upload of that file resumes. It is never uploaded.

## Replacing and adding files later

To correct a file, change it in the dataset folder and run the same two commands again, the dry run first. A file with the same name as an object replaces that object. Only new and changed files are sent: a file added since the last upload is `new`, and a file changed since then is `size` or `newer`. The other files are counted as unchanged.

A file that is renamed, moved or deleted in the folder is another matter. The upload sends a renamed file under its new name, and the object of the old name stays in the bucket: the dry run counts it in the line `N object(s) of the bucket are not in the folder and are kept.`

A dry run that lists nearly every file as `newer` means that the files got a later modification time than the upload, for example when the folder was copied to another disk without keeping the times. Uploading them again is safe and takes the time of a full upload. `--comparison Size` sends only new files and files whose size differs, and so does not send a corrected file of the same size.

## Do not use `--delete` for an upload

`--delete` makes the bucket, or the folder of it given by `--prefix`, an exact copy of the local folder: after the upload it deletes every object there that the local folder does not have. An upload of a dataset does not need it.

With `--delete`, a wrong folder or prefix deletes data. With `my-dataset/sub-01` as `LOCAL_FOLDER`, the command plans to upload the files of that folder under names without `sub-01/`, and to delete every object of the dataset:

```text
Syncing "my-dataset/sub-01" to bucket "my-bucket".
2 file(s) to upload (4.8 MB), 4 to delete, 0 unchanged.
  [dry-run] Upload ses-01/behavior.csv (new)
  [dry-run] Upload ses-01/imaging.tif (new)
  [dry-run] Delete README.md (extraneous)
  [dry-run] Delete sub-01/ses-01/behavior.csv (extraneous)
  [dry-run] Delete sub-01/ses-01/imaging.tif (extraneous)
  [dry-run] Delete sub-02/ses-01/imaging.tif (extraneous)
```

Use it only to remove objects whose files were renamed, moved or deleted in the folder, and only after a dry run in which every `Delete` line names an object that should go. `--max-delete N` stops the command before it changes anything when it would delete more than N objects. Files left out by a pattern are neither uploaded nor deleted.

## Keeping a record of the upload

`--plan-file plan.json` writes the plan and the outcome of a run as JSON: the bucket, the prefix, the patterns, and one entry per file with its action, reason, size and outcome. Give a path outside the dataset folder, as in step 2:

```bash
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore --plan-file plan.json
```

## On Windows

The commands of this page are typed in PowerShell as they are written here, in PowerShell 7 and in Windows PowerShell 5.1. A quoted pattern such as `"._*"`, `"*.tmp"` or `"~$*"` reaches the program as it is typed.

The exit status is `$LASTEXITCODE`, read on the line after the command:

```powershell
ebrains-bucket-sync push my-dataset my-bucket --exclude-from dataset.ignore
$LASTEXITCODE
```

A folder of the computer is written with `\` or `/`, as in `.\my-dataset` or `D:\upload\my-dataset`, and a leading `~` stands for the home folder. The folder of the bucket given to `--prefix` is written with `/`. A long command is split over lines with a backtick at the end of each line but the last:

```powershell
ebrains-bucket-sync push my-dataset my-bucket `
    --prefix data/v2 `
    --exclude-from dataset.ignore `
    --dry-run
```
