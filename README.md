# Discord League Bot

A multi-server Discord bot for Madden and College Football leagues. Guild settings, owners, rosters, fixtures, results, channel destinations, reminders, AI jobs, and career records are isolated by Discord server and season.

## Madden workflow

The bot uses prepared CSV snapshots; it does not connect directly to NeonSportz.

1. `/setup` saves the league name, game, season, timezone, Commissioner role, and creates/reuses team roles. It does **not** create permanent channels or permanent categories.
2. Commissioners map existing server channels with the destination commands. `/destinations` shows the saved routing.
3. `/importrosters csv_file:<file>` accepts either the prepared `madden_team_rosters.csv` snapshot or raw player exports such as `MAD27_players.csv`. The format is detected automatically; unassigned free agents and retirees in raw exports are excluded. Both formats use the same preview and confirmation workflow. Reimporting either format preserves existing franchise IDs and ownership for matching team names.
4. `/setopenteamlist` posts one roster card per franchise with private paginated **View Team** and **Claim Team** controls. Claims remain pending until a commissioner uses the persistent Approve/Deny review buttons. Commissioners can directly assign or replace one owner with `/assign-team`, or bulk-assign owners with `/importmembers`.
5. `/importfixtures` imports `output/neonsportz-derived/madden_18_week_fixtures.csv` (272 fixtures, Weeks 1–18). Team ownership lasts for the full season.
6. The active week gets a top-level `WEEK X MATCHUPS` category and one channel per fixture. Each channel contains one owner-tagged matchup card with **Mark as Scheduled** and **Game Complete / Submit Score**. Either matchup owner or a Commissioner/Admin can use these controls. Rollover creates the next week first, then deletes the previous week’s channels/category. Results and history remain in SQLite.

Matchup cards are not pinned. Once the owners agree on a game time, either owner or a Commissioner/Admin marks it **SCHEDULED**, which stops reminders without closing the channel. Either owner or a Commissioner/Admin can submit both final scores from the card—no matchup IDs or slash commands are required. Commissioner audit receives an **Approve / Edit Score / Reject** review card. Approval finalizes standings and history, posts the official result once, and locks/renames the matchup channel.

Each card also has **Force Win: <Away>** and **Force Win: <Home>** buttons. An owner can request a force win only for their own team: the card shows the pending request, the force buttons lock, and commissioner audit gets a role ping with persistent **Approve Force Win / Deny** buttons. Approval finalizes the result exactly like a dashboard force win; denial reopens the buttons. A Commissioner/Admin clicking a card button confirms and applies the force win immediately. Approving or confirming a force win offers an optional final score (the awarded team must have the higher one); leaving it blank finalizes without a score. To add or fix the score afterwards, open `/week`, select the matchup, and press **Set Force Win Score**. Force-win scores appear on the ruling, final-scores post and history, but do not count toward points for/against or point differential.

## Permanent destination commands

- `/setannouncementchannel`
- `/setscorechannel`
- `/setstorylinechannel`
- `/settradechannel`
- `/setopenteamlist` (`/setopenchannel` alias)
- `/setpollchannel`
- `/settransactionchannel`
- `/setstreamchannel`
- `/setauditchannel`
- `/setrecruitingchannel` (primarily College Football)

Weekly matchup categories are automatic and are not mapped to a permanent category.

## Other major features

- Atomic `/importmembers` CSV onboarding, direct `/assign-team` assignment/reassignment, plus `/syncmemberroles` repair.
- Runtime custom-team-emoji resolution by emoji name via `/syncteamemojis` and `/setteamemoji`; Discord emoji IDs are never hardcoded.
- Commissioner dashboards, force wins, fair simulations, result evidence/review, team release, and restart-safe reminders.
- Career profiles, XP, leaderboard, season history, archival, and retryable season cleanup.
- Confirmation-protected `/season-force-delete` clears an active demo/test season, imports, ownership, claims, and tracked Discord content while preserving audit logs, permanent configuration, manual channels, and completed history by default. Set `erase_completed_history:true` with the stronger confirmation phrase only when active-season career/history must also be erased.
- Confirmation-protected `/season-test-reset` removes generated weekly channels and resets unfinished matchup workflow while preserving completed results, career history, rosters, fixtures, and ownership.
- Game of the Week graphics with team-emoji voting.
- Deterministic rankings/weekly recap facts, season awards, and optional Gemini narrative generation.
- Team members use `/requeststream` for commissioner Approve/Reject review in audit, `/removemystream` for immediate self-removal, and `/mystreams` for account/request status. Commissioners retain `/registerstreams` and `/removestream`; Twitch/YouTube alerts only for live titles containing **Gridiron Legends** or **Legacy** (case-insensitive), with member/team, current matchup, and restart-safe session deduplication. See [stream setup](docs/STREAM_SETUP.md).
- Automatic new-member welcome cards in the configured announcements channel.

## Local development

Requires Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
# Add secrets to .env locally.
python -m compileall -q leaguebot tests scripts
python -m pytest -q
python main.py
```

Invite the bot with `bot` and `applications.commands`. Enable Server Members intent. The bot needs View Channels, Send Messages, Embed Links, Attach Files, Read Message History, Manage Messages, Manage Roles, and Manage Channels. Keep its role above all team roles.

Run `/serverhealth` after `/setup` (and whenever something says it is not set up). It lists missing bot permissions, team roles above the bot, unmapped audit/score/announcement channels, missing rosters/fixtures and matchups without channels, each with the exact fix.

### Moving the league to a new Discord server

Settings are per server, so a new server starts empty: invite the bot, give its role the permissions above and drag it above all team roles, then run `/setup` → `/setauditchannel` and `/setscorechannel` (plus the other setters) → `/importrosters` → `/importfixtures` → `/serverhealth` → `/week`.

## Fresh bot-hosting.net deployment

The repository intentionally contains no live database or `.env`.

1. Create an **Application** deployment using the GitHub repository or a ZIP.
2. Choose Python 3.11 or newer.
3. Set **Entry File (`STARTUP_FILE`)** to `main.py`.
4. Keep `requirements.txt` in the repository root; the host installs it automatically.
5. Add the variables from `.env.example` in the host’s Environment Variables tab. `DISCORD_TOKEN` is required; Gemini, Twitch, and YouTube are optional.
6. Start the deployment. The bot creates `data/leaguebot.sqlite3` automatically.
7. Run `/setup`, map the permanent channels, import rosters, and import fixtures.

For later GitHub updates, back up `data/leaguebot.sqlite3` first and use a merge-style sync so host-only runtime data is not removed.

See [the hosting guide](docs/HOSTING_TRANSFER.md), [operator guide](docs/OPERATOR_GUIDE.md), and [agent handoff](AGENTS.md).

## Optional website integration

The Vercel website connects to an optional signed HTTP API running in this same bot process. The existing SQLite file remains authoritative; do not replace or upload a new database during this update. See [website setup and restart checklist](docs/WEBSITE_SETUP.md).

Leave `WEB_API_SECRET` unset to continue normal bot-only operation. A restart installs the code but does not configure Discord OAuth or connect Vercel automatically.

## Security

Never commit `.env`, Discord tokens, API keys, SQLite databases, logs, PIDs, or backups. Rotate any token that has ever been exposed. Production secrets belong only in the host’s environment-variable manager.
