# -*- coding: utf-8 -*-
import sys
import os
import datetime
from collections import deque
from threading import Thread
from multiprocessing import Queue

from core.config import cfg, data_path

# An interactive console is only started when attached to a terminal
# (`docker attach` / running by hand). Under docker compose stdin is closed.
INTERACTIVE = sys.stdin is not None and sys.stdin.isatty()

if INTERACTIVE:
	import rlcompleter  # noqa: F401 - this does python autocomplete by tab
	try:
		import readline
	except ModuleNotFoundError:  # windows support
		import pyreadline as readline
else:
	readline = None

LogLevelToInt = {
	'CHAT': 0,
	'DEBUG': 1,
	'COMMANDS': 2,
	'INFO': 3,
	'ERRORS': 4,
	'NOTHING': 5
}


LEVEL_COLOURS = {'WARN': "\033[33m", 'ERROR': "\033[31m"}  # in a terminal; the web panel colours them itself


class Log:
	""" Writes to fragq.log in LOG_DIR. At LOG_FILE_SIZE it becomes fragq.log.1 (older ones move up to .2, the
	oldest is dropped) and a new fragq.log starts, so at most LOG_FILES files are kept. Restarts append. """

	LOG_NAME = "fragq.log"
	LOG_FILES = 3
	LOG_FILE_SIZE = 2 * 1024 * 1024

	def __init__(self):
		self.loglevel = LogLevelToInt.get(cfg.LOG_LEVEL, 3)
		self.recent = deque(maxlen=500)  # shown in the web interface
		fallback = None
		try:
			self._open(cfg.LOG_DIR or data_path("logs"), 'a')
		except OSError as e:
			if not cfg.LOG_DIR:
				raise
			# LOG_DIR isn't writable (a host folder owned by another user, say): keep logging in the data folder.
			fallback = f"Can't write log files to {cfg.LOG_DIR} ({e.strerror}), writing them to {data_path('logs')} instead."
			self._open(data_path("logs"), 'a')
		if fallback:
			self.warning(fallback)

	def _open(self, folder, mode):
		os.makedirs(folder, exist_ok=True)
		self.path = os.path.join(folder, self.LOG_NAME)
		self.file = open(self.path, mode, encoding='utf-8', newline='\n')  # LF on Windows too, so the size adds up
		self.size = os.path.getsize(self.path)

	def _rotate(self):
		self.file.close()
		try:
			for i in range(self.LOG_FILES - 1, 0, -1):  # fragq.log.1 -> .2, then fragq.log -> .1
				older = self.path if i == 1 else f"{self.path}.{i - 1}"
				if os.path.exists(older):
					os.replace(older, f"{self.path}.{i}")
		except OSError:
			pass  # can't rename: start fragq.log over instead
		self._open(os.path.dirname(self.path), 'w')

	@staticmethod
	def display(string, colour=None):
		# Have to do this encoding/decoding because python fails to encode some symbols by default
		encoding = sys.stdout.encoding or 'utf-8'
		string = string.encode(encoding, 'ignore').decode(encoding)
		if colour and sys.stdout.isatty():
			string = colour + string + "\033[0m"

		if readline is not None:
			# Save user input line, print string and then user input line
			line_buffer = readline.get_line_buffer()
			sys.stdout.write("\r\n\033[F\033[K" + string + '\r\n>' + line_buffer)
		else:
			sys.stdout.write(string + "\n")
		sys.stdout.flush()

	def log(self, data, log_level):
		string = "{}|{}> {}".format(
			datetime.datetime.now().strftime("%d.%m.%Y (%H:%M:%S)"),
			log_level,
			str(data))
		self.display(string, LEVEL_COLOURS.get(log_level))
		self.recent.append(string)
		line = string + '\n'
		size = len(line.encode('utf-8'))
		if self.size and self.size + size > self.LOG_FILE_SIZE:
			self._rotate()
		self.file.write(line)
		self.file.flush()
		self.size += size

	def close(self):
		self.file.close()

	def chat(self, data):
		if self.loglevel <= 0:
			self.log(data, 'CHAT')

	def debug(self, data):
		if self.loglevel <= 1:
			self.log(data, 'DEBUG')

	def command(self, data):
		if self.loglevel <= 2:
			self.log(data, 'COMMANDS')

	def info(self, data):
		if self.loglevel <= 3:
			self.log(data, 'INFO')

	def warning(self, data):
		""" Advice that goes with an error (shown in yellow, at the same log level as errors). """
		if self.loglevel <= 4:
			self.log(data, 'WARN')

	def error(self, data):
		if self.loglevel <= 4:
			self.log(data, 'ERROR')


def user_input():
	readline.parse_and_bind("tab: complete")
	while 1:
		try:
			input_cmd = input('>')
		except EOFError:
			return
		user_input_queue.put(input_cmd)


def terminate():
	global alive
	alive = False


alive = True
log = Log()
user_input_queue = Queue()

# Init user console
if INTERACTIVE:
	thread = Thread(target=user_input, name="user_input")
	thread.daemon = True
	thread.start()
