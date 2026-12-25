import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from leaguebot import commissioner_ui, force_win_ui, guild_health
from leaguebot.availability_ui import open_force_request
from leaguebot.channel_workflow import create_week_matchup_channels, matchup_channel_embed
from leaguebot.db import Database
from leaguebot.force_win_ui import (
    ForceWinDecisionButton,
    ForceWinDecisionView,
    MatchupForceWinButton,
)
from leaguebot.guild_health import (
    AUDIT_CHANNEL_MISSING,
    bot_self_overwrite,
    missing_bot_permissions,
    server_health,
)
from leaguebot.result_ui import MatchupScoreSubmissionView


def _guild(perms: discord.Permissions, guild_id: int = 1):
    me = SimpleNamespace(
        guild_permissions=perms,
        top_role=SimpleNamespace(name="League Bot", is_default=lambda: False),
    )
    return SimpleNamespace(
        id=guild_id,
        name="New Server",
        me=me,
        default_role=object(),
        get_channel=lambda _id: None,
        get_role=lambda _id: None,
        create_category=AsyncMock(),
        create_text_channel=AsyncMock(),
    )


async def _db(tmp_path, name="db.sqlite3") -> Database:
    db = Database(tmp_path / name)
    await db.initialize()
    return db


async def _matchup(db, status="waiting") -> int:
    return await db.execute(
        f"""INSERT INTO matchups
           (guild_id,season,week,external_key,away_team,home_team,
            away_user_id,home_user_id,channel_id,status,created_at,updated_at)
           VALUES (1,'1',1,'fw','Vikings','49ers',10,20,555,'{status}','now','now')"""
    )


# --- permissions -----------------------------------------------------------

def test_missing_permissions_are_reported_with_discord_labels():
    guild = _guild(discord.Permissions(view_channel=True, send_messages=True))
    missing = missing_bot_permissions(guild)
    assert "Manage Channels" in missing
    assert "Manage Roles" in missing
    assert "Send Messages" not in missing


def test_administrator_bot_is_never_missing_permissions():
    guild = _guild(discord.Permissions(administrator=True))
    assert missing_bot_permissions(guild) == []


def test_bot_overwrite_only_grants_permissions_the_bot_holds():
    guild = _guild(discord.Permissions(
        view_channel=True, send_messages=True, manage_channels=True
    ))
    overwrite = bot_self_overwrite(guild)
    allowed, _ = overwrite.pair()
    assert allowed.view_channel and allowed.send_messages and allowed.manage_channels
    # Granting these without holding them is what causes 403 / 50013.
    assert not allowed.manage_messages
    assert not allowed.embed_links


@pytest.mark.asyncio
async def test_week_channels_explain_missing_manage_channels_without_calling_discord(tmp_path):
    db = await _db(tmp_path)
    await _matchup(db)
    guild = _guild(discord.Permissions(view_channel=True, manage_roles=True))
    interaction = SimpleNamespace(guild=guild)

    created, errors = await create_week_matchup_channels(
        interaction, db, season="1", week=1
    )

    assert created == 0
    assert "Manage Channels" in errors[0]
    assert "Server Settings → Roles" in errors[0]
    guild.create_category.assert_not_awaited()


@pytest.mark.asyncio
async def test_forbidden_category_error_becomes_actionable(tmp_path):
    db = await _db(tmp_path)
    await _matchup(db)
    guild = _guild(discord.Permissions(
        view_channel=True, manage_roles=True, manage_channels=True
    ))
    response = SimpleNamespace(status=403, reason="Forbidden")
    guild.create_category.side_effect = discord.Forbidden(response, "Missing Permissions")

    created, errors = await create_week_matchup_channels(
        SimpleNamespace(guild=guild), db, season="1", week=1
    )

    assert created == 0
    assert "Could not create the Week 1 category" in errors[0]
    assert "above every team role" in errors[0]


@pytest.mark.asyncio
async def test_server_health_flags_missing_audit_channel_and_data(tmp_path):
    db = await _db(tmp_path)
    guild = _guild(discord.Permissions(administrator=True))

    checks = {check.label: check for check in await server_health(db, guild)}

    audit = checks["Commissioner audit (score approvals)"]
    assert not audit.ok and "/setauditchannel" in audit.detail
    assert not checks["Rosters"].ok
    assert not checks["Fixtures"].ok
    assert checks["Bot permissions"].ok


def test_audit_missing_message_points_to_real_command():
    assert "/setauditchannel" in AUDIT_CHANNEL_MISSING
    assert "/setup" not in AUDIT_CHANNEL_MISSING


# --- force-win card buttons ------------------------------------------------

def test_card_view_adds_named_force_win_buttons():
    view = MatchupScoreSubmissionView(42, away_team="Vikings", home_team="49ers")
    ids = {item.custom_id for item in view.children}
    assert {"leaguebot:matchup:force:away:42", "leaguebot:matchup:force:home:42"} <= ids
    labels = {item.item.label for item in view.children}
    assert {"Force Win: Vikings", "Force Win: 49ers"} <= labels


def test_force_buttons_are_restart_safe():
    for custom_id in ("leaguebot:matchup:force:home:9", "leaguebot:matchup:force:away:9"):
        assert re.fullmatch(MatchupForceWinButton.__discord_ui_compiled_template__, custom_id)
    for custom_id in ("leaguebot:forcewin:approve:3", "leaguebot:forcewin:deny:3"):
        assert re.fullmatch(ForceWinDecisionButton.__discord_ui_compiled_template__, custom_id)
    assert ForceWinDecisionView(3).timeout is None


def _interaction(db, user_id, audit=None):
    guild = SimpleNamespace(get_channel=lambda _id: audit)
    return SimpleNamespace(
        guild_id=1,
        client=SimpleNamespace(
            db=db,
            get_guild=lambda _id: guild,
            get_channel=lambda _id: None,
        ),
        user=SimpleNamespace(id=user_id),
        response=SimpleNamespace(
            send_message=AsyncMock(), defer=AsyncMock(), send_modal=AsyncMock()
        ),
        edit_original_response=AsyncMock(),
        message=SimpleNamespace(content=""),
    )


@pytest.mark.asyncio
async def test_owner_cannot_request_force_win_for_opponent(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=False))
    interaction = _interaction(db, user_id=10)  # away owner

    await MatchupForceWinButton("home", matchup_id).callback(interaction)

    assert "your own team" in interaction.response.send_message.call_args.args[0]
    assert await open_force_request(db, matchup_id) is None


@pytest.mark.asyncio
async def test_owner_request_needs_audit_channel(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=False))
    interaction = _interaction(db, user_id=20, audit=None)

    await MatchupForceWinButton("home", matchup_id).callback(interaction)

    assert interaction.response.send_message.call_args.args[0] == AUDIT_CHANNEL_MISSING


@pytest.mark.asyncio
async def test_owner_request_opens_case_and_disables_force_buttons(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=False))
    audit = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(force_win_ui, "_audit_channel", lambda *_: audit)
    interaction = _interaction(db, user_id=20)  # home owner

    await MatchupForceWinButton("home", matchup_id).callback(interaction)

    case = await open_force_request(db, matchup_id)
    assert case["kind"] == "force_home_request"
    audit.send.assert_awaited_once()
    assert isinstance(audit.send.call_args.kwargs["view"], ForceWinDecisionView)
    matchup = await db.fetchone("SELECT * FROM matchups WHERE id=?", (matchup_id,))
    embed = await matchup_channel_embed(db, matchup, await db.settings(1))
    assert any("Force Win Requested" in field.name for field in embed.fields)

    # A second click while pending is refused.
    again = _interaction(db, user_id=20)
    await MatchupForceWinButton("home", matchup_id).callback(again)
    assert "already waiting" in again.response.send_message.call_args.args[0]


@pytest.mark.asyncio
async def test_commissioner_card_click_asks_for_confirmation(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=True))
    interaction = _interaction(db, user_id=99)

    await MatchupForceWinButton("away", matchup_id).callback(interaction)

    kwargs = interaction.response.send_message.call_args.kwargs
    assert kwargs["ephemeral"] is True
    assert kwargs["view"].action == "force_away"


def _fill(modal, away, home):
    modal.away_score._value = away
    modal.home_score._value = home


async def _open_request(db, matchup_id, side="home", user_id=20):
    matchup = await db.fetchone("SELECT * FROM matchups WHERE id=?", (matchup_id,))
    audit = SimpleNamespace(send=AsyncMock())
    client = SimpleNamespace(db=db, get_channel=lambda _id: None)
    return await force_win_ui.request_force_win(client, db, matchup, side, user_id, audit)


@pytest.mark.asyncio
async def test_approve_finalizes_force_win_once(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    case_id = await _open_request(db, matchup_id)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=True))
    from leaguebot import commissioner_ui

    monkeypatch.setattr(commissioner_ui, "send_audit_notice", AsyncMock())
    monkeypatch.setattr(commissioner_ui, "publish_outcome", AsyncMock())
    import leaguebot.weekly_content as weekly_content

    monkeypatch.setattr(weekly_content, "publish_weekly_recap", AsyncMock())

    monkeypatch.setattr(commissioner_ui, "is_commissioner", AsyncMock(return_value=True))

    first = _interaction(db, user_id=99)
    await ForceWinDecisionButton("approve", case_id).callback(first)
    modal = first.response.send_modal.call_args.args[0]
    # Nothing is decided until the score form is submitted.
    assert (await open_force_request(db, matchup_id)) is not None
    _fill(modal, "17", "24")
    submit = _interaction(db, user_id=99)
    await modal.on_submit(submit)
    assert "Vikings 17 - 24 49ers" in submit.edit_original_response.call_args.kwargs["content"]

    matchup = await db.fetchone("SELECT * FROM matchups WHERE id=?", (matchup_id,))
    assert matchup["status"] == "force_home"
    assert (matchup["away_score"], matchup["home_score"]) == (17, 24)
    home = await db.fetchone("SELECT * FROM teams WHERE name='49ers'")
    assert (home["wins"], home["losses"]) == (1, 0)
    case = await db.fetchone("SELECT * FROM matchup_cases WHERE id=?", (case_id,))
    assert case["status"] == "resolved"

    second = _interaction(db, user_id=98)
    await ForceWinDecisionButton("approve", case_id).callback(second)
    home = await db.fetchone("SELECT * FROM teams WHERE name='49ers'")
    assert (home["wins"], home["losses"]) == (1, 0)
    assert "Already handled" in second.edit_original_response.call_args.kwargs["content"]


@pytest.mark.asyncio
async def test_deny_closes_request_and_reenables_buttons(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    case_id = await _open_request(db, matchup_id, side="away", user_id=10)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=True))

    interaction = _interaction(db, user_id=99)
    await ForceWinDecisionButton("deny", case_id).callback(interaction)

    assert await open_force_request(db, matchup_id) is None
    matchup = await db.fetchone("SELECT * FROM matchups WHERE id=?", (matchup_id,))
    assert matchup["status"] == "waiting"
    assert "Denied" in interaction.edit_original_response.call_args.kwargs["content"]


@pytest.mark.asyncio
async def test_non_commissioner_cannot_decide(tmp_path, monkeypatch):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    case_id = await _open_request(db, matchup_id)
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=False))

    interaction = _interaction(db, user_id=20)
    await ForceWinDecisionButton("approve", case_id).callback(interaction)

    assert "Only a Commissioner" in interaction.response.send_message.call_args.args[0]
    assert (await open_force_request(db, matchup_id)) is not None


# --- force-win scores ------------------------------------------------------

@pytest.fixture
def quiet(monkeypatch):
    """Commissioner access, with every Discord post stubbed out."""
    import leaguebot.weekly_content as weekly_content

    publish = AsyncMock()
    monkeypatch.setattr(commissioner_ui, "is_commissioner", AsyncMock(return_value=True))
    monkeypatch.setattr(force_win_ui, "is_commissioner", AsyncMock(return_value=True))
    monkeypatch.setattr(commissioner_ui, "send_audit_notice", AsyncMock())
    monkeypatch.setattr(commissioner_ui, "publish_outcome", publish)
    monkeypatch.setattr(weekly_content, "publish_weekly_recap", AsyncMock())
    return publish


async def _row(db, matchup_id):
    return await db.fetchone("SELECT * FROM matchups WHERE id=?", (matchup_id,))


@pytest.mark.asyncio
@pytest.mark.parametrize("away,home,expected", [
    ("", "", None), (" 21 ", "14", (21, 14)), ("7", "0", (7, 0)),
])
async def test_force_score_accepts_winner_or_blank(tmp_path, away, home, expected):
    db = await _db(tmp_path)
    matchup = await _row(db, await _matchup(db))
    assert commissioner_ui.parse_force_score(matchup, "force_away", away, home) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("away,home", [
    ("14", "21"), ("7", "7"), ("7", ""), ("", "7"), ("-1", "-3"), ("x", "1"),
])
async def test_force_score_rejects_loser_leading_or_bad_input(tmp_path, away, home):
    db = await _db(tmp_path)
    matchup = await _row(db, await _matchup(db))
    with pytest.raises(ValueError):
        commissioner_ui.parse_force_score(matchup, "force_away", away, home)


@pytest.mark.asyncio
async def test_commissioner_can_force_win_with_score(tmp_path, quiet):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    click = _interaction(db, user_id=99)
    await MatchupForceWinButton("away", matchup_id).callback(click)
    view = click.response.send_message.call_args.kwargs["view"]
    assert [b.label for b in view.children] == ["Enter Score & Confirm", "Confirm Without Score"]

    opened = _interaction(db, user_id=99)
    await view.enter_score.callback(opened)
    modal = opened.response.send_modal.call_args.args[0]

    _fill(modal, "3", "10")  # the losing side leads
    bad = _interaction(db, user_id=99)
    await modal.on_submit(bad)
    assert "must be the higher one" in bad.response.send_message.call_args.args[0]
    assert (await _row(db, matchup_id))["status"] == "waiting"

    _fill(modal, "28", "10")
    await modal.on_submit(_interaction(db, user_id=99))
    row = await _row(db, matchup_id)
    assert (row["status"], row["away_score"], row["home_score"]) == ("force_away", 28, 10)
    published = quiet.await_args.args[1]
    assert "Vikings 28 - 10 49ers" in commissioner_ui.outcome_description(published, "force_away")
    # Points stay out of career totals, so reopening reverses cleanly.
    career = await db.fetchone("SELECT * FROM career_profiles WHERE user_id=10")
    assert (career["wins"], career["points_for"]) == (1, 0)


@pytest.mark.asyncio
async def test_force_win_without_score_clears_stale_submission(tmp_path, quiet):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    await db.execute("UPDATE matchups SET away_score=30,home_score=3 WHERE id=?", (matchup_id,))

    view = commissioner_ui.OutcomeConfirmationView(db, matchup_id, "force_home", 99)
    await view.confirm.callback(_interaction(db, user_id=99))

    row = await _row(db, matchup_id)
    assert row["status"] == "force_home"
    assert row["away_score"] is None and row["home_score"] is None


@pytest.mark.asyncio
async def test_score_can_be_added_after_force_win_is_final(tmp_path, quiet):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    waiting = await _row(db, matchup_id)
    assert commissioner_ui.CommissionerMatchupActionsView(db, waiting, 99).force_score.disabled
    await commissioner_ui.apply_commissioner_outcome(db, waiting, "force_home", 99)

    view = commissioner_ui.CommissionerMatchupActionsView(db, await _row(db, matchup_id), 99)
    assert not view.force_score.disabled
    opened = _interaction(db, user_id=99)
    await view.force_score.callback(opened)
    modal = opened.response.send_modal.call_args.args[0]
    _fill(modal, "13", "20")
    await modal.on_submit(_interaction(db, user_id=99))

    row = await _row(db, matchup_id)
    assert (row["status"], row["away_score"], row["home_score"]) == ("force_home", 13, 20)
    assert quiet.await_args.kwargs == {"announce": False}
    home = await db.fetchone("SELECT * FROM teams WHERE name='49ers'")
    assert (home["wins"], home["losses"]) == (1, 0)

    # A form left open across a reopen must not write to the live matchup.
    assert await commissioner_ui.reopen_final_matchup(db, row, 99)
    late = _interaction(db, user_id=99)
    await modal.on_submit(late)
    assert (await _row(db, matchup_id))["home_score"] is None
    assert "changed before" in late.edit_original_response.call_args.kwargs["content"]


@pytest.mark.asyncio
async def test_approval_form_is_ignored_after_denial(tmp_path, quiet):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    case_id = await _open_request(db, matchup_id)
    opened = _interaction(db, user_id=99)
    await ForceWinDecisionButton("approve", case_id).callback(opened)
    modal = opened.response.send_modal.call_args.args[0]
    await ForceWinDecisionButton("deny", case_id).callback(_interaction(db, user_id=98))

    _fill(modal, "", "")
    late = _interaction(db, user_id=99)
    await modal.on_submit(late)
    assert (await _row(db, matchup_id))["status"] == "waiting"
    assert "Already handled" in late.edit_original_response.call_args.kwargs["content"]


@pytest.mark.asyncio
async def test_website_event_includes_force_win_score(tmp_path):
    db = await _db(tmp_path)
    matchup_id = await _matchup(db)
    await commissioner_ui.apply_commissioner_outcome(
        db, await _row(db, matchup_id), "force_away", 99, (28, 10)
    )
    event = await db.fetchone("SELECT * FROM web_events WHERE kind='force_away'")
    assert event["body"] == "28 – 10"
