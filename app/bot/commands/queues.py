__all__ = [
	'add', 'remove', 'who', 'add_player', 'remove_player', 'promote', 'start', 'split',
	'reset', 'subscribe', 'server', 'maps', 'end_series', 'role'
]

import time
from random import choice
from nextcord import Member
from core.utils import error_embed, join_and, find, seconds_to_str, get_nick
import bot


def _is_queue_word(qc, word):
	return any(word == q.name.lower() or word in (a["alias"].lower() for a in q.cfg.aliases) for q in qc.queues)


def split_role(qc, queues: str = None):
	"""
	'!add ctf sniper': a word that is one of the channel's player roles (Roles tab) and not a queue name or alias is
	the role. Returns (queue words, role or None).
	"""
	targets = queues.lower().split() if queues else []
	roles = [w for w in targets if not _is_queue_word(qc, w) and any(q.find_role(w) for q in qc.queues)]
	return [w for w in targets if w not in roles], (roles[-1] if roles else None)


async def add(ctx, queues: str = None, role: str = None):
	""" add author to channel queues """
	phrase = await ctx.qc.check_allowed_to_add(ctx, ctx.author)

	targets, typed_role = split_role(ctx.qc, queues)
	role = (role or "").strip() or typed_role
	# select the only one queue on the channel
	if not len(targets) and len(ctx.qc.queues) == 1:
		t_queues = ctx.qc.queues

	# select queues requested by user
	elif len(targets):
		t_queues = [q for q in ctx.qc.queues if any(
			(t == q.name.lower() or t in (a["alias"].lower() for a in q.cfg.aliases) for t in targets)
		)]

	# select active queues or default queues if no active queues
	else:
		t_queues = [q for q in ctx.qc.queues if len(q.queue) and q.cfg.is_default]
		if not len(t_queues):
			t_queues = [q for q in ctx.qc.queues if q.cfg.is_default]

	# Paused queues (each queue has its own pause) are left out; the player joins the others they asked for.
	paused = [q for q in t_queues if q.paused]
	paused_text = None
	if paused:
		t_queues = [q for q in t_queues if q not in paused]
		paused_text = (ctx.qc.gt("{queues} is paused, joining is disabled for now.") if len(paused) == 1
					   else ctx.qc.gt("{queues} are paused, joining is disabled for now.")).format(
			queues=join_and([f"**{q.name}**" for q in paused]))
		if not t_queues:
			raise bot.Exc.PermissionError(paused_text)

	# Slipgate rating limits (bot.slipgate): queues the player's Slipgate rating keeps them out of are left out, and
	# named; they join the others they asked for.
	refused, limit_link = await bot.slipgate.check_limits(ctx.author, t_queues, ctx.qc.gt)
	if refused:
		t_queues = [q for q in t_queues if q not in refused]
		if not t_queues:
			raise bot.Exc.PermissionError("\n".join(([paused_text] if paused_text else []) + list(refused.values())))

	# Queues that require a linked Steam account: an unlinked player is asked to link one, and joins them once it
	# is linked; the other queues they asked for they join right away. A queue with a Slipgate rating limit that
	# doesn't let unrated players in needs a link too.
	need_link = [q for q in t_queues if q.cfg.require_steam_link or q in limit_link] if not bot.steam.get_link(ctx.author.id) else []
	if need_link:
		t_queues = [q for q in t_queues if q not in need_link]
		if not t_queues:
			await bot.steam.prompt(ctx, need_link)
			return

	# The role they asked for, in each queue that has it (role_errors: why it wasn't set)
	role_errors = []
	if role and not any(q.find_role(role) for q in t_queues):
		role_errors.append(ctx.qc.gt("{queues} has no role called {role}, joined without one.").format(
			queues=join_and([f"**{q.name}**" for q in t_queues]), role=f"`{role}`"))
	q_roles = {}
	for q in t_queues:
		if role and (r := q.find_role(role)):
			if q.role_full(r, ctx.author):
				role_errors.append(ctx.qc.gt("**{role}** is full in **{queue}** ({n}/{n}), joined without a role.").format(
					role=r['name'], queue=q.name, n=q.role_limit(r)))
			else:
				q_roles[q] = r['name']

	qr = dict()  # get queue responses
	for q in t_queues:
		qr[q] = await q.add_member(ctx, ctx.author, role=q_roles.get(q))
		if qr[q] == bot.Qr.QueueStarted:
			await ctx.notice(ctx.qc.topic)
			return
		if qr[q] == bot.Qr.Duplicate and q in q_roles:   # already in: '!add ctf sniper' changes their role
			q.set_role(ctx.author, q_roles[q])
			qr[q] = bot.Qr.Success

	if paused_text:
		await ctx.error(paused_text)
	for text in role_errors:
		await ctx.error(text)
	for text in refused.values():
		await ctx.error(text)

	for q in [q for q in qr.keys() if qr[q] == bot.Qr.Held]:
		await ctx.error(bot.series.held_message(q))

	if len(not_allowed := [q for q in qr.keys() if qr[q] == bot.Qr.NotAllowed]):
		await ctx.error(ctx.qc.gt("You are not allowed to add to {queues} queues.".format(
			queues=join_and([f"**{q.name}**" for q in not_allowed])
		)))

	if bot.Qr.Success in qr.values():
		await ctx.qc.update_expire(ctx.author)
		if phrase:
			await ctx.reply(phrase)
		await ctx.notice(ctx.qc.topic)
		# Queues with roles they joined without picking one: offer the roles
		for q in [q for q, r in qr.items() if r == bot.Qr.Success and q.role_list() and not q.role_of(ctx.author)]:
			await bot.panel.offer_roles(ctx, q)
	elif not need_link:  # have to give some response for slash commands
		await ctx.ignore(content=ctx.qc.topic, embed=error_embed(ctx.qc.gt("Action had no effect."), title=None))
	if need_link:
		await bot.steam.prompt(ctx, need_link)


async def role(ctx, role: str = None):
	"""
	Pick a player role (the queue's Roles tab) in the queues you're in: '!role sniper', '!role none' to drop it.
	Without a name, list the roles.
	"""
	role = (role or "").strip()
	with_roles = [q for q in ctx.qc.queues if q.role_list()]
	if not with_roles:
		raise bot.Exc.NotFoundError(ctx.qc.gt("No queue on this channel has roles."))

	if not role:
		lines = []
		for q in with_roles:
			mine = q.role_of(ctx.author)
			lines.append(f"> **{q.name}** | {q.roles_text()}" + (" | " + ctx.qc.gt("yours: **{role}**").format(role=mine) if mine else ""))
		lines.append(ctx.qc.gt("Pick one with {cmd}.").format(cmd=f"`{ctx.qc.cfg.prefix}role <role>`"))
		await ctx.reply("\n".join(lines))
		return

	mine = [q for q in with_roles if q.is_added(ctx.author)]
	if not mine:
		raise bot.Exc.ValueError(ctx.qc.gt("Join a queue first, then pick your role."))

	if role.lower() == "none":
		for q in mine:
			q.set_role(ctx.author, None)
		await ctx.reply(ctx.qc.gt("You have no role in {queues} now.").format(queues=join_and([f"**{q.name}**" for q in mine])))
		return

	having = [q for q in mine if q.find_role(role)]
	if not having:
		raise bot.Exc.NotFoundError(ctx.qc.gt("{queues} has no role called {role}.").format(
			queues=join_and([f"**{q.name}**" for q in mine]), role=f"`{role}`"))
	done, errors = [], []
	for q in having:
		try:
			r = q.set_role(ctx.author, role)
			done.append(q)
		except bot.Exc.ValueError as e:
			errors.append(str(e))
	for text in errors:
		await ctx.error(text)
	if done:
		r = done[0].find_role(role)
		await ctx.reply(ctx.qc.gt("Your role in {queues} is now **{role}**.").format(
			queues=join_and([f"**{q.name}**" for q in done]), role=bot.PickupQueue.role_label(r)))


def _targeted(q, targets):
	""" No targets means every queue; otherwise a queue named by its name or an alias. """
	return not targets or any(t == q.name.lower() or t in (a["alias"].lower() for a in q.cfg.aliases) for t in targets)


async def remove(ctx, queues: str = None, mod=None):
	"""
	Remove ctx.author from the channel's queues. A full queue moves its players into the match's check-in,
	out of the queue, so a player there drops out of the check-in instead (as !notready), and a player in a
	match past the check-in is told how to get a substitute. mod: the moderator removing ctx.author
	(/queue remove_player), who takes the player out of a check-in whatever its settings.
	"""
	targets = queues.lower().split(" ") if queues else []
	t_queues = [q for q in ctx.qc.queues if _targeted(q, targets) and q.is_added(ctx.author)]

	if len(t_queues):
		for q in t_queues:
			q.pop_members(ctx.author)

		if not any((q.is_added(ctx.author) for q in ctx.qc.queues)):
			bot.expire.cancel(ctx.qc, ctx.author)

		await ctx.notice(ctx.qc.topic)
		return

	match = next((
		m for m in bot.active_matches if m.qc is ctx.qc and ctx.author in m.players and _targeted(m.queue, targets)
	), None)
	if mod is not None and match is not None and match.state == match.CHECK_IN:
		await match.check_in.abort_member(ctx, ctx.author, by=mod)
	elif mod is not None and match is not None:
		raise bot.Exc.NotFoundError(ctx.qc.gt(
			"{player} is in match #{id} of **{queue}**, not in a queue. Swap them out with {cmd}."
		).format(player=f"<@{ctx.author.id}>", id=match.id, queue=match.queue.name, cmd="`/match sub_player`"))
	elif match is not None and match.state == match.CHECK_IN:
		marking = not match.check_in.discard_immediately   # otherwise the check-in is called off, which says so itself
		await match.check_in.set_ready(ctx, ctx.author, False)
		if marking:
			await ctx.success(ctx.qc.gt("You're marked as not ready in the check-in of **{queue}**.").format(
				queue=match.queue.name))
	elif match is not None:
		raise bot.Exc.NotFoundError(ctx.qc.gt(
			"You're in match #{id} of **{queue}**, not in a queue. To leave it, ask for a substitute with {cmd}."
		).format(id=match.id, queue=match.queue.name, cmd=f"`{ctx.qc.cfg.prefix}subme`"))
	else:
		await ctx.ignore(content=ctx.qc.topic, embed=error_embed(ctx.qc.gt("Action had no effect."), title=None))


async def who(ctx, queues: str = None):
	""" List added players """
	targets = queues.lower().split(" ") if queues else []

	if len(targets):
		t_queues = [
			q for q in ctx.qc.queues if
			any((t == q.name.lower() or t in (a["alias"].lower() for a in q.cfg.aliases) for t in targets))
		]
	else:
		t_queues = [q for q in ctx.qc.queues if len(q.queue)]

	if not len(t_queues):
		await ctx.reply(f"> {ctx.qc.gt('no players')}")
	else:
		await ctx.reply("\n".join([f"> **{q.name}** ({q.status}) | {q.who}" for q in t_queues]))


async def add_player(ctx, player: Member, queue: str):
	""" Add a player to a queue """
	ctx.check_perms(ctx.Perms.MODERATOR)
	if (p := await ctx.get_member(player)) is None:
		raise bot.Exc.SyntaxError(ctx.qc.gt("Specified user not found."))
	if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")

	resp = await q.add_member(ctx, p)
	if resp == bot.Qr.Success:
		await ctx.qc.update_expire(p)
		await ctx.reply(ctx.qc.topic)
	elif resp == bot.Qr.QueueStarted:
		await ctx.reply(ctx.qc.topic)
	elif resp == bot.Qr.Held:
		await ctx.error(bot.series.held_message(q))
	else:
		await ctx.error(f"Got bad queue response: {resp.__name__}.")


async def remove_player(ctx, player: Member, queues: str = None):
	""" Remove a player from queues """
	ctx.check_perms(ctx.Perms.MODERATOR)

	if (p := await ctx.get_member(player)) is None:
		raise bot.Exc.SyntaxError(ctx.qc.gt("Specified user not found."))
	mod, ctx.author = ctx.author, p
	await remove(ctx, queues=queues, mod=mod)


async def promote(ctx, queue: str = None):
	""" Promote a queue """
	if not queue:
		if (q := next(iter(sorted(
			(i for i in ctx.qc.queues if i.length),
			key=lambda i: i.length, reverse=True
		)), None)) is None:
			raise bot.Exc.NotFoundError(ctx.qc.gt("Nothing to promote."))
	else:
		if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
			raise bot.Exc.NotFoundError(ctx.qc.gt("Specified queue not found."))

	now = int(time.time())
	if ctx.qc.cfg.promotion_delay and ctx.qc.cfg.promotion_delay+ctx.qc.last_promote > now:
		raise bot.Exc.PermissionError(ctx.qc.gt("You're promoting too often, please wait `{delay}` until next promote.".format(
			delay=seconds_to_str((ctx.qc.cfg.promotion_delay+ctx.qc.last_promote)-now)
		)))

	await q.promote(ctx)
	ctx.qc.last_promote = now


async def start(ctx, queue: str = None):
	""" Manually start a queue """
	ctx.check_perms(ctx.Perms.MODERATOR)
	if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
	await q.start(ctx)
	await ctx.reply(ctx.qc.topic)


async def split(ctx, queue: str, group_size: int = None, sort_by_rating: bool = False):
	""" Split queue players into X separate matches """
	ctx.check_perms(ctx.Perms.MODERATOR)
	if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
	await q.split(ctx, group_size=group_size, sort_by_rating=sort_by_rating)
	await ctx.reply(ctx.qc.topic)


async def reset(ctx, queue: str = None):
	""" Reset all or specified queue """
	ctx.check_perms(ctx.Perms.MODERATOR)
	if queue:
		if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
			raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
		await q.reset()
	else:
		for q in ctx.qc.queues:
			await q.reset()
	await ctx.reply(ctx.qc.topic)


async def end_series(ctx, queue: str):
	""" End a queue's series now: the queue opens again """
	ctx.check_perms(ctx.Perms.MODERATOR)
	if not queue:
		raise bot.Exc.SyntaxError(ctx.qc.gt("Name the queue whose series to end."))
	if (q := find(lambda i: i.name.lower() == queue.strip().lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
	if not bot.series.of(q):
		raise bot.Exc.NotFoundError(ctx.qc.gt("**{queue}** has no series in progress.").format(queue=q.name))
	await bot.series.end(q, ctx.qc.gt("ended by {player}").format(player=get_nick(ctx.author)), ctx)


async def subscribe(ctx, queues: str = None, unsub: bool = False):
	if not queues:
		roles = [ctx.qc.cfg.promotion_role] if ctx.qc.cfg.promotion_role else []
	else:
		queues = queues.split(" ")
		roles = (q.cfg.promotion_role for q in ctx.qc.queues if q.cfg.promotion_role and any(
			(t == q.name.lower() or t in (a["alias"].lower() for a in q.cfg.aliases) for t in queues)
		))

	if unsub:
		roles = [r for r in roles if r in ctx.author.roles]
		if not len(roles):
			raise bot.Exc.ValueError(ctx.qc.gt("No changes to apply."))
		await ctx.author.remove_roles(*roles, reason="subscribe command")
		await ctx.success(ctx.qc.gt("Removed `{count}` roles from you.").format(
			count=len(roles)
		))

	else:
		roles = [r for r in roles if r not in ctx.author.roles]
		if not len(roles):
			raise bot.Exc.ValueError(ctx.qc.gt("No changes to apply."))
		await ctx.author.add_roles(*roles, reason="subscribe command")
		await ctx.success(ctx.qc.gt("Added `{count}` roles to you.").format(
			count=len(roles)
		))


async def server(ctx, queue: str):
	if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
	if not q.server_text:
		raise bot.Exc.NotFoundError(ctx.qc.gt("Server for **{queue}** is not set.").format(
			queue=q.name
		))
	await ctx.success(q.server_text, title=ctx.qc.gt("Server for **{queue}**").format(
		queue=q.name
	))


async def maps(ctx, queue: str, one: bool = False):
	if (q := find(lambda i: i.name.lower() == queue.lower(), ctx.qc.queues)) is None:
		raise bot.Exc.SyntaxError(f"Queue '{queue}' not found on the channel.")
	if not len(q.cfg.maps):
		raise bot.Exc.NotFoundError(ctx.qc.gt("No maps is set for **{queue}**.").format(
			queue=q.name
		))

	if one:
		await ctx.success(f"`{choice(q.cfg.maps)['name']}`")
	else:
		await ctx.success(
			", ".join((f"`{i['name']}`" for i in q.cfg.maps)),
			title=ctx.qc.gt("Maps for **{queue}**").format(queue=q.name)
		)
