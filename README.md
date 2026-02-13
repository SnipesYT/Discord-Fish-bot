# Discord Fishing Bot (Python)

A Discord fishing bot built with Python and `discord.py`. It provides slash commands for fishing, inventory, and stats, with persistent data stored in a local SQLite database.

## Features

- **/fish**: Go fishing, catch random fish of different rarities, earn XP, and fill your inventory.
- **/inventory**: View all fish you’ve caught and how many of each you own.
- **/stats**: See your level and XP toward the next level.
- **Cooldowns**: You can only use `/fish` every 30 seconds to prevent spam.
- **Leveling system**: Each catch gives XP; when you hit the XP threshold \(level × 100\), you level up.
- **Persistence**: All stats and inventory are stored in `fishing.db` (SQLite) so they survive restarts.

## Setup (Windows, Python)

### 1. Install Python

Install the latest Python 3.x from the official website and make sure “Add Python to PATH” is checked during installation.

### 2. Create and activate a virtual environment (recommended)

From the project root (`d:\DiscordFishingBot`), in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

You should see `(.venv)` at the start of your prompt once it’s active.

### 3. Install dependencies

With the virtual environment active, run:

```powershell
pip install -r requirements.txt
```

This installs `discord.py` and `python-dotenv`.

### 4. Configure environment variables

Create a `.env` file in the project root, based on `.env.example`:

```powershell
copy .env.example .env
```

Then edit `.env` and set:

- `DISCORD_TOKEN` – your bot token from the [Discord Developer Portal](https://discord.com/developers/applications)

> **Important security note**: Never commit or share your real `DISCORD_TOKEN`. If it has been exposed anywhere, go to the Developer Portal and **regenerate** the token immediately, then update your `.env` file.

### 5. Set up the bot in the Developer Portal

In the Developer Portal, for your application:

- Go to the **Bot** tab and make sure the bot is created.
- Enable the required intents:
  - `SERVER MEMBERS INTENT`: not required for this bot.
  - `MESSAGE CONTENT INTENT`: not required for the slash commands used here.
- Save changes.

Then, in **OAuth2 → URL Generator**:

- Under **Scopes**, select `bot` and `applications.commands`.
- Under **Bot Permissions**, give at least:
  - `Read Messages/View Channels`
  - `Send Messages`
- Copy the generated URL, open it in your browser, and invite the bot to your server.

### 6. Run the bot (Python)

With your virtual environment active and `.env` configured:

```powershell
python bot.py
```

If everything is set up correctly, you should see output similar to:

```text
Slash commands synced.
Logged in as YourBotName (ID: 1234567890)
------
```

Then, in any server where the bot is present, use the following slash commands:

- `/fish`
- `/inventory`
- `/stats`

## Keeping the bot online long-term

To keep your Python bot online 24/7, you can:

- **Host on a VPS or server** (e.g., a Linux VPS) and run the bot under a process manager.
- **Use a hosting platform** that supports long-running Python processes (e.g., Render, Railway, etc.).

### Example with a simple process manager on Linux

On a Linux server (inside your venv and project directory):

```bash
nohup python bot.py > bot.log 2>&1 &
```

Or you can use a more robust setup with `systemd` or `pm2` for Python via `pm2 start "python bot.py" --name fishing-bot`.

The key idea is: **as long as `python bot.py` is running on some machine connected to the internet, your Discord bot will stay online.**

