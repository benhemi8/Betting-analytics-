# Put Linework Analytics on www.lineworka.com (Cloudflare, free)

PythonAnywhere won't add a 4th web app on the current plan ("your account only allows 3"), so Cloudflare serves the domain itself. A free Cloudflare Worker passes every visit on www.lineworka.com to the live site, nflapp-benjimeier.pythonanywhere.com, and sends lineworka.com to www. Nothing changes on PythonAnywhere. The old address keeps working, and every release shows up on both addresses at once.

## Steps (about 5 minutes, no cost)

1. In the Cloudflare dashboard, open **Workers & Pages** and click **Create**. Choose **Create Worker** (the "Hello World" starter), name it `linework`, and click **Deploy**.
2. Click **Edit code**. Delete everything in the editor and paste in the whole of `cloudflare-worker.js` (deploy/cloudflare-worker.js in the repo). Click **Deploy**.
3. Go back to the Worker and open **Settings → Domains & Routes → Add → Custom domain**. Enter `www.lineworka.com` and click **Add domain**.
4. Do the same again for `lineworka.com`.

Cloudflare creates the DNS records and the HTTPS certificates for both names on its own. You don't need to add any DNS records by hand. The certificates can take a few minutes to appear.

## What it does

- `https://www.lineworka.com/...` shows the same page as `https://nflapp-benjimeier.pythonanywhere.com/...`.
- `lineworka.com/...` and any `http://` address answer with a permanent (301) redirect to `https://www.lineworka.com/...`. The path and query are kept.
- Redirects from the site, such as old page addresses, stay on www.lineworka.com.
- Clicks between pages count as internal visits on the site's visit counter.

The free plan allows 100,000 Worker requests a day.

## Checking it

Run the workflow with action `domain-status`. It shows DNS and HTTPS answers for both names. Releases need no change: the Worker always serves whatever is live on PythonAnywhere.

If the PythonAnywhere address ever changes, update `ORIGIN` at the top of the script and deploy it again in Cloudflare.
