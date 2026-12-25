# League Bot Operator Guide

## First deployment

1. Deploy the repository with Python 3.11+ and entry file `main.py`.
2. Add `DISCORD_TOKEN` and optional integration variables from `.env.example` in the host environment manager.
3. Invite the bot with `bot` and `applications.commands`; enable Server Members intent.
4. Put the bot role above team roles and grant Manage Roles, Manage Channels, Manage Messages, View Channels, Send Messages, Embed Links, Attach Files, and Read Message History.

## First Discord setup

Run `/setup` with league name, game, season, timezone, and Commissioner role. This saves configuration and creates/reuses team roles; it does not create channels.

Map the server’s existing channels:

- `/setannouncementchannel`
- `/setscorechannel`
- `/setstorylinechannel`
- `/settradechannel`
- `/setopenteamlist`
- `/setpollchannel`
- `/settransactionchannel`
- `/setstreamchannel`
- `/setauditchannel`
- `/setrecruitingchannel` when needed for College Football

Run `/destinations` to verify the routing. Any mapping can be changed later by rerunning its setter. Weekly matchup categories are automatic and have no permanent destination.

Then run `/serverhealth`. It checks bot permissions (Manage Channels and Manage Roles are required for weekly channels), role order, the audit/score/announcement channels, rosters, fixtures and the current week's channels, and says exactly how to fix each ❌.

**New server?** Nothing carries over from the old server. Repeat this whole section there: give the bot role the permissions, drag it above every team role, run `/setup`, map the channels (at minimum `/setauditchannel` for score approvals), import rosters and fixtures, then `/serverhealth` and `/week`.

## Madden season onboarding

1. `/importrosters csv_file:<file>` with either `madden_team_rosters.csv` or a raw player export such as `MAD27_players.csv`; review and confirm. Both formats are detected automatically by the same command. Raw exports exclude unassigned free agents and retirees; invalid assigned-player rows still block the entire import.
2. `/syncteamemojis` if the server has team emojis.
3. Members claim from an Open Teams card, or a commissioner runs `/importmembers`. The recommended CSV header is `team,discord_id,twitch,youtube`; `discord_username` may replace `discord_id`, but IDs are more reliable.

During the active week, owners communicate directly inside their generated matchup channel. Once a game time is agreed, either owner or a Commissioner/Admin presses **Mark as Scheduled**; the channel confirms the status and reminders stop. When finished, either owner or a Commissioner/Admin presses **Game Complete / Submit Score** and enters the two team scores. Commissioners review the resulting audit card with **Approve**, **Edit Score**, or **Reject**. Approval updates records/history and automatically locks the channel.
4. Use `/syncmemberroles` if Discord role synchronization reported failures.
5. `/importfixtures` with `output/neonsportz-derived/madden_18_week_fixtures.csv`. Use `start_now:True` to create Week 1 and begin the seven-day clock.

## Weekly operation

- Each active week has a top-level `WEEK X MATCHUPS` category.
- Only assigned owners and commissioners can interact; everyone else is read-only.
- Owners schedule through ordinary channel conversation and submit the final score from the matchup card; no player commands, reactions, or matchup IDs are required.
- `/week number:<week>` remains a commissioner-only operational dashboard for reminders, exceptional rulings, and advancement.
- `/gameoftheweek week:<week> matchup_id:<choice> graphic:<image>` posts the vote graphic to the configured polls channel.
- Advancement creates the next week first and then removes the old Discord category/channels. Database history is retained.

If a Game of the Week picker appears empty, enter the `week` option first; the matchup picker filters to that selected week.

## Rosters and owners

- `/roster team:<team>` and `/playersearch player:<name>` query imported data.
- Available Open Teams cards provide **View Team** and **Claim Team**. Claims remain pending until a commissioner approves or denies the audit card.
- `/team-release` safely removes an owner, reopens eligible unfinished games, and preserves history.

## Results

Each card also has **Force Win: <Away>** and **Force Win: <Home>** buttons. An owner can request a force win only for their own team: the card shows the pending request, the force buttons lock, and commissioner audit gets a role ping with persistent **Approve Force Win / Deny** buttons. Approval finalizes the result exactly like a dashboard force win; denial reopens the buttons. A Commissioner/Admin clicking a card button confirms and applies the force win immediately. Approving or confirming a force win offers an optional final score (the awarded team must have the higher one); leaving it blank finalizes without a score. To add or fix the score afterwards, open `/week`, select the matchup, and press **Set Force Win Score**. Force-win scores appear on the ruling, final-scores post and history, but do not count toward points for/against or point differential.

Either assigned owner or a Commissioner/Admin presses **Game Complete / Submit Score**, enters the two team-labeled scores, and sends the result to commissioner audit. Commissioners can **Approve**, **Edit Score**, or **Reject**. Approval posts the official result once, updates records/history/XP, and locks the matchup channel.

## AI and streams

- `/aistatus` checks Gemini readiness without exposing the key.
- `/aisettings`, `/airecap`, `/aiweek`, and `/weekmvp` control generated content.
- Gemini is optional; failures never block gameplay.
- Twitch/YouTube credentials are optional. With blank credentials, the rest of the bot works normally.

## Season close and backups

1. Resolve all required games and complete/publish the eight season awards.
2. Run `/backup` and download the file outside the host.
3. Run `/season-close` and confirm.
4. If cleanup partially fails, fix Discord permissions and run `/season-cleanup`.

The bot preserves compact results, careers, XP, ownership history, and awards while clearing active operational data and team-role members.
### Fully reset a demo or test season

Use this only when the active season is disposable and must be reset even though games or awards are unfinished.

For ordinary schedule/channel testing, use `/season-test-reset confirmation:RESET <current season>` instead. It returns unfinished matchups to `waiting`, removes generated weekly channels and pending workflow data, and preserves completed results, career history, rosters, fixtures, and ownership.

1. Run `/backup` and download the database file.
2. Run `/season-force-delete new_season:<new name> confirmation:DELETE <current season>`.
3. Review the private deletion preview and press **Reset Test Season**. Completed game/career history is preserved by default.
4. To explicitly erase completed active-season history too, set `erase_completed_history:true` and enter `confirmation:DELETE HISTORY <current season>`.
5. Reimport rosters, assign owners, and reimport fixtures. The Open Teams header is already refreshed to an empty state.

This removes the active season's rosters, fixtures, owners, claims, result workflow, tracked posts, generated matchup channels, recaps, awards, and reminders. It deletes only database-tracked matchup channels; a generated week category is deleted only when empty, so manually created or untracked channels remain untouched. It preserves configured permanent destination channels, the Commissioner role, team-role definitions, audit logs, other Discord servers, and previously archived history. It posts a clean empty Open Teams dashboard in the configured channel. Completed active-season game/career history and XP are preserved unless the Commissioner explicitly enables history erasure with the stronger confirmation phrase.

## Troubleshooting

- `403 Forbidden (50013) Missing Permissions` when creating week channels: run `/serverhealth`, turn on the listed permissions for the bot role, drag it above team roles, then `/week`.
- “The commissioner audit channel isn't set”: run `/setauditchannel` in this server.
- Missing slash commands: restart and confirm `applications.commands` was included in the invite.
- Role failures: move the bot role above team roles, then `/syncmemberroles`.
- Destination failures: rerun the relevant setter and ensure View Channel, Send Messages, and Embed Links.
- Missing opponent DM: Discord privacy can block DMs; the commissioner audit review remains available.
- Slow roster import: the confirmation is acknowledged immediately and roster cards refresh in the background.
- Before replacing host files: download/back up `data/leaguebot.sqlite3`.
