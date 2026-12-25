"""Force-win buttons on matchup cards.

Team owners request a force win for their own team; the request opens a
matchup case and pings commissioners in audit with persistent Approve/Deny
buttons. Commissioners clicking the card buttons get the usual confirmation
and the ruling is applied immediately. Both paths offer an optional score.
"""
from __future__ import annotations

import re

import discord

from .availability_ui import (
    FORCE_REQUEST_KINDS,
    _claim_case,
    _close_case,
    create_or_update_case,
    open_force_request,
)
from .checks import is_commissioner
from .commissioner_ui import (
    FORCE_SCORE_HINT,
    ForceWinScoreModal,
    OutcomeConfirmationView,
    finalize_commissioner_outcome,
    force_score_text,
)
from .db import Database
from .guild_health import AUDIT_CHANNEL_MISSING
from .helpers import FINAL_STATUSES

SIDE_ACTION = {"home": "force_home", "away": "force_away"}
SIDE_KIND = {"home": "force_home_request", "away": "force_away_request"}


def _audit_channel(client: discord.Client, guild_id: int, settings: dict):
    guild = client.get_guild(guild_id)
    channel = guild.get_channel(settings.get("audit_channel_id") or 0) if guild else None
    return channel if isinstance(channel, discord.TextChannel) else None


def _winner(matchup, side: str) -> str:
    return matchup["home_team"] if side == "home" else matchup["away_team"]


class MatchupForceWinButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"leaguebot:matchup:force:(?P<side>home|away):(?P<matchup_id>\d+)",
):
    def __init__(
        self,
        side: str,
        matchup_id: int,
        *,
        team: str | None = None,
        disabled: bool = False,
    ):
        self.side = side
        self.matchup_id = matchup_id
        super().__init__(
            discord.ui.Button(
                label=f"Force Win: {team or side.title()}"[:80],
                emoji="⚖️",
                style=discord.ButtonStyle.secondary,
                custom_id=f"leaguebot:matchup:force:{side}:{matchup_id}",
                disabled=disabled,
            )
        )

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> "MatchupForceWinButton":
        return cls(match["side"], int(match["matchup_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        db: Database = interaction.client.db
        matchup = await db.fetchone(
            "SELECT * FROM matchups WHERE id=?", (self.matchup_id,)
        )
        if not matchup or interaction.guild_id != matchup["guild_id"]:
            await interaction.response.send_message(
                "This matchup no longer exists in this server.", ephemeral=True
            )
            return
        if matchup["status"] in FINAL_STATUSES:
            await interaction.response.send_message(
                "This matchup is already final.", ephemeral=True
            )
            return
        if matchup["status"] in ("result_pending", "issue_reported"):
            await interaction.response.send_message(
                "A score is already waiting for commissioner review.", ephemeral=True
            )
            return
        settings = await db.settings(matchup["guild_id"])
        winner = _winner(matchup, self.side)

        if await is_commissioner(interaction, settings):
            await interaction.response.send_message(
                f"Confirm: **award a force win to {winner}**?\n{FORCE_SCORE_HINT}",
                view=OutcomeConfirmationView(
                    db, matchup["id"], SIDE_ACTION[self.side], interaction.user.id
                ),
                ephemeral=True,
            )
            return

        owner_id = matchup["home_user_id"] if self.side == "home" else matchup["away_user_id"]
        if interaction.user.id not in (matchup["away_user_id"], matchup["home_user_id"]):
            await interaction.response.send_message(
                "Only the matchup owners or a Commissioner can use force-win buttons.",
                ephemeral=True,
            )
            return
        if interaction.user.id != owner_id:
            await interaction.response.send_message(
                f"You can only request a force win for your own team. Only the "
                f"{winner} owner can request this one.",
                ephemeral=True,
            )
            return
        if await open_force_request(db, matchup["id"]):
            await interaction.response.send_message(
                "A force-win request is already waiting for the commissioners.",
                ephemeral=True,
            )
            return
        audit = _audit_channel(interaction.client, matchup["guild_id"], settings)
        if audit is None:
            await interaction.response.send_message(AUDIT_CHANNEL_MISSING, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        case_id = await request_force_win(
            interaction.client, db, matchup, self.side, interaction.user.id, audit
        )
        await interaction.edit_original_response(
            content=(
                f"Force-win request for **{winner}** sent to the commissioners "
                f"(case #{case_id}). You'll see the decision in this channel."
            )
        )


async def request_force_win(
    client: discord.Client,
    db: Database,
    matchup,
    side: str,
    user_id: int,
    audit: discord.TextChannel,
) -> int:
    winner = _winner(matchup, side)
    case_id = await create_or_update_case(
        db,
        matchup=matchup,
        opened_by=user_id,
        kind=SIDE_KIND[side],
        reason=f"{winner} owner requested a force win.",
    )
    await db.audit(
        matchup["guild_id"],
        user_id,
        "force_win_requested",
        target_type="matchup",
        target_id=str(matchup["id"]),
        details={"case_id": case_id, "side": side},
    )
    settings = await db.settings(matchup["guild_id"])
    mention = (
        f"<@&{settings['commissioner_role_id']}>"
        if settings.get("commissioner_role_id")
        else "Commissioners"
    )
    channel_ref = f"<#{matchup['channel_id']}>" if matchup["channel_id"] else "—"
    await audit.send(
        mention,
        embed=discord.Embed(
            title=f"Force Win Request · Case #{case_id}",
            description=(
                f"**Matchup:** {channel_ref} · Week {matchup['week']} · "
                f"{matchup['away_team']} @ {matchup['home_team']}\n"
                f"**Requested by:** <@{user_id}>\n"
                f"**Award win to:** {winner}"
            ),
            color=discord.Color.orange(),
        ),
        view=ForceWinDecisionView(case_id),
        allowed_mentions=discord.AllowedMentions(roles=True, users=False, everyone=False),
    )
    from .channel_workflow import refresh_matchup_message

    await refresh_matchup_message(client, db, matchup["id"])
    channel = client.get_channel(matchup["channel_id"] or 0)
    if isinstance(channel, discord.TextChannel):
        try:
            await channel.send(
                f"⚖️ <@{user_id}> requested a force win for **{winner}**. "
                "A commissioner has been notified.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.Forbidden, discord.HTTPException):
            pass
    return case_id


class ForceWinDecisionButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"leaguebot:forcewin:(?P<action>approve|deny):(?P<case_id>\d+)",
):
    def __init__(self, action: str, case_id: int, *, disabled: bool = False):
        self.action = action
        self.case_id = case_id
        super().__init__(
            discord.ui.Button(
                label="Approve Force Win" if action == "approve" else "Deny",
                style=(
                    discord.ButtonStyle.success
                    if action == "approve"
                    else discord.ButtonStyle.danger
                ),
                custom_id=f"leaguebot:forcewin:{action}:{case_id}",
                disabled=disabled,
            )
        )

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: discord.ui.Button,
        match: re.Match[str],
        /,
    ) -> "ForceWinDecisionButton":
        return cls(match["action"], int(match["case_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        db: Database = interaction.client.db
        case = await db.fetchone(
            "SELECT * FROM matchup_cases WHERE id=?", (self.case_id,)
        )
        if not case or case["kind"] not in FORCE_REQUEST_KINDS:
            await interaction.response.send_message(
                "This force-win request no longer exists.", ephemeral=True
            )
            return
        settings = await db.settings(case["guild_id"])
        if not await is_commissioner(interaction, settings):
            await interaction.response.send_message(
                "Only a Commissioner can decide force-win requests.", ephemeral=True
            )
            return
        if case["status"] == "open" and self.action == "approve":
            matchup = await db.fetchone(
                "SELECT * FROM matchups WHERE id=?", (case["matchup_id"],)
            )
            if matchup and matchup["status"] not in FINAL_STATUSES:
                # Opening a modal must be the first response, so approval
                # finishes in ForceWinApprovalModal.
                await interaction.response.send_modal(
                    ForceWinApprovalModal(db, matchup, case)
                )
                return
        await interaction.response.defer()
        if case["status"] != "open":
            await _close_audit_card(interaction, self.case_id, "Already handled.")
            return
        matchup = await db.fetchone(
            "SELECT * FROM matchups WHERE id=?", (case["matchup_id"],)
        )
        if not matchup or matchup["status"] in FINAL_STATUSES:
            await _close_case(db, case["id"], interaction.user.id, "Matchup already final")
            await _close_audit_card(interaction, self.case_id, "Matchup was already final; request closed.")
            return
        await self._deny(interaction, db, case, matchup)

    async def _deny(self, interaction, db: Database, case, matchup) -> None:
        if not await _claim_case(db, case["id"]):
            await _close_audit_card(interaction, self.case_id, "Another Commissioner already handled this request.")
            return
        await _close_case(db, case["id"], interaction.user.id, "Force win denied")
        await db.audit(
            case["guild_id"],
            interaction.user.id,
            "force_win_denied",
            target_type="matchup",
            target_id=str(matchup["id"]),
            details={"case_id": case["id"]},
        )
        from .channel_workflow import refresh_matchup_message

        await refresh_matchup_message(interaction.client, db, matchup["id"])
        channel = interaction.client.get_channel(matchup["channel_id"] or 0)
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(
                    f"❌ The commissioner denied the force-win request from "
                    f"<@{case['opened_by']}>. Keep working to get the game played.",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
            except (discord.Forbidden, discord.HTTPException):
                pass
        await _close_audit_card(interaction, self.case_id, f"❌ Denied by <@{interaction.user.id}>.")


class ForceWinApprovalModal(ForceWinScoreModal):
    """Approve an owner's request, with an optional final score."""

    def __init__(self, db: Database, matchup, case):
        super().__init__(
            db, matchup, FORCE_REQUEST_KINDS[case["kind"]], title="Approve Force Win"
        )
        self.case_id = case["id"]

    async def save(self, interaction, matchup, scores) -> None:
        await interaction.response.defer()
        case = await self.db.fetchone(
            "SELECT status FROM matchup_cases WHERE id=?", (self.case_id,)
        )
        # The request may have been denied while this form was open.
        if not case or case["status"] != "open":
            await _close_audit_card(interaction, self.case_id, "Already handled.")
            return
        if not await finalize_commissioner_outcome(
            interaction, self.db, matchup, self.action, scores
        ):
            await _close_audit_card(
                interaction, self.case_id, "Another Commissioner already handled this matchup."
            )
            return
        updated = await self.db.fetchone(
            "SELECT * FROM matchups WHERE id=?", (self.matchup_id,)
        )
        score = force_score_text(updated, self.action)
        await _close_audit_card(
            interaction,
            self.case_id,
            f"✅ Approved by <@{interaction.user.id}> — force win awarded to "
            f"**{_winner(matchup, self.action.removeprefix('force_'))}**."
            + (f" Final score: **{score}**." if score else ""),
        )


async def _close_audit_card(
    interaction: discord.Interaction, case_id: int, note: str
) -> None:
    message = interaction.message
    content = f"{getattr(message, 'content', '') or ''}\n{note}".strip()[:1900]
    try:
        await interaction.edit_original_response(
            content=content,
            view=ForceWinDecisionView(case_id, disabled=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        pass


class ForceWinDecisionView(discord.ui.View):
    def __init__(self, case_id: int, *, disabled: bool = False):
        super().__init__(timeout=None)
        self.add_item(ForceWinDecisionButton("approve", case_id, disabled=disabled))
        self.add_item(ForceWinDecisionButton("deny", case_id, disabled=disabled))
