# -*- coding: utf-8 -*-

from core.console import log
from core.cfg_factory import FactoryTable, CfgFactory, Variables, VariableTable
from core.utils import get_nick, get, SafeTemplateDict
from core.client import dc

import bot

MAX_ROLES = 10


def _role_name_ok(name):
	return 0 < len(name) <= 20 and not any(c in name for c in ": \t\n`*_~|") and name.lower() != "none"


class PickupQueue:

	cfg_factory = CfgFactory(
		table=FactoryTable(name="pq_configs", p_key="pq_id", f_key="channel_id"),
		name="pq_config",
		sections=["General", "Teams", "Appearance", "Maps", "Roles", "Voice", "Slipgate"],
		icon='pq.png',
		variables=[
			Variables.StrVar(
				"name",
				display="Queue name",
				section="General",
				notnull=True,
				verify=lambda name: len(name) and not any((c in name for c in ": \t\n")),
				verify_message="Invalid queue name. A queue name should be one word without +-: characters."
			),
			Variables.ServerVar(
				"designated_server",
				display="Designate a server for this queue (optional)",
				section="General",
				description="\n".join([
					"One of the channel's servers (its Server List tab). When a match of this queue starts, its address "
					"comes first in the match's server information, above the queue's Server text (Appearance).",
					"A server removed from the Server List is no longer used."
				])
			),
			Variables.TextVar(
				"description",
				display="Description",
				section="Appearance",
				description="Set an answer on '!help queue' command."
			),
			Variables.IntVar(
				"size",
				display="Queue size",
				section="General",
				verify=lambda i: 0 < i < 1001,
				notnull=True
			),
			Variables.BoolVar(
				"is_default",
				display="is default",
				section="General",
				default=1,
				description="Set if users can add to this queue without specifying its name.",
				notnull=True
			),
			Variables.BoolVar(
				"ranked",
				display="is ranked",
				section="General",
				default=0,
				description="Enable rating features on this queue.",
				notnull=True
			),
			Variables.BoolVar(
				"autostart",
				display="Start when full",
				section="General",
				default=1,
				notnull=True
			),
			Variables.BoolVar(
				"require_steam_link",
				display="Require linked Steam IDs",
				section="General",
				default=0,
				notnull=True,
				description="\n".join([
					"Requires linked Steam key. Players must link a Steam account before they can join this queue: the first "
					"time they press Join or type !add, FragQ asks for their Steam ID and adds them once it is linked.",
					"Adding to several queues at once, they join the queues that don't need a link straight away. "
					"Moderators can still add unlinked players with Add Player."
				])
			),
			Variables.DurationVar(
				"check_in_timeout",
				display="Require check-in",
				section="General",
				verify=lambda i: 0 < i < 3601,
				default=60*5,
				verify_message="Check in timeout must be less than a hour.",
				description="Set the check-in stage duration."
			),
			Variables.BoolVar(
				"check_in_discard",
				display="Allow discard check-in",
				section="General",
				default=1,
				description="".join((
					"Allow to discard participation during the check-in stage ",
					"and abort the match if not everyone is ready in time.")),
				notnull=True
			),
			Variables.BoolVar(
				"check_in_discard_immediately",
				display="Check-in discard immediately",
				section="General",
				default=1,
				description="Revert check-in state immediately when someone discards check-in",
				notnull=True
			),
			Variables.IntVar(
				"team_size",
				display="Force team size",
				section="Teams",
				description="Force a maximum amount of players per team.",
				verify=lambda i: 0 < i < 101
			),
			Variables.OptionVar(
				"pick_teams",
				display="Pick teams",
				section="Teams",
				options=["draft", "matchmaking", "random teams", "no teams"],
				default="draft",
				description="\n".join([
					"Set how teams should be picked:",
					"  draft - host a draft stage where captains will have to pick players",
					"  matchmaking - form teams automatically based on players ratings",
					"  random teams - form teams randomly",
					"  no teams - do not form teams, only print the players list"
				]),
				notnull=True
			),
			Variables.OptionVar(
				"pick_captains",
				display="Pick captains",
				section="Teams",
				options=["by role and rating", "fair pairs", "random with role preference", "random", "no captains"],
				default="by role and rating",
				description="\n".join([
					"Set how captains should be picked (for 'draft' or 'no teams' above):",
					"  by role and rating - sort by captain role and rating and pick the best",
					"  fair pairs - pick random pair of players with closest ratings to each other",
					"  random with role preference - pick captains randomly with preference of the captain role",
					"  random - pick captains randomly",
					"  no captains - do not pick captains automatically"
				]),
				notnull=True
			),
			Variables.OptionVar(
				"slipgate_game_type",
				display="Slipgate game type",
				section="Slipgate",
				options=["ca", "duel", "ctf", "ft", "tdm", "ffa", "ad", "domination", "harvester", "1flag", "redrover"],
				description="\n".join([
					"The Quake Live game type whose Slipgate ratings this queue uses (ca, ctf, tdm, ...). "
					"Needs a Slipgate API key on the Settings page.",
					"Not set: the queue doesn't use Slipgate."
				])
			),
			Variables.OptionVar(
				"slipgate_ladder",
				display="Slipgate ladder",
				section="Slipgate",
				options=["standard", "modified"],
				default="standard",
				notnull=True,
				description="\n".join([
					"Which of the game type's Slipgate ladders this queue uses for its rating limits, team balancing and "
					"starting ratings: standard (normal settings) or modified (PQL, instagib and other non-standard settings)."
				])
			),
			Variables.BoolVar(
				"slipgate_balance",
				display="Balance teams with Slipgate",
				section="Slipgate",
				default=0,
				notnull=True,
				description="\n".join([
					"With Pick teams 'matchmaking' and a Slipgate game type: Slipgate splits the players into even teams "
					"from their linked Steam accounts, and the match message shows the fairness and each team's chance.",
					"If a player isn't linked to Steam, or Slipgate is slow or unavailable, FragQ's own matchmaking "
					"picks the teams, and the match message says why."
				])
			),
			Variables.BoolVar(
				"slipgate_results_off",
				display="Disable Slipgate Results",
				section="Slipgate",
				default=0,
				notnull=True,
				description="\n".join([
					"On: results a game server posts for this queue never get Slipgate's details (the link to the match, "
					"its highlights and demos), even when the game server's connector has 'Add Slipgate details to "
					"results' on and Slipgate is connected on the Settings page.",
					"The result itself is still posted. Off: the connector decides."
				])
			),
			Variables.IntVar(
				"slipgate_min_rating",
				display="Minimum Slipgate rating",
				section="Slipgate",
				verify=lambda n: 0 <= n <= 10000,
				verify_message="A Slipgate rating limit is between 0 and 10000.",
				description="\n".join([
					"Players whose Slipgate display rating (in the game type and ladder above) is lower can't join this "
					"queue. Needs a Slipgate game type and a Slipgate API key.",
					"Not set: no minimum."
				])
			),
			Variables.IntVar(
				"slipgate_max_rating",
				display="Maximum Slipgate rating",
				section="Slipgate",
				verify=lambda n: 0 <= n <= 10000,
				verify_message="A Slipgate rating limit is between 0 and 10000.",
				description="\n".join([
					"Players whose Slipgate display rating is higher can't join this queue, such as for a newcomers' queue.",
					"Not set: no maximum."
				])
			),
			Variables.BoolVar(
				"slipgate_allow_unrated",
				display="Let unrated players in",
				section="Slipgate",
				default=1,
				notnull=True,
				description="\n".join([
					"With a rating limit set: players Slipgate has no rating for in this game type, or who aren't linked "
					"to Steam, can still join. Off: they can't (unlinked players are asked to link their Steam account)."
				])
			),
			Variables.BoolVar(
				"slipgate_allow_provisional",
				display="Let provisional players in",
				section="Slipgate",
				default=1,
				notnull=True,
				description="\n".join([
					"With a rating limit set: players whose Slipgate rating is still provisional (too few games to be sure) "
					"can join whatever their rating. Off: they can't join until their rating has settled."
				])
			),
			Variables.StrVar(
				"pick_order",
				display="Teams picking order",
				section="Teams",
				verify=lambda s: set(s) == set("ab"),
				default="abababba",
				verify_message="Pick order can only contain a and b characters.",
				description="a - 1st team picks, b - 2nd team picks, example: ababba"
			),
			Variables.StrVar(
				"team_names",
				display="Team names",
				section="Teams",
				verify=lambda s: len(s.split()) == 2,
				verify_message="Team names must be exactly two words separated by space.",
				description="Team names separated by space, example: Alpha Beta"
			),
			Variables.StrVar(
				"team_emojis",
				display="Team emojis",
				section="Teams",
				verify=lambda s: len(s.split()) == 2,
				verify_message="Team emojis must be exactly two emojis separated by space.",
				description="Team emojis separated by space."
			),
			Variables.TextVar(
				"start_msg",
				display="Start message",
				section="Appearance",
				verify=lambda s: len(s) < 1001,
				description="Set additional information to be printed on a match start.",
				verify_message="Start message is too long."
			),
			Variables.TextVar(
				"start_direct_msg",
				display="Start direct message",
				section="Appearance",
				verify=lambda s: len(s) < 1001,
				description="\n".join([
					"Set the content of a direct message sent to players when the queue starts.",
					"You can use this aliases in text: {queue}, {channel}, {server}.",
					"If not set, default translated message is used."
				]),
				verify_message="Start direct message is too long."
			),
			Variables.TextVar(
				"server",
				display="Server",
				section="Appearance",
				description="Print this server on a match start.",
				verify=lambda s: len(s) < 501,
				verify_message="Server string is too long."
			),
			Variables.RoleVar(
				"promotion_role",
				display="Promotion role",
				section="General",
				description="Set a role to highlight on !promote and !sub commands."
			),
			Variables.TextVar(
				"promotion_msg",
				display="Promotion message",
				section="Appearance",
				description="Replace default promotion message. You can use {name}, {role} and {left} placeholders in the text."
			),
			Variables.BoolVar(
				"show_streamers",
				display="Show streamers",
				section="Appearance",
				default=1,
				notnull=True,
				description="Show streaming players on a match start."
			),
			Variables.RoleVar(
				"captains_role",
				display="Captains role",
				section="Teams",
				description="Users with this role may have preference in captains choosing process."
			),
			Variables.RoleVar(
				"blacklist_role",
				display="Blacklist role",
				section="General",
				description="Users with this role wont be able to add to this queue."
			),
			Variables.RoleVar(
				"whitelist_role",
				display="Whitelist role",
				section="General",
				description="Only users with this role will be able to add to this queue."
			),
			Variables.DurationVar(
				"match_lifetime",
				display="Match lifetime",
				verify=lambda i: 299 < i < 86401,
				verify_message="Must be not lesser than 5 minutes and not bigger than 24 hours.",
				section="General",
				description="Set a custom match life time before it times out then ranked is enabled. Default: 3 hours."
			),
			Variables.DurationVar(
				"hold_time",
				display="Hold players after start",
				verify=lambda i: 0 <= i < 86401,
				verify_message="Must be not bigger than 24 hours.",
				section="General",
				description="\n".join([
					"Unranked queues only: keep an unranked match in progress for this long after it starts, so its players "
					"can't add again while they play.",
					"It ends earlier when the game server posts the match's result, a player of the match types /report, "
					"or a moderator reports or cancels it. Empty or 0: off, the match ends as soon as it starts."
				])
			),
			Variables.IntVar(
				"series_length",
				display="Series length",
				section="General",
				default=1,
				notnull=True,
				verify=lambda n: 1 <= n <= 25,
				verify_message="Series length must be between 1 and 25 games.",
				description="\n".join([
					"Games one pickup plays on the game server before the queue opens again. 1: off.",
					"While a series is on, nobody can add to the queue. Each result the game server posts for the match "
					"counts one game; the series ends with the last one, /endseries, the match being canceled, or no "
					"result for the match lifetime. Unranked matches stay in progress until the series ends."
				])
			),
			Variables.BoolVar(
				"panel_names",
				display="Names under panel avatars",
				section="Appearance",
				default=0,
				notnull=True,
				description="\n".join([
					"On: the queue panel shows 6 avatars per row with each player's name under their picture "
					"(long names are shortened).",
					"Off: 8 avatars per row without names; the names are listed above the pictures either way."
				])
			),
			Variables.IntVar(
				"map_count",
				display="Map count",
				section="Maps",
				default=1,
				verify=lambda n: 0 <= n <= 15,
				verify_message="Maps number must be between 0 and 5.",
				description="Number of maps to show on match start."
			),
			Variables.IntVar(
				"map_cooldown",
				display="Map cooldown",
				section="Maps",
				default=1,
				notnull=True,
				verify=lambda n: 0 <= n <= 100,
				verify_message="Map cooldown number must be between 0 and 100.",
				description="\n".join([
					"Prefer to not choose last played map(s) for the next specified matches amount.",
					"This affects map voting pools as well. Set 0 to disable."
				])
			),
			Variables.IntVar(
				"vote_maps",
				display="Vote poll map count",
				section="Maps",
				default=None,
				verify=lambda n: 2 <= n <= 9,
				verify_message="Vote maps number must be between 2 and 9.",
				description="Set to enable map voting, this requires check-in timeout to be set."
			),
			VariableTable(
				"aliases", display="Aliases", section="General",
				description="Other names for this queue, you can also group queues by giving them a same alias.",
				variables=[
					Variables.StrVar("alias", notnull=True)
				]
			),
			VariableTable(
				"maps", display="Maps", section="Maps",
				description="List of maps to choose from.",
				variables=[
					Variables.StrVar("name", notnull=True)
				]
			),
			VariableTable(
				"player_roles", display="Player roles", section="Roles",
				description=(
					"Players can optionally select an in-game player role when joining a queue, (Offense, Defense, etc). "
					"These are not Discord roles. After joining, FragQ privately prompts players to choose a role. This can "
					"also be specified with \"!add ctf sniper\" or changed later using !role."
				),
				add_label="Add Role",
				note="\n".join([
					"\"Max Duplicate Roles\" sets the maximum number of players assigned to each role on a single team. "
					"Random team generation distributes roles as evenly as possible. During a draft, captains can see each "
					"player's selected role.",
					"Supports up to " + str(MAX_ROLES) + " configurable roles."
				]),
				variables=[
					Variables.StrVar(
						"name", display="Role", notnull=True, description="One word, at most 20 characters.",
						verify=lambda s: _role_name_ok(s),
						verify_message="A role name is one word of at most 20 characters, and not 'none'."
					),
					Variables.EmojiVar("emoji", display="Emoji", description="Optional, shown next to the players who picked the role."),
					Variables.IntVar(
						"per_team", display="Max Duplicate Roles",
						description="Optional: at most this many players on each team can have this role.",
						verify=lambda n: 1 <= n <= 50, verify_message="Max Duplicate Roles must be between 1 and 50."
					),
				],
				verify=lambda rows: len(rows) <= MAX_ROLES and len({r['name'].lower() for r in rows}) == len(rows),
				verify_message="Up to " + str(MAX_ROLES) + " roles, each with a different name."
			),
			Variables.BoolVar(
				"voice_moves",
				display="Move players in voice",
				section="Voice",
				default=0,
				notnull=True,
				description="When a match starts, move its players from the Lobby voice channel into their team's channel. "
							"Only players who are in the Lobby are moved. Needs the three voice channels below, and the bot "
							"needs Move Members and Connect on them."
			),
			Variables.VoiceChanVar(
				"voice_lobby",
				display="Lobby voice channel",
				section="Voice",
				description="Where players wait for a match. Players in any other voice channel, or not in voice, are never moved."
			),
			Variables.VoiceChanVar(
				"voice_team1",
				display="First team's voice channel",
				section="Voice",
				description="For the first team in the match message. A game server's teams go to the channel with their "
							"name in it (red to a channel named Red...), otherwise to where their players already are."
			),
			Variables.VoiceChanVar(
				"voice_team2",
				display="Second team's voice channel",
				section="Voice",
				description="For the second team in the match message."
			),
			Variables.BoolVar(
				"voice_return",
				display="Back to the lobby after the match",
				section="Voice",
				default=1,
				notnull=True,
				description="When the match is reported or canceled, move its players from the team channels back to the Lobby."
			)
		]
	)

	@staticmethod
	def validate_name(name):
		if not len(name) or any((c in name for c in ": \t\n")):
			raise ValueError(f"Invalid queue name '{name}'. A queue name should be one word without +-: characters.")
		return name

	@classmethod
	async def create(cls, ctx, name, size=2):
		cfg = await cls.cfg_factory.spawn(ctx.channel.guild, f_key=ctx.channel.id)
		await cfg.update({"name": name, "size": str(size)})
		return cls(ctx.qc, cfg)

	def serialize(self):
		return dict(
			queue_type=self.__class__.__name__,
			queue_id=self.id,
			channel_id=self.qc.id,
			players=[i.id for i in self.queue if i],
			roles={str(m.id): r for m in self.queue if m and (r := self.role_of(m))}
		)

	@classmethod
	async def from_json(cls, data):
		if (qc := bot.queue_channels.get(data['channel_id'])) is None:
			raise bot.Exc.ValueError("QueueChannel not found.")
		if (q := get(qc.queues, id=data['queue_id'])) is None:
			raise bot.Exc.ValueError("Queue not found.")
		if (guild := dc.get_guild(qc.guild_id)) is None:
			raise bot.Exc.ValueError("Guild not found.")

		players = [guild.get_member(user_id) for user_id in data['players']]
		if None in players:
			raise bot.Exc.ValueError(f"Error fetching guild members.")

		q.queue = players
		q.roles = {int(uid): name for uid, name in (data.get('roles') or {}).items()}
		if q.length and q not in bot.active_queues:
			bot.active_queues.append(q)

	def __init__(self, qc, cfg):
		self.qc = qc
		self.cfg = cfg
		self.id = self.cfg.p_key
		self.queue = []
		self.roles = {}  # member id -> the player role (Roles tab) they picked in this queue
		self.last_maps = []
		self.series = None  # dict while a series is on: bot.series

	@property
	def name(self):
		return self.cfg.name

	@property
	def paused(self):
		""" A paused queue refuses !add / ++ / Join (moderators can still add players). Kept in the queue's cfg_info. """
		return bool(self.cfg.cfg_info.get('paused'))

	async def set_paused(self, paused: bool):
		info = dict(self.cfg.cfg_info)
		if paused:
			info['paused'] = True
		else:
			info.pop('paused', None)
		await self.cfg.set_info(info)

	@property
	def status(self):  # (length/max)
		return f"{len(self.queue)}/{self.cfg.size}"

	@property
	def who(self):
		return "/".join([f"`{get_nick(m)}`" + self.role_suffix(m) for m in self.queue])

	# ---- player roles (the Roles tab): optional, picked after joining

	def role_list(self):
		""" The queue's roles: [{name, emoji, per_team}]. """
		return list(self.cfg.player_roles or [])

	def find_role(self, name):
		""" The role row with this name (any case), or None. """
		name = (name or "").strip().lower()
		return next((r for r in self.role_list() if r['name'].lower() == name), None)

	def role_of(self, member):
		""" The name of the role a queued member picked, if it still exists. """
		if member not in self.queue:
			return None
		role = self.find_role(self.roles.get(member.id))
		return role['name'] if role else None

	@staticmethod
	def role_label(role):
		return f"{role['emoji']} {role['name']}" if role.get('emoji') else role['name']

	def role_suffix(self, member):
		""" ' 🎯' or ' *Sniper*' after a player's name, or ''. """
		role = self.find_role(self.role_of(member))
		if not role:
			return ""
		return f" {role['emoji']}" if role.get('emoji') else f" *{role['name']}*"

	def role_count(self, name):
		return sum(1 for m in self.queue if self.role_of(m) == name)

	def role_limit(self, role):
		""" How many players of the queue can have the role (both teams), or None. """
		return role['per_team'] * 2 if role.get('per_team') else None

	def role_full(self, role, member=None):
		limit = self.role_limit(role)
		if limit is None or (member is not None and self.role_of(member) == role['name']):
			return False
		return self.role_count(role['name']) >= limit

	def roles_text(self):
		""" '🎯 Sniper 1/2 · Offense 2' — each role and how many have it. """
		parts = []
		for r in self.role_list():
			n, limit = self.role_count(r['name']), self.role_limit(r)
			parts.append(self.role_label(r) + f" {n}" + (f"/{limit}" if limit else ""))
		return " · ".join(parts)

	def set_role(self, member, name):
		"""
		Set (or with None, clear) a queued member's role. Raises bot.Exc.ValueError if there's no such role or it's
		full. Returns the role row, or None when cleared.
		"""
		if member not in self.queue:
			raise bot.Exc.ValueError(self.qc.gt("You are not in **{queue}**.").format(queue=self.name))
		if name is None:
			self.roles.pop(member.id, None)
			return None
		role = self.find_role(name)
		if role is None:
			raise bot.Exc.ValueError(self.qc.gt("**{queue}** has no role called {role}.").format(queue=self.name, role=f"`{name}`"))
		if self.role_full(role, member):
			raise bot.Exc.ValueError(self.qc.gt("**{role}** is full in **{queue}** ({n}/{n}).").format(
				role=role['name'], queue=self.name, n=self.role_limit(role)))
		self.roles[member.id] = role['name']
		return role

	def _prune_roles(self):
		ids = {m.id for m in self.queue}
		self.roles = {uid: r for uid, r in self.roles.items() if uid in ids}

	def _roles_cfg(self, players):
		""" For the match: who has which role, and the roles as they are now. """
		return dict(
			player_roles={str(p.id): r for p in players if (r := self.role_of(p))},
			role_list=[dict(r) for r in self.role_list()]
		)

	@property
	def length(self):
		return len(self.queue)

	@property
	def server_text(self):
		"""
		What a match of this queue shows as its server: the designated server's address (while it is on the channel's
		Server List) on the first line, then the queue's Server text. None if there is neither.
		"""
		designated = self.cfg.designated_server
		listed = {row["address"] for row in self.qc.cfg.servers or []}
		lines = [designated] if designated and designated in listed else []
		if self.cfg.server:
			lines.append(self.cfg.server)
		return "\n".join(lines) or None

	def _match_cfg(self):
		return bot.queuegen.match_cfg(self, self._own_match_cfg())   # a QueueGen event: its fixed teams

	def _own_match_cfg(self):
		return dict(
			team_names=self.cfg.team_names.split(" ") if self.cfg.team_names else None,
			team_emojis=self.cfg.team_emojis.split(" ") if self.cfg.team_emojis else None,
			ranked=self.cfg.ranked, pick_captains=self.cfg.pick_captains,
			captains_role_id=self.cfg.captains_role.id if self.cfg.captains_role else None,
			pick_teams=self.cfg.pick_teams, pick_order=self.cfg.pick_order,
			maps=[i['name'] for i in self.cfg.maps], vote_maps=self.cfg.vote_maps,
			map_count=self.cfg.map_count, check_in_timeout=self.cfg.check_in_timeout,
			check_in_discard=self.cfg.check_in_discard, check_in_discard_immediately=self.cfg.check_in_discard_immediately,
			match_lifetime=self.cfg.match_lifetime, hold_time=self.cfg.hold_time or 0,
			series_length=bot.series.length(self),
			slipgate_game_type=self.cfg.slipgate_game_type, slipgate_balance=bool(self.cfg.slipgate_balance),
			slipgate_ladder=self.cfg.slipgate_ladder,
			start_msg=self.cfg.start_msg, server=self.server_text
		)

	async def promote(self, ctx):
		promotion_role = self.cfg.promotion_role or self.qc.cfg.promotion_role
		promotion_msg = self.cfg.promotion_msg or self.qc.gt("{role} Please add to **{name}** pickup, `{left}` players left!")
		promotion_msg = promotion_msg.format_map(SafeTemplateDict(
			role=promotion_role.mention if promotion_role else "",
			name=self.name,
			left=self.cfg.size-self.length
		))

		if (
			promotion_role and not promotion_role.mentionable and
			ctx.channel.guild.me and not ctx.channel.guild.me.guild_permissions.mention_everyone
		):
			raise bot.Exc.PermissionError("Insufficient permissions to ping the promotion role.")
		else:
			# answers on /slash commands do not ping, so have to answer sth on /slash command first before sending ctx.notice
			await ctx.ignore(ctx.qc.gt("Sending **{queue}** promotion...").format(queue=self.name))
			await ctx.notice(promotion_msg)

	async def reset(self):
		self.queue = []
		self.roles = {}
		if self in bot.active_queues:
			bot.active_queues.remove(self)

	async def check_allowed_to_add(self, member):
		if (
			self.cfg.blacklist_role and self.cfg.blacklist_role in member.roles
			or self.cfg.whitelist_role and self.cfg.whitelist_role not in member.roles
		):
			raise bot.Exc.PermissionError(
				self.qc.gt("You are not allowed to add to {queues} queues.".format(queues=self.name))
			)

	async def add_member(self, ctx, member, role=None):
		""" role: a role name the caller already checked (find_role, not full); set before a full queue starts. """
		if (
			self.cfg.blacklist_role and self.cfg.blacklist_role in member.roles
			or self.cfg.whitelist_role and self.cfg.whitelist_role not in member.roles
		):
			return bot.Qr.NotAllowed
		if not bot.queuegen.allowed(self, member):   # a QueueGen event's queue: its roster only
			return bot.Qr.NotAllowed

		if self.series:
			return bot.Qr.Held

		if len(self.queue) >= self.cfg.size:
			return bot.Qr.QueueFull

		if member not in self.queue:
			self.queue.append(member)
			if role:
				self.roles[member.id] = role

			if self not in bot.active_queues:
				bot.active_queues.append(self)

			if len(self.queue) == self.cfg.size and self.cfg.autostart:
				await self.start(ctx)
				return bot.Qr.QueueStarted

			bot.panel.added(self.qc)
			return bot.Qr.Success
		else:
			return bot.Qr.Duplicate

	def is_added(self, member):
		return member in self.queue

	def pop_members(self, *members):
		ids = [m.id for m in members]
		members = [member for member in self.queue if member.id in ids]
		for m in members:
			self.queue.remove(m)
		self._prune_roles()
		return members

	async def start(self, ctx):
		if len(self.queue) < 2:
			raise bot.Exc.PubobotException(self.qc.gt("Not enough players to start the queue."))

		players = list(self.queue)
		roles = self._roles_cfg(players)   # before queue_started takes the players out of the queues
		dm_text = self.cfg.start_direct_msg or self.qc.gt("**{queue}** pickup has started @ {channel}!")
		await self.qc.queue_started(
			ctx,
			members=players,
			message=dm_text.format_map(SafeTemplateDict(
				queue=self.name,
				channel=ctx.channel.mention,
				server=self.server_text
			))
		)
		if self.cfg.team_size:
			team_size = min(int(self.cfg.size / 2), int(self.cfg.team_size))
		else:
			team_size = int(self.cfg.size / 2)

		await bot.Match.new(ctx, self, players, team_size=team_size, **self._match_cfg(), **roles)

	async def split(self, ctx, group_size: int = None, sort_by_rating: bool = False):
		group_size = group_size or len(self.queue)//2

		if len(self.queue) < group_size or group_size < 2:
			raise bot.Exc.PubobotException(self.qc.gt("Not enough players to start the queue."))

		if sort_by_rating:
			ratings = {p['user_id']: p['rating'] for p in await ctx.qc.rating.get_players((p.id for p in self.queue))}
			self.queue = sorted(self.queue, key=lambda p: ratings[p.id], reverse=True)

		groups = [self.queue[i-group_size:i] for i in range(group_size, len(self.queue)+1, group_size)]
		roles = [self._roles_cfg(group) for group in groups]   # before queue_started takes the players out
		for group, group_roles in zip(groups, roles):
			dm_text = self.cfg.start_direct_msg or self.qc.gt("**{queue}** pickup has started @ {channel}!")
			await self.qc.queue_started(
				ctx,
				members=group,
				message=dm_text.format_map(SafeTemplateDict(
					queue=self.name,
					channel=ctx.channel.mention,
					server=self.server_text
				))
			)

			await bot.Match.new(ctx, self, group, team_size=group_size//2, **self._match_cfg(), **group_roles)

	async def fake_ranked_match(self, ctx, winners, losers, draw=False):
		if not self.cfg.ranked:
			raise bot.Exc.ValueError("Specified queue is not ranked.")

		await bot.Match.fake_ranked_match(
			ctx, self, self.qc, winners, losers, draw=draw,
			team_names=self.cfg.team_names.split(" ") if self.cfg.team_names else None,
		)

	async def revert(self, ctx, not_ready, ready, roles=None):
		""" roles: the match's player_roles, so players who go back to the queue keep the role they had. """
		old_players = list(self.queue)
		known = {**{int(uid): r for uid, r in (roles or {}).items()}, **self.roles}
		self.roles = dict(known)
		self.queue = list(ready)
		if self.cfg.autostart:
			while len(self.queue) < self.cfg.size and len(old_players):
				self.queue.append(old_players.pop(0))
			if len(self.queue) >= self.cfg.size:
				await self.start(ctx)
				self.queue = list(old_players)
			else:
				for p in ready:
					await self.qc.update_expire(p)
		else:
			self.queue = list(ready) + old_players
			for p in ready:
				await self.qc.update_expire(p)

		self.roles = known   # a start above pruned the roles of the players left waiting
		self._prune_roles()
		await ctx.notice(self.qc.topic)
		if self not in bot.active_queues and self.length:
			bot.active_queues.append(self)
