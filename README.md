# Knowledge is Power: Tech News, Explained Simply

Free and private. No paid AI.

## How to use it
- **Read:** open `Tech News Explained.html` (or click the Windows notification).
  - Click a blue word to see what it means, a comparison to everyday life, and why it matters.
  - Click **"I understand this ✓"** on an article, or **"I know this word now"** on a word, to track what you've learned.
  - The **My dictionary** tab lists every word, so you can study them.
- **Automatic:** Windows runs it every 3 hours (Task Scheduler → "Knowledge is Power - Tech News").
  It shows a notification when there is **big news** (stories covered by several sites or about major companies).
- **Run it by hand:** `python news.py --open`
- **Explain one word in the terminal:** `python news.py explain "zero-day"`

## Where the explanations come from (all free)
1. `glossary.json`: about 100 tech words written in simple English. **Add your own** by copying an entry.
2. Simple English Wikipedia: unknown short codes (like FAA or QR) are looked up automatically.
3. Optional: **Ollama**, a free AI that runs on your own PC. Set it up once:
   ```
   ollama pull llama3.2:3b
   ```
   Then keep the Ollama app running. Each run, the top 5 stories get a short explanation made on your PC.

## Optional: notifications on your phone (Telegram, free)
1. In Telegram, talk to **@BotFather** → `/newbot` → copy the token.
2. Send any message to your new bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `"chat":{"id": ...}`.
3. Put both in `config.json` under `"telegram"` and set `"enabled": true`.

## Change the news sources
Edit the `feeds` list in `config.json` (any RSS feed works).

## Turn it off
```
Unregister-ScheduledTask -TaskName "Knowledge is Power - Tech News" -Confirm:$false
```
