# Hevy substitutes

A read-only web app that lists substitute exercises for your Hevy routines.
It only reads from the Hevy API, so it changes nothing in your account.
It is an independent add-on, not affiliated with or endorsed by Hevy.

## Run

1. Create an OAuth app at https://developers.hevy.com/apps (this needs Hevy Pro).
   - Redirect URI: `http://127.0.0.1:8000/oauth/callback`
   - Scopes: `read-routine`, `read-exercise`, `read-workout`
2. Put `EXERCISE_SUBSTITUTION_CLIENT_ID=...` and `EXERCISE_SUBSTITUTION_CLIENT_SECRET=...` in `.env`.
3. Run `.venv/bin/python -m hevy_substitutes`.
4. Open http://127.0.0.1:8000, connect to Hevy, pick a routine, then pick an exercise.

The tokens are stored encrypted in `data/sessions.sqlite3`; the key of a local run is in
`data/token.key`. Git ignores both.

## Host it

Set these on the host, and add `<APP_BASE_URL>/oauth/callback` to the OAuth app's redirect URIs.

| Variable | Value |
| --- | --- |
| `APP_BASE_URL` | The public `https://` address, without a path |
| `HOST`, `PORT` | Where to listen, for example `0.0.0.0` and `8000` |
| `DATA_DIR` | A directory on storage that survives restarts |
| `TOKEN_ENCRYPTION_KEY` | Output of `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `OPERATOR_NAME`, `OPERATOR_CONTACT`, `HOSTING_PROVIDER` | Shown in the privacy notice |

The `Dockerfile` builds an image that any container host can run; mount storage at `/data`.
The host must terminate HTTPS. Run one instance with one process: token refreshes are locked
in memory, and a refresh token works only once.

## How the list is made

- Same primary muscle, compatible exercise type, not already in the routine.
- No versions of the same exercise: a name that contains the other, ignoring tool and set-up.
- One suggestion per kind of lift, taken from the last word of the name (deadlift, press, curl).
  The closest one wins: plainest name, then same equipment, nearest muscles, recently done.
- Most shared secondary muscles first, then most recently done, then name.
- "Same movement" is a label only. Hevy has no movement field, so it is guessed from the name.
- A starting weight needs a normal set of 1 to 10 reps from the last 90 days.
- "Recently done" looks at your latest 50 workouts when choosing which 5 to show.

### Render (free)

1. In Render, choose **New**, then **Blueprint**, and pick this repository and the `hosting` branch.
2. Enter the client ID, client secret, operator name and contact when asked.
3. Add `<the service's address>/oauth/callback` to the OAuth app's redirect URIs.

The free service sleeps after 15 minutes without traffic, takes about a minute to wake, and has
no lasting storage, so users connect again after a restart.

## Develop

    .venv/bin/python -m pytest
    .venv/bin/ruff check . && .venv/bin/ruff format --check .
