# Budget Buddy

A simple budget tracker with a dark/light theme, spending insights, goals and an optional account system that syncs your data across devices. Amounts are shown in rupees (₹).

**Live app:** add your Vercel link here, e.g. `https://your-project.vercel.app`

## Features

- **Home** – overview of your spending for the month
- **Insights** – where your money goes, plus a forecast of next month's spending
- **Spending plan** – set a plan and see how you are doing against it
- **Goals** – track savings goals
- **History** – every expense you have added, with CSV import/export
- **Friends** – compare and share with friends
- **Demo mode** – try the app with sample data, nothing is saved
- **Dark and light theme**
- **Optional login and sync** – register once, then open your data on any device

Without an account, your data is stored in your own browser (localStorage). With an account, it is saved to a database so it follows you across devices.

## Project structure

```
index.html     the whole app (HTML, CSS and JavaScript)
api/index.py   backend: register, login, sync and forecast (Python, Vercel serverless)
vercel.json    sends /api/... requests to the backend
```

## Deploy on Vercel

1. Push this repo to GitHub.
2. On [vercel.com](https://vercel.com), choose **Add New → Project**, import the repo and click **Deploy**.
3. Open the project's **Storage** tab, add **Upstash Redis** and connect it to the project. This sets `KV_REST_API_URL` and `KV_REST_API_TOKEN` automatically.
4. Click **Redeploy** once so the backend picks up those variables.

Open your `.vercel.app` link, register an account and log in. Leave the "server" field empty.

## Run on GitHub Pages (no login)

GitHub Pages only serves static files, so the app works there but login and sync need the Vercel backend. To use accounts from the GitHub Pages site, type your Vercel link into the "server" field on the login screen.

## Run locally

Open `index.html` in a browser. Everything works except login and the Python forecast, which falls back to a simple browser average.

## Security notes

- Passwords are hashed with PBKDF2 (SHA-256, 200,000 rounds) with a random salt per user. They are never stored in plain text.
- Login attempts are rate limited per IP address.
- Login tokens expire after 60 days.

## Tech

HTML, CSS and JavaScript on the front end. Python with the standard library only on the back end. Upstash Redis for storage.
