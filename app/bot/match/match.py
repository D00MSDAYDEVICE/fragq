# -*- coding: utf-8 -*-
from time import time
from itertools import combinations
import random
from nextcord import DiscordException

import bot
from core.utils import find, get, iter_to_dict, join_and, get_nick
from core.console import log
from core.client import dc

from .check_in import CheckIn
from .draft import Draft
from .embeds import Embeds


class Match:

	INIT = 0
	CHECK_IN = 1
	DRAFT = 2
	WAITING_REPORT = 3

	TEAM_EMOJIS = [
		":fox:", ":wolf:", ":dog:", ":bear:", ":panda_face:", ":tiger:", ":lion:", ":pig:", ":octopus:", ":boar:",
		":scorpion:", ":crab:", ":eagle:", ":shark:", ":bat:", ":rhino:", ":dragon_face:", ":deer:"
	]

	default_cfg = dict(
		teams=None, team_names=['Alpha', 'Beta'], team_emojis=None, ranked=False,
		team_size=1, pick_captains="no captains", captains_role_id=None, pick_teams="draft",
		pick_order=None, maps=[], vote_maps=0, map_count=0, check_in_timeout=0,
		check_in_discard=True, check_in_discard_immediately=True, match_lifetime=3*60*60, start_msg=None, server=None,
		show_streamers=True, hold_time=0, series_length=1, slipgate_game_type=None, slipgate_balance=False,
		slipgate_ladder="standard", player_roles={}, role_list=[]
	)

	class Team(list):
		""" Team is basically a set of member objects, but we need it ordered so list is used """

		def __init__(self, name=None, emoji=None, players=None, idx=-1):
			super().__init__(players or [])
			self.name = name
			self.emoji = emoji
			self.draw_flag = False  # 1 - wants draw; 2 - wants cancel
			self.idx = idx

		def set(self, players):
			self.clear()
			self.extend(players)

		def add(self, p):
			if p not in self:
				self.append(p)

		def rem(self, p):
			if p in self:
				self.remove(p)

	@classmethod
	async def new(cls, ctx, queue, players, **kwargs):
		# Ranked: players new to the channel's ratings may start at their Slipgate rating (bot.slipgate)
		if kwargs.get('ranked') and kwargs.get('pick_teams') != 'no teams':
			await bot.slipgate.seed_ratings(ctx.qc, players, kwargs.get('slipgate_game_type'), kwargs.get('slipgate_ladder'))
		# Create the Match object
		ratings = {p['user_id']: p['rating'] for p in await ctx.qc.rating.get_players((p.id for p in players))}
		match_id = await bot.stats.next_match()
		match = cls(match_id, queue, ctx.qc, players, ratings, **kwargs)
		# Prepare the Match object
		match.maps = match.random_maps(match.cfg['maps'], match.cfg['map_count'], queue.last_maps)
		match.init_captains(match.cfg['pick_captains'], match.cfg['captains_role_id'])
		match.balance = await bot.slipgate.balance_match(match)
		match.init_teams(match.cfg['pick_teams'])
		if match.ranked or match.held:
			match.states.append(match.WAITING_REPORT)
		bot.active_matches.append(match)
		await bot.queuegen.match_started(match)

	@classmethod
	async def fake_ranked_match(cls, ctx, queue, qc, winners, losers, draw=False, **kwargs):
		players = winners + losers
		if len(set(players)) != len(players):
			raise bot.Exc.ValueError("Players list can not contains duplicates.")
		ratings = {p['user_id']: p['rating'] for p in await qc.rating.get_players((p.id for p in players))}
		match_id = await bot.stats.next_match()
		match = cls(match_id, queue, qc, players, ratings, pick_teams="premade", **kwargs)
		match.teams[0].set(winners)
		match.teams[1].set(losers)
		if draw:
			match.winner = None
		else:
			match.winner = 0
			match.scores[match.winner] = 1
		await bot.stats.register_match_ranked(ctx, match)

	def serialize(self):
		return dict(
			match_id=self.id,
			queue_id=self.queue.id,
			channel_id=self.queue.qc.id,
			cfg=self.cfg,
			players=[p.id for p in self.players if p],
			teams=[[p.id for p in team if p] for team in self.teams],
			maps=self.maps,
			state=self.state,
			states=self.states,
			ready_players=[p.id for p in self.check_in.ready_players if p],
			hold_until=self.hold_until,
			balance=self.balance
		)

	@classmethod
	async def from_json(cls, data):
		if (qc := bot.queue_channels.get(data['channel_id'])) is None:
			raise bot.Exc.ValueError('QueueChannel not found.')
		if (queue := get(qc.queues, id=data['queue_id'])) is None:
			raise bot.Exc.ValueError('Queue not found.')
		if (guild := dc.get_guild(qc.guild_id)) is None:
			raise bot.Exc.ValueError('Guild not found.')

		data['players'] = [guild.get_member(user_id) for user_id in data['players']]
		if None in data['players']:
			raise bot.Exc.ValueError(f"Error fetching guild members.")

		# Fill data with discord objects
		for i in range(len(data['teams'])):
			data['teams'][i] = [get(data['players'], id=user_id) for user_id in data['teams'][i]]
		data['ready_players'] = [get(data['players'], id=user_id) for user_id in data['ready_players']]

		# Create the Match object
		ratings = {p['user_id']: p['rating'] for p in await qc.rating.get_players((p.id for p in data['players']))}
		match_id = await bot.stats.next_match()
		match = cls(match_id, queue, qc, data['players'], ratings, **data['cfg'])

		# Set state data
		for i in range(len(match.teams)):
			match.teams[i].set(data['teams'][i])
		match.check_in.ready_players = set(data['ready_players'])
		match.maps = data['maps']
		match.state = data['state']
		match.states = data['states']
		match.hold_until = data.get('hold_until')
		match.balance = data.get('balance')
		bot.series.match_renumbered(queue, data['match_id'], match.id)
		if match.state == match.CHECK_IN:
			ctx = bot.SystemContext(qc)
			await match.check_in.start(ctx)  # Spawn a new check_in message

		bot.active_matches.append(match)

	def __init__(self, match_id, queue, qc, players, ratings, **cfg):

		# Set parent objects and shorthands
		self.queue = queue
		self.qc = qc
		self.gt = qc.gt

		# Set configuration variables
		cfg = {k: v for k, v in cfg.items() if v is not None}  # filter kwargs for notnull values
		self.cfg = self.default_cfg.copy()
		self.cfg.update(cfg)

		# Set working objects
		self.id = match_id
		self.ranked = self.cfg['ranked'] and self.cfg['pick_teams'] != 'no teams'
		# An unranked match normally ends as soon as it starts. Held, it stays in progress (players can't add
		# elsewhere) until its result comes in, the hold time is up, or its series ends (bot.series).
		self.held = not self.ranked and bool(self.cfg['hold_time'] or (self.cfg['series_length'] or 1) > 1)
		self.hold_until = None
		self.balance = None  # how the teams were balanced, when the queue balances with Slipgate (bot.slipgate)
		self.players = list(players)
		self.ratings = ratings
		self.winner = None
		self.scores = [0, 0]

		team_names = self.cfg['team_names']
		team_emojis = self.cfg['team_emojis'] or random.sample(self.TEAM_EMOJIS, 2)
		self.teams = [
			self.Team(name=team_names[0], emoji=team_emojis[0], idx=0),
			self.Team(name=team_names[1], emoji=team_emojis[1], idx=1),
			self.Team(name="unpicked", emoji="📋", idx=-1)
		]

		self.captains = []
		self.states = []
		self.maps = []
		self.lifetime = self.cfg['match_lifetime']
		self.start_time = int(time())
		self.state = self.INIT

		# Init self sections
		self.check_in = CheckIn(self, self.cfg['check_in_timeout'])
		self.draft = Draft(self, self.cfg['pick_order'], self.cfg['captains_role_id'])
		self.embeds = Embeds(self)

	@staticmethod
	def random_maps(maps, map_count, last_maps=None):
		for last_map in (last_maps or [])[::-1]:
			if last_map in maps and map_count < len(maps):
				maps.remove(last_map)

		return random.sample(maps, min(map_count, len(maps)))

	# ---- player roles (the queue's Roles tab), as they were when the match started

	def role_of(self, p):
		return self.cfg['player_roles'].get(str(p.id))

	def role_tag(self, p):
		""" ' 🎯' or ' *Sniper*' after a player's name, or ''. """
		name = self.role_of(p)
		if not name:
			return ""
		role = next((r for r in self.cfg['role_list'] if r['name'] == name), None)
		return f" {role['emoji']}" if role and role.get('emoji') else f" *{name}*"

	def role_imbalance(self, team):
		""" How unevenly a candidate first team splits the roles: 0 when every role is split evenly. """
		if not self.cfg['player_roles']:
			return 0
		total, mine = {}, {}
		for p in self.players:
			if r := self.role_of(p):
				total[r] = total.get(r, 0) + 1
		for p in team:
			if r := self.role_of(p):
				mine[r] = mine.get(r, 0) + 1
		return sum(abs(2 * mine.get(r, 0) - n) for r, n in total.items())

	def deal_by_role(self, players):
		"""
		Random teams that split each role evenly: players are grouped by role (no role is a group too), shuffled,
		and dealt to the two teams in turn, carrying on from the team whose turn it is.
		"""
		groups = {}
		for p in random.sample(players, len(players)):
			groups.setdefault(self.role_of(p), []).append(p)
		order = [g for r, g in groups.items() if r] + ([groups[None]] if None in groups else [])
		teams, turn = ([], []), random.randrange(2)
		for group in order:
			for p in group:
				teams[turn].append(p)
				turn = 1 - turn
		return teams

	def sort_players(self, players):
		""" sort given list of members by captains role and rating """
		return sorted(
			players,
			key=lambda p: [self.cfg['captains_role_id'] in [role.id for role in p.roles], self.ratings[p.id]],
			reverse=True
		)

	def init_captains(self, pick_captains, captains_role_id):
		if pick_captains == "by role and rating":
			self.captains = self.sort_players(self.players)[:2]
		elif pick_captains == "fair pairs":
			candidates = sorted(self.players, key=lambda p: [self.ratings[p.id]], reverse=True)
			i = random.randrange(len(candidates) - 1)
			self.captains = [candidates[i], candidates[i + 1]]
		elif pick_captains == "random":
			self.captains = random.sample(self.players, 2)
		elif pick_captains == "random with role preference":
			rand = random.sample(self.players, len(self.players))
			self.captains = sorted(
				rand, key=lambda p: self.cfg['captains_role_id'] in [role.id for role in p.roles], reverse=True
			)[:2]

	def init_teams(self, pick_teams):
		if pick_teams == "draft":
			self.teams[0].set(self.captains[:1])
			self.teams[1].set(self.captains[1:])
			self.teams[2].set([p for p in self.players if p not in self.captains])
		elif pick_teams == "matchmaking" and self.balance and self.balance.get("source") == "slipgate":
			by_id = {p.id: p for p in self.players}
			for team, ids in zip(self.teams[:2], self.balance["teams"]):
				team.set(self.sort_players([by_id[uid] for uid in ids]))
			self.teams[2].set([p for p in self.players if p not in [*self.teams[0], *self.teams[1]]])
		elif pick_teams == "matchmaking":
			team_len = min(self.cfg['team_size'], int(len(self.players)/2))
			best_rating = sum(self.ratings.values())/2
			best_team = min(   # roles split as evenly as they can be first, then the closest ratings
				combinations(self.players, team_len),
				key=lambda team: (self.role_imbalance(team), abs(sum([self.ratings[m.id] for m in team])-best_rating))
			)
			self.teams[0].set(self.sort_players(
				best_team[:self.cfg['team_size']]
			))
			self.teams[1].set(self.sort_players(
				[p for p in self.players if p not in best_team][:self.cfg['team_size']]
			))
			self.teams[2].set([p for p in self.players if p not in [*self.teams[0], *self.teams[1]]])
		elif pick_teams == "premade" and self.cfg.get('teams'):
			# fixed teams (a QueueGen event): [[user ids], [user ids]]
			by_id = {p.id: p for p in self.players}
			for team, ids in zip(self.teams[:2], self.cfg['teams']):
				team.set([by_id[uid] for uid in ids if uid in by_id])
			self.teams[2].set([p for p in self.players if p not in [*self.teams[0], *self.teams[1]]])
		elif pick_teams == "random teams" and self.cfg['player_roles']:
			first, second = sorted(self.deal_by_role(self.players), key=len)   # the second team gets an odd player
			self.teams[0].set(first[:self.cfg['team_size']])
			self.teams[1].set(second[:self.cfg['team_size']])
			self.teams[2].set([p for p in self.players if p not in [*self.teams[0], *self.teams[1]]])
		elif pick_teams == "random teams":
			self.teams[0].set(random.sample(self.players, min(len(self.players)//2, self.cfg['team_size'])))
			self.teams[1].set([p for p in self.players if p not in self.teams[0]][:self.cfg['team_size']])
			self.teams[2].set([p for p in self.players if p not in [*self.teams[0], *self.teams[1]]])

	async def think(self, frame_time):
		if self.state == self.INIT:
			await self.next_state(bot.SystemContext(self.qc))

		elif self.state == self.CHECK_IN:
			await self.check_in.think(frame_time)

		elif self.held and self.state == self.WAITING_REPORT:
			if bot.series.for_match(self):
				pass   # it ends with its series, which has its own timeout
			elif self.hold_until and frame_time >= self.hold_until:
				await self.end_hold(bot.SystemContext(self.qc), self.gt("hold time is up"))
			elif not self.hold_until:
				await self.end_hold(bot.SystemContext(self.qc), self.gt("series over"))

		elif frame_time > self.lifetime + max(self.start_time, bot.series.last_activity(self) or 0):
			ctx = bot.SystemContext(self.qc)
			try:
				await ctx.error(self.gt("Match {queue} ({id}) has timed out.").format(
					queue=self.queue.name,
					id=self.id
				))
			except DiscordException:
				pass
			await self.cancel(ctx)

	async def next_state(self, ctx):
		if len(self.states):
			self.state = self.states.pop(0)
			if self.state == self.CHECK_IN:
				await self.check_in.start(ctx)
			elif self.state == self.DRAFT:
				await self.draft.start(ctx)
			elif self.state == self.WAITING_REPORT:
				await self.start_waiting_report(ctx)
		else:
			if self.state != self.WAITING_REPORT:
				await self.final_message(ctx)
			await self.finish_match(ctx)

	def rank_str(self, member):
		return self.queue.qc.rating_rank(self.ratings[member.id])['rank']

	async def start_waiting_report(self, ctx):
		if self.held and self.cfg['hold_time']:
			self.hold_until = int(time()) + int(self.cfg['hold_time'])
		# remove never picked players from the match
		if len(self.teams[2]):
			for p in self.teams[2]:
				self.players.remove(p)
			await ctx.notice(self.gt("{players} were removed from the match.").format(
				players=join_and([m.mention for m in self.teams[2]])
			))
			unpicked = list(self.teams[2])
			self.teams[2].clear()
			await self.final_message(ctx)
			await self.queue.revert(ctx, [], unpicked, roles=self.cfg['player_roles'])
		else:
			await self.final_message(ctx)

	async def report_loss(self, ctx, member, draw_flag):
		if self.state != self.WAITING_REPORT:
			raise bot.Exc.MatchStateError(self.gt("The match must be on the waiting report stage."))

		if self.held:
			await self.report_held(ctx, member, draw_flag)
			return

		team = find(lambda team: member in team[:1], self.teams[:2])
		if team is None:
			raise bot.Exc.PermissionError(self.gt("You must be a team captain to report a loss or draw."))

		enemy_team = self.teams[1-team.idx]
		if draw_flag and not enemy_team.draw_flag == draw_flag:
			team.draw_flag = draw_flag
			await ctx.notice(
				self.gt(
					"{self} is calling a draw, waiting for {enemy} to type `/report draw`." if draw_flag == 1 else
					"{self} offers to cancel the match, waiting for {enemy} to type `/report abort`."
				).format(
					self=member.mention,
					enemy=enemy_team[0].mention,
				)
			)
			return

		if draw_flag == 2:
			await self.cancel(ctx)
			return

		elif draw_flag == 1:
			self.winner = None
		else:
			self.winner = enemy_team.idx
			self.scores[self.winner] = 1
		await self.finish_match(ctx)

	async def report_held(self, ctx, member, draw_flag):
		""" /report in a held unranked match: any of its players ends it (nothing is rated). """
		if member not in self.players:
			raise bot.Exc.PermissionError(self.gt("Only the match's players can end it."))
		if bot.series.for_match(self):
			raise bot.Exc.PermissionError(self.gt(
				"This match is playing a series: it ends after the last game. A moderator can end it with /endseries."
			))
		if draw_flag == 2:
			await self.cancel(ctx)
			return
		team = find(lambda t: member in t, self.teams[:2])
		self.winner = None if draw_flag or team is None else 1 - team.idx
		if self.winner is not None:
			self.scores[self.winner] = 1
		await self.end_hold(ctx, self.gt("reported by {player}").format(player=get_nick(member)))

	async def end_hold(self, ctx, why):
		""" A held unranked match is over: its players can add again. """
		try:
			await ctx.notice(self.gt("Match {queue} ({id}) is over ({why}). Its players can add again.").format(
				queue=self.queue.name, id=self.id, why=why
			))
		except DiscordException:
			pass
		await self.finish_match(ctx)

	async def report_win(self, ctx, team_name, draw=False):  # version for admins/mods
		if self.state != self.WAITING_REPORT:
			raise bot.Exc.MatchStateError(self.gt("The match must be on the waiting report stage."))

		if draw:
			self.winner = None
		elif team_name and (team := find(lambda t: t.name.lower() == team_name.lower(), self.teams[:2])) is not None:
			self.winner = team.idx
			self.scores[self.winner] = 1
		else:
			raise bot.Exc.SyntaxError(self.gt("Specified team name not found."))

		await self.finish_match(ctx)

	async def report_scores(self, ctx, scores):
		if self.state != self.WAITING_REPORT:
			raise bot.Exc.MatchStateError(self.gt("The match must be on the waiting report stage."))

		if scores[0] > scores[1]:
			self.winner = 0
		elif scores[1] > scores[0]:
			self.winner = 1
		else:
			self.winner = None

		self.scores = scores
		await self.finish_match(ctx)

	async def print_rating_results(self, ctx, before, after):
		msg = "```markdown\n"
		msg += f"{self.queue.name.capitalize()}({self.id}) results\n"
		msg += "-------------"

		if self.winner is not None:
			winners, losers = self.teams[self.winner], self.teams[abs(self.winner-1)]
		else:
			winners, losers = self.teams[:2]

		if len(winners) == 1 and len(losers) == 1:
			p = winners[0]
			msg += f"\n1. {get_nick(p)} {before[p.id]['rating']} ⟼ {after[p.id]['rating']}"
			p = losers[0]
			msg += f"\n2. {get_nick(p)} {before[p.id]['rating']} ⟼ {after[p.id]['rating']}"
		else:
			n = 0
			for team in (winners, losers):
				avg_bf = int(sum((before[p.id]['rating'] for p in team))/len(team))
				avg_af = int(sum((after[p.id]['rating'] for p in team))/len(team))
				msg += f"\n{n}. {team.name} {avg_bf} ⟼ {avg_af}\n"
				msg += "\n".join(
					(f"> {get_nick(p)} {before[p.id]['rating']} ⟼ {after[p.id]['rating']}" for p in team)
				)
				n += 1
		msg += "```"
		await ctx.notice(msg)

	async def final_message(self, ctx, ping=True):
		#  Embed message with teams
		try:
			if self.qc.cfg.match_embed_style == "classic":
				await ctx.notice(embed=self.embeds.final_message())
			else:
				# Mentions inside an embed don't notify anyone, so ping the players in the message text.
				content = " ".join(p.mention for p in self.players) if ping and self.qc.cfg.match_ping else None
				await ctx.notice(content=content, embed=self.embeds.final_message_modern())
		except DiscordException:
			pass
		bot.series.started(self)
		bot.panel.bump(self.qc)
		bot.voice.start(bot.voice.match_started(self))

	async def finish_match(self, ctx):
		bot.active_matches.remove(self)
		if self.state == self.WAITING_REPORT:  # reported or held; an unranked match ends as soon as it starts
			bot.voice.start(bot.voice.match_ended(self))
		if self.held:
			await bot.series.match_over(self)
		self.queue.last_maps += self.maps
		self.queue.last_maps = self.queue.last_maps[-len(self.maps)*self.queue.cfg.map_cooldown:]

		if self.ranked:
			await bot.stats.register_match_ranked(ctx, self)
		else:
			await bot.stats.register_match_unranked(ctx, self)
		await bot.queuegen.match_done(self, reported=True)

	def print(self):
		return f"> *({self.id})* **{self.queue.name}** | `{join_and([get_nick(p) for p in self.players])}`"

	async def cancel(self, ctx):
		if self.check_in.message and self.check_in.message.id in bot.waiting_reactions.keys():
			bot.waiting_reactions.pop(self.check_in.message.id)
		try:
			await ctx.notice(
				self.gt("{players} your match has been canceled.").format(players=join_and([p.mention for p in self.players]))
			)
		except DiscordException:
			pass
		bot.active_matches.remove(self)
		if self.state == self.WAITING_REPORT:
			bot.voice.start(bot.voice.match_ended(self))
		await bot.series.match_over(self, canceled=True)
		await bot.queuegen.match_done(self, reported=False)
