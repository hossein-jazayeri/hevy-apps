# Hevy substitutes

A local, read-only web page that lists substitute exercises.
It only sends GET requests to the Hevy API, so it changes nothing in your account.

## Run

1. Create an OAuth app at https://developers.hevy.com/apps (this needs Hevy Pro).
   - Redirect URI: `http://127.0.0.1:8000/oauth/callback`
   - Scopes: `read-routine`, `read-exercise`, `read-workout`
2. Put `EXERCISE_SUBSTITUTION_CLIENT_ID=...` and `EXERCISE_SUBSTITUTION_CLIENT_SECRET=...` in `.env`.
3. Run `.venv/bin/python -m hevy_substitutes`.
4. Open http://127.0.0.1:8000, connect to Hevy, pick a routine, then pick an exercise.

The tokens are stored in `data/tokens.json`, readable only by you and ignored by git.

## How the list is made

- Same primary muscle, compatible exercise type, not already in the routine.
- No versions of the same exercise: a name that contains the other, ignoring tool and set-up.
- One suggestion per kind of lift, taken from the last word of the name (deadlift, press, curl).
  The closest one wins: plainest name, then same equipment, nearest muscles, recently done.
- Most shared secondary muscles first, then most recently done, then name.
- "Same movement" is a label only. Hevy has no movement field, so it is guessed from the name.
- A starting weight needs a normal set of 1 to 10 reps from the last 90 days.
- "Recently done" looks at your latest 50 workouts when choosing which 5 to show.

## Develop

    .venv/bin/python -m pytest
    .venv/bin/ruff check . && .venv/bin/ruff format --check .
