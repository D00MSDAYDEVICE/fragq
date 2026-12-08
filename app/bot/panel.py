# -*- coding: utf-8 -*-
"""
Queue panel: a message with one Join button per queue and a Leave button, kept up to date as
players add and remove. Buttons run the same code as the /add and /remove commands.

Moderators also get Add Player (pick a queue and members, works while paused) and Pause Queue, which
stops Join / !add / ++ for a queue until it is resumed. Each queue has its own pause (PickupQueue.paused): on a
channel with one queue the button toggles it, with several it opens a menu of the queues plus "all queues";
the panel turns amber only when every queue is paused. On a channel with a series queue
(Series length above 1) there is also End Series, which asks for confirmation (and which series, if several run).

Players' profile pictures are shown as a row of avatars (bot.avatars) at the bottom of the embed,
right above the buttons.

A player joining a queue posts the panel if the channel has none, or moves it below the newest messages
(like Refresh Panel). With the channel's panel_autorefresh set, a panel buried by chat is also moved
back down every that many minutes.

The panel's message id is kept in the channel's cfg_info, so it survives restarts. Presses are routed by
custom_id ("fragq:add:<queue_id>", "fragq:remove", "fragq:pause", "fragq:mod_add", the selects
"fragq:mod_queue" / "fragq:mod_users:<queue_id>", "fragq:pause_pick", End Series "fragq:series_end" with "fragq:series_pick",
"fragq:series_yes:<queue_id>:<match_id>" and "fragq:series_no", "fragq:steam_prompt:<queues>" and the Steam ID form
"fragq:steam_link:<queues>"), so no view registration is needed.
"""
import io
import time
import traceback
from asyncio import wait_for, shield
from asyncio.exceptions import TimeoutError as aTimeoutError

from nextcord import Embed, Colour, ButtonStyle, Interaction, InteractionType, NotFound, Forbidden, HTTPException
from nextcord import SelectOption, File
from nextcord.ui import View, Button, StringSelect, UserSelect

from core.client import dc
from core.console import log
from core.utils import get_nick, error_embed

import bot
from bot.context.slash.context import SlashContext
from bot.context.context import blocked

PREFIX = "fragq:"
MAX_QUEUES = 20          # 4 rows of 5 join buttons, the 5th row holds Leave and the moderator buttons
PAUSED_COLOUR = 0xf5a524
EDIT_INTERVAL = 2.0      # seconds between edits of one panel (Discord rate limits message edits)
ADD_DELAY = 1.5          # after a player joins, wait for the command reply before moving the panel down

_state = {}  # qc.id -> dict(sig=..., edited=float, repost=bool, added=float)
_migrated = False


def _bar(n, size, width=12):
	if size <= width:
		return "▰" * n + "▱" * (size - n)
	filled = round(width * n / size)
	return "▰" * filled + "▱" * (width - filled)


def build(qc):
	""" Returns (embed, view) for a queue channel. """
	guild = dc.get_guild(qc.guild_id)
	channel = dc.get_channel(qc.id)
	queues = qc.queues[:MAX_QUEUES]
	paused = qc.paused   # every queue paused: the whole panel shows it; otherwise each paused queue does

	if paused:
		description = "⏸️ **" + qc.gt("Queue paused") + "**: " + qc.gt("joining is disabled for now. Moderators can still add players.")
	else:
		description = qc.gt("Press **Join** to add yourself to a queue, **Leave** to remove yourself from all of them.")
	embed = Embed(
		colour=Colour(PAUSED_COLOUR if paused else 0x1ff2a2),
		title="\U0001F3AE " + qc.gt("Pickup queues"),
		description=description,
	)
	if guild and channel:
		embed.set_author(name=f"{guild.name} · #{channel.name}", icon_url=str(guild.icon.with_size(64)) if guild.icon else None)

	if not queues:
		embed.add_field(name="​", value=qc.gt("No queues on this channel yet."), inline=False)
	for q in queues:
		n, size = len(q.queue), q.cfg.size
		title = f"{q.name} · {n}/{size}" + (" · ⭐ ranked" if q.cfg.ranked else "")
		if bot.series.length(q) > 1:
			title += " · 🔁 " + qc.gt("series of {n} games").format(n=bot.series.length(q))
		if limit := bot.slipgate.limits_text(q):   # Slipgate rating limit
			title += f" · 🎯 {limit}"
		players = " · ".join(f"`{get_nick(m)}`" + q.role_suffix(m) for m in q.queue) or "*" + qc.gt("waiting for players") + "*"
		if bot.series.of(q):
			title = f"🔒 {q.name} · " + qc.gt("held") + (" · ⭐ ranked" if q.cfg.ranked else "")
			players = "*" + bot.series.text(q) + "*"
		elif q.paused:
			title = f"⏸️ {q.name} · {n}/{size} · " + qc.gt("paused") + (" · ⭐ ranked" if q.cfg.ranked else "")
		value = f"`{_bar(n, size)}`\n{players}"
		if q.role_list() and not bot.series.of(q):
			value += "\n-# " + q.roles_text()
		embed.add_field(name=title, value=value[:1024], inline=False)

	matches = [m for m in bot.active_matches if m.qc is qc]
	if matches:
		lines = []
		for m in matches[:5]:
			state = {1: "check-in", 2: "draft", 3: "in game"}.get(m.state, "starting")
			mins = max(0, int((time.time() - m.start_time) // 60))
			lines.append(f"`#{m.id}` **{m.queue.name}** — {state} · {mins} min")
		embed.add_field(name="⚔️ " + qc.gt("Matches in progress"), value="\n".join(lines), inline=False)

	footer = qc.gt("Updates live · or type {add} / {remove}").format(add=f"{qc.cfg.prefix}add", remove=f"{qc.cfg.prefix}remove")
	series_button = _has_series(qc)
	if qc.cfg.panel_mod_buttons:  # the moderator buttons are icon-only, so say what they do
		several = len(queues) > 1
		footer += "\n" + qc.gt("Moderators: 👤 add player · {icon} {action}").format(
			icon="▶️" if paused else "⏸️",
			action=(qc.gt("resume queues") if several else qc.gt("resume queue")) if paused
			else (qc.gt("pause queues") if several else qc.gt("pause queue"))
		)
		if series_button:
			footer += " · ⏹️ " + qc.gt("end series")
	embed.set_footer(text=footer)

	# Presses are answered by on_component(); auto_defer would race it and answer first.
	view = View(timeout=None, auto_defer=False)
	joins = []
	for q in queues:
		closed = q.paused or len(q.queue) >= q.cfg.size or bool(bot.series.of(q))
		joins.append(Button(
			style=ButtonStyle.secondary if closed else ButtonStyle.success,
			label=(qc.gt("Join") + " " + q.name)[:80] if len(queues) > 1 else qc.gt("Join"),
			emoji="➕",
			custom_id=f"{PREFIX}add:{q.id}",
			disabled=closed,
		))
	# Leave and the moderator buttons stay together, after the last Join button if they fit in its row.
	group = [Button(style=ButtonStyle.danger, label=qc.gt("Leave"), emoji="✖️", custom_id=f"{PREFIX}remove")]
	if qc.cfg.panel_mod_buttons:
		# Icon-only: Discord buttons can't show hover tooltips, so the state is in the icon and colour.
		group.append(Button(style=ButtonStyle.secondary, emoji="👤", custom_id=f"{PREFIX}mod_add", disabled=not queues))
		group.append(Button(
			style=ButtonStyle.primary if paused else ButtonStyle.secondary,
			emoji="▶️" if paused else "⏸️",
			custom_id=f"{PREFIX}pause",
		))
		if series_button:
			group.append(Button(
				style=ButtonStyle.secondary, emoji="⏹️", custom_id=f"{PREFIX}series_end",
				disabled=not _running_series(qc),
			))
	for i, item in enumerate(joins):
		item.row = i // 5
		view.add_item(item)
	used = len(joins) % 5
	row = (len(joins) - 1) // 5 if joins and used and used + len(group) <= 5 else -(-len(joins) // 5)
	for item in group:
		item.row = row
		view.add_item(item)
	return embed, view


def _signature(qc):
	return (
		qc.cfg.prefix, qc.paused, qc.cfg.panel_mod_buttons, bot.avatars.signature(qc),
		tuple((q.id, q.name, q.cfg.size, q.cfg.ranked, q.paused, bot.slipgate.limits_text(q), bot.series.length(q), tuple((m.id, q.role_of(m)) for m in q.queue), q.roles_text(), str(bot.series.of(q)))
			for q in qc.queues),
		tuple((m.id, m.state, int((time.time() - m.start_time) // 60)) for m in bot.active_matches if m.qc is qc),
	)


def message_id(qc):
	return (qc.cfg.cfg_info.get("panel") or {}).get("message_id")


async def _set_message_id(qc, mid):
	info = dict(qc.cfg.cfg_info)
	if mid:
		info["panel"] = dict(message_id=mid)
	else:
		info.pop("panel", None)
	await qc.cfg.set_info(info)


async def post(qc):
	""" Post the panel at the bottom of the channel, replacing an existing one. """
	channel = dc.get_channel(qc.id)
	if channel is None:
		raise bot.Exc.NotFoundError("Discord channel not found.")
	await remove(qc, forget=False)
	sig = _signature(qc)
	embed, view, file = await _render(qc)
	try:
		msg = await channel.send(embed=embed, view=view, file=file)
	except Forbidden:
		raise bot.Exc.PermissionError("The bot can't send messages in this channel.")
	await _set_message_id(qc, msg.id)
	_state[qc.id] = dict(sig=sig, edited=time.time(), repost=False, msg=msg, posted=time.time())
	return msg.id


async def _render(qc):
	""" (embed, view, file): the panel, with the player avatars attached as an image if anyone is queued. """
	embed, view = build(qc)
	try:
		png = await bot.avatars.queue_image(qc)
	except Exception as e:
		log.error(f"Failed to draw queue panel avatars for {qc.id}: {e}\n{traceback.format_exc()}")
		png = None
	if png is None:
		return embed, view, None
	embed.set_image(url="attachment://players.png")
	return embed, view, File(io.BytesIO(png), filename="players.png")


def bump(qc):
	""" A match message was posted: move the panel below it on the next tick (if enabled). """
	if message_id(qc) and qc.cfg.panel_repost:
		_state.setdefault(qc.id, dict(sig=None, edited=0))["repost"] = True


def added(qc):
	""" A player joined a queue: post the panel, or move it to the bottom, shortly (see think). """
	if bot.queuegen.is_event_channel(qc.id):   # a QueueGen event has its own message instead of a panel
		return
	_state.setdefault(qc.id, dict(sig=None, edited=0, repost=False))["added"] = time.time()


async def remove(qc, forget=True):
	""" Delete the panel message. """
	mid = message_id(qc)
	if mid and (channel := dc.get_channel(qc.id)):
		try:
			await channel.get_partial_message(mid).delete()
		except (NotFound, Forbidden, HTTPException):
			pass
	if forget:
		await _set_message_id(qc, None)
		_state.pop(qc.id, None)


async def refresh(qc, force=False):
	mid = message_id(qc)
	if not mid:
		return
	st = _state.setdefault(qc.id, dict(sig=None, edited=0, repost=False))
	sig = _signature(qc)
	if not force and sig == st["sig"] and not st.get("repost"):
		return
	now = time.time()
	if not force and now - st["edited"] < EDIT_INTERVAL:
		return

	if st.get("repost"):  # keep the panel below the newest match message
		try:
			await post(qc)
		except Exception as e:
			st["repost"] = False
			log.error(f"Failed to re-post queue panel in {qc.id}: {e}")
		return

	channel = dc.get_channel(qc.id)
	if channel is None:
		return
	st["sig"], st["edited"] = sig, now  # set first: a concurrent refresh sees nothing to do
	try:
		# A full Message is needed to swap the avatar image (PartialMessage.edit can't upload files).
		msg = st.get("msg")
		if msg is None or msg.id != mid:
			msg = await channel.fetch_message(mid)
		embed, view, file = await _render(qc)
		kwargs = dict(embed=embed, view=view, attachments=[])
		if file is not None:
			kwargs["file"] = file
		st["msg"] = await msg.edit(**kwargs) or msg
	except NotFound:  # deleted by someone: stop updating it
		log.info(f"Queue panel in #{channel.name} was deleted.")
		await _set_message_id(qc, None)
		_state.pop(qc.id, None)
	except Forbidden as e:
		blocked(channel, e, what="update the queue panel")
	except HTTPException as e:
		log.error(f"Failed to update queue panel in #{channel.name}: {e}")


def _buried(qc, mid):
	""" Newer messages than the panel in its channel (ephemeral replies don't count). """
	channel = dc.get_channel(qc.id)
	last = getattr(channel, "last_message_id", None)
	return bool(last and last > mid)


async def _migrate():
	""" FragQ 1.0.0 had one bot-wide auto-repost switch on the Settings page; it is per channel now. """
	global _migrated
	_migrated = True
	if not bot.settings.get("panel_autorepost"):
		return
	minutes = min(1440, max(1, int(bot.settings.get("panel_autorepost_minutes") or 5)))
	await bot.settings.put("panel_autorepost", False)
	for qc in list(bot.queue_channels.values()):
		if qc.cfg.panel_autorefresh is None:
			await qc.cfg.update(dict(panel_autorefresh=str(minutes)))
	log.info(f"Queue panel auto-repost is now a channel setting: set every channel to {minutes} min.")


async def _post_new(qc):
	try:
		await post(qc)
	except Exception as e:
		log.error(f"Failed to post queue panel in {qc.id}: {e}")


async def think(frame_time):
	if not bot.bot_ready:
		return
	if not _migrated or bot.settings.get("panel_autorepost"):  # also after restoring an old backup
		await _migrate()
	for qc in list(bot.queue_channels.values()):
		if qc.legacy_paused:   # paused the FragQ 1.4 way (the whole channel): pause each of its queues instead
			await qc.migrate_pause()
	for qc in list(bot.queue_channels.values()):
		st = _state.get(qc.id)
		if st and st.get("added") and frame_time - st["added"] >= ADD_DELAY:
			st["added"] = None
			if not message_id(qc):
				await _post_new(qc)
				continue
			if _buried(qc, message_id(qc)):
				st["repost"] = True
		if not (mid := message_id(qc)):
			continue
		if minutes := qc.cfg.panel_autorefresh:  # move a panel buried by chat back to the bottom
			st = _state.setdefault(qc.id, dict(sig=None, edited=0, repost=False))
			st.setdefault("posted", frame_time)
			if frame_time - st["posted"] >= minutes * 60:
				st["posted"] = frame_time
				if _buried(qc, mid):
					st["repost"] = True
		await refresh(qc)


# ------------------------------------------------------------------ buttons

class PanelContext(SlashContext):
	"""
	Context for panel buttons. The panel already shows who is in the queues, so queue status
	replies only go to the clicking user. Everything else (match messages, check-ins) goes to the
	channel as usual.
	"""

	async def _ack(self):
		if not self.interaction.response.is_done():
			await self.interaction.response.defer()

	async def _private(self, *args, **kwargs):
		if not self.interaction.response.is_done():
			await self.interaction.response.send_message(*args, **kwargs, ephemeral=True)
		else:
			await self.interaction.followup.send(*args, **kwargs, ephemeral=True)

	async def notice(self, content=None, embed=None, **kwargs):
		if embed is None and content == self.qc.topic:
			await self._private(content=content)
			return
		await self._ack()
		await self.interaction.channel.send(content=content, embed=embed)

	async def reply(self, *args, **kwargs):
		await self._private(*args, **kwargs)

	async def reply_dm(self, *args, **kwargs):
		await self._private(*args, **kwargs)

	async def ignore(self, *args, **kwargs):
		await self._private(*args, **kwargs)

	async def error(self, *args, **kwargs):
		await self._private(embed=error_embed(*args, **kwargs))

	async def success(self, *args, **kwargs):
		await self._private(*args, **kwargs)


async def _run(ctx, coro, **kwargs):
	try:
		await coro(ctx, **kwargs)
	except bot.Exc.PubobotException as e:
		await ctx.error(str(e), title=e.__class__.__name__)
	except Exception as e:
		await ctx.error(str(e), title="RuntimeError")
		log.error(f"Error processing panel button {coro.__name__} in {ctx.qc.id}: {e}\n{traceback.format_exc()}")
	await ctx._ack()


# ------------------------------------------------------------------ player roles

def role_view(q, member):
	""" One button per role of the queue (full ones disabled, the member's own highlighted), and No role. """
	view = View(timeout=None, auto_defer=False)
	mine = q.role_of(member)
	for r in q.role_list()[:24]:
		n, limit = q.role_count(r['name']), q.role_limit(r)
		view.add_item(Button(
			style=ButtonStyle.success if r['name'] == mine else ButtonStyle.secondary,
			label=(r['name'] + f" {n}" + (f"/{limit}" if limit else ""))[:80],
			emoji=r.get('emoji') or None,
			custom_id=f"{PREFIX}role:{q.id}:{r['name']}",
			disabled=q.role_full(r, member),
		))
	view.add_item(Button(style=ButtonStyle.primary if mine is None else ButtonStyle.secondary,
						 label=q.qc.gt("No role"), custom_id=f"{PREFIX}role:{q.id}:"))
	return view


def _role_text(q, member):
	mine = q.find_role(q.role_of(member))
	if mine:
		return q.qc.gt("Your role in **{queue}**: **{role}**. Change it any time while you wait.").format(
			queue=q.name, role=q.role_label(mine))
	return q.qc.gt("Pick a role in **{queue}** (optional):").format(queue=q.name)


async def offer_roles(ctx, q):
	""" After joining a queue with roles: the role buttons, privately (a button or /add), or a hint (a typed !add). """
	interaction = getattr(ctx, "interaction", None)
	if interaction is None:
		cmds = " · ".join(f"`{q.qc.cfg.prefix}role {r['name'].lower()}`" for r in q.role_list())
		await ctx.reply(q.qc.gt("Pick a role in **{queue}**: {commands}").format(queue=q.name, commands=cmds))
		return
	kwargs = dict(content=_role_text(q, ctx.author), view=role_view(q, ctx.author), ephemeral=True)
	if interaction.response.is_done():
		await interaction.followup.send(**kwargs)
	else:
		await interaction.response.send_message(**kwargs)


async def _pick_role(ctx, arg):
	""" A role button: set (or with an empty name, clear) the presser's role, and redraw the buttons. """
	qid, _, name = arg.partition(":")
	q = _find_queue(ctx.qc, qid)
	if not q.is_added(ctx.author):
		await ctx.interaction.response.edit_message(
			content=ctx.qc.gt("You are not in **{queue}** any more.").format(queue=q.name), view=None)
		return
	try:
		q.set_role(ctx.author, name or None)
		text = _role_text(q, ctx.author)
	except bot.Exc.ValueError as e:
		text = "⚠️ " + str(e) + "\n" + _role_text(q, ctx.author)
	await ctx.interaction.response.edit_message(content=text, view=role_view(q, ctx.author))
	log.info(f"{get_nick(ctx.author)} picked the role {q.role_of(ctx.author) or 'none'} in {q.name}.")


# ------------------------------------------------------------------ moderator buttons

async def _toggle_pause(ctx):
	""" Pause button: one queue on the channel is paused or resumed at once; with several, pick which. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	qc = ctx.qc
	if len(qc.queues) <= 1:
		await qc.set_paused(not qc.paused)
		log.info(f"{get_nick(ctx.author)} {'paused' if qc.paused else 'resumed'} the queues in #{ctx.interaction.channel.name}.")
		await ctx._ack()
		await refresh(qc, force=True)
		return
	view = View(timeout=None, auto_defer=False)
	options = [
		SelectOption(label=(qc.gt("Resume {queue}") if q.paused else qc.gt("Pause {queue}")).format(queue=q.name)[:100],
					 value=f"q:{q.id}", emoji="▶️" if q.paused else "⏸️",
					 description=(qc.gt("paused") if q.paused else qc.gt("open")) + f" · {len(q.queue)}/{q.cfg.size}")
		for q in qc.queues[:23]
	]
	options.append(SelectOption(label=qc.gt("Pause all queues"), value="all:1", emoji="⏸️"))
	options.append(SelectOption(label=qc.gt("Resume all queues"), value="all:0", emoji="▶️"))
	view.add_item(StringSelect(custom_id=f"{PREFIX}pause_pick", placeholder=qc.gt("Pause or resume a queue"), options=options))
	await ctx.interaction.response.send_message(content=qc.gt("Which queue should be paused or resumed?"), view=view, ephemeral=True)


async def _pause_pick(ctx):
	""" A queue (or all of them) picked from the Pause button's menu. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	qc = ctx.qc
	kind, _, arg = ((ctx.interaction.data.get("values") or [""])[0]).partition(":")
	if kind == "all":
		now_paused = arg == "1"
		await qc.set_paused(now_paused)
		text = qc.gt("All queues are paused.") if now_paused else qc.gt("All queues are open again.")
	else:
		q = _find_queue(qc, arg)
		now_paused = not q.paused
		await q.set_paused(now_paused)
		text = (qc.gt("**{queue}** is paused.") if now_paused else qc.gt("**{queue}** is open again.")).format(queue=q.name)
	log.info(f"{get_nick(ctx.author)} on #{ctx.interaction.channel.name}: {text}")
	await ctx.interaction.response.edit_message(content=("⏸️ " if now_paused else "▶️ ") + text, view=None)
	await refresh(qc, force=True)


def _user_picker(qc, q):
	free = q.cfg.size - len(q.queue)
	view = View(timeout=None, auto_defer=False)
	view.add_item(UserSelect(
		custom_id=f"{PREFIX}mod_users:{q.id}",
		placeholder=qc.gt("Select players to add to {queue}").format(queue=q.name)[:150],
		min_values=1, max_values=max(1, min(25, free)),
	))
	text = qc.gt("Add players to **{queue}** ({n}/{size}).").format(queue=q.name, n=len(q.queue), size=q.cfg.size)
	return text, view


async def _mod_add(ctx):
	""" Add Player button: pick the queue (if there are several), then the members. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	queues = ctx.qc.queues[:25]
	if not queues:
		raise bot.Exc.NotFoundError(ctx.qc.gt("No queues on this channel yet."))
	if len(queues) == 1:
		text, view = _user_picker(ctx.qc, queues[0])
	else:
		view = View(timeout=None, auto_defer=False)
		view.add_item(StringSelect(
			custom_id=f"{PREFIX}mod_queue",
			placeholder=ctx.qc.gt("Select a queue"),
			options=[
				SelectOption(label=q.name[:100], value=str(q.id), description=f"{len(q.queue)}/{q.cfg.size}")
				for q in queues
			],
		))
		text = ctx.qc.gt("Which queue should the players be added to?")
	await ctx.interaction.response.send_message(content=text, view=view, ephemeral=True)


def _find_queue(qc, qid):
	q = next((q for q in qc.queues if str(q.id) == str(qid)), None)
	if q is None:
		raise bot.Exc.NotFoundError(qc.gt("This queue no longer exists."))
	return q


async def _mod_queue(ctx):
	""" Queue picked from the Add Player menu: swap the menu for the member picker. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	q = _find_queue(ctx.qc, (ctx.interaction.data.get("values") or [None])[0])
	text, view = _user_picker(ctx.qc, q)
	await ctx.interaction.response.edit_message(content=text, view=view)


async def _mod_users(ctx, qid):
	""" Members picked: add them like !add_player does. Works while the channel is paused. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	qc, interaction = ctx.qc, ctx.interaction
	q = _find_queue(qc, qid)
	await interaction.response.defer()

	members = []
	for uid in interaction.data.get("values") or []:
		member = interaction.guild.get_member(int(uid))
		if member is None:
			try:
				member = await interaction.guild.fetch_member(int(uid))
			except (NotFound, HTTPException):
				member = None
		if member is not None:
			members.append(member)

	added, skipped = [], []
	for i, m in enumerate(members):
		if m.bot:
			skipped.append((m, qc.gt("bot")))
			continue
		if any(m in match.players for match in bot.active_matches):
			skipped.append((m, qc.gt("in a match")))
			continue
		resp = await q.add_member(ctx, m)
		if resp == bot.Qr.Success:
			added.append(m)
			await qc.update_expire(m)
		elif resp == bot.Qr.QueueStarted:
			added.append(m)
			skipped.extend((r, qc.gt("queue started")) for r in members[i + 1:])
			break
		else:
			skipped.append((m, {
				bot.Qr.Duplicate: qc.gt("already in queue"),
				bot.Qr.QueueFull: qc.gt("queue full"),
				bot.Qr.NotAllowed: qc.gt("not allowed by queue roles"),
				bot.Qr.Held: qc.gt("queue held by a series"),
			}.get(resp, resp.__name__)))

	lines = []
	if added:
		lines.append("✅ " + qc.gt("Added {players} to **{queue}**.").format(
			players=", ".join(f"**{get_nick(m)}**" for m in added), queue=q.name
		))
		log.info(f"{get_nick(ctx.author)} added {', '.join(get_nick(m) for m in added)} to {q.name} from the queue panel.")
	if skipped:
		lines.append("⚠️ " + qc.gt("Not added: {players}.").format(
			players=", ".join(f"{get_nick(m)} ({why})" for m, why in skipped)
		))
	await interaction.edit_original_message(content="\n".join(lines) or qc.gt("Action had no effect."), view=None)


def _has_series(qc):
	""" Show End Series: a queue of the channel plays series, or still has one going. """
	return any(bot.series.length(q) > 1 or bot.series.of(q) for q in qc.queues)


def _running_series(qc):
	return [q for q in qc.queues if bot.series.of(q)]


def _series_confirm(qc, q):
	s = bot.series.of(q)
	text = "⏹️ " + qc.gt("End the series of **{queue}** now? {played} of {total} games played (match #{id}). "
		"The queue opens again.").format(queue=q.name, played=s["played"], total=s["length"], id=s["match_id"])
	view = View(timeout=None, auto_defer=False)
	view.add_item(Button(style=ButtonStyle.danger, label=qc.gt("End series"), custom_id=f"{PREFIX}series_yes:{q.id}:{s['match_id']}"))
	view.add_item(Button(style=ButtonStyle.secondary, label=qc.gt("Cancel"), custom_id=f"{PREFIX}series_no"))
	return text, view


async def _series_end(ctx):
	""" End Series button: pick the series (if several are running), then confirm. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	running = _running_series(ctx.qc)[:25]
	if not running:
		raise bot.Exc.NotFoundError(ctx.qc.gt("No series in progress on this channel."))
	if len(running) == 1:
		text, view = _series_confirm(ctx.qc, running[0])
	else:
		view = View(timeout=None, auto_defer=False)
		view.add_item(StringSelect(
			custom_id=f"{PREFIX}series_pick",
			placeholder=ctx.qc.gt("Select the series to end"),
			options=[SelectOption(label=q.name[:100], value=str(q.id), description=bot.series.text(q)[:100]) for q in running],
		))
		text = ctx.qc.gt("Which series should end?")
	await ctx.interaction.response.send_message(content=text, view=view, ephemeral=True)


async def _series_pick(ctx):
	ctx.check_perms(ctx.Perms.MODERATOR)
	q = _find_queue(ctx.qc, (ctx.interaction.data.get("values") or [None])[0])
	if not bot.series.of(q):
		await ctx.interaction.response.edit_message(
			content=ctx.qc.gt("**{queue}** has no series in progress.").format(queue=q.name), view=None)
		return
	text, view = _series_confirm(ctx.qc, q)
	await ctx.interaction.response.edit_message(content=text, view=view)


async def _series_yes(ctx, arg):
	""" Confirmed: end the series, unless it already ended (or another one started) meanwhile. """
	ctx.check_perms(ctx.Perms.MODERATOR)
	qid, _, match_id = arg.partition(":")
	q = _find_queue(ctx.qc, qid)
	s = bot.series.of(q)
	if not s or str(s["match_id"]) != match_id:
		await ctx.interaction.response.edit_message(
			content=ctx.qc.gt("This series is already over."), view=None)
		return
	await ctx.interaction.response.edit_message(
		content="✅ " + ctx.qc.gt("Series of **{queue}** ended.").format(queue=q.name), view=None)
	log.info(f"{get_nick(ctx.author)} ended the series of {q.name} from the queue panel.")
	await bot.series.end(q, ctx.qc.gt("ended by {player}").format(player=get_nick(ctx.author)), ctx)


async def _series_no(ctx):
	await ctx.interaction.response.edit_message(content=ctx.qc.gt("The series goes on."), view=None)


async def on_component(interaction: Interaction) -> bool:
	""" Handle a FragQ button press. Returns False if the interaction isn't ours. """
	custom_id = (interaction.data or {}).get("custom_id", "")
	if not custom_id.startswith(PREFIX):
		return False

	if not bot.bot_ready:
		await interaction.response.send_message(embed=error_embed("Bot is connecting, try again in a moment."), ephemeral=True)
		return True
	if custom_id.startswith(bot.connectors.BUTTON):  # confirmation of a !link typed on a game server (a DM)
		await bot.connectors.on_button(interaction)
		return True
	qc = bot.queue_channels.get(interaction.channel_id)
	if qc is None:
		await interaction.response.send_message(embed=error_embed("The bot is not enabled on this channel."), ephemeral=True)
		return True

	action, _, arg = custom_id[len(PREFIX):].partition(":")
	ctx = PanelContext(qc, interaction)
	log.command(f"{interaction.guild.name} | #{interaction.channel.name} | {get_nick(interaction.user)}: [button] {action} {arg}")

	if action == "add":
		q = next((q for q in qc.queues if str(q.id) == arg), None)
		if q is None:
			await ctx.error("This queue no longer exists.", title=None)
			await refresh(qc, force=True)
			return True
		task = _run(ctx, bot.commands.add, queues=q.name)
	elif action == "role":
		task = _run(ctx, _pick_role, arg=arg)
	elif action == "remove":
		task = _run(ctx, bot.commands.remove)  # also drops the player out of a check-in
	elif action == "pause":
		task = _run(ctx, _toggle_pause)
	elif action == "pause_pick":
		task = _run(ctx, _pause_pick)
	elif action == "mod_add":
		task = _run(ctx, _mod_add)
	elif action == "mod_queue":
		task = _run(ctx, _mod_queue)
	elif action == "mod_users":
		task = _run(ctx, _mod_users, qid=arg)
	elif action == "series_end":
		task = _run(ctx, _series_end)
	elif action == "series_pick":
		task = _run(ctx, _series_pick)
	elif action == "series_yes":
		task = _run(ctx, _series_yes, arg=arg)
	elif action == "series_no":
		task = _run(ctx, _series_no)
	elif action == "steam_prompt":
		await interaction.response.send_modal(bot.steam.link_modal(arg or None))
		return True
	else:
		await ctx.error("Unknown button.", title=None)
		return True

	# Interactions must be answered within 3 seconds.
	try:
		await wait_for(shield(task), timeout=2.5)
	except (TimeoutError, aTimeoutError):
		await ctx._ack()
	await refresh(qc)
	return True


async def on_modal(interaction: Interaction) -> bool:
	""" Handle a FragQ pop-up form. Returns False if the interaction isn't ours. """
	custom_id = (interaction.data or {}).get("custom_id", "")
	if not custom_id.startswith(f"{PREFIX}steam_link:"):
		return False
	ok, queues = await bot.steam.on_modal(interaction)
	qc = bot.queue_channels.get(interaction.channel_id)
	if ok and qc is not None:  # finish the join the player started
		await _run(PanelContext(qc, interaction), bot.commands.add, queues=queues)
		await refresh(qc)
	return True


@dc.event
async def on_interaction(interaction: Interaction):
	# Registering this event replaces nextcord's default handler, so slash commands are passed on.
	if interaction.type == InteractionType.component and await on_component(interaction):
		return
	if interaction.type == InteractionType.modal_submit and await on_modal(interaction):
		return
	await dc.process_application_commands(interaction)


@dc.event
async def on_think(frame_time):
	await think(frame_time)
