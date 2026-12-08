"""
/fragqinfo: the FragQ version and basic facts about this bot. It works in any channel, enabled or not, and only
the member who asked sees the reply.
"""
import platform
import time

from nextcord import Embed, Colour, __version__ as nextcord_version

from core.client import dc
from core.config import cfg, __version__

import bot

STARTED = time.time()
DOCS_URL = "https://d00msdaydevice.github.io/fragq/"
REPO_URL = "https://github.com/D00MSDAYDEVICE/fragq"


def _uptime(seconds):
	d, rest = divmod(int(seconds), 86400)
	h, rest = divmod(rest, 3600)
	m = rest // 60
	return (f"{d}d " if d else "") + f"{h}h {m}m"


def _count(n, one, many):
	return f"{n} {one if n == 1 else many}"


def embed(guild=None, channel_id=None):
	e = Embed(
		title=f"FragQ v{__version__}", colour=Colour(0x1ff2a2),
		description="A self-hosted pickup game bot for Discord, built on PUBobot2, with a web panel."
	)
	latency = dc.latency
	e.add_field(name="Uptime", value=_uptime(time.time() - STARTED))
	e.add_field(name="Latency", value=f"{round(latency * 1000)} ms" if latency == latency else "—")  # NaN before the first heartbeat
	e.add_field(name="Servers", value=str(len(dc.guilds)))

	if guild is not None:
		channels = [qc for qc in bot.queue_channels.values() if qc.guild_id == guild.id]
		queues = sum(len(qc.queues) for qc in channels)
		matches = sum(1 for m in bot.active_matches if m.qc.guild_id == guild.id)
		e.add_field(name="This server", inline=False, value=" · ".join((
			_count(len(channels), "queue channel", "queue channels"),
			_count(queues, "queue", "queues"),
			_count(matches, "match in progress", "matches in progress"),
		)))
		if channel_id in bot.queue_channels:
			here = "FragQ is enabled here."
		elif bot.queuegen.is_event_channel(channel_id):
			here = "A QueueGen event channel."
		else:
			here = "FragQ isn't enabled here. A server admin can type `!enable_fragq` or use `/channel enable`."
		e.add_field(name="This channel", value=here, inline=False)

	links = ([f"[Web panel]({cfg.WS_ROOT_URL})"] if cfg.WS_ROOT_URL else []) + [
		f"[Commands]({cfg.COMMANDS_URL or DOCS_URL + 'reference/commands/'})", f"[Docs]({DOCS_URL})", f"[GitHub]({REPO_URL})"]
	e.add_field(name="Links", value=" · ".join(links), inline=False)
	e.set_footer(text=f"Python {platform.python_version()} · nextcord {nextcord_version}")
	return e


# /fragqhelp. {p} is the channel's prefix. Keep each section under Discord's 1024 characters per field.
HELP_PLAYERS = (
	("Joining", (
		"`++` `{p}add [queue] [role]` `/add` join the default or named queues",
		"`--` `{p}remove [queue]` `/remove` leave them, or drop out of a check-in",
		"`+queue` `-queue` join or leave one queue",
		"`{p}who` who is queued · `{p}queues` the queues",
		"`{p}role [role]` pick your player role, `none` drops it",
		"`{p}promote [queue]` ping for players · `/subscribe` `/unsubscribe`",
		"`{p}expire [time]` your expire timer · `{p}ao` stay queued while offline",
	)),
	("Matches", (
		"`{p}r` `{p}nr` ready or not ready in the check-in · `{p}ar [time]` auto-ready",
		"`{p}p <player>` pick · `{p}capme` · `{p}capfor <team>`",
		"`{p}subme` ask for a substitute · `{p}subfor <player>` take their place",
		"`{p}rl` `{p}rd` `{p}rc` report a loss, a draw or cancel (captains)",
		"`{p}teams` · `{p}matches` · `{p}cm` live status · `{p}lg` last game",
		"`/maps` `/map` `/server` · `/switch_dms` · `/cointoss`",
	)),
	("Stats and more", (
		"`{p}rank [player]` · `{p}lb` leaderboard · `/top` · `/stats show`",
		"`{p}steam [id]` link your Steam account · `{p}sg [player]` Slipgate ratings",
		"`/nick` · `/help` channel or queue help · `/fragqinfo` about the bot",
	)),
)
HELP_MODS = (
	"`/queue add_player` · `/queue remove_player` (also out of a check-in)",
	"`/queue clear` · `/queue start` · `/queue split` · `{p}endseries <queue>`",
	"`{p}cancel_match <id>` · `{p}rw <id> <team>` · `/match report` `create` `sub_player` `put`",
	"`/noadds` · `/phrases` · `/rating seed` `penality` · `{p}rating_hide_player` · `/stats undo_match`",
)
HELP_ADMINS = (
	"`/channel set` · `/queue set` · `/queue create_pickup` · `/queue delete`",
	"`{p}panel [off]` queue panel · `/rating reset` `snap` · `/stats reset` · `{p}stats_replace_player`",
	"`/channel enable` `disable` (Discord Administrator)",
)


def help_level(member, channel, qc):
	""" 0 player, 1 moderator, 2 admin: as the channel's Moderator and Admin roles say (Context.access_level). """
	if member is None or not hasattr(member, "roles"):
		return 0
	perms = channel.permissions_for(member) if channel is not None and hasattr(channel, "permissions_for") else None
	if member.id == cfg.DC_OWNER_ID or (perms is not None and perms.administrator):
		return 2
	if qc is None:
		return 0
	if qc.cfg.admin_role and qc.cfg.admin_role in member.roles:
		return 2
	if qc.cfg.moderator_role and qc.cfg.moderator_role in member.roles:
		return 1
	return 0


def help_embed(member, channel, channel_id):
	""" The commands, with the moderator and admin ones for members who can use them on this channel. """
	qc = bot.queue_channels.get(channel_id)
	p = qc.cfg.prefix if qc else "!"
	level = help_level(member, channel, qc)
	e = Embed(title="FragQ commands", colour=Colour(0x1ff2a2), description=(
		f"Chat commands start with `{p}` in this channel. `[ ]` is optional, `< >` is required."
		if qc else "FragQ isn't enabled in this channel: these work in its queue channels, where the prefix may differ."
	))

	def lines(rows):
		return "\n".join(r.format(p=p) for r in rows)
	for name, rows in HELP_PLAYERS:
		e.add_field(name=name, value=lines(rows), inline=False)
	if level >= 1:
		e.add_field(name="Moderators", value=lines(HELP_MODS), inline=False)
	if level >= 2:
		e.add_field(name="Admins", value=lines(HELP_ADMINS), inline=False)
	url = cfg.COMMANDS_URL or DOCS_URL + "reference/commands/"
	e.add_field(name="All commands", value=f"[Every command, with details]({url})", inline=False)
	return e
