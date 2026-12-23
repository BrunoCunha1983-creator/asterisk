"""Pinned AVA Core engine in the same add-on; no Docker socket."""
import base64
import json
import os
import pwd
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
import yaml
from bc_persistence import atomic_text, spool_path
from bc_ava_settings import effective

CONF=Path("/config/asterisk")
STATE=Path("/config/state")
ROOT=Path("/config/ava")
DEFAULTS=Path("/opt/ava-defaults")
RUNTIME=Path("/run/bc-ava")
DIALPLAN="extensions_bc_ava.conf"
APP="asterisk-ai-voice-agent"
PROVIDERS={
    "openai_realtime":("ai-agent.golden-openai.yaml","OPENAI_API_KEY"),
    "google_live":("ai-agent.golden-google-live.yaml","GOOGLE_API_KEY"),
    "deepgram":("ai-agent.golden-deepgram.yaml","DEEPGRAM_API_KEY"),
}
STOP=False
CHILD=None


def options():
    return effective()


def set_status(**values):
    RUNTIME.mkdir(parents=True,exist_ok=True)
    atomic_text(RUNTIME/"status.json",json.dumps(values),0o644)


def clean_extension(value):
    value=str(value or "").strip()
    if not re.fullmatch(r"\*?[0-9]{2,6}",value):
        raise ValueError("Invalid AVA extension")
    return value


def install_dialplan(opt,pbx,conf=CONF):
    path=conf/"extensions.conf"
    text=path.read_text()
    text=re.sub(r"(?m)^[ \t]*include[ \t]*=>[ \t]*bc-ava[ \t]*$\n?","",text)
    text=re.sub(r"(?m)^[ \t]*#include[ \t]+extensions_bc_ava\.conf[ \t]*$\n?","",text)
    enabled=bool(opt.get("ava_enabled",False))
    extension=clean_extension(opt.get("ava_extension","*70")) if enabled else ""
    existing={str(x.get("extension","")) for k in ("extensions","ivrs") for x in pbx.get(k,[]) if isinstance(x,dict)}
    if enabled and extension in existing:
        raise ValueError("AVA extension conflicts with existing PBX route")
    if enabled:
        exact=re.compile(r"(?im)^\s*exten\s*=>\s*"+re.escape(extension)+r"\s*,")
        for f in conf.glob("extensions*.conf"):
            if f.name!=DIALPLAN and exact.search(f.read_text(errors="replace")):
                raise ValueError("AVA extension conflicts with "+f.name)
        marker=re.search(r"(?m)^\[from-internal\][ \t]*$",text)
        if not marker:
            raise ValueError("Missing from-internal")
        text=text[:marker.end()]+"\ninclude => bc-ava\n"+text[marker.end():]
    fallback=str(opt.get("ava_fallback_extension") or "").strip()
    if enabled and fallback and (fallback not in existing or fallback==extension):
        raise ValueError("Fallback must be an existing different extension")
    provider=opt.get("ava_provider","custom")
    if enabled and provider not in (*PROVIDERS,"custom"):
        raise ValueError("Invalid provider")
    lines=["; Managed BC AVA dialplan","[bc-ava]"]
    if enabled:
        lines += [f"exten => {extension},1,Goto(bc-ava-agent,s,1)","[bc-ava-agent]",
                  "exten => s,1,NoOp(BC AVA voice agent)"]
        if provider in PROVIDERS:
            lines += [f" same => n,Set(AI_PROVIDER={provider})"]
        lines += [f" same => n,Stasis({APP})",
                  ' same => n,GotoIf($["${STASISSTATUS}"="FAILED"]?bc-ava-unavailable,s,1)',
                  " same => n,Hangup()"]
    lines += ["[bc-ava-unavailable]","exten => s,1,NoOp(BC AVA unavailable)"]
    if enabled and fallback:
        lines += [f" same => n,Goto(from-internal,{clean_extension(fallback)},1)"]
    else:
        lines += [" same => n,Answer()"," same => n,Playback(sorry-youre-having-problems)"," same => n,Hangup()"]
    atomic_text(conf/DIALPLAN,"\n".join(lines)+"\n")
    atomic_text(path,text.rstrip()+"\n\n#include "+DIALPLAN+"\n")
    return extension


def link_dir(path,target):
    if path.is_symlink():
        if path.resolve()!=target.resolve():
            raise RuntimeError("Unexpected symlink")
        return
    if path.exists():
        if not path.is_dir() or any(path.iterdir()):
            raise RuntimeError("Refusing to overwrite existing data")
        path.rmdir()
    path.parent.mkdir(parents=True,exist_ok=True)
    path.symlink_to(target,target_is_directory=True)


def prepare_engine(opt):
    user=pwd.getpwnam("bcava")
    ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
    for name in ("config","data","logs","models","secrets","media","media/ai-generated"):
        (ROOT/name).mkdir(parents=True,exist_ok=True,mode=0o700)
    provider=opt.get("ava_provider","custom")
    config=ROOT/"config"
    for source in DEFAULTS.rglob("*"):
        if source.is_file() and not source.is_symlink():
            relative=source.relative_to(DEFAULTS)
            target=config/relative
            if source.suffix.lower() in (".yaml",".yml",".json",".md",".txt") and relative.as_posix() != "ai-agent.yaml" and not target.exists():
                atomic_text(target,source.read_text(encoding="utf-8"))
    if provider in PROVIDERS:
        file=DEFAULTS/PROVIDERS[provider][0]
        if not str(opt.get("ava_api_key") or "").strip():
            raise ValueError("AVA provider key required")
    else:
        file=config/"ai-agent.custom.yaml"
        if not file.exists():
            atomic_text(file,(DEFAULTS/"ai-agent.yaml").read_text())
            raise ValueError("Configure ai-agent.custom.yaml first")
    cfg=yaml.safe_load(file.read_text())
    if not isinstance(cfg,dict):
        raise ValueError("Invalid AVA YAML")
    cfg.setdefault("audiosocket",{})["host"]="127.0.0.1"
    cfg["audiosocket"]["advertise_host"]="127.0.0.1"
    cfg.setdefault("external_media",{})["rtp_host"]="127.0.0.1"
    cfg["external_media"]["advertise_host"]="127.0.0.1"
    cfg["on_provider_failure"]="dialplan_redirect"
    cfg["provider_failure_redirect_context"]="bc-ava-unavailable"
    cfg["provider_failure_redirect_extension"]="s"
    cfg["provider_failure_redirect_priority"]=1
    if provider in PROVIDERS:
        cfg["default_provider"]=provider
        greeting=str(opt.get("ava_greeting") or "Olá. Em que posso ajudar?")
        prompt=str(opt.get("ava_instructions") or "Responde em português de Portugal.")
        cfg.setdefault("llm",{}).update(initial_greeting=greeting,prompt=prompt)
        cfg.setdefault("contexts",{}).setdefault("default",{}).update(greeting=greeting,prompt=prompt,provider=provider)
        profile=cfg.setdefault("providers",{}).setdefault(provider,{})
        profile.update(greeting=greeting,instructions=prompt)
        model=str(opt.get("ava_model") or "").strip()
        voice=str(opt.get("ava_voice") or "").strip()
        if model:
            profile["llm_model" if provider=="google_live" else "model"]=model
        if voice:
            profile[{"google_live":"tts_voice_name","deepgram":"tts_model","openai_realtime":"voice"}[provider]]=voice
        cfg.setdefault("barge_in",{})["enabled"]=bool(opt.get("ava_barge_in",True))
    # Generated base only. Preserve the operator's ai-agent.local.yaml and custom YAML.
    atomic_text(config/"ai-agent.yaml",yaml.safe_dump(cfg,sort_keys=False,allow_unicode=True))
    for name in ("config","data","logs","models"):
        link_dir(Path("/app")/name,ROOT/name)
    link_dir(Path("/app/project/secrets"),ROOT/"secrets")
    link_dir(Path("/mnt/asterisk_media"),ROOT/"media")
    link_dir(Path("/var/lib/asterisk/sounds/ai-generated"),ROOT/"media/ai-generated")
    for p in (ROOT,*ROOT.rglob("*")):
        if not p.is_symlink():
            os.chown(p,user.pw_uid,user.pw_gid)
    return user


def prepare():
    opt=options()
    pbx=json.loads((STATE/"pbx.json").read_text())
    if not opt.get("ava_enabled",False):
        install_dialplan(opt,pbx)
        set_status(enabled=False,state="disabled")
        return
    try:
        prepare_engine(opt)
        extension=install_dialplan(opt,pbx)
        set_status(enabled=True,state="prepared",extension=extension,provider=opt["ava_provider"])
    except Exception:
        install_dialplan({"ava_enabled":False},pbx)
        set_status(enabled=True,state="configuration_error")
        raise


def handle_signal(signum,frame):
    global STOP
    STOP=True
    if CHILD is not None and CHILD.poll() is None:
        CHILD.terminate()


def ari_ready(port,user,password):
    token=base64.b64encode((user+":"+password).encode()).decode()
    req=Request(f"http://127.0.0.1:{port}/ari/asterisk/info",headers={"Authorization":"Basic "+token})
    try:
        with urlopen(req,timeout=3) as response:
            return response.status==200
    except Exception:
        return False


def supervise():
    global CHILD
    opt=options()
    if not opt.get("ava_enabled"):
        return
    status=json.loads((RUNTIME/"status.json").read_text())
    if status.get("state")!="prepared":
        return
    user=pwd.getpwnam("bcava")
    sec=json.loads((STATE/"secrets.json").read_text())
    port=int(opt.get("ari_port",8088))
    # Do not pass Supervisor token or unrelated credentials to the engine.
    env={k:v for k,v in os.environ.items() if k in ("PATH","LANG","LC_ALL","SSL_CERT_FILE","SSL_CERT_DIR")}
    env.update(ASTERISK_HOST="127.0.0.1",ASTERISK_ARI_PORT=str(port),
               ASTERISK_ARI_USERNAME=sec["ari_user"],ASTERISK_ARI_PASSWORD=sec["ari_password"],
               PYTHONPATH="/app",PYTHONUNBUFFERED="1",PYTHONDONTWRITEBYTECODE="1",
               HEALTH_BIND_HOST="127.0.0.1",HEALTH_BIND_PORT="15000",
               CALL_HISTORY_DB_PATH="/app/data/call_history.db",
               ASTERISK_RECORDING_PATH=str(spool_path()/"monitor"),
               TZ=str(opt.get("timezone","Europe/Lisbon")),HOME=str(ROOT))
    provider=opt.get("ava_provider","custom")
    if provider in PROVIDERS:
        env[PROVIDERS[provider][1]]=str(opt.get("ava_api_key") or "")
    else:
        p=ROOT/"provider-env.json"
        if p.is_file():
            values=json.loads(p.read_text())
            allowed={"OPENAI_API_KEY","DEEPGRAM_API_KEY","GOOGLE_API_KEY","ELEVENLABS_API_KEY","GROQ_API_KEY","LOCAL_WS_URL","LOCAL_WS_AUTH_TOKEN","OLLAMA_BASE_URL"}
            env.update({k:str(v) for k,v in values.items() if k in allowed})
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,handle_signal)
    while not STOP:
        if not ari_ready(port,sec["ari_user"],sec["ari_password"]):
            set_status(**{**status,"state":"waiting_for_ari"})
            time.sleep(5)
            continue
        set_status(**{**status,"state":"starting"})
        try:
            CHILD=subprocess.Popen(["/opt/ava-venv/bin/python","/app/main.py"],cwd="/app",env=env,
                user=user.pw_uid,group=user.pw_gid,extra_groups=[])
            set_status(**{**status,"state":"process_running"})
            code=CHILD.wait()
            if not STOP:
                set_status(**{**status,"state":"retrying","exit_code":code})
        except Exception as e:
            set_status(**{**status,"state":"retrying","error_type":type(e).__name__})
        CHILD=None
        if not STOP:
            time.sleep(15)
    set_status(**{**status,"state":"stopped"})


def manager():
    """Watch persisted UI settings and control only AVA, never the PBX process."""
    import hashlib
    global STOP
    worker=None
    applied=None
    retry_at=0
    def stopping(signum,frame):
        global STOP
        STOP=True
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,stopping)

    def stop_worker():
        nonlocal worker
        if worker is not None and worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=12)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(worker.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                worker.wait(timeout=5)
        worker=None

    def cli(command):
        return subprocess.run(["/usr/sbin/asterisk","-C",str(CONF/"asterisk.conf"),"-rx",command],
                              capture_output=True,text=True,timeout=10)

    try:
        while not STOP:
            try:
                opt=options()
                digest=hashlib.sha256(json.dumps(opt,sort_keys=True).encode()).hexdigest()
                if digest!=applied:
                    # Do not apply a route until the PBX control socket is ready.
                    check=cli("core show version")
                    if check.returncode!=0 or "Asterisk" not in check.stdout:
                        time.sleep(2)
                        continue
                    stop_worker()
                    try:
                        prepare()
                        result=cli("dialplan reload")
                        if result.returncode!=0 or "Unable to connect" in result.stdout+result.stderr:
                            raise RuntimeError("Dialplan reload failed")
                    except Exception as exc:
                        set_status(enabled=bool(opt.get("ava_enabled")),state="configuration_error",
                                   error_type=type(exc).__name__)
                        applied=digest
                        time.sleep(2)
                        continue
                    if opt.get("ava_enabled"):
                        worker=subprocess.Popen([sys.executable,__file__,"supervise"],start_new_session=True)
                    applied=digest
                    retry_at=time.monotonic()+15
                elif worker is not None and worker.poll() is not None and time.monotonic()>=retry_at:
                    # Reprepare on crash; leave PBX and other services alone.
                    applied=None
                    retry_at=time.monotonic()+15
                time.sleep(2)
            except Exception as exc:
                stop_worker()
                set_status(state="manager_error",error_type=type(exc).__name__)
                applied=None
                time.sleep(5)
    finally:
        stop_worker()
        set_status(state="stopped")


if __name__=="__main__":
    try:
        {"prepare":prepare,"supervise":supervise,"manager":manager}[sys.argv[1]]()
    except Exception as e:
        print("[BC AVA]",type(e).__name__,"— inspect AVA settings",flush=True)
        raise SystemExit(1)
