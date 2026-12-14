# Website for Dayana Jadarian

A public homepage, journal, and video archive, with a private studio for Dayana. The Journal includes all posts. Videos lists posts with a YouTube video.

## Run locally

Requires Python 3.10 or later.

### Windows PowerShell

From the repository folder in VS Code, start the site with:

```powershell
.\start-local.ps1
```

The launcher uses the existing `.venv`. On a new clone, create it and install dependencies once with `py -3.13 -m venv .venv` and `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.

Open [the homepage](http://127.0.0.1:5000/) or [Studio](http://127.0.0.1:5000/studio). Sign in with your existing local Studio password. Flask reloads when code changes. Press **Ctrl+C** to stop it.

The launcher always uses `instance/studio-local-test.sqlite3`, including any account and posts already there. It keeps its local signing key in `instance/studio-local-signing.key` for subsequent starts. Git ignores the entire `instance/` directory. The launcher leaves `instance/journal.sqlite3` alone, and it neither issues setup links nor seeds posts. Use this launcher for local development only.

### Bash or Zsh

In a Bash or Zsh terminal:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
flask --app app run
```

Open http://127.0.0.1:5000 to view the public site. The studio stays closed until you configure the owner credentials.

## Set up Studio locally

Generate a signing key and set a password hash in your shell. Use a strong, unique password for the local Studio account. Enter it when prompted:

```sh
export DAYANA_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export DAYANA_OWNER_PASSWORD_HASH="$(python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass("Studio password: ")))')"
export DAYANA_LOCAL_HTTP=1
flask --app app run
```

Visit http://127.0.0.1:5000/studio and sign in. Use **New post** to publish text, a YouTube video, or both. Upload videos to YouTube separately and use a public or unlisted link with embedding enabled. The studio lists published posts with **Edit** and **Delete** controls. Readers can browse without an account.

## Host the site

Use a Python host with HTTPS and a persistent writable volume. Set `DAYANA_SECRET_KEY` and `DAYANA_OWNER_PASSWORD_HASH` as server secrets. Keep `DAYANA_LOCAL_HTTP` unset so the studio cookie requires HTTPS. Set `DAYANA_DATABASE` to a SQLite file on the persistent volume, for example `/data/journal.sqlite3`. Back up that file using SQLite’s backup facilities. Run a single application instance behind the host’s HTTPS proxy:

```sh
waitress-serve --listen=127.0.0.1:8000 --call app:create_app
```

Use the listen address and port required by your host if its proxy runs separately. The app creates its database on first startup.

## Public contact page

Set `DAYANA_CONTACT_EMAIL` to an address Dayana wants visitors to see. With the variable unset, the page displays a short availability message.

## Studio administration

A server operator provisions the Studio account and assists with recovery using privileged access to the configured site database. The setup page accepts an existing, short-lived, single-use link. Recovery for a 2FA-enabled account also requires a valid second factor unless the operator performs an explicit emergency reset.

The owner can change their password and manage an authenticator from **Studio → Settings**. Keep signing and encryption keys, setup links, and database backups private. Only enable `DAYANA_TRUST_PROXY=1` when one trusted reverse proxy controls the rightmost `X-Forwarded-For` value and the application can only be reached through that proxy.

## Test Studio two-factor authentication on Windows

Stop the running server, then run these commands from the repository folder in PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start-local.ps1
```

1. Open [the local Studio](http://127.0.0.1:5000/studio) and sign in with your existing **local** password. Open **Settings**, enter that password in the two-factor section, and select **Set up authenticator**.
2. In your authenticator app, add a time-based account and scan the QR code. If you are using the same device, choose manual entry and copy the displayed setup key. Enter the current six-digit code in Studio, then save the recovery codes privately. Use a separate authenticator entry for this local test.
3. Sign out and sign back in. After the password prompt, Studio asks for a fresh authenticator code. If you just used the current code, wait for the next one. Each code works only once and only during its current 30-second window.
4. To test recovery, sign in with the password and one recovery code. Sign out and try the same recovery code again. It should be rejected. To replace or disable the authenticator, use **Settings** with your current password and a fresh authenticator code or an unused recovery code.
5. To run the automated checks, use a second terminal in the repository folder and run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

The launcher keeps its encryption key in the Git-ignored `instance/studio-local-totp.key`. Keep that file with your local backup. It is separate from the signing key and from any hosted credentials. The existing account, posts, and local signing key are reused.

## Configure two-factor authentication on a hosted site

Generate a Fernet key with the command below in a private environment and supply it as the `DAYANA_TOTP_KEY` server secret. Use a different key from local development and from `DAYANA_SECRET_KEY`.

```sh
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

Keep `DAYANA_LOCAL_HTTP` unset and serve Studio over HTTPS. Store a protected copy of the encryption key separately from database backups so authenticator data can be restored on another host. Keep the key stable across deployments. An unused recovery code can still be used if the authenticator key is unavailable.

## Write and publish in Studio

Open **Studio → Overview**, then choose **Write a journal entry** or **Add a video**. Use **Save draft** to keep your work private, **Preview** to save and see the article layout, and **Publish** when it is ready. Draft edits to a published article stay private until you choose **Publish changes**. Both versions use the same public article address after publishing.

The editor bundle is included and served by Flask. Node.js is needed only if you change the editor source. To rebuild it, run `npm ci` and `npm run build` in the `editor` directory. Tiptap and its bundled dependencies run locally in the browser.

The SQLite migration runs on startup and leaves existing publications and Studio accounts in place. Use a copy of the database for migration testing and keep a pre-upgrade backup before opening a database containing content you want to keep.

## Media Library

Install the updated requirements after pulling the Media Library change. In Windows PowerShell, from the project directory:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\start-local.ps1
```

Pillow processes still JPEG, PNG, and WebP images. Studio accepts files up to 25 MB and 60 megapixels, corrects orientation, strips metadata, and creates a 2,000-pixel WebP and a 480-pixel thumbnail without stretching the image. Only the processed variants are retained.

For direct HEIC/HEIF support, optionally install the open-source Pillow plugin. Restart Flask after installation:

```powershell
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: "pillow-heif>=1.1,<2"
```

If there is no wheel for your Python or an iPhone photo does not decode, export a JPEG and upload it instead. For future photos, the iPhone **Settings → Camera → Formats → Most Compatible** option saves JPEG photos where supported.

Studio images stay private until a published post references them. Removing the last published reference stops the site from serving the image publicly. Visitors may retain a copy they saved while it was public. Library alternative text and captions are defaults copied into each post or draft when the image is selected.

By default, the media root is a `<database-stem>-media` folder next to the SQLite file. The Windows launcher uses the local database under the Git-ignored `instance/` directory and its matching media root. For other launch methods, set `DAYANA_MEDIA_ROOT` to a persistent directory outside the web server's document root and Git checkout. Flask uses a database-specific subdirectory within that root. Keep it alongside your database backups. For a consistent backup or move, stop writes, back up SQLite and its media subdirectory together, then restore both before starting Flask. Keep signing and TOTP keys separately protected as described above.

## Organize entries by journal

Choose **English**, **Svenska**, or **العربية** in the Studio editor before saving a draft, previewing, or publishing. Each journal has its own homepage feed, while the combined archive, Videos, and Search still show published entries across journals. The migration assigns existing entries and drafts to English. To move one, edit its journal and publish the change. Draft saves leave the live journal assignment in place, and the article URL and original publication date stay the same.

## Update the homepage portrait and statement

Replace `static/author-portrait.webp` with Dayana’s approved photo, then update the alt text and dimensions in `templates/_author_portrait.html` and remove the temporary caption. The portrait uses a responsive crop in the homepage layout.

Once Dayana approves her wording, replace the sample statement in `templates/home.html` and remove its sample label. The current text is an editorial placeholder.
