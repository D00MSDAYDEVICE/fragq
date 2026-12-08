#!/usr/bin/env python3
"""
Container entry point. Docker starts it as root so it can make the bind-mounted logs folder (LOG_DIR in .env,
/logs in the container) writable: Docker creates that folder as root when it doesn't exist yet. It then drops
to the unprivileged fragq user and replaces itself with FragQ.py, which keeps PID 1 so docker stop still
reaches the bot and it saves its state.
"""
import os
import pwd
import sys

USER = "fragq"


def main():
	if os.geteuid() == 0:
		user = pwd.getpwnam(USER)
		for folder in filter(None, (os.environ.get("DATA_DIR"), os.environ.get("LOG_DIR"))):
			try:
				os.makedirs(folder, exist_ok=True)
				os.chown(folder, user.pw_uid, user.pw_gid)  # the folder only; the files in it are FragQ's own
			except OSError as e:  # a read-only or network mount: FragQ falls back if it can't write there
				print(f"docker-start: can't prepare {folder}: {e.strerror}", flush=True)
		os.setgroups([])
		os.setgid(user.pw_gid)
		os.setuid(user.pw_uid)
		os.environ["HOME"] = user.pw_dir
	os.execv(sys.executable, [sys.executable, "FragQ.py"])


if __name__ == "__main__":
	main()
