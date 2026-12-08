# -*- coding: utf-8 -*-
from typing import Optional, List
import re
import emoji
import json
from nextcord import Guild

from core.database import db
from core.client import dc
from core.utils import format_emoji, parse_duration, seconds_to_str, valid_server_address
from core.console import log

FACTORY_VERSION = 1


class Variable:
	""" Variable base class """

	def __init__(
			self, name, default=None, display=None, description=None,
			notnull=False, on_change=None, verify=None, verify_message=None, section=None
	):
		self.name = name
		self.default = default
		self.display = display or name
		self.description = description
		self.notnull = notnull
		self.on_change = on_change
		self.verify_f = verify or (lambda x: True)
		self.verify_message = verify_message
		self.section = section

	async def validate(self, string: str, guild: Guild):
		""" Validate and return database-friendly object from received string """
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		return string

	async def wrap(self, value, guild: Guild):
		""" Return useful objects like role from role_id string etc """
		return value

	def readable(self, obj):
		""" returns string from a useful object"""
		return str(obj) if obj is not None else None

	def verify(self, obj) -> None:
		""" optional verification of generated object """
		if obj is not None and not self.verify_f(obj):
			raise(VerifyError(self.verify_message))

	def jsonify(self, obj):
		return obj


class FactoryTable:
	""" Database table representation that is passed to a CfgFactory object. """

	def __init__(self, name: str, p_key: str, f_key: Optional[str] = None):
		self.name = name
		self.p_key = p_key
		self.f_key = f_key

		keys = [dict(cname=p_key, ctype=db.types.int, notnull=True, autoincrement=True)]
		if f_key:
			keys.append(dict(cname=f_key, ctype=db.types.int))

		db.ensure_table(dict(
			tname=self.name,
			columns=[
				*keys,
				dict(cname='factory_version', ctype=db.types.int),
				dict(cname='cfg_name', ctype=db.types.str),
				dict(cname='cfg_info', ctype=db.types.text),
				dict(cname='cfg_data', ctype=db.types.dict)
			],
			primary_keys=[self.p_key]
		))

		db.loop.run_until_complete(self.ensure_versions())

	async def ensure_versions(self) -> None:
		""" Ensure all rows in the table have correct FACTORY_VERSION """
		if any((
			row['factory_version'] != FACTORY_VERSION
			for row in await db.select(['factory_version'], self.name)
		)):
			raise ValueError("Not all the existing table rows have the correct factory_version, please run `update_db.py` script.")

	async def get_next_p_key(self) -> int:
		""" Get next primary key value """

		data = await db.select_one([self.p_key], self.name, order_by=self.p_key, limit=1)
		return data.get(self.p_key)+1 if data else 0


class CfgFactory:
	""" ConfigFactory describes the config structure and manages creation/loading of its Config objects """

	def __init__(
			self, table: FactoryTable, name: str, variables: List[Variable],
			display: Optional[str] = None, icon: Optional[str] = "star.png", sections: Optional[List[str]] = None
	):
		self.table = table
		self.name = name
		self.display = display or name
		self.icon = icon
		self.sections = sections
		self.variables = {v.name: v for v in variables}
		self.blank = {v.name: v.default for v in self.variables.values()}

	async def spawn(self, guild: Guild, p_key: Optional[int] = None, f_key: Optional[int] = None):
		""" Load existing Config from db by given p_key if exists or spawn a new one """

		row = await db.select_one(['*'], self.table.name, {'cfg_name': self.name, self.table.p_key: p_key})
		if row:
			return await Config.load(self, row, guild)
		else:
			row = dict(factory_version=FACTORY_VERSION, cfg_name=self.name, cfg_info="{}", cfg_data=json.dumps(self.blank))
			if p_key:
				row[self.table.p_key] = p_key
			if f_key:
				row[self.table.f_key] = f_key
			this_p_key = await db.insert(self.table.name, row)
			row[self.table.p_key] = this_p_key

			return await Config.load(self, row, guild)

	async def select(self, guild: Guild, keys: List[dict]):
		""" Returns all Config objects from db by given keys """

		rows = await db.select(['*'], self.table.name, keys)
		return [await Config.load(self, row, guild) for row in rows]

	async def p_keys(self):
		""" Return all config p_keys related to this class """

		return [
			row[self.table.p_key]
			for row in await db.select([self.table.p_key], self.table.name, where={'cfg_name': self.name})
		]


class Config:

	@classmethod
	async def load(cls, cfg_factory: CfgFactory, row: dict, guild: Guild):
		self = Config(cfg_factory, row, guild)

		# Wrap database data into useful objects and update self attributes
		cfg_data = json.loads(row['cfg_data'])
		for var in self._factory.variables.values():
			try:
				value = cfg_data.get(var.name)
				if value is None and (var.name not in cfg_data or var.notnull):
					value = var.default  # missing, or empty where it can't be: the default
				obj = await var.wrap(value, guild)
			except Exception as e:
				log.error("Failed to wrap variable '{}': {}".format(var.name, str(e)))
				obj = await var.wrap(var.default, guild)
			setattr(self, var.name, obj)

		return self

	def _get_guild(self) -> Guild:
		if (guild := dc.get_guild(self._guild_id)) is None:
			raise ValueError(f"Guild with id {self._guild_id} for config {self.cfg_info} is not found.")
		return guild

	def __init__(self, cfg_factory: CfgFactory, row: dict, guild: Guild):
		self._guild_id = guild.id
		self._factory = cfg_factory
		self.cfg_info = json.loads(row.pop("cfg_info"))
		self.p_key = row.pop(cfg_factory.table.p_key)

	def role_error(self, key, obj, allow_role):
		"""
		Why `obj` (a wrapped value of variable `key`) can't be saved by someone limited by allow_role(role) -> bool,
		or None. Only roles that aren't in the current value are checked, so a role set earlier by an admin can stay.
		"""
		vo = self._factory.variables[key]
		had = {r.id for r in role_values(vo, getattr(self, key, None))}
		for role in role_values(vo, obj):
			if role.id not in had and not allow_role(role):
				return f"You can't choose @{role.name}: it is higher than your highest Discord role."
		return None

	async def update(self, data: dict, allow_role=None) -> None:
		""" allow_role(role) -> bool: refuse newly chosen Discord roles it rejects (see role_error). """
		guild = self._get_guild()

		objects = dict()
		# Validate data
		for key, value in data.items():
			if key not in self._factory.variables.keys():
				raise KeyError("Variable '{}' not found.".format(key))
			vo = self._factory.variables[key]
			data[key] = await vo.validate(value, guild)
			objects[key] = await vo.wrap(data[key], guild)
			vo.verify(objects[key])
			if allow_role and (err := self.role_error(key, objects[key], allow_role)):
				raise ValueError(err)

		# Update useful objects and push to database
		on_change_triggers = set()
		if len(data):
			for key, value in data.items():
				vo = self._factory.variables[key]
				setattr(self, key, objects[key])
				if vo.on_change:
					on_change_triggers.add(vo.on_change)
			await db.update(
				self._factory.table.name, {'cfg_data': json.dumps(self.jsonify())},
				{self._factory.table.p_key: self.p_key}
			)

		for f in on_change_triggers:
			f(self)

	def jsonify(self) -> dict:
		data = {key: value.jsonify(getattr(self, key)) for key, value in self._factory.variables.items()}
		return data

	def readable(self) -> dict:
		data = {key: value.readable(getattr(self, key)) for key, value in self._factory.variables.items()}
		return data

	async def set_info(self, d: dict):
		self.cfg_info = d
		await db.update(self._factory.table.name, {'cfg_info': json.dumps(d)}, {self._factory.table.p_key: self.p_key})

	async def delete(self):
		await db.delete(self._factory.table.name, {self._factory.table.p_key: self.p_key})


class StrVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.str


class EmojiVar(Variable):
	# Returns unicode emoji or a guild's custom emoji string

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.str

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		if re.match("^:[^ ]*:$", string):
			return format_emoji(string.strip(':'), guild) or emoji.emojize(string, language='alias')
		else:
			return string


class TextVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.text


class OptionVar(Variable):

	def __init__(self, name, options, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.str
		self.options = options

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		string = string.lower()
		for i in self.options:
			if i.lower() == string:
				return i
		raise ValueError('Specified value not in options list.')


class BoolVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		# 0 == False and 1 == True in python
		value = string.lower()
		if value in ['none', 'null']:
			if self.notnull and self.default is not None:
				return self.default  # an export or backup with an empty on/off switch takes the default
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		elif value in ['1', 'on', 'true']:
			return 1
		elif value in ['0', 'off', 'false']:
			return 0
		raise (ValueError('{} value must be set to 0 or 1 or None'.format(self.name)))

	def readable(self, obj):
		if obj is not None:
			return 'on' if obj else 'off'
		return None


class IntVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		return int(string)


class SliderVar(Variable):

	def __init__(self, name, min_val=0, max_val=100, unit="%", **kwargs):
		super().__init__(name, **kwargs)
		self.min_val = min_val
		self.max_val = max_val
		self.unit = unit
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		if self.min_val <= (num := int(string)) <= self.max_val:
			return num
		raise ValueError(f"{self.name} value must be between {self.min_val} and {self.max_val}.")


class RoleVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		mention = re.match('^<@&([0-9]+)>$', string)
		if mention:
			role_id = int(mention.group(1))
			if not guild.get_role(role_id):
				raise ValueError("Role '{}' not found on the dc guild.".format(string))

		else:
			try:
				role_id = next((role for role in guild.roles if role.name == string or str(role.id) == string)).id
			except StopIteration:
				raise ValueError("Role '{}' not found on the dc guild.".format(string))

		return role_id

	async def wrap(self, value, guild):
		if value:
			role = guild.get_role(value)
			if role:
				return role
			else:
				raise ValueError("Requested role for variable '{}' not found on the guild".format(self.name))

	def readable(self, obj):
		if obj:
			return obj.name
		else:
			return None

	def jsonify(self, obj):
		if obj:
			return obj.id
		return None


class MemberVar(Variable):

	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		mention = re.match("^<@[!]*([0-9]+)>$", string)
		if mention:
			user_id = int(mention.group(1))
			if not guild.get_member(user_id):
				raise ValueError("User '{}' not found on the guild.".format(string))

		else:
			string = string.lower()
			try:
				user_id = next((member for member in guild.members if
								(member.nick or member.name).lower() == string or str(member.id) == string
								))
			except StopIteration:
				raise ValueError("User '{}' not found on the guild.".format(string))

		return user_id

	async def wrap(self, value, guild):
		if value:
			member = guild.get_member(value)
			if member:
				return member
			else:
				raise ValueError("Requested user for variable '{}' not found on the guild.".format(self.name))

	def readable(self, obj):
		if obj:
			return obj.name + "#" + obj.discriminator
		else:
			return None

	def jsonify(self, obj):
		if obj:
			return obj.id
		return None


class TextChanVar(Variable):
	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		mention = re.match("^<#([0-9]+)>$", string)
		if mention:
			channel_id = int(mention.group(1))
			if not guild.get_channel(channel_id):
				raise ValueError("Channel '{}' not found on the dc guild.".format(string))

		else:
			try:
				channel_id = next((channel for channel in guild.channels if
					channel.name == string.lstrip('#') or str(channel.id) == string
				)).id
			except StopIteration:
				raise ValueError("Channel '{}' not found on the guild.".format(string))

		return channel_id

	async def wrap(self, value, guild):
		if value:
			channel = guild.get_channel(value)
			if channel:
				return channel
			else:
				raise ValueError("Requested channel for variable '{}' not found on the guild.".format(self.name))

	def readable(self, obj):
		if obj:
			return "#" + obj.name
		else:
			return None

	def jsonify(self, obj):
		if obj:
			return obj.id
		return None


class VoiceChanVar(TextChanVar):
	""" A voice channel: a mention, an id or a name (with or without #). """

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		mention = re.match("^<#([0-9]+)>$", string)
		key = mention.group(1) if mention else string.lstrip('#')
		channel = next((c for c in guild.voice_channels if str(c.id) == key or c.name == key), None)
		if channel is None:
			raise ValueError("Voice channel '{}' not found on the guild.".format(string))
		return channel.id


class DurationVar(Variable):
	def __init__(self, name, **kwargs):
		super().__init__(name, **kwargs)
		self.ctype = db.types.int

	async def validate(self, string, guild):
		if not string or string.lower() in ['none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None

		try:
			return parse_duration(string).total_seconds()
		except ValueError:
			raise ValueError("Invalid duration format.")

	async def wrap(self, value, guild):
		return value

	def readable(self, obj):
		if obj:
			#  return seconds_to_str(obj)
			hours, remainder = divmod(obj, 3600)
			minutes, seconds = divmod(remainder, 60)
			return '{:02}:{:02}:{:02}'.format(int(hours), int(minutes), int(seconds))
		else:
			return None


class VariableTable(Variable):

	def __init__(
			self, name, variables=[], blank=None, default=[], add_label=None, note=None, **kwargs):
		super().__init__(name, default=default, **kwargs)
		self.variables = {v.name: v for v in variables}
		self.blank = blank if blank else {i: None for i in self.variables.keys()}
		# Web editor only: the add button's label ("Add row" when not set), and text shown beside it.
		self.add_label = add_label
		self.note = note

	async def validate(self, data, guild):
		if type(data) == str:
			data = json.loads(data)
		elif type(data) != list:
			raise (ValueError('Value must be a a json string or a list.'))

		validated = []
		for row in data:
			if row.keys() != self.variables.keys():
				raise (ValueError(f"Incorrect columns for table {self.name}."))
			validated.append(
				{var_name: await self.variables[var_name].validate(value, guild) for var_name, value in row.items()}
			)
		return validated

	async def wrap(self, data, guild):
		wrapped = []
		for row in data:
			wrapped.append(
				{var_name: await self.variables[var_name].wrap(value, guild) for var_name, value in row.items()})
		return wrapped

	def readable(self, l):
		return [{var_name: self.variables[var_name].readable(value) for var_name, value in d.items()} for d in l]

	def readable_row(self, d):
		return {var_name: self.variables[var_name].readable(value) for var_name, value in d.items()}

	def verify(self, l):
		# Each column's verify() raises VerifyError and returns None: check every cell (all() stopped at the first).
		for d in l:
			for key, value in d.items():
				self.variables[key].verify(value)
		if l and not self.verify_f(l):   # checks across rows (unique names, a row limit...)
			raise VerifyError(self.verify_message)
		return True

	def jsonify(self, l):
		return [{var_name: self.variables[var_name].jsonify(value) for var_name, value in d.items()} for d in l]


class ServerVar(StrVar):
	""" A game server address, IP or host name and port (131.153.224.87:27970), stored trimmed. """

	async def validate(self, string, guild):
		if string is None or str(string).strip().lower() in ['', 'none', 'null']:
			if self.notnull:
				raise ValueError(f"{self.name} can't be null.")
			return None
		string = str(string).strip()
		if not valid_server_address(string):
			raise ValueError(f"'{string[:60]}' is not a server address: use IP:port, such as 131.153.224.87:27970.")
		return string


def role_values(vo, obj):
	""" The Discord roles in a wrapped value: a RoleVar's role, or the role cells of a table's rows. """
	if obj is None:
		return []
	if isinstance(vo, RoleVar):
		return [obj]
	if isinstance(vo, VariableTable):
		return [r for row in obj for k, col in vo.variables.items() for r in role_values(col, row.get(k))]
	return []


def role_limit(member, is_admin=False):
	"""
	allow_role for Config.update(): roles no higher than the member's highest Discord role. Discord admins
	(is_admin) may choose any role; no member (left the server): none at all.
	"""
	if is_admin:
		return lambda role: True
	if member is None:
		return lambda role: False
	return lambda role: role <= member.top_role


class Variables:
	StrVar = StrVar
	ServerVar = ServerVar
	EmojiVar = EmojiVar
	TextVar = TextVar
	OptionVar = OptionVar
	BoolVar = BoolVar
	IntVar = IntVar
	SliderVar = SliderVar
	RoleVar = RoleVar
	TextChanVar = TextChanVar
	VoiceChanVar = VoiceChanVar
	DurationVar = DurationVar
	VariableTable = VariableTable


class VerifyError(Exception):
	def __init__(self, message=None):
		self.message = message
