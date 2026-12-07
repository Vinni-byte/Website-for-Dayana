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

## Set up Dayana’s studio

Generate a signing key and set a password hash in your shell. Use a strong, unique password for Dayana’s account. Enter it when prompted:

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

## Set up or recover Dayana’s account on a hosted site

The operator configures `DAYANA_SECRET_KEY` as a random server secret and runs the following once from a private runtime shell. Use the actual public HTTPS origin:

```sh
flask --app app studio-setup --site-url https://example.com
```

Share the printed link privately with Dayana. The link expires after 30 minutes and works once. It lets her set her password in the browser. Generating a new link invalidates the previous link. Completing setup or recovery signs out other sessions. Dayana can change her password from **Studio → Settings**. Recovery uses a new operator-issued link.

An existing `DAYANA_OWNER_PASSWORD_HASH` remains usable until Dayana sets or changes her password in the Studio. The account then uses the password hash stored in SQLite. Keep that database on persistent storage and protect its backups.

Only set `DAYANA_TRUST_PROXY=1` when one trusted reverse proxy controls the rightmost `X-Forwarded-For` value and the application can only be reached through that proxy. Verify this against the hosting configuration before enabling it. This lets login throttling distinguish client IPs behind the proxy.

## Test Studio two-factor authentication on Windows

Stop the running server, then run these commands from the repository folder in PowerShell:

```powershell
Set-Location 'C:\xampp\htdocs\Website-for-Dayana'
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

Keep `DAYANA_LOCAL_HTTP` unset and serve Studio over HTTPS. Store a protected copy of the encryption key separately from database backups so authenticator data can be restored on another host. Keep the key stable across deployments. If a key is lost, an unused recovery code still works, and Dayana can use one to authorize replacement of the authenticator after the operator has configured a new key.

## Operator-assisted Studio recovery

Verify Dayana directly, in person or through a phone number you already know, before issuing a recovery link. Use a private runtime shell configured for the correct site's database. Give the link only to Dayana through a private channel and ask her to open it within 30 minutes. She chooses the new password herself.

- **Forgotten password, authenticator or recovery code still available.** Run `flask --app app studio-setup --site-url https://example.com` with the site's HTTPS origin. Dayana enters a new password and, if 2FA is enabled, her current authenticator code or an unused recovery code.
- **Lost authenticator, password and unused recovery codes still available.** Dayana signs in with her password and one recovery code. In **Studio → Settings**, she selects **Replace authenticator** and verifies with her password and another unused recovery code. Save the new recovery codes. If she has only one code left, use the emergency procedure after confirming she has no other way to complete replacement.
- **Lost authenticator with no usable recovery codes, including when the password is also lost.** After verifying Dayana directly, run:

  ```sh
  flask --app app studio-setup --site-url https://example.com --reset-lost-authenticator
  ```

  Confirm the prompt. This immediately invalidates the old password, authenticator, recovery codes, sessions, and previously issued links. Dayana opens the new single-use link, sets a password, and immediately re-enrolls an authenticator in **Studio → Settings**. 2FA is off between the emergency reset and re-enrollment. If the emergency link expires, issue a normal setup link. The old password stays invalid.

The recovery commands change Studio credentials only. Journal entries, videos, categories, topics, series, and their relationships stay in the database. Public password reset requests and automated recovery email are outside this workflow.
