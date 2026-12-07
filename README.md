# Website for Dayana Jadarian

A public homepage, journal, and video archive, with a private studio for Dayana. The Journal includes all posts. Videos lists posts with a YouTube video.

## Run locally

Requires Python 3.10 or later. In a Bash or Zsh terminal:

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
