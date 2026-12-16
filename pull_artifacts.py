import argparse, getpass, os, socket, stat
import paramiko

FILES = ["policy.zip", "vecnorm.pkl", "policy.json", "obs_names.json", "human.json", "human_styles.json"]
DIRS = ["human", "human_bot"]

ap = argparse.ArgumentParser()
ap.add_argument("remote", nargs="?", default=os.environ.get("SKRAP_REMOTE_DIR"), help="user@host:dir (a path to a file inside the dir, e.g. .../policy.json, also works)")
ap.add_argument("--dest", default=os.path.dirname(os.path.abspath(__file__)), help="local folder (default: this repo)")
a = ap.parse_args()
if not a.remote: ap.error("give user@host:dir (or set SKRAP_REMOTE_DIR)")
ruser, _, rest = a.remote.partition("@"); rhost, _, rdir = rest.partition(":")
rdir = rdir.replace("\\", "/").rstrip("/")
if os.path.splitext(rdir)[1]: rdir = rdir.rsplit("/", 1)[0]

c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(socket.getaddrinfo(rhost, 22, socket.AF_INET)[0][4][0], username=ruser,
          password=getpass.getpass(f"SSH password for {ruser}@{rhost}: "), timeout=10)
sftp = c.open_sftp()


def get(rpath, lpath, size):
    if os.path.exists(lpath) and os.path.getsize(lpath) == size and os.path.getmtime(lpath) >= sftp.stat(rpath).st_mtime: return False
    os.makedirs(os.path.dirname(lpath), exist_ok=True)
    sftp.get(rpath, lpath + ".part"); os.replace(lpath + ".part", lpath)
    return True


def pull(rpath, lpath):
    try: st = sftp.stat(rpath)
    except IOError: print("missing", rpath); return
    if stat.S_ISDIR(st.st_mode):
        for e in sftp.listdir_attr(rpath):
            if not stat.S_ISDIR(e.st_mode): pull(f"{rpath}/{e.filename}", os.path.join(lpath, e.filename))
        return
    print(("downloaded " if get(rpath, lpath, st.st_size) else "up to date ") + rpath)


try:
    for n in FILES + DIRS: pull(f"{rdir}/{n}", os.path.join(a.dest, n))
finally:
    sftp.close(); c.close()
