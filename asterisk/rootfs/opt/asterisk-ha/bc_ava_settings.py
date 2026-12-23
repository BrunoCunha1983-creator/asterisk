"""Persistent AVA settings, independent from PBX and Supervisor options."""
import json
import re
import threading
import uuid
from pathlib import Path
from bc_persistence import atomic_text

FILE=Path("/config/ava-control/settings.json")
OPTIONS=Path("/data/options.json")
LOCK=threading.RLock()
PROVIDERS=("openai_realtime","google_live","deepgram","custom")
DEFAULTS={
    "ava_enabled":False,"ava_provider":"openai_realtime","ava_extension":"*70",
    "ava_fallback_extension":"","ava_greeting":"Olá, sou a AVA. Em que posso ajudar?",
    "ava_instructions":"Responde em português de Portugal, com frases curtas. Não inventes informações.",
    "ava_model":"","ava_voice":"","ava_barge_in":True,
}


def read_object(path):
    value=json.loads(path.read_text())
    if not isinstance(value,dict):
        raise ValueError("Invalid AVA settings")
    return value


def load(file=FILE, options_file=OPTIONS):
    original=read_object(options_file)
    settings={k:original.get(k,v) for k,v in DEFAULTS.items()}
    keys={}
    if original.get("ava_provider","openai_realtime") in PROVIDERS and original.get("ava_api_key"):
        keys[original.get("ava_provider","openai_realtime")]=str(original["ava_api_key"])
    if file.exists():
        try:
            stored=read_object(file)
        except (OSError,ValueError):
            stored=read_object(file.with_suffix(".previous.json"))
        settings.update({k:stored[k] for k in DEFAULTS if k in stored})
        if isinstance(stored.get("keys"),dict):
            keys=stored["keys"]
        settings["_revision"]=str(stored.get("_revision",""))
    settings["keys"]=keys
    return settings


def effective(file=FILE, options_file=OPTIONS):
    opt=read_object(options_file)
    s=load(file,options_file)
    opt.update({k:s[k] for k in DEFAULTS})
    opt["ava_api_key"]=s["keys"].get(s["ava_provider"],"")
    opt["_revision"]=s.get("_revision","")
    return opt


def public(settings):
    result={k:settings[k] for k in DEFAULTS}
    result["key_configured"]={p:bool(settings["keys"].get(p)) for p in PROVIDERS}
    result["revision"]=settings.get("_revision","")
    return result


def checked_text(value,limit):
    if not isinstance(value,str) or len(value)>limit or "\x00" in value:
        raise ValueError("Invalid text field")
    return value.strip()


def save(payload, pbx, file=FILE, options_file=OPTIONS):
    if not isinstance(payload,dict):
        raise ValueError("Invalid request")
    with LOCK:
        old=load(file,options_file)
        s={**old,"keys":dict(old["keys"])}
        for k in ("ava_enabled","ava_barge_in"):
            if k in payload:
                if type(payload[k]) is not bool:
                    raise ValueError("Invalid switch")
                s[k]=payload[k]
        for k,limit in (("ava_provider",40),("ava_extension",10),("ava_fallback_extension",10),
                        ("ava_greeting",2000),("ava_instructions",16000),("ava_model",200),("ava_voice",200)):
            if k in payload:
                s[k]=checked_text(payload[k],limit)
        provider=s["ava_provider"]
        if provider not in PROVIDERS:
            raise ValueError("Fornecedor inválido")
        ext=s["ava_extension"]
        if not re.fullmatch(r"\*?[0-9]{2,6}",ext):
            raise ValueError("Extensão AVA inválida")
        numbers={str(e.get("extension","")) for e in pbx.get("extensions",[]) if isinstance(e,dict)}
        ivrs={str(e.get("extension","")) for e in pbx.get("ivrs",[]) if isinstance(e,dict)}
        if s["ava_enabled"] and ext in numbers|ivrs:
            raise ValueError("Extensão AVA já utilizada")
        fallback=s["ava_fallback_extension"]
        if fallback and (fallback not in numbers or fallback==ext):
            raise ValueError("Fallback deve ser uma extensão SIP existente e diferente")
        for field in ("ava_model","ava_voice"):
            if s[field] and not re.fullmatch(r"[A-Za-z0-9_.:/ -]+",s[field]):
                raise ValueError("Modelo/voz inválidos")
        key=checked_text(payload.get("api_key",""),4096)
        if key and any(ord(c)<32 or ord(c)==127 for c in key):
            raise ValueError("Chave API inválida")
        if payload.get("clear_key") is True:
            s["keys"].pop(provider,None)
        elif key:
            s["keys"][provider]=key
        if s["ava_enabled"] and provider!="custom" and not s["keys"].get(provider):
            raise ValueError("Introduz a chave API do fornecedor")
        # No key or arbitrary option is returned to the browser.
        s["_revision"]=uuid.uuid4().hex
        file.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        atomic_text(file.with_suffix(".previous.json"),json.dumps(old,ensure_ascii=False),0o600)
        atomic_text(file,json.dumps(s,ensure_ascii=False),0o600)
        return public(s)
