"""
Update check: every 4 hours FragQ reads the version file on GitHub's main branch (every release bumps it) and
compares it with its own. The running container has no git checkout, so this reads the repository over HTTPS:
one GET of a few bytes, with a "FragQ/<version>" user agent and nothing else. UPDATE_CHECK=false turns it off.
The web panel's bell (bot owner only) turns yellow when a newer version is out.
"""
import asyncio
import re
import time

import aiohttp

from core.config import cfg, __version__
from core.console import log

INTERVAL = 4 * 3600      # between checks
FIRST_DELAY = 60         # after start, so it doesn't slow the start-up
RETRY = 30 * 60          # after a failed check
MANUAL_GAP = 30          # seconds between two "Check now" presses
REPO_URL = "https://github.com/D00MSDAYDEVICE/fragq"

state = dict(latest=None, checked_at=None, error=None, next_at=time.time() + FIRST_DELAY)
_task = None


def _parse(v):
	m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (v or "").strip())
	return tuple(int(x) for x in m.groups()) if m else None


def available():
	latest, current = _parse(state["latest"]), _parse(__version__)
	return bool(latest and current and latest > current)


async def check():
	""" Read the latest version now. Never raises: a failure is kept in state["error"]. """
	now = time.time()
	try:
		async with aiohttp.ClientSession(
				timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": f"FragQ/{__version__}"}) as session:
			async with session.get(cfg.UPDATE_CHECK_URL) as r:
				if r.status != 200:
					raise ValueError(f"GitHub answered HTTP {r.status}")
				text = (await r.text())[:64].strip()
		if not _parse(text):
			raise ValueError(f"unexpected version file: {text[:20]!r}")
	except Exception as e:
		error = str(e) or e.__class__.__name__
		if error != state["error"]:  # once per new problem, not every retry
			log.info(f"Update check failed: {error}. Trying again in {RETRY // 60} minutes.")
		state.update(error=error, checked_at=now, next_at=now + RETRY)
		return
	new = text != state["latest"]
	state.update(latest=text, checked_at=now, error=None, next_at=now + INTERVAL)
	if new and available():
		log.info(f"FragQ {text} is available (this is {__version__}). See {REPO_URL}/blob/main/CHANGELOG.md")


async def think(frame_time):
	global _task
	if not cfg.UPDATE_CHECK or frame_time < state["next_at"] or (_task and not _task.done()):
		return
	state["next_at"] = frame_time + INTERVAL  # check() sets the real next time
	_task = asyncio.create_task(check())


async def check_now():
	""" The bell's "Check now": a fresh check, at most every MANUAL_GAP seconds. """
	if cfg.UPDATE_CHECK and (_task is None or _task.done()) and time.time() - (state["checked_at"] or 0) >= MANUAL_GAP:
		await check()
	elif _task and not _task.done():
		await asyncio.shield(_task)
	return info()


def info():
	return dict(
		enabled=cfg.UPDATE_CHECK,
		current=__version__,
		latest=state["latest"],
		available=available(),
		checked_at=int(state["checked_at"]) if state["checked_at"] else None,
		next_at=int(state["next_at"]) if cfg.UPDATE_CHECK else None,
		error=state["error"],
		changelog=f"{REPO_URL}/blob/main/CHANGELOG.md",
		releases=f"{REPO_URL}/releases",
	)
