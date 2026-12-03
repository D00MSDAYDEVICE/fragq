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
