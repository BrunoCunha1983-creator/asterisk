"""AVA manager inside the authenticated Home Assistant Ingress panel."""
import json
import secrets
from pathlib import Path
from urllib.parse import urlparse
from bc_ava_settings import load, public, save

CSRF=secrets.token_urlsafe(32)


def install(app):
    html=app.server.INDEX
    target="async function render(){let a=E('#app');"
    if target not in html or "const tabs=[" not in html:
        print("[BC AVA] UI hook not found; existing UI preserved",flush=True)
    else:
        html=html.replace("const tabs=[","const tabs=['AVA AI',",1)
        html=html.replace(target,target+"if(current==='AVA AI'){await bcAvaView(a);return;}",1)
        js=r"""
let bcAvaToken='',bcAvaData={};
function bcAvaField(label,id,value,type='text'){
  return '<label>'+esc(label)+'<input id="'+id+'" type="'+type+'" value="'+esc(value||'')+'"></label>';
}
function bcAvaOptions(values,selected){
  return values.map(x=>'<option value="'+esc(x[0])+'" '+(x[0]===selected?'selected':'')+'>'+esc(x[1])+'</option>').join('');
}
async function bcAvaView(a){
  a.textContent='A consultar AVA…';
  try{
    const d=await api('api/bc-ava-status');
    if(d.error)throw Error(d.error);
    const s=d.settings;bcAvaData=s;bcAvaToken=d.csrf;
    const exts=[['','Sem fallback']].concat(d.extensions.map(x=>[x,x]));
    a.innerHTML='<div class="card"><h2>BC AVA AI — Gestor vocal</h2><div id="bcava-status"></div>'+
      '<div class="actions"><button class="btn" onclick="bcAvaRefresh()">Atualizar estado</button><button class="btn" onclick="bcAvaCommand(true)">Iniciar / Reiniciar AVA</button><button class="btn" onclick="bcAvaCommand(false)">Parar AVA</button></div>'+
      '<p class="note">Guardar ou reiniciar pode interromper chamadas da AVA, mas não reinicia a central Asterisk. Usa a extensão de teste antes de encaminhar chamadas reais.</p></div>'+
      '<div class="card"><h2>Configuração da IA</h2><label><input id="bcava-enabled" type="checkbox" '+(s.ava_enabled?'checked':'')+'> Ativar AVA no arranque</label>'+
      '<label>Fornecedor<select id="bcava-provider" onchange="bcAvaProviderChanged()">'+bcAvaOptions([['openai_realtime','OpenAI Realtime'],['google_live','Google Gemini Live'],['deepgram','Deepgram Voice Agent'],['custom','Personalizado / local avançado']],s.ava_provider)+'</select></label>'+
      '<label>Chave API<input id="bcava-key" type="password" autocomplete="new-password" placeholder="Deixar vazio para manter a chave"></label><p id="bcava-key-status" class="sub"></p>'+
      '<label><input id="bcava-clear" type="checkbox"> Remover a chave guardada deste fornecedor</label>'+
      bcAvaField('Modelo (vazio = perfil original)','bcava-model',s.ava_model)+bcAvaField('Voz (vazio = perfil original)','bcava-voice',s.ava_voice)+
      '<label><input id="bcava-barge" type="checkbox" '+(s.ava_barge_in?'checked':'')+'> Permitir interrupções durante a fala</label>'+
      '<p class="sub">A voz e o modelo dependem do fornecedor. Deepgram predefinido usa uma voz inglesa. Modo personalizado requer configuração local compatível com AVA.</p></div>'+
      '<div class="card"><h2>Personalidade e instruções</h2><label>Saudação inicial<textarea id="bcava-greeting" rows="3">'+esc(s.ava_greeting)+'</textarea></label>'+
      '<label>Instruções / comportamento<textarea id="bcava-prompt" rows="9">'+esc(s.ava_instructions)+'</textarea></label></div>'+
      '<div class="card"><h2>Telefonia</h2>'+bcAvaField('Extensão para chamar a AVA','bcava-extension',s.ava_extension)+
      '<label>Extensão de fallback<select id="bcava-fallback">'+bcAvaOptions(exts,s.ava_fallback_extension)+'</select></label>'+
      '<p class="sub">Nenhuma trunk GSM, IVR ou rota de entrada é alterada automaticamente.</p>'+
      '<button class="btn primary" onclick="bcAvaSave()">Guardar e aplicar</button><div id="bcava-result"></div></div>';
    bcAvaKeyStatus();bcAvaShowStatus(d);
  }catch(e){a.textContent='AVA indisponível: '+String(e);}
}
function bcAvaKeyStatus(){
  const p=E('#bcava-provider').value;
  E('#bcava-key-status').textContent=bcAvaData.key_configured[p]?'Chave guardada (oculta)':'Sem chave guardada';
}
function bcAvaProviderChanged(){
  E('#bcava-model').value='';E('#bcava-voice').value='';E('#bcava-key').value='';E('#bcava-clear').checked=false;bcAvaKeyStatus();
}
function bcAvaShowStatus(d){
  E('#bcava-status').innerHTML='<p>Motor: <b>'+esc(d.state)+'</b> · ARI: '+(d.ari_registered?'Registado':'Não registado')+
      ' · Extensão ativa: '+esc(d.extension||'—')+'</p><p>Recuperação PBX: '+(d.recovery_ready?'Disponível':'Não confirmada')+
      '</p>'+(d.error_type?'<p>Diagnóstico: '+esc(d.error_type)+'</p>':'')+'<p class="sub">Registo ARI não confirma áudio nem autenticação no fornecedor.</p>';
}
async function bcAvaRefresh(){
  try{const d=await api('api/bc-ava-status');if(d.error)throw Error(d.error);bcAvaShowStatus(d)}
  catch(e){E('#bcava-status').textContent=String(e)}
}
async function bcAvaSend(payload){
  const r=await api('api/bc-ava-settings',{method:'POST',headers:{'Content-Type':'application/json','X-BC-AVA-CSRF':bcAvaToken},body:JSON.stringify(payload)});
  if(!r.ok)throw Error(r.error||'Falha ao guardar');
  await bcAvaView(E('#app'));
  E('#bcava-result').textContent='Guardado. O motor aplica a configuração automaticamente. Atualiza o estado para verificar.';
}
async function bcAvaCommand(enabled){
  if(!confirm(enabled?'Iniciar/reiniciar apenas a AVA? As chamadas AVA ativas podem terminar.':'Parar a AVA? As chamadas AVA ativas podem terminar.'))return;
  try{await bcAvaSend({ava_enabled:enabled})}catch(e){E('#bcava-result').textContent=String(e)}
}
async function bcAvaSave(){
  if(!confirm('Guardar e aplicar? As chamadas AVA ativas podem terminar.'))return;
  try{
    await bcAvaSend({ava_enabled:E('#bcava-enabled').checked,ava_provider:E('#bcava-provider').value,
      api_key:E('#bcava-key').value,clear_key:E('#bcava-clear').checked,ava_model:E('#bcava-model').value,
      ava_voice:E('#bcava-voice').value,ava_barge_in:E('#bcava-barge').checked,ava_greeting:E('#bcava-greeting').value,
      ava_instructions:E('#bcava-prompt').value,ava_extension:E('#bcava-extension').value,ava_fallback_extension:E('#bcava-fallback').value});
  }catch(e){E('#bcava-result').textContent=String(e)}
}
"""
        app.server.INDEX=html.replace("</script>",js+"\n</script>",1)
    base=app.H

    class Handler(base):
        def _ava_guard(self):
            # Unlike the existing LAN GUI, secret/control APIs require HA Ingress.
            if self._peer_ip()!="172.30.32.2":
                self.sendj({"error":"Abre a interface através do Home Assistant (Ingress)."},403)
                return False
            return self._guard_web()

        def do_GET(self):
            if urlparse(self.path).path.rstrip("/")!="/api/bc-ava-status":
                return super().do_GET()
            if not self._ava_guard():
                return
            try:
                try:
                    data=json.loads(Path("/run/bc-ava/status.json").read_text())
                except (OSError,ValueError):
                    data={"state":"unknown"}
                out={k:data.get(k) for k in ("enabled","state","extension","provider","exit_code","error_type")}
                out["ari_registered"]="asterisk-ai-voice-agent" in str(app.server.ast("ari show apps").get("output",""))
                backup=Path("/data/bc-recovery/current/state")
                out["recovery_ready"]=all((backup/n).is_file() for n in ("pbx.json","secrets.json"))
                out["settings"]=public(load())
                out["csrf"]=CSRF
                out["extensions"]=[str(e["extension"]) for e in app.server.load_pbx_state().get("extensions",[]) if isinstance(e,dict) and e.get("extension")]
                self.sendj(out)
            except Exception:
                self.sendj({"error":"Não foi possível ler o estado/configuração AVA."},500)

        def do_POST(self):
            if urlparse(self.path).path.rstrip("/")!="/api/bc-ava-settings":
                return super().do_POST()
            if not self._ava_guard():
                return
            if not secrets.compare_digest(self.headers.get("X-BC-AVA-CSRF",""),CSRF):
                self.sendj({"error":"Sessão inválida. Atualiza a página."},403)
                return
            try:
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=65536 or self.headers.get("Content-Type","").split(";")[0]!="application/json":
                    self.sendj({"error":"Pedido inválido"},400)
                    return
                payload=json.loads(self.rfile.read(n))
                self.sendj({"ok":True,"settings":save(payload,app.server.load_pbx_state())})
            except ValueError as exc:
                # Validation messages are controlled by the settings module.
                self.sendj({"error":str(exc) if type(exc) is ValueError else "JSON inválido"},400)
            except Exception:
                self.sendj({"error":"Não foi possível guardar a configuração."},500)
    app.H=Handler
