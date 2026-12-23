"""Atomic PBX state and private, last-known-good recovery."""
import json
import fcntl
from contextlib import contextmanager
import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path

CONFIG = Path("/config")
BACKUP = Path("/data/bc-recovery")
CRITICAL = ("pbx.json", "secrets.json")


def atomic_text(path, text, mode=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise OSError("Refusing to overwrite symlink: " + str(path))
    oldmode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            os.fchmod(out.fileno(), oldmode if mode is None else mode)
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def valid(name, text):
    try:
        data = json.loads(text)
        if name == "pbx.json":
            return isinstance(data, dict) and isinstance(data.get("extensions"), list) and isinstance(data.get("routes"), dict)
        if name == "secrets.json":
            return isinstance(data, dict) and all(isinstance(data.get(k), str) and data[k] for k in ("ami_user","ami_password","ari_user","ari_password"))
        return isinstance(data, (dict,list))
    except (ValueError,TypeError):
        return False


def good(path, validate=False):
    try:
        text = path.read_text(encoding="utf-8")
        return text if not validate or valid(path.name,text) else None
    except (OSError,UnicodeError):
        return None


def mirror(relative, text, backup=BACKUP):
    backup.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup.chmod(0o700)
    current = backup/"current"/relative
    previous = backup/"previous"/relative
    old = good(current, current.suffix == ".json")
    if old == text:
        return
    if old is not None:
        atomic_text(previous,old,0o600)
    atomic_text(current,text,0o600)


@contextmanager
def state_lock(backup):
    backup.mkdir(parents=True,exist_ok=True,mode=0o700)
    backup.chmod(0o700)
    fd=os.open(backup/".lock",os.O_CREAT|os.O_RDWR,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd,fcntl.LOCK_UN)
        os.close(fd)


def recover(config=CONFIG, backup=BACKUP, fresh=True):
    with state_lock(backup):
        return _recover(config,backup,fresh)


def _recover(config, backup, fresh):
    state = config/"state"
    state.mkdir(parents=True,exist_ok=True)
    prior = (backup/"initialized").exists() or any(
        (state/n).exists() or (backup/"current/state"/n).exists() or
        (backup/"previous/state"/n).exists() for n in CRITICAL)
    restored = []
    for name in CRITICAL:
        path = state/name
        text = good(path,True)
        if text is not None:
            mirror(Path("state")/name,text,backup)
            continue
        for generation in ("current","previous"):
            text = good(backup/generation/"state"/name,True)
            if text is not None:
                if path.exists():
                    quarantine=backup/"quarantine"/(name+"."+str(time.time_ns())+".bad")
                    quarantine.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                    shutil.copyfile(path,quarantine)
                    quarantine.chmod(0o600)
                atomic_text(path,text,0o600)
                mirror(Path("state")/name,text,backup)
                restored.append(name)
                break
        else:
            if prior or not fresh:
                raise RuntimeError("Missing or corrupt "+name+"; restore backup. Defaults NOT generated.")
    if all(good(state/n,True) is not None for n in CRITICAL):
        atomic_text(backup/"initialized","1\n",0o600)
    return restored


def save_json(path, obj, config=CONFIG, backup=BACKUP):
    path=Path(path)
    text=json.dumps(obj,indent=2,ensure_ascii=False)+"\n"
    if path.parent==config/"state" and path.name in CRITICAL:
        if not valid(path.name,text):
            raise ValueError("Invalid critical state: "+path.name)
        with state_lock(backup):
            old=good(path,True)
            if old is not None:
                mirror(Path("state")/path.name,old,backup)
            atomic_text(path,text,0o600)
            mirror(Path("state")/path.name,text,backup)
    else:
        atomic_text(path,text)


def load_json(path, default, config=CONFIG, backup=BACKUP):
    path=Path(path)
    if path.parent==config/"state" and path.name in CRITICAL:
        text=good(path,True)
        if text is None:
            recover(config,backup,fresh=False)
            text=good(path,True)
        if text is None:
            raise RuntimeError("Cannot load "+path.name)
        return json.loads(text)
    try:
        return json.loads(path.read_text())
    except (OSError,ValueError):
        return default


def snapshot(config=CONFIG, backup=BACKUP):
    for folder,pattern in (("asterisk","*.conf"),("state","*.json")):
        for path in (config/folder).glob(pattern):
            if (folder == "state" and path.name in CRITICAL) or path.is_symlink() or not path.is_file():
                continue
            text=good(path,path.suffix==".json")
            if text is not None and text.strip():
                mirror(path.relative_to(config),text,backup)


def restore_missing(config=CONFIG,backup=BACKUP):
    for path in (backup/"current/asterisk").glob("*.conf"):
        target=config/"asterisk"/path.name
        if not target.exists() and not target.is_symlink():
            text=good(path)
            if text:
                atomic_text(target,text,0o600)


def runtime_storage(config=CONFIG):
    """Persist AstDB and voicemail, without overriding custom AstDB location."""
    db=config/"runtime/astdb"
    spool=config/"runtime/spool"
    db.mkdir(parents=True,exist_ok=True,mode=0o700)
    spool.mkdir(parents=True,exist_ok=True,mode=0o700)
    conf=config/"asterisk/asterisk.conf"
    text=conf.read_text()
    if re.search(r"(?m)^[ \t]*astdbdir[ \t]*=>[ \t]*/var/lib/asterisk[ \t]*$",text):
        old=Path("/var/lib/asterisk/astdb.sqlite3")
        if old.is_file() and not (db/old.name).exists():
            for suffix in ("","-wal","-shm"):
                p=Path(str(old)+suffix)
                if p.is_file():
                    shutil.copy2(p,db/p.name)
        text=re.sub(r"(?m)^[ \t]*astdbdir[ \t]*=>[ \t]*/var/lib/asterisk[ \t]*$","astdbdir => "+str(db),text)
        atomic_text(conf,text)
    legacy=Path("/var/spool/asterisk")
    if legacy.is_symlink():
        if legacy.resolve()!=spool.resolve():
            raise RuntimeError("Custom spool link needs manual migration")
        return
    if legacy.is_dir():
        for p in legacy.rglob("*"):
            if p.is_symlink():
                continue
            target=spool/p.relative_to(legacy)
            if p.is_dir():
                target.mkdir(parents=True,exist_ok=True)
            elif p.is_file() and not target.exists():
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(p,target)
        old=legacy.with_name("asterisk.bc-legacy-"+str(time.time_ns()))
        legacy.rename(old)
        try:
            legacy.symlink_to(spool,target_is_directory=True)
        except OSError:
            old.rename(legacy)
            raise
    else:
        legacy.symlink_to(spool,target_is_directory=True)


if __name__=="__main__":
    import sys
    action=sys.argv[1]
    if action=="recover":
        print("[BC Recovery] restored:",recover(),flush=True)
        restore_missing()
        snapshot()
    elif action=="runtime":
        recover(fresh=False)
        runtime_storage()
        snapshot()
    elif action=="watch":
        while True:
            try:
                snapshot()
            except Exception as e:
                print("[BC Recovery] snapshot failed:",type(e).__name__,flush=True)
            time.sleep(60)
    else:
        raise SystemExit("Unknown action")
