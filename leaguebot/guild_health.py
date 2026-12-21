"""Server readiness checks: bot permissions, role order, destinations and data.

Every message here names the exact Discord setting or slash command that fixes
the problem, so commissioners setting up a new server are never told to run a
command that cannot help them.
"""
from __future__ import annotations

from dataclasses import dataclass

import discord

from .db import Database


# (discord.Permissions attribute, label shown in Discord's role settings)
REQUIRED_BOT_PERMS: tuple[tuple[str, str], ...] = (
    ("view_channel", "View Channels"),
    ("manage_channels", "Manage Channels"),
    ("manage_roles", "Manage Roles"),
    ("send_messages", "Send Messages"),
    ("embed_links", "Embed Links"),
    ("attach_files", "Attach Files"),
    ("read_message_history", "Read Message History"),
    ("manage_messages", "Manage Messages"),
    ("add_reactions", "Add Reactions"),
)

# Permissions without which weekly matchup channels cannot be created at all.
CHANNEL_CREATION_PERMS = ("manage_channels", "manage_roles", "view_channel")

# Permissions the bot grants itself on each matchup channel.
BOT_CHANNEL_OVERWRITE_PERMS = (
    "view_channel",
    "send_messages",
    "add_reactions",
    "manage_messages",
    "manage_channels",
    "read_message_history",
    "attach_files",
    "embed_links",
)

AUDIT_CHANNEL_MISSING = (
    "The commissioner audit channel isn't set for this server. A commissioner "
    "can run `/setauditchannel`, then `/serverhealth` to check everything else."
)


def _label(attr: str) -> str:
    return dict(REQUIRED_BOT_PERMS).get(attr, attr.replace("_", " ").title())


def missing_bot_permissions(
    guild: discord.Guild, perms: tuple[str, ...] | None = None
) -> list[str]:
    """Return the Discord labels of required permissions the bot lacks server-wide."""
    me = guild.me
    if me is None:
        return []
    granted = me.guild_permissions
    if granted.administrator:
        return []
    wanted = perms or tuple(attr for attr, _ in REQUIRED_BOT_PERMS)
    return [_label(attr) for attr in wanted if not getattr(granted, attr, False)]


def bot_self_overwrite(guild: discord.Guild) -> discord.PermissionOverwrite | None:
    """Build the bot's own channel overwrite from permissions it actually holds.

    Discord rejects (403 / 50013) any overwrite granting a permission the bot does
    not itself have, so only already-held permissions are included.
    """
    me = guild.me
    if me is None:
        return None
    granted = me.guild_permissions
    allowed = {
        attr: True
        for attr in BOT_CHANNEL_OVERWRITE_PERMS
        if granted.administrator or getattr(granted, attr, False)
    }
    return discord.PermissionOverwrite(**allowed) if allowed else None


async def roles_above_bot(db: Database, guild: discord.Guild) -> list[discord.Role]:
    """Team roles positioned at or above the bot's highest role (it cannot manage them)."""
    me = guild.me
    if me is None:
        return []
    rows = await db.fetchall(
        "SELECT role_id FROM team_roles WHERE guild_id=?", (guild.id,)
    )
    roles = [guild.get_role(row["role_id"]) for row in rows]
    return [role for role in roles if role is not None and role >= me.top_role]


def bot_role_name(guild: discord.Guild) -> str:
    me = guild.me
    if me is None:
        return "the bot's role"
    return f"**{me.top_role.name}**" if not me.top_role.is_default() else "the bot's role"


def permission_fix_text(guild: discord.Guild, missing: list[str]) -> str:
    perms = ", ".join(f"**{item}**" for item in missing) or "the required permissions"
    return (
        f"The bot is missing Discord permissions: {perms}. Fix: Server Settings → "
        f"Roles → {bot_role_name(guild)} → turn on {perms}, and drag that role "
        "above every team role. Then run `/week` again."
    )


def describe_discord_error(guild: discord.Guild, exc: Exception) -> str:
    """Turn a Discord permission error into an actionable message."""
    if isinstance(exc, discord.Forbidden):
        missing = missing_bot_permissions(guild)
        if missing:
            return permission_fix_text(guild, missing)
        return (
            "Discord refused the action (Missing Permissions). Check that "
            f"{bot_role_name(guild)} is above every team role and that no category "
            "or channel override denies the bot View Channels / Manage Channels. "
            "Then run `/week` again."
        )
    return str(exc)


@dataclass
class HealthCheck:
    ok: bool
    label: str
    detail: str


def _channel_check(
    guild: discord.Guild, settings: dict, field: str, label: str, command: str
) -> HealthCheck:
    channel = guild.get_channel(settings.get(field) or 0)
    if not isinstance(channel, discord.TextChannel):
        return HealthCheck(False, label, f"Not set. Run `{command}`.")
    me = guild.me
    if me is not None:
        perms = channel.permissions_for(me)
        if not (perms.view_channel and perms.send_messages and perms.embed_links):
            return HealthCheck(
                False,
                label,
                f"{channel.mention} is set, but the bot can't post there. Give "
                f"{bot_role_name(guild)} View Channel, Send Messages and Embed Links "
                "in that channel.",
            )
    return HealthCheck(True, label, channel.mention)


async def server_health(db: Database, guild: discord.Guild) -> list[HealthCheck]:
    settings = await db.settings(guild.id)
    checks: list[HealthCheck] = []

    commissioner = guild.get_role(settings.get("commissioner_role_id") or 0)
    checks.append(
        HealthCheck(True, "League setup", f"{settings.get('league_name')} · season {settings.get('season')} · {commissioner.mention}")
        if commissioner
        else HealthCheck(False, "League setup", "Commissioner role not set. Run `/setup`.")
    )

    missing = missing_bot_permissions(guild)
    checks.append(
        HealthCheck(False, "Bot permissions", permission_fix_text(guild, missing))
        if missing
        else HealthCheck(True, "Bot permissions", "All required permissions granted.")
    )

    blocked_roles = await roles_above_bot(db, guild)
    if blocked_roles:
        names = ", ".join(role.name for role in blocked_roles[:6])
        more = f" (+{len(blocked_roles) - 6} more)" if len(blocked_roles) > 6 else ""
        checks.append(HealthCheck(
            False,
            "Role order",
            f"{len(blocked_roles)} team role(s) sit above {bot_role_name(guild)}: "
            f"{names}{more}. Drag the bot role above them in Server Settings → Roles.",
        ))
    else:
        checks.append(HealthCheck(True, "Role order", "Bot role is above all team roles."))

    checks.append(_channel_check(
        guild, settings, "audit_channel_id", "Commissioner audit (score approvals)",
        "/setauditchannel",
    ))
    checks.append(_channel_check(
        guild, settings, "final_scores_channel_id", "Final scores", "/setscorechannel",
    ))
    checks.append(_channel_check(
        guild, settings, "announcements_channel_id", "Announcements",
        "/setannouncementchannel",
    ))

    season = settings.get("season")
    franchises = await db.fetchone(
        "SELECT COUNT(*) AS n FROM franchises WHERE guild_id=? AND season=?",
        (guild.id, season),
    )
    checks.append(
        HealthCheck(True, "Rosters", f"{franchises['n']} team(s) imported.")
        if franchises and franchises["n"]
        else HealthCheck(False, "Rosters", "No rosters for this season. Run `/importrosters`.")
    )

    fixtures = await db.fetchone(
        "SELECT COUNT(*) AS n FROM matchups WHERE guild_id=? AND season=?",
        (guild.id, season),
    )
    if not fixtures or not fixtures["n"]:
        checks.append(HealthCheck(False, "Fixtures", "No schedule for this season. Run `/importfixtures`."))
    else:
        week = settings.get("current_week") or 1
        no_channel = await db.fetchone(
            """SELECT COUNT(*) AS n FROM matchups
               WHERE guild_id=? AND season=? AND week=?
               AND (channel_id IS NULL OR channel_id=0)""",
            (guild.id, season, week),
        )
        missing_channels = no_channel["n"] if no_channel else 0
        checks.append(
            HealthCheck(
                False,
                f"Week {week} channels",
                f"{missing_channels} matchup(s) have no channel. Fix permissions above, then run `/week`.",
            )
            if missing_channels
            else HealthCheck(True, f"Week {week} channels", f"{fixtures['n']} fixture(s) imported; all Week {week} channels exist.")
        )
    return checks


def health_embed(guild: discord.Guild, checks: list[HealthCheck]) -> discord.Embed:
    problems = sum(1 for check in checks if not check.ok)
    embed = discord.Embed(
        title=f"Server health · {guild.name}",
        description=(
            "Everything is ready." if not problems
            else f"**{problems}** item(s) need attention. Fix them top to bottom."
        ),
        color=discord.Color.green() if not problems else discord.Color.orange(),
    )
    for check in checks:
        embed.add_field(
            name=f"{'✅' if check.ok else '❌'} {check.label}",
            value=check.detail[:1024],
            inline=False,
        )
    embed.set_footer(text="Settings are per server; a new server must be set up on its own.")
    return embed


def health_summary(checks: list[HealthCheck]) -> str:
    problems = [check for check in checks if not check.ok]
    if not problems:
        return "Server health: everything is ready."
    lines = "\n".join(f"• **{check.label}:** {check.detail}" for check in problems)
    return f"Still to do on this server:\n{lines}"
