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


def legacy_json(name, text):
    """Only add a missing routes section to recognizable legacy PBX JSON."""
    if text is None:
        return None
    if valid(name,text):
        return text
    if name != "pbx.json":
        return None
    try:
        data=json.loads(text)
        if not isinstance(data,dict) or not isinstance(data.get("extensions"),list):
            return None
        if "routes" in data:
            return None
        if any(not isinstance(e,dict) or not e.get("extension") for e in data["extensions"]):
            return None
        data["routes"]={}
        return json.dumps(data,ensure_ascii=False,indent=2)+"\n"
    except (ValueError,TypeError):
        return None


def has_pbx_evidence(config, backup):
    """A surviving secrets file alone does not establish a configured PBX."""
    for folder in (config/"asterisk",backup/"current/asterisk",backup/"previous/asterisk"):
        for path in folder.glob("*gui.conf"):
            text=good(path) or ""
            if path.name in ("extensions_dongle_gui.conf",):
                # Incoming GSM default is generated even without a configured modem.
                continue
            if any(line.strip() and not line.lstrip().startswith(";") for line in text.splitlines()):
                return True
        text=good(folder/"dongle.conf") or ""
        if any(section not in ("general","defaults") for section in re.findall(r"(?m)^\s*\[([^]]+)\]",text)):
            return True
    return False


def archive_recovery(config, backup):
    """Archive existing files before explicit initialization; never delete the tree."""
    archive=backup/"manual-recovery"/str(time.time_ns())
    archive.mkdir(parents=True,mode=0o700)
    for name in ("state","asterisk"):
        source=config/name
        if source.is_dir():
            shutil.copytree(source,archive/name,symlinks=True)
    for generation in ("current","previous"):
        source=backup/generation
        if source.is_dir():
            shutil.copytree(source,archive/("backup-"+generation),symlinks=True)
    print("[BC Recovery] Preserved old configuration in",archive,flush=True)
    return archive


def recover(config=CONFIG, backup=BACKUP, fresh=True, initialize_missing=False):
    with state_lock(backup):
        return _recover(config,backup,fresh,initialize_missing)


def _recover(config, backup, fresh, initialize_missing):
    state = config/"state"
    state.mkdir(parents=True,exist_ok=True)
    initialized=(backup/"initialized").exists()
    pbx_evidence=has_pbx_evidence(config,backup)
    recovery_marker=backup/"manual-initialization-used"
    if not initialize_missing and recovery_marker.exists():
        recovery_marker.unlink()
    allow_manual=fresh and initialize_missing and not recovery_marker.exists()
    archived=False
    restored = []
    for name in CRITICAL:
        path = state/name
        raw=good(path)
        text=legacy_json(name,raw)
        if text is not None:
            if text!=raw:
                archive_recovery(config,backup)
                atomic_text(path,text,0o600)
                restored.append(name)
            mirror(Path("state")/name,text,backup)
            continue
        candidates=[backup/generation/"state"/name for generation in ("current","previous")]
        candidates.extend([config/name,backup.parent/name])
        for candidate in candidates:
            text=legacy_json(name,good(candidate))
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
            # Fresh interrupted bootstrap can leave only secrets.json behind.
            # Do not silently overwrite an existing PBX or a corrupt file.
            file_evidence=path.exists() or any(candidate.exists() for candidate in candidates)
            safe_fresh=fresh and not initialized and not file_evidence and not pbx_evidence
            if name=="secrets.json" and good(state/"pbx.json",True) is not None:
                safe_fresh=False
            if safe_fresh:
                print("[BC Recovery] Fresh/incomplete first install:",name,flush=True)
                continue
            if allow_manual and name=="pbx.json":
                if not archived:
                    archive_recovery(config,backup)
                    archived=True
                if path.exists():
                    path.unlink()
                print("[BC Recovery] Explicit initialization of missing PBX state; old files archived.",flush=True)
                continue
            raise RuntimeError("Missing or corrupt "+name+
                "; restore backup. If only PBX state is unavailable and you accept a fresh PBX, enable recovery_initialize_missing once. Defaults NOT generated.")
    if archived:
        atomic_text(recovery_marker,"1\n",0o600)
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


def spool_path(config=CONFIG):
    """Read the actual Asterisk spool path, including an explicit custom path."""
    text=(config/"asterisk/asterisk.conf").read_text()
    match=re.search(r"(?m)^[ \t]*astspooldir[ \t]*=>[ \t]*([^;\r\n]+)",text)
    return Path(match.group(1).strip()) if match else Path("/var/spool/asterisk")


def copy_missing_file(source,target):
    """Never replace an existing persistent file or leave a partial copy."""
    if target.exists() or target.is_symlink():
        return
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".bc-migrate-",dir=target.parent)
    os.close(fd)
    try:
        shutil.copy2(source,tmp)
        with open(tmp,"rb") as f:
            os.fsync(f.fileno())
        # Publish only if the destination does not already exist.
        try:
            os.link(tmp,target)
        except FileExistsError:
            pass
    finally:
        os.unlink(tmp)


def migrate_spool(config=CONFIG, legacy=Path("/var/spool/asterisk")):
    """Copy old data once, then switch astspooldir; never rename a mountpoint."""
    conf=config/"asterisk/asterisk.conf"
    text=conf.read_text()
    spool=config/"runtime/spool"
    current=spool_path(config)
    if current not in (Path("/var/spool/asterisk"),legacy,spool):
        print("[BC Recovery] Custom astspooldir retained:",current,flush=True)
        return current
    spool.mkdir(parents=True,exist_ok=True,mode=0o700)
    if legacy.is_symlink() and legacy.resolve()!=spool.resolve():
        raise RuntimeError("Custom spool link needs manual migration")
    marker=spool/".bc-spool-migrated"
    if not marker.exists():
        if legacy.is_dir() and legacy.resolve()!=spool.resolve():
            for source in legacy.rglob("*"):
                if source.is_symlink():
                    continue
                target=spool/source.relative_to(legacy)
                if source.is_dir():
                    target.mkdir(parents=True,exist_ok=True)
                elif source.is_file():
                    copy_missing_file(source,target)
        # Existing rc4 copies are retained, and old deleted messages are not
        # resurrected by another migration at every restart.
        atomic_text(marker,"1\n",0o600)
    for name in ("voicemail","monitor","outgoing","outgoing_done","tmp","dictate","meetme","system"):
        (spool/name).mkdir(parents=True,exist_ok=True,mode=0o700)
    pattern=r"(?m)^([ \t]*astspooldir[ \t]*=>[ \t]*)[^;\r\n]+"
    if re.search(pattern,text):
        updated=re.sub(pattern,lambda m:m.group(1)+str(spool),text,count=1)
    else:
        updated=re.sub(r"(?m)^(\[directories\][ \t]*)$",lambda m:m.group(1)+"\nastspooldir => "+str(spool),text,count=1)
        if updated==text:
            raise RuntimeError("Missing directories section in asterisk.conf")
    if updated!=text:
        atomic_text(conf,updated)
    print("[BC Recovery] Persistent spool:",spool,"(legacy retained)",flush=True)
    return spool


def runtime_storage(config=CONFIG):
    """Persist AstDB and voicemail, without moving mounted directories."""
    db=config/"runtime/astdb"
    db.mkdir(parents=True,exist_ok=True,mode=0o700)
    conf=config/"asterisk/asterisk.conf"
    text=conf.read_text()
    if re.search(r"(?m)^[ \t]*astdbdir[ \t]*=>[ \t]*/var/lib/asterisk[ \t]*$",text):
        old=Path("/var/lib/asterisk/astdb.sqlite3")
        if old.is_file() and not (db/old.name).exists():
            for suffix in ("","-wal","-shm"):
                source=Path(str(old)+suffix)
                if source.is_file():
                    copy_missing_file(source,db/source.name)
        text=re.sub(r"(?m)^[ \t]*astdbdir[ \t]*=>[ \t]*/var/lib/asterisk[ \t]*$","astdbdir => "+str(db),text)
        atomic_text(conf,text)
    migrate_spool(config)


if __name__=="__main__":
    import sys
    action=sys.argv[1]
    if action=="recover":
        try:
            opts=json.loads(Path("/data/options.json").read_text())
        except (OSError,ValueError):
            opts={}
        print("[BC Recovery] restored:",recover(initialize_missing=opts.get("recovery_initialize_missing") is True),flush=True)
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
