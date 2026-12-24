# Hevy Labs submission draft

Deadline: January 16, 2027, 23:59 PST. Rules: https://www.hevyapp.com/labs/rules/

## Project

- **Name:** Hevy Substitutes
- **Main category:** Best Utility
- **One line:** Pick any exercise in your routine and get up to five substitutes, with a starting weight.

## What it does

**The intention:** substitutes become a new tab on Hevy's exercise page, next to Summary, History
and How to. An outside app cannot add a tab to Hevy, so this web app is a working prototype of it.

When you cannot or do not want to do an exercise, the app lists others that work the same main
muscle. It leaves out variations of the same exercise and offers one per lift. Exercises that
share more secondary muscles come first, then the ones you did most recently. Where your own
history allows, it suggests a starting weight for the routine's planned reps.

It is an independent add-on, not affiliated with or endorsed by Hevy.

## Integration with Hevy

- OAuth sign-in with three read-only scopes: `read-routine`, `read-exercise`, `read-workout`.
- Endpoints: routines, exercise templates, recent workouts and exercise history.
- It never writes to a Hevy account.

## Links

- **Working app:** https://hevy-substitutes.onrender.com/substitutes
- **Repository:** https://github.com/hossein-jazayeri/hevy-apps
- **Screenshots** (from the live app): `1-routines.png`, `2-routine.png`, `3-substitutes.png`

## Testing instructions

1. Open https://hevy-substitutes.onrender.com/substitutes and choose **Connect to Hevy**.
2. Sign in and approve the three read permissions.
3. Choose **Hevy Substitutes**, pick a routine, then an exercise.
4. Read the suggestions on the **Substitutes** tab.
5. Choose **Disconnect** on the routines page to delete your stored sign-in.

The app sleeps when idle, so the first page can take about a minute to load.
If it asks you to connect again, it has restarted.

You need at least one routine. Starting weights need sets of 10 reps or fewer from the last
90 days.

## Privacy and technical information

- Privacy notice: https://hevy-substitutes.onrender.com/privacy
- Stored: the Hevy user id and encrypted tokens, for 30 days at most after sign-in.
- Not stored: routines and workouts. The exercise list is held in memory for about 5 minutes.
- No analytics, advertising or AI services receive Hevy data.
- Python, FastAPI and SQLite in one container.

## Known limits

- Hevy has no movement field, so the movement and the kind of lift come from the exercise name.
- An exercise with few others for its main muscle gets a short list.
