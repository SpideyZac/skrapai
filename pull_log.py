import argparse, getpass, os, socket
import paramiko

ap = argparse.ArgumentParser()
ap.add_argument("remote", nargs="?", default=os.environ.get("SKRAP_REMOTE_LOG_SRC"), help="user@host:path")
ap.add_argument("--tail", type=int, default=40)
a = ap.parse_args()
if not a.remote: ap.error("give user@host:path (or set SKRAP_REMOTE_LOG_SRC)")
ruser, _, rest = a.remote.partition("@"); rhost, _, rpath = rest.partition(":")
dest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "train.remote.log")

c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(socket.getaddrinfo(rhost, 22, socket.AF_INET)[0][4][0], username=ruser,
          password=getpass.getpass(f"SSH password for {ruser}@{rhost}: "), timeout=10)
try:
    sftp = c.open_sftp(); sftp.get(rpath, dest); sftp.close()
finally:
    c.close()
with open(dest, errors="replace") as f:
    print("".join(f.readlines()[-a.tail:]), end="")
