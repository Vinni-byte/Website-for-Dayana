# Roadmap

## Future deployment and client demo

**Status: Planned — not started.**

Deploy Dayana’s website to Render when it is ready for client demonstrations. Use the GitHub `main` branch as the source for automatic deployments. Visitors can read the journal and watch videos over HTTPS, and Dayana can manage posts through her private Studio.

### Current architecture

- `app.py` exposes the Flask application factory `create_app()`. Jinja templates in `templates/` render the public homepage, journal, video archive, and Studio. Styles live in `static/`.
- Flask creates the SQLite database and posts table at startup. The database defaults to `instance/journal.sqlite3`, with `DAYANA_DATABASE` available to set a different path. It stores post text, publication times, and optional YouTube video IDs. YouTube hosts the videos themselves.
- The Studio is password-protected and uses signed sessions and CSRF tokens for write actions. It stays closed until `DAYANA_SECRET_KEY` and `DAYANA_OWNER_PASSWORD_HASH` are configured. Session cookies require HTTPS by default. `DAYANA_LOCAL_HTTP=1` is for local development.
- `requirements.txt` includes Flask and Waitress. `seed_demo.py` can add four fictional posts to the database selected by Flask.

### Deployment steps for when the site is ready

1. **Create the Render web service.** Connect the GitHub repository, choose the Python runtime and the `main` branch, and enable automatic deployment on commits to that branch. Choose a service plan that supports a persistent disk and keep the service at one instance while using SQLite.
2. **Configure the build and start commands.** Use `pip install -r requirements.txt` for the build. Run Flask with Waitress as the production WSGI server, binding to Render’s assigned port:

   ```sh
   waitress-serve --listen=0.0.0.0:$PORT --call app:create_app
   ```

3. **Attach persistent storage.** Mount the disk at a path such as `/var/data` and set `DAYANA_DATABASE=/var/data/journal.sqlite3`. Keep customer content on this disk across restarts and deployments. Plan SQLite-consistent backups, store copies separately from the service disk, and test restoring them. A disk-backed Render service can have brief downtime on deploy, so allow for that when scheduling demos.
4. **Protect the Studio.** Generate a strong random signing key and a Werkzeug hash of a strong, unique Studio password. Store them in Render’s environment settings as `DAYANA_SECRET_KEY` and `DAYANA_OWNER_PASSWORD_HASH`. Keep `DAYANA_LOCAL_HTTP` unset so the session cookie requires HTTPS. Keep credentials and database files out of GitHub. Verify that signed-out visitors cannot create, edit, or delete posts. Assess sign-in rate limiting before sharing the demo URL.
5. **Optionally seed a separate staging service.** Give staging its own disk, database path, and secrets. If sample content is useful for a demo, run `python seed_demo.py` from the staging service’s runtime shell after confirming its database path. Keep demo seeding out of the production build and startup commands.
6. **Verify before sharing.** Use `/` as the health check path. Test the public homepage, journal, video playback, and Studio sign-in and editing over HTTPS. On staging, verify a test post survives a restart and redeploy. Confirm that a merge to `main` triggers the expected deployment before sharing the client demo URL.

See [Render’s web service guide](https://render.com/docs/web-services), [automatic deployment guide](https://render.com/docs/deploys), and [persistent disk guide](https://render.com/docs/disks) when implementing this plan.
