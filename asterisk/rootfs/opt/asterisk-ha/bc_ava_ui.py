"""Diagnostics in the original PBX panel. No secret values returned."""
import json
from pathlib import Path
from urllib.parse import urlparse


def install(app):
    html=app.server.INDEX
    target="async function render(){let a=E('#app');"
    if target in html and "const tabs=[" in html:
        html=html.replace("const tabs=[","const tabs=['AVA AI',",1)
        html=html.replace(target,target+"if(current==='AVA AI'){await bcAvaView(a);return;}",1)
        js="""
async function bcAvaView(a){
  a.textContent='A consultar AVA…';
  try{
    const d=await api('api/bc-ava-status');
    a.innerHTML='<div class="grid"><div class="card"><h2>BC AVA AI</h2><p>Estado: '+esc(d.state)+'</p><p>Extensão: '+esc(d.extension||'—')+'</p><p>Registo ARI: '+esc(d.ari_registered?'Sim':'Não')+'</p><p>Fornecedor: '+esc(d.provider||'—')+'</p></div><div class="card"><h2>BC Recovery</h2><p>Backup crítico: '+esc(d.recovery_ready?'Disponível':'Não confirmado')+'</p><p>O backup local não substitui um backup externo.</p></div></div><div class="card"><h2>Configuração</h2><p>Configura as opções do add-on. A extensão de teste predefinida é *70. Nenhuma rota existente muda automaticamente.</p><p>Personalização avançada: /config/ava/config/ai-agent.local.yaml</p><p>Motor em execução não equivale a uma chamada testada.</p></div>';
  }catch(e){a.textContent='AVA indisponível: '+String(e);}
}
"""
        app.server.INDEX=html.replace("</script>",js+"\n</script>",1)
    else:
        print("[BC AVA] UI hook not found; existing UI preserved",flush=True)
    base=app.H

    class Handler(base):
        def do_GET(self):
            if urlparse(self.path).path.rstrip("/")!="/api/bc-ava-status":
                return super().do_GET()
            if not self._guard_web():
                return
            try:
                data=json.loads(Path("/run/bc-ava/status.json").read_text())
            except Exception:
                data={"state":"unknown"}
            out={k:data.get(k) for k in ("enabled","state","extension","provider","exit_code")}
            out["ari_registered"]="asterisk-ai-voice-agent" in str(app.server.ast("ari show apps").get("output",""))
            backup=Path("/data/bc-recovery/current/state")
            out["recovery_ready"]=all((backup/n).is_file() for n in ("pbx.json","secrets.json"))
            self.sendj(out)
    app.H=Handler
