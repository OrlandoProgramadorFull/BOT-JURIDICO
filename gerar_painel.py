"""
Painel Jurídico (HTML) - KL Rent a Car

Gera relatorios/painel_juridico.html (e uma cópia datada) a partir de:
  - leitura_projudi.json  -> o que o bot leu no Projudi (busca KAELE)
  - kl_snapshot.json      -> como está o Jurídico da KL (ou kl_todos.json, formato da API)

Uso:
  py -3.12 gerar_painel.py                 # usa os arquivos que já existem
  py -3.12 gerar_painel.py --atualizar-kl  # antes, lê o Jurídico da KL de novo (abre o navegador)
  py -3.12 gerar_painel.py --nao-abrir
"""
import argparse
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from bot_processos import (
    CFG, KL_URL, PASTA, PASTA_REL, normalizar_numero, formatar_numero, data_no_texto_kl,
)

import partes as PARTES_MOD

PARTES = PARTES_MOD.carregar()
ROTULOS = list(dict.fromkeys(p["rotulo"] for p in PARTES))
LEITURA = PASTA / "leitura_projudi.json"
KL_SNAPSHOT = PASTA / "kl_snapshot.json"
KL_TODOS = PASTA / "kl_todos.json"


# --------------------------------------------------------------------------
# Dados
# --------------------------------------------------------------------------
def _sem_acento(t):
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn").upper()


TIPOS = [  # (tipo, regex sobre o começo da descrição, sem acento)
    ("Arquivamento", r"ARQUIV|BAIXA DEFINITIVA|BAIXAD"),
    ("Juntada", r"^JUNTADA"),
    ("Prazo decorrido", r"DECORRIDO PRAZO|DECURSO DE PRAZO"),
    ("Audiência", r"AUDIENCIA"),
    ("Sentença", r"SENTENCA|EXTINT|JULGAD|PROCEDEN|HOMOLOGAD|TRANSITAD"),
    ("Decisão / Despacho", r"DECISAO|DESPACH|DEFERID|INDEFERID|CONCEDID"),
    ("Publicação", r"PUBLICA|DISPONIBILIZ|DIARIO|DJEN"),
    ("Intimação / Citação", r"INTIMA|CITA|EXPEDI|MANDADO|CARTA|NOTIFICA|LEITURA"),
    ("Remessa / Distribuição", r"REMETID|REMESSA|RECEBID|DISTRIBU|REDISTRIBU|ENVIAD|DEVOLVID"),
    ("Conclusão", r"CONCLUS"),
    ("Recurso", r"RECURSO|APELA|EMBARGO|AGRAVO"),
    ("Habilitação", r"HABILITA"),
    ("Petição", r"PETICAO|PETIC"),
]


def tipo_mov(desc):
    t = _sem_acento(desc)[:90]
    for nome, rx in TIPOS:
        if re.search(rx, t):
            return nome
    return "Outros"


def situacao_projudi(status):
    s = _sem_acento(status)
    if "ARQUIV" in s or "BAIXAD" in s:
        return "Arquivado"
    if "INSTANCIA SUPERIOR" in s:
        return "Em instância superior"
    if "SUSPENS" in s:
        return "Suspenso"
    return "Em andamento" if not s else status.strip().capitalize()


def valor_num(v):
    m = re.search(r"([\d.]+,\d{2})", v or "")
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def grupos_do(d, autor, reu):
    """Partes monitoradas do processo: as da busca + as que aparecem no nome das partes."""
    g = list(d.get("grupos") or [])
    for p in PARTES:
        if p["rotulo"] not in g and PARTES_MOD.nome_no_texto(p, autor + " " + reu):
            g.append(p["rotulo"])
    if not g:
        g = [PARTES[0]["rotulo"]]
    return sorted(g, key=lambda x: ROTULOS.index(x) if x in ROTULOS else 99)


def polo_kl(autor, reu, grupos=None):
    ps = [p for p in PARTES if p["rotulo"] in (grupos or [PARTES[0]["rotulo"]])]
    a = any(PARTES_MOD.nome_no_texto(p, autor) for p in ps)
    r = any(PARTES_MOD.nome_no_texto(p, reu) for p in ps)
    return "Autor e réu" if a and r else "Autor" if a else "Réu" if r else "Não identificado"


def comarca(juizo):
    m = re.search(r"Comarca de ([^-–,]+)", juizo or "")
    return m.group(1).strip() if m else ""


def esfera(juizo, classe):
    t = _sem_acento(f"{juizo} {classe}")
    if re.search(r"CRIMIN|PENAL|INQUERITO", t):
        return "Criminal"
    if "JUIZADO" in t:
        return "Juizado Especial"
    return "Justiça Comum"


def carregar_kl():
    """Lista normalizada {id, processo, mov, status} do Jurídico da KL."""
    for arq in (KL_SNAPSHOT, KL_TODOS):
        if arq.exists():
            bruto = json.loads(arq.read_text(encoding="utf-8"))
            itens = bruto.get("processos", bruto) if isinstance(bruto, dict) else bruto
            quando = bruto.get("quando") if isinstance(bruto, dict) else datetime.fromtimestamp(arq.stat().st_mtime).isoformat()
            lista = [{
                "id": x.get("id", x.get("pro_ju_id")),
                "processo": x.get("processo", x.get("pro_ju_processo")) or "",
                "mov": x.get("mov", x.get("ult_movimentacao")) or "",
                "status": x.get("status", x.get("pro_status")) or "",
            } for x in itens]
            return lista, quando
    return [], None


def salvar_snapshot_kl(kl):
    KL_SNAPSHOT.write_text(json.dumps({"quando": datetime.now().isoformat(), "processos": [
        {"id": x.get("id"), "processo": x.get("processo"), "mov": x.get("mov"), "status": x.get("status")} for x in kl
    ]}, ensure_ascii=False), encoding="utf-8")


def montar_registros(processos, kl, ignorados):
    por_num = {}
    for x in kl:
        d = normalizar_numero(x["processo"])
        if d:
            por_num.setdefault(d, []).append(x)

    regs = []
    for numero, d in processos.items():
        d20 = normalizar_numero(numero)
        ult = d.get("ultima") or {}
        data = (ult.get("data") or "")[:10]
        desc = (ult.get("descricao") or "").strip()
        k = (por_num.get(d20) or [None])[0]
        kl_data = data_no_texto_kl(k["mov"]) if k else None
        if d.get("erro"):
            sync = "Falha"
        elif not k:
            sync = "Não cadastrado"
        elif data and (not kl_data or kl_data.strftime("%Y-%m-%d") < data):
            sync = "Desatualizado"
        else:
            sync = "Sincronizado"
        autor, reu = d.get("autor", ""), d.get("reu", "")
        grupos = grupos_do(d, autor, reu)
        if not k and not d.get("erro") and not any(p["cadastrar"] for p in PARTES if p["rotulo"] in grupos):
            sync = "Só painel"  # parte que não vai para o sistema KL (FLEX, PRIME...)
        regs.append({
            "n": formatar_numero(d20) if d20 else numero,
            "autor": autor, "reu": reu,
            "classe": d.get("classe", ""), "assunto": d.get("assunto", ""),
            "juizo": d.get("juizo", ""), "juiz": d.get("juiz", ""),
            "comarca": comarca(d.get("juizo", "")),
            "esfera": esfera(d.get("juizo", ""), d.get("classe", "")) if not d.get("erro") else "",
            "valor": d.get("valor", ""), "valorNum": valor_num(d.get("valor", "")),
            "statusProj": d.get("status", ""),
            "situacao": "Falha de consulta" if d.get("erro") else situacao_projudi(d.get("status", "")),
            "data": data, "desc": desc, "tipo": tipo_mov(desc) if desc else "",
            "dist": d.get("distribuicao", ""),
            "movs": [[(m.get("data") or "")[:16], m.get("descricao", "")] for m in (d.get("movs") or [])[:80]]
                    or ([[(ult.get("data") or "")[:16], desc]] if desc else []),
            "polo": polo_kl(autor, reu, grupos),
            "grupos": grupos,
            "klId": k["id"] if k else None,
            "klStatus": (k["status"].replace("_", " ") if k else ""),
            "klMov": k["mov"] if k else "",
            "klDup": len(por_num.get(d20) or []) > 1,
            "sync": sync,
            "erro": d.get("erro", ""),
        })
    for x in ignorados or []:
        regs.append({
            "n": x["numero"], "autor": x.get("partes", ""), "reu": "", "classe": "", "assunto": "", "juizo": "",
            "juiz": "", "comarca": "", "esfera": "", "valor": "", "valorNum": None, "statusProj": "",
            "situacao": "Falha de consulta", "data": "", "desc": "", "tipo": "", "polo": "Não identificado",
            "grupos": [x.get("parte") or PARTES[0]["rotulo"]],
            "dist": "", "movs": [],
            "klId": None, "klStatus": "", "klMov": "", "klDup": False, "sync": "Falha",
            "erro": f"Ignorado: a busca trouxe um nome parecido, {x.get('parte') or PARTES[0]['rotulo']} não aparece nas partes",
        })
    return regs


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------
def gerar_painel(processos=None, quando_leitura=None, kl=None, quando_kl=None, ignorados=None, abrir=False):
    if processos is None:
        bruto = json.loads(LEITURA.read_text(encoding="utf-8"))
        processos, quando_leitura = bruto["processos"], bruto.get("quando")
        if ignorados is None:
            ignorados = bruto.get("ignorados", [])
    if kl is None:
        kl, quando_kl = carregar_kl()

    regs = montar_registros(processos, kl, ignorados)
    meta = {
        "leitura": quando_leitura or datetime.now().isoformat(),
        "kl": quando_kl or "",
        "gerado": datetime.now().isoformat(),
        "periodo": f'{CFG.get("projudi", "data_inicio_registro", fallback="").strip()} a '
                   f'{CFG.get("projudi", "data_fim_registro", fallback="").strip()}',
        "parte": ", ".join(ROTULOS),
        "partes": ROTULOS,
        "klUrl": KL_URL,
    }
    dados = json.dumps({"meta": meta, "regs": regs}, ensure_ascii=False).replace("</", "<\\/")
    pagina = MODELO.replace("__DADOS__", dados)

    PASTA_REL.mkdir(exist_ok=True)
    fixo = PASTA_REL / "painel_juridico.html"
    fixo.write_text(pagina, encoding="utf-8")
    (PASTA_REL / f"painel_juridico_{datetime.now():%Y-%m-%d_%H%M}.html").write_text(pagina, encoding="utf-8")
    if abrir:
        import webbrowser
        webbrowser.open(fixo.as_uri())
    return fixo


def atualizar_kl():
    from playwright.sync_api import sync_playwright
    from bot_processos import abrir_navegador, esta_logado, ler_processos_kl
    with sync_playwright() as p:
        ctx = abrir_navegador(p, False)
        page = ctx.new_page()
        if not esta_logado(page):
            ctx.close()
            raise SystemExit("ERRO: não consegui entrar no sistema da KL.")
        kl = ler_processos_kl(page)
        ctx.close()
    salvar_snapshot_kl(kl)
    print(f"{len(kl)} processos lidos do Jurídico da KL.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--atualizar-kl", action="store_true", help="lê o Jurídico da KL de novo antes de gerar")
    ap.add_argument("--nao-abrir", action="store_true")
    a = ap.parse_args()
    if a.atualizar_kl:
        atualizar_kl()
    abrir = not a.nao_abrir and CFG.getboolean("saida", "abrir_relatorio", fallback=True)
    print(f"Painel: {gerar_painel(abrir=abrir)}")


MODELO = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Painel Jurídico · KL Rent a Car</title>
<style>
:root{
  --navy:#0F1929; --navy-2:#16223A; --navy-3:#1E2C47; --line-dark:#24334F;
  --blue:#1D4ED8; --blue-2:#2563EB; --blue-3:#3B82F6; --blue-soft:#EAF1FF; --blue-ink:#1E40AF;
  --bg:#F3F6FB; --card:#FFFFFF; --line:#E3E8F0; --line-2:#EEF2F7;
  --ink:#0F1929; --ink-2:#334155; --muted:#64748B; --muted-2:#94A3B8;
  --green:#15803D; --green-soft:#E7F6EC; --red:#B91C1C; --red-soft:#FDECEC;
  --amber:#B45309; --amber-soft:#FFF4E0; --orange:#FCA311; --violet:#6D28D9; --violet-soft:#F1EBFF;
  --radius:14px; --shadow:0 1px 2px rgba(15,25,41,.05),0 4px 16px rgba(15,25,41,.05);
}
*{box-sizing:border-box}
html,body{margin:0}
body{font-family:Inter,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;background:var(--bg);color:var(--ink);font-size:14px;-webkit-font-smoothing:antialiased}
button,input,select{font:inherit;color:inherit}
svg{flex:none}
a{color:inherit}

/* ---------- layout ---------- */
.app{display:grid;grid-template-columns:240px 1fr;min-height:100vh}
.side{background:var(--navy);color:#fff;display:flex;flex-direction:column;padding:22px 16px;position:sticky;top:0;height:100vh}
.brand{display:flex;align-items:center;gap:12px;padding:0 6px 26px}
.logo{width:44px;height:44px;border-radius:12px;background:linear-gradient(135deg,#3B82F6,#1D4ED8);display:grid;place-items:center;font-weight:800;font-style:italic;font-size:19px;letter-spacing:-.5px;box-shadow:0 6px 16px rgba(37,99,235,.35)}
.brand b{display:block;font-size:16px}
.brand small{color:#9FB0CC;font-size:12px}
.side h6{margin:6px 10px 10px;font-size:11px;letter-spacing:.14em;color:#8FA0BD;font-weight:700}
.nav{display:flex;flex-direction:column;gap:4px}
.nav button{all:unset;cursor:pointer;display:flex;align-items:center;gap:11px;padding:11px 12px;border-radius:10px;color:#D5DEEC;font-weight:600;position:relative}
.nav button:hover{background:var(--navy-2);color:#fff}
.nav button.on{background:var(--navy-3);color:#fff}
.nav button.on::before{content:"";position:absolute;left:-16px;top:9px;bottom:9px;width:4px;border-radius:0 4px 4px 0;background:var(--blue-3)}
.nav .cnt{margin-left:auto;background:#2B3A57;color:#fff;font-size:11px;padding:2px 7px;border-radius:6px}
.side .foot{margin-top:auto;border-top:1px solid var(--line-dark);padding-top:16px}
.main{min-width:0}
.top{height:68px;background:#fff;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;padding:0 32px;position:sticky;top:0;z-index:20}
.crumb{color:var(--muted);font-size:14px}
.crumb b{color:var(--ink);font-weight:700}
.crumb span{margin:0 10px;color:var(--muted-2)}
.content{padding:28px 32px 40px;max-width:1440px}

/* ---------- botões ---------- */
.btn{text-decoration:none;display:inline-flex;align-items:center;gap:8px;border:1px solid var(--line);background:#fff;border-radius:10px;padding:9px 14px;font-weight:700;cursor:pointer;white-space:nowrap}
.btn:hover{border-color:#C7D2E3;background:#FAFBFD}
.btn.primary{background:var(--blue);border-color:var(--blue);color:#fff;box-shadow:0 4px 12px rgba(29,78,216,.25)}
.btn.primary:hover{background:var(--blue-ink)}
.btn.soft{background:var(--blue-soft);border-color:var(--blue-soft);color:var(--blue-ink)}
.btn.soft.on,.btn.soft:hover{border-color:#BFD3FF}
.btn.sm{padding:6px 12px;font-size:13px;border-radius:8px}
.btn.ghost{border-color:transparent;background:transparent;color:var(--muted)}
.btn.ghost:hover{color:var(--ink);background:var(--line-2)}
.btn:disabled{opacity:.45;cursor:not-allowed}
:focus-visible{outline:3px solid #93B4FF;outline-offset:2px}

/* ---------- hero ---------- */
.hero{position:relative;overflow:hidden;border-radius:18px;color:#fff;padding:34px 30px;background:linear-gradient(115deg,#0E2A78 0%,#1840B0 48%,#2559DB 100%);box-shadow:0 10px 30px rgba(24,64,176,.25);display:flex;justify-content:space-between;align-items:center;gap:24px}
.hero::before{content:"";position:absolute;right:-120px;top:-160px;width:560px;height:560px;border-radius:50%;border:46px solid rgba(255,255,255,.06);box-shadow:0 0 0 70px rgba(255,255,255,.03)}
.hero::after{content:"";position:absolute;inset:0;background-image:radial-gradient(rgba(255,255,255,.16) 1px,transparent 1.4px);background-size:14px 14px;-webkit-mask-image:linear-gradient(90deg,transparent 55%,#000 100%);mask-image:linear-gradient(90deg,transparent 55%,#000 100%)}
.hero>*{position:relative;z-index:1}
.eyebrow{display:flex;align-items:center;gap:8px;font-size:12px;letter-spacing:.16em;font-weight:800;color:#CFE0FF}
.hero h1{margin:8px 0 8px;font-size:40px;letter-spacing:-1.2px;line-height:1.05}
.hero p{margin:0;color:#DCE7FF;font-size:15px}
.hero .chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
.hero .chip{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.18);padding:5px 11px;border-radius:999px;font-size:12.5px;font-weight:600}
.when{display:flex;gap:12px;align-items:center;background:rgba(10,24,70,.45);border:1px solid rgba(255,255,255,.18);border-radius:12px;padding:14px 18px;backdrop-filter:blur(4px);min-width:250px}
.when .ic{width:38px;height:38px;border-radius:10px;background:rgba(255,255,255,.12);display:grid;place-items:center}
.when small{display:block;color:#C9D8F5;font-size:12.5px}
.when b{font-size:17px}
.when .sub{color:#A9BCE3;font-size:11.5px;margin-top:2px}

/* ---------- KPIs ---------- */
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:18px 0}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:18px;display:flex;gap:14px;box-shadow:var(--shadow);cursor:pointer;text-align:left;transition:transform .12s,border-color .12s}
.kpi:hover{border-color:#C7D5EE;transform:translateY(-1px)}
.kpi .ic{width:40px;height:40px;border-radius:10px;display:grid;place-items:center;background:var(--blue-soft);color:var(--blue)}
.kpi .ic.g{background:var(--green-soft);color:var(--green)}
.kpi .ic.v{background:var(--violet-soft);color:var(--violet)}
.kpi .ic.a{background:var(--amber-soft);color:var(--amber)}
.kpi h4{margin:0;font-size:14px;color:var(--ink-2)}
.kpi .n{font-size:32px;font-weight:800;letter-spacing:-1px;line-height:1.15;margin:2px 0 6px;font-variant-numeric:tabular-nums}
.kpi small{color:var(--muted);font-size:12.5px}

/* ---------- resumo ---------- */
.insights{display:grid;grid-template-columns:1.3fr 1fr 1fr;gap:16px;margin-bottom:18px}
.box{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:18px 20px}
.box h3{margin:0 0 2px;font-size:15px}
.box .hint{color:var(--muted);font-size:12.5px;margin:0 0 14px}
.months{display:flex;align-items:flex-end;gap:6px;height:130px;padding-top:6px}
.months .col{flex:1;display:flex;flex-direction:column;align-items:center;gap:6px;height:100%;justify-content:flex-end;cursor:pointer}
.months .bar{width:100%;max-width:30px;border-radius:5px 5px 2px 2px;background:var(--blue-2);min-height:2px;transition:background .12s}
.months .col:hover .bar{background:var(--blue-ink)}
.months .col.sel .bar{background:var(--orange)}
.months .lab{font-size:11px;color:var(--muted)}
.months .v{font-size:11px;font-weight:700;color:var(--ink-2)}
.rank{display:flex;flex-direction:column;gap:9px}
.rank button{all:unset;cursor:pointer;display:grid;grid-template-columns:1fr auto;gap:4px 10px;font-size:13px}
.rank button:hover .lbl{color:var(--blue)}
.rank .lbl{font-weight:600;color:var(--ink-2)}
.rank .val{font-weight:700;font-variant-numeric:tabular-nums}
.rank .track{grid-column:1/3;height:6px;border-radius:4px;background:var(--line-2);overflow:hidden}
.rank .fill{height:100%;border-radius:4px;background:var(--blue-2)}
.rank button.sel .fill{background:var(--orange)}
.rank button.sel .lbl{color:var(--ink)}

/* ---------- resumo do dia ---------- */
.day{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1.6fr);gap:0;padding:0;overflow:hidden;margin-bottom:18px}
.day-l{padding:20px 22px;border-right:1px solid var(--line-2)}
.day-h{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:16px}
.day-h h3{margin:0;font-size:16px}
.day-h .hint{margin:2px 0 0}
.dnav{display:flex;align-items:center;gap:6px}
.dnav .inp{height:36px;width:150px;font-weight:700}
.dnav .btn{height:36px;padding:0 10px}
.dstats{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.dstat{border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:2px;cursor:pointer;text-align:left;background:#fff;transition:border-color .12s,background .12s}
.dstat:hover{border-color:#BFD3FF;background:#FAFCFF}
.dstat.on{border-color:var(--blue-3);background:#F3F7FF;box-shadow:0 0 0 3px rgba(59,130,246,.12)}
.dstat .lb{font-size:13px;font-weight:700;color:var(--ink-2);display:flex;align-items:center;gap:8px}
.dstat .lb i{width:9px;height:9px;border-radius:3px;display:inline-block}
.dstat .big{font-size:38px;font-weight:800;letter-spacing:-1.2px;line-height:1.1;font-variant-numeric:tabular-nums}
.dstat small{color:var(--muted);font-size:12.5px}
.dstat .go{margin-top:8px;font-size:12.5px;font-weight:700;color:var(--blue)}
.cmpd{font-size:12px;font-weight:700;margin-left:4px}
.cmpd.up{color:var(--green)}.cmpd.dn{color:var(--red)}
.day-r{padding:20px 22px;background:#FBFCFE}
.leg{display:flex;gap:14px;font-size:12.5px;color:var(--muted);font-weight:600}
.leg i{width:9px;height:9px;border-radius:3px;display:inline-block;margin-right:6px;vertical-align:-1px}
.days{display:flex;align-items:flex-end;gap:5px;height:150px;margin-top:8px}
.days .d{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;gap:5px;cursor:pointer;border-radius:8px;padding:4px 0 2px;min-width:0}
.days .d:hover{background:#EEF3FC}
.days .d.sel{background:#E4ECFB}
.days .pair{display:flex;align-items:flex-end;gap:2px;width:100%;justify-content:center;flex:1}
.days .b{width:42%;max-width:14px;border-radius:3px 3px 1px 1px;min-height:2px}
.days .b.m{background:var(--blue-2)}
.days .b.n{background:var(--orange)}
.days .lab{font-size:10.5px;color:var(--muted);white-space:nowrap}
.days .d.sel .lab{color:var(--ink);font-weight:800}
.days .d.fds .lab{color:var(--muted-2)}
.tl{list-style:none;margin:0;padding:0;position:relative}
.tl::before{content:"";position:absolute;left:5px;top:6px;bottom:6px;width:2px;background:var(--line)}
.tl li{position:relative;padding:0 0 14px 22px}
.tl li::before{content:"";position:absolute;left:0;top:4px;width:12px;height:12px;border-radius:50%;background:#fff;border:2.5px solid var(--muted-2)}
.tl li:first-child::before{border-color:var(--blue-2);background:var(--blue-soft)}
.tl li.hl::before{border-color:var(--orange);background:#FFF4E0}
.tl small{display:block;color:var(--muted);font-size:12px;font-weight:700;font-variant-numeric:tabular-nums}
.tl p{margin:2px 0 0;line-height:1.45;font-size:13.5px}
.tl .more-mv{all:unset;cursor:pointer;color:var(--blue);font-weight:700;font-size:13px;margin-left:22px}
.dist{color:var(--muted-2);font-size:11.5px;margin-top:3px;font-variant-numeric:tabular-nums}
.dist.new{color:var(--amber);font-weight:700}
@media (max-width:1180px){.day{grid-template-columns:1fr}.day-l{border-right:0;border-bottom:1px solid var(--line-2)}}
@media (max-width:560px){.dstats{grid-template-columns:1fr}.days .lab{font-size:9px}}

/* ---------- tabela ---------- */
.panel{background:var(--card);border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow);overflow:hidden}
.panel-h{display:flex;justify-content:space-between;align-items:center;gap:16px;padding:22px 22px 18px}
.panel-h h2{margin:0;font-size:20px;letter-spacing:-.3px}
.panel-h p{margin:4px 0 0;color:var(--muted);font-size:13px}
.panel-h .acts{display:flex;gap:10px}
.filters{border-top:1px solid var(--line-2);border-bottom:1px solid var(--line-2);background:#FBFCFE;padding:16px 22px;display:grid;gap:14px}
.row{display:grid;gap:12px;align-items:end}
.row.r1{grid-template-columns:1.8fr 1.1fr 1.1fr 1.1fr 1.1fr auto}
.pt{display:inline-block;margin:0 4px 3px 0;padding:2px 7px;border-radius:6px;font-size:10.5px;font-weight:800;letter-spacing:.03em;background:#0F1929;color:#fff;cursor:pointer;border:0;font-family:inherit}
.pt.p1{background:#FCA311;color:#0F1929}.pt.p2{background:#2563eb}.pt.p3{background:#0f766e}.pt.p4{background:#7c3aed}
.hero .chip.ptc{cursor:pointer;font-family:inherit;color:inherit}.hero .chip.ptc.on{background:#FCA311;color:#0F1929;border-color:#FCA311}
.row.r2,.row.r3{grid-template-columns:repeat(4,1fr)}
.more{display:none}
.more.open{display:grid}
label.f{display:flex;flex-direction:column;gap:6px;font-size:13px;font-weight:700;color:var(--ink-2);min-width:0}
.inp{height:42px;border:1px solid #D6DEEA;background:#fff;border-radius:10px;padding:0 12px;width:100%;transition:border-color .12s,box-shadow .12s}
.inp:hover{border-color:#BCC8DA}
.inp:focus{outline:none;border-color:var(--blue-3);box-shadow:0 0 0 3px rgba(59,130,246,.18)}
select.inp{appearance:none;padding-right:34px;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%2364748B' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");background-repeat:no-repeat;background-position:right 12px center;text-overflow:ellipsis}
.search{position:relative}
.search svg{position:absolute;left:12px;top:50%;transform:translateY(-50%);color:var(--muted-2)}
.search .inp{padding-left:38px;padding-right:34px}
.search .x{position:absolute;right:8px;top:50%;transform:translateY(-50%);border:0;background:none;color:var(--muted);cursor:pointer;display:none;padding:4px;border-radius:6px}
.search .x:hover{background:var(--line-2)}
.inp.act{border-color:#9DB8F5;background-color:#F6F9FF}
.applied{display:flex;flex-wrap:wrap;gap:8px;align-items:center;min-height:0}
.applied:empty{display:none}
.tag{display:inline-flex;align-items:center;gap:6px;background:var(--blue-soft);color:var(--blue-ink);border-radius:999px;padding:4px 6px 4px 11px;font-size:12.5px;font-weight:600}
.tag button{all:unset;cursor:pointer;width:18px;height:18px;border-radius:50%;display:grid;place-items:center}
.tag button:hover{background:#D3E1FF}
.applied .clear{font-size:12.5px;font-weight:700;color:var(--muted);background:none;border:0;cursor:pointer;text-decoration:underline}
.tabs{display:flex;gap:28px;padding:0 22px;border-bottom:1px solid var(--line);overflow-x:auto}
.tabs button{all:unset;cursor:pointer;padding:15px 2px 13px;font-weight:700;color:var(--muted);border-bottom:2.5px solid transparent;display:flex;gap:8px;align-items:center;white-space:nowrap}
.tabs button:hover{color:var(--ink)}
.tabs button.on{color:var(--blue);border-bottom-color:var(--blue)}
.tabs .c{background:var(--line-2);color:var(--ink-2);font-size:11.5px;padding:2px 7px;border-radius:6px}
.tabs button.on .c{background:var(--blue-soft);color:var(--blue-ink)}
.tw{overflow-x:auto}
table{width:100%;border-collapse:collapse;min-width:980px}
thead th{background:#F6F8FC;text-align:left;font-size:13.5px;color:var(--ink-2);font-weight:700;padding:13px 16px;border-bottom:1px solid var(--line);white-space:nowrap;user-select:none}
thead th.s{cursor:pointer}
thead th.s:hover{color:var(--ink)}
thead th .ar{opacity:.35;margin-left:4px;font-size:11px}
thead th.sorted .ar{opacity:1;color:var(--blue)}
tbody td{padding:15px 16px;border-bottom:1px solid var(--line-2);vertical-align:middle}
tbody tr{transition:background .1s}
tbody tr:hover{background:#F8FAFF}
.pn{color:var(--blue);font-weight:700;font-size:14.5px;cursor:pointer;background:none;border:0;padding:0;font-variant-numeric:tabular-nums}
.pn:hover{text-decoration:underline}
.parts{color:var(--muted);font-size:12.5px;margin-top:3px;max-width:330px;line-height:1.35}
.parts b{color:var(--ink-2);font-weight:600}
.kl{color:var(--muted);font-size:12.5px;line-height:1.4;max-width:220px}
.kl .d{display:block;color:var(--ink-2);font-weight:600;font-variant-numeric:tabular-nums}
.mv b{display:block;font-weight:700;font-size:14px;line-height:1.35;max-width:400px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mv small{color:var(--muted);font-size:12px}
.dt{font-variant-numeric:tabular-nums;color:var(--ink-2);white-space:nowrap}
.dt small{display:block;color:var(--muted-2);font-size:11.5px}
.badge{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border-radius:7px;font-size:12px;font-weight:700;white-space:nowrap}
.badge::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.b-and{background:var(--blue-soft);color:var(--blue-ink)}
.b-arq{background:#EEF1F5;color:#475569}
.b-sup{background:var(--violet-soft);color:var(--violet)}
.b-sus{background:var(--amber-soft);color:var(--amber)}
.b-err{background:var(--red-soft);color:var(--red)}
.b-ok{background:var(--green-soft);color:var(--green)}
.b-warn{background:var(--amber-soft);color:var(--amber)}
.b-no{background:#EEF1F5;color:#475569}
.stack{display:flex;flex-direction:column;gap:5px;align-items:flex-start}
.empty{padding:56px 20px;text-align:center;color:var(--muted)}
.empty b{display:block;color:var(--ink);font-size:16px;margin-bottom:4px}
.pager{display:flex;justify-content:space-between;align-items:center;padding:14px 22px;gap:12px;flex-wrap:wrap}
.pager .info{color:var(--muted);font-size:13px}
.pager .ctl{display:flex;gap:10px;align-items:center;color:var(--muted);font-size:13px}
.pager select.inp{height:36px;width:76px}
.pager .pg{color:var(--ink-2);font-weight:600;min-width:52px;text-align:center}
.note{color:var(--muted);font-size:12.5px;margin:14px 2px 0;line-height:1.5}

/* ---------- gaveta de detalhes ---------- */
.scrim{position:fixed;inset:0;background:rgba(15,25,41,.45);opacity:0;pointer-events:none;transition:opacity .18s;z-index:50}
.scrim.open{opacity:1;pointer-events:auto}
.drawer{position:fixed;top:0;right:0;height:100vh;width:min(560px,100vw);background:#fff;z-index:51;transform:translateX(100%);transition:transform .22s ease;display:flex;flex-direction:column;box-shadow:-12px 0 40px rgba(15,25,41,.18)}
.drawer.open{transform:none}
.dh{padding:22px 24px 18px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:12px}
.dh small{color:var(--muted);font-weight:700;font-size:11.5px;letter-spacing:.12em}
.dh h3{margin:4px 0 8px;font-size:21px;letter-spacing:-.3px;font-variant-numeric:tabular-nums}
.db{padding:20px 24px;overflow:auto;flex:1}
.sec{margin-bottom:22px}
.sec h5{margin:0 0 10px;font-size:11.5px;letter-spacing:.12em;color:var(--muted);font-weight:800}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px 18px}
.fld small{display:block;color:var(--muted);font-size:12px;margin-bottom:2px}
.fld div{font-weight:600;line-height:1.4;word-break:break-word}
.fld.full{grid-column:1/3}
.cmp{display:grid;gap:10px}
.cmp .c{border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.cmp .c.now{border-color:#BFD3FF;background:#F6F9FF}
.cmp .c small{font-weight:800;color:var(--muted);font-size:11.5px;letter-spacing:.08em}
.cmp .c p{margin:6px 0 0;line-height:1.5}
.df{padding:16px 24px;border-top:1px solid var(--line);display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap}
.toast{position:fixed;bottom:22px;left:50%;transform:translate(-50%,20px);background:var(--navy);color:#fff;padding:10px 16px;border-radius:10px;font-weight:600;opacity:0;transition:.2s;z-index:60;pointer-events:none}
.toast.on{opacity:1;transform:translate(-50%,0)}

/* ---------- modo relatório / impressão ---------- */
body.rel .side,body.rel .filters,body.rel .pager .ctl,body.rel .panel-h .acts .btn:not(.keep),body.rel .insights,body.rel .day-r{display:none}
body.rel .app{grid-template-columns:1fr}
@media print{
  body{background:#fff}
  .side,.top,.filters,.pager .ctl,.panel-h .acts,.tabs,.insights,td:last-child,th:last-child,.drawer,.scrim{display:none!important}
  .app{display:block}.content{padding:0}
  .hero{box-shadow:none;-webkit-print-color-adjust:exact;print-color-adjust:exact}
  .panel,.kpi,.box{box-shadow:none}
  tr{break-inside:avoid}
}

/* ---------- responsivo ---------- */
@media (max-width:1180px){
  .row.r1{grid-template-columns:1fr 1fr 1fr}
  .row.r1 .search-f{grid-column:1/4}
  .kpis{grid-template-columns:repeat(2,1fr)}
  .insights{grid-template-columns:1fr 1fr}
  .insights .box:first-child{grid-column:1/3}
}
@media (max-width:900px){
  .app{grid-template-columns:1fr}
  .side{position:static;height:auto;padding:14px 16px;flex-direction:row;align-items:center;gap:14px;overflow-x:auto}
  .side h6,.side .foot,.brand small{display:none}
  .brand{padding:0}
  .nav{flex-direction:row}
  .nav button.on::before{display:none}
  .content{padding:18px}
  .top{padding:0 18px}
  .hero{flex-direction:column;align-items:flex-start}
  .hero h1{font-size:32px}
  .row.r1,.row.r2,.row.r3{grid-template-columns:1fr 1fr}
  .row.r1 .search-f{grid-column:1/3}
  .insights{grid-template-columns:1fr}.insights .box:first-child{grid-column:auto}
}
@media (max-width:560px){
  .kpis{grid-template-columns:1fr}
  .row.r1,.row.r2,.row.r3{grid-template-columns:1fr}
  .row.r1 .search-f{grid-column:auto}
  .panel-h{flex-direction:column;align-items:flex-start}
  .grid2{grid-template-columns:1fr}.fld.full{grid-column:auto}
}
</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <div class="brand"><div class="logo">KL</div><div><b>KL Rent a Car</b><small>Jurídico corporativo</small></div></div>
    <h6>MONITORAMENTO</h6>
    <nav class="nav">
      <button data-nav="geral" class="on"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>Visão geral</button>
      <button data-nav="processos"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>Processos</button>
      <button data-nav="falhas"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>Falhas de consulta<span class="cnt" id="navFalhas">0</span></button>
    </nav>
    <div class="foot nav"><button id="sobreBtn"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/></svg>Sobre o relatório</button></div>
  </aside>

  <main class="main">
    <header class="top">
      <div class="crumb">Jurídico<span>/</span><b id="crumb">Visão geral</b></div>
      <button class="btn soft sm keep" id="relBtn"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg><span>Modo relatório</span></button>
    </header>

    <div class="content">
      <section class="hero" id="topo">
        <div>
          <div class="eyebrow"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v18M5 21h14M3 7h18M6 7l-3 7a3 3 0 0 0 6 0zM18 7l-3 7a3 3 0 0 0 6 0z"/></svg>MONITORAMENTO PROCESSUAL</div>
          <h1>Painel Jurídico</h1>
          <p>Acompanhe as movimentações do tribunal e compare com o cadastro da KL.</p>
          <div class="chips" id="heroChips"></div>
        </div>
        <div class="when">
          <div class="ic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/></svg></div>
          <div><small>Consulta do relatório</small><b id="quando"></b><div class="sub" id="quandoKl"></div></div>
        </div>
      </section>

      <section class="kpis" id="kpis"></section>

      <section class="box day" id="dia">
        <div class="day-l">
          <div class="day-h">
            <div><h3>Resumo do dia</h3><p class="hint" id="diaHint"></p></div>
            <div class="dnav">
              <button class="btn sm" id="diaAnt" aria-label="Dia anterior">‹</button>
              <input type="date" class="inp" id="diaInp" aria-label="Dia">
              <button class="btn sm" id="diaProx" aria-label="Próximo dia">›</button>
              <button class="btn sm soft" id="diaHoje">Último dia</button>
            </div>
          </div>
          <div class="dstats">
            <button class="dstat" id="stMov"><span class="lb"><i style="background:var(--blue-2)"></i>Movimentações no dia</span><span class="big" id="nMov">0</span><small id="sMov"></small><span class="go">Ver na tabela →</span></button>
            <button class="dstat" id="stNovo"><span class="lb"><i style="background:var(--orange)"></i>Novos processos</span><span class="big" id="nNovo">0</span><small id="sNovo"></small><span class="go">Ver na tabela →</span></button>
          </div>
        </div>
        <div class="day-r">
          <div class="day-h" style="margin-bottom:4px"><div><h3>Últimos 21 dias</h3><p class="hint">Clique num dia para ver o resumo dele</p></div>
            <div class="leg"><span><i style="background:var(--blue-2)"></i>Movimentações</span><span><i style="background:var(--orange)"></i>Novos processos</span></div></div>
          <div class="days" id="days"></div>
        </div>
      </section>

      <section class="insights" id="insights">
        <div class="box"><h3>Movimentações por mês</h3><p class="hint">Clique numa barra para ver os processos que se moveram no mês</p><div class="months" id="months"></div></div>
        <div class="box"><h3>Tipos de movimentação</h3><p class="hint">Os mais frequentes na última movimentação</p><div class="rank" id="rankTipo"></div></div>
        <div class="box"><h3>Assuntos</h3><p class="hint">Os assuntos mais comuns</p><div class="rank" id="rankAssunto"></div></div>
      </section>

      <section class="panel" id="tabela">
        <div class="panel-h">
          <div><h2>Consulta de processos</h2><p id="sub"></p></div>
          <div class="acts">
            <button class="btn" id="printBtn"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="7"/></svg>Imprimir</button>
            <button class="btn primary keep" id="csvBtn"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/></svg>Exportar CSV</button>
          </div>
        </div>

        <div class="filters">
          <div class="row r1">
            <label class="f search-f">Buscar processo
              <div class="search"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
              <input class="inp" id="q" placeholder="Número, parte, juiz ou movimentação" autocomplete="off"><button class="x" id="qx" title="Limpar busca" aria-label="Limpar busca">✕</button></div>
            </label>
            <label class="f">Parte<select class="inp" id="fParte"></select></label>
            <label class="f">Situação no tribunal<select class="inp" id="fSit"></select></label>
            <label class="f">Movimentação<select class="inp" id="fTipo"></select></label>
            <label class="f">Período da movimentação<select class="inp" id="fPer">
              <option value="">Todo o período</option><option value="7">Últimos 7 dias</option><option value="15">Últimos 15 dias</option>
              <option value="30">Últimos 30 dias</option><option value="90">Últimos 90 dias</option><option value="180">Últimos 6 meses</option>
              <option value="m">Mês selecionado</option><option value="custom">Personalizado</option></select></label>
            <button class="btn soft" id="maisBtn" style="height:42px"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>Mais filtros<span id="maisN"></span></button>
          </div>
          <div class="row r2 more" id="more1">
            <label class="f">Cadastro na KL<select class="inp" id="fKl"><option value="">Todos</option><option>Sincronizado</option><option>Desatualizado</option><option>Não cadastrado</option><option>Só painel</option></select></label>
            <label class="f">Status na KL<select class="inp" id="fKlSt"><option value="">Todos</option><option>Em Andamento</option><option>Finalizado</option><option value="-">Sem cadastro</option></select></label>
            <label class="f">Posição da parte<select class="inp" id="fPolo"><option value="">Todas as posições</option><option>Autor</option><option>Réu</option><option>Autor e réu</option><option>Não identificado</option></select></label>
            <label class="f">Esfera<select class="inp" id="fEsf"><option value="">Todas</option><option>Juizado Especial</option><option>Justiça Comum</option><option>Criminal</option></select></label>
          </div>
          <div class="row r3 more" id="more2">
            <label class="f">Comarca<select class="inp" id="fCom"></select></label>
            <label class="f">Assunto<select class="inp" id="fAss"></select></label>
            <label class="f">Movimentação de<input type="date" class="inp" id="fDe"></label>
            <label class="f">Movimentação até<input type="date" class="inp" id="fAte"></label>
          </div>
          <div class="applied" id="applied"></div>
        </div>

        <div class="tabs" id="tabs"></div>
        <div class="tw"><table>
          <thead><tr>
            <th class="s" data-sort="n">Processo / Partes<span class="ar">↕</span></th>
            <th>Antes · KL</th>
            <th class="s" data-sort="tipo">Agora · Tribunal<span class="ar">↕</span></th>
            <th class="s" data-sort="data">Data<span class="ar">↕</span></th>
            <th class="s" data-sort="situacao">Situação<span class="ar">↕</span></th>
            <th style="text-align:right">Detalhes</th>
          </tr></thead>
          <tbody id="tb"></tbody>
        </table></div>
        <div class="pager">
          <div class="info" id="info"></div>
          <div class="ctl">Por página <select class="inp" id="pp"><option>10</option><option selected>25</option><option>50</option><option>100</option><option value="0">Todos</option></select>
            <button class="btn sm" id="prev">Anterior</button><span class="pg" id="pg"></span><button class="btn sm" id="next">Próxima</button></div>
        </div>
      </section>
      <p class="note" id="note"></p>
    </div>
  </main>
</div>

<div class="scrim" id="scrim"></div>
<aside class="drawer" id="drawer" role="dialog" aria-modal="true" aria-labelledby="dTitle">
  <div class="dh"><div><small id="dEy">PROCESSO</small><h3 id="dTitle"></h3><div id="dBadges" class="stack" style="flex-direction:row;flex-wrap:wrap"></div></div>
    <button class="btn ghost" id="dClose" aria-label="Fechar" style="height:38px">✕</button></div>
  <div class="db" id="dBody"></div>
  <div class="df" id="dFoot"></div>
</aside>
<div class="toast" id="toast"></div>

<script id="dados" type="application/json">__DADOS__</script>
<script>
(() => {
const {meta, regs} = JSON.parse(document.getElementById("dados").textContent);
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const norm = s => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const MESES = ["jan","fev","mar","abr","mai","jun","jul","ago","set","out","nov","dez"];
const fmtD = iso => iso ? iso.slice(8,10) + "/" + iso.slice(5,7) + "/" + iso.slice(0,4) : "—";
const dtLeitura = new Date(meta.leitura);
const hojeISO = meta.leitura.slice(0,10);
const diasAtras = iso => iso ? Math.round((new Date(hojeISO) - new Date(iso)) / 864e5) : null;
const brl = v => v == null ? "—" : v.toLocaleString("pt-BR", {style:"currency", currency:"BRL"});
regs.forEach(r => { r.grupos = r.grupos && r.grupos.length ? r.grupos : [(meta.partes || [meta.parte])[0]]; });
const PARTES_L = meta.partes || [meta.parte];
const ptCls = g => "pt p" + Math.max(0, PARTES_L.indexOf(g));
const ptTags = r => r.grupos.map(g => `<button class="${ptCls(g)}" data-pt="${esc(g)}" title="Filtrar por ${esc(g)}">${esc(g)}</button>`).join("");
regs.forEach((r, i) => { r._i = i; r._busca = norm([r.n, r.grupos.join(" "), r.n.replace(/\D/g,""), r.autor, r.reu, r.desc, r.juiz, r.juizo, r.classe, r.assunto, r.klMov, r.erro].join(" ")); });

regs.forEach(r => { r._dias = new Set(r.movs.map(m => m[0].slice(0,10))); r._meses = new Set(r.movs.map(m => m[0].slice(0,7))); });
const ok = regs.filter(r => r.sync !== "Falha");
/* contagens por dia */
const evDia = new Map(), procDia = new Map(), novoDia = new Map();
ok.forEach(r => { r.movs.forEach(m => { const d = m[0].slice(0,10); evDia.set(d, (evDia.get(d) || 0) + 1); });
  r._dias.forEach(d => procDia.set(d, (procDia.get(d) || 0) + 1)); if (r.dist) novoDia.set(r.dist, (novoDia.get(r.dist) || 0) + 1); });
const temDist = ok.some(r => r.dist);
const ultimoDia = [...evDia.keys(), ...novoDia.keys()].filter(d => d <= hojeISO).sort().at(-1) || hojeISO;
const addDia = (iso, n) => { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + n); return d.toISOString().slice(0,10); };
const SEM = ["dom","seg","ter","qua","qui","sex","sáb"];
const diaSemana = iso => SEM[new Date(iso + "T12:00:00").getDay()];
let diaSel = ultimoDia, diaModo = "";
const falhas = regs.filter(r => r.sync === "Falha");

/* ---------- cabeçalho ---------- */
const fmtQuando = d => `${d.getDate()} ${MESES[d.getMonth()]} ${d.getFullYear()} · ${String(d.getHours()).padStart(2,"0")}:${String(d.getMinutes()).padStart(2,"0")}`;
$("#quando").textContent = fmtQuando(dtLeitura);
if (meta.kl) $("#quandoKl").textContent = "Cadastro KL conferido em " + fmtQuando(new Date(meta.kl));
function desenharChips() {
  const sel = $("#fParte").value;
  $("#heroChips").innerHTML = PARTES_L.map(g => `<button class="chip ptc ${sel === g ? "on" : ""}" data-pt="${esc(g)}">${esc(g)} · ${regs.filter(r => r.grupos.includes(g) && r.sync !== "Falha").length}</button>`).join("")
    + [`Projudi TJAM`, meta.periodo.trim() !== "a" ? `Registro: ${meta.periodo}` : ""].filter(Boolean).map(t => `<span class="chip">${esc(t)}</span>`).join("");
}
document.addEventListener("click", e => { const b = e.target.closest("[data-pt]"); if (!b) return; e.stopPropagation();
  set("fParte", $("#fParte").value === b.dataset.pt ? "" : b.dataset.pt); if (b.classList.contains("ptc")) irPara("processos"); }, true);
$("#navFalhas").textContent = falhas.length;

/* ---------- KPIs ---------- */
const cad = ok.filter(r => r.klId);
const desat = ok.filter(r => r.sync === "Desatualizado").length;
const recentes = ok.filter(r => diasAtras(r.data) !== null && diasAtras(r.data) <= 30).length;
const andamento = ok.filter(r => r.situacao !== "Arquivado").length;
const pct = (a, b) => b ? (a / b * 100).toLocaleString("pt-BR", {maximumFractionDigits:1}) + "%" : "0%";
const ICON = {
  doc:'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/></svg>',
  pulse:'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12h4l3-8 4 16 3-8h4"/></svg>',
  check:'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
  warn:'<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>'
};
const kpis = [
  {ic:"doc", c:"", t:"Processos lidos", n:regs.length, s:`${ok.length} lidos com sucesso no Projudi`, go:() => setTab("todos")},
  {ic:"pulse", c:"v", t:"Movimentados em 30 dias", n:recentes, s:`${pct(recentes, ok.length)} dos processos lidos`, go:() => setTab("recentes")},
  {ic:"check", c:"g", t:"Cadastrados na KL", n:cad.length, s:desat ? `${desat} com movimentação a atualizar` : `Todos com a última movimentação em dia`, go:() => { setTab("todos"); set("fKl", desat ? "Desatualizado" : "Sincronizado"); }},
  {ic:"warn", c:"a", t:"Não encontrados / erro", n:falhas.length, s:falhas.length ? "Segredo de justiça ou nome parecido na busca" : "Nenhuma falha na leitura", go:() => setTab("falhas")},
];
$("#kpis").innerHTML = kpis.map((k, i) => `<button class="kpi" data-k="${i}"><div class="ic ${k.c}">${ICON[k.ic]}</div><div><h4>${k.t}</h4><div class="n">${k.n.toLocaleString("pt-BR")}</div><small>${esc(k.s)}</small></div></button>`).join("");
$("#kpis").addEventListener("click", e => { const b = e.target.closest(".kpi"); if (b) { kpis[b.dataset.k].go(); irPara("processos"); } });

/* ---------- opções dos filtros ---------- */
const contar = (lista, f) => { const m = new Map(); lista.forEach(r => { const k = f(r); if (k) m.set(k, (m.get(k) || 0) + 1); }); return [...m].sort((a, b) => b[1] - a[1]); };
const opts = (sel, todos, pares, sort) => { const p = sort ? [...pares].sort((a, b) => a[0].localeCompare(b[0], "pt-BR")) : pares;
  $(sel).innerHTML = `<option value="">${todos}</option>` + p.map(([k, n]) => `<option value="${esc(k)}">${esc(k)} (${n})</option>`).join(""); };
$("#fParte").innerHTML = `<option value="">Todas as partes</option>` + PARTES_L.map(g => `<option value="${esc(g)}">${esc(g)} (${regs.filter(r => r.grupos.includes(g)).length})</option>`).join("");
opts("#fSit", "Todas as situações", contar(regs, r => r.situacao));
opts("#fTipo", "Todos os tipos", contar(ok, r => r.tipo));
opts("#fCom", "Todas as comarcas", contar(ok, r => r.comarca), true);
opts("#fAss", "Todos os assuntos", contar(ok, r => r.assunto), true);

/* ---------- resumo visual ---------- */
let mesSel = "";
function desenharMeses() {
  const m = new Map(); ok.forEach(r => r.movs.forEach(x => { const k = x[0].slice(0,7); if (k) m.set(k, (m.get(k) || 0) + 1); }));
  const ks = [...m.keys()].sort(); if (!ks.length) { $("#months").innerHTML = '<span class="hint">Sem dados</span>'; return; }
  const [a0, m0] = ks[0].split("-").map(Number), [a1, m1] = ks.at(-1).split("-").map(Number), todos = [];
  for (let a = a0, mm = m0; a < a1 || (a === a1 && mm <= m1); mm === 12 ? (a++, mm = 1) : mm++) todos.push(`${a}-${String(mm).padStart(2,"0")}`);
  const mx = Math.max(...m.values());
  $("#months").innerHTML = todos.map(k => { const v = m.get(k) || 0; const [a, mm] = k.split("-");
    return `<div class="col ${mesSel === k ? "sel" : ""}" data-m="${k}" title="${MESES[mm-1]}/${a}: ${v} movimentação(ões)"><span class="v">${v || ""}</span><div class="bar" style="height:${Math.max(v / mx * 100, v ? 4 : 1.5)}%"></div><span class="lab">${MESES[mm-1]}</span></div>`; }).join("");
}
function desenharRank(sel, campo, filtroId, n) {
  const p = contar(ok, r => r[campo]).slice(0, n), mx = p.length ? p[0][1] : 1, atual = $(filtroId).value;
  $(sel).innerHTML = p.map(([k, v]) => `<button data-v="${esc(k)}" class="${atual === k ? "sel" : ""}"><span class="lbl">${esc(k)}</span><span class="val">${v}</span><span class="track"><span class="fill" style="display:block;width:${v / mx * 100}%"></span></span></button>`).join("");
}
$("#months").addEventListener("click", e => { const c = e.target.closest(".col"); if (!c) return;
  mesSel = mesSel === c.dataset.m ? "" : c.dataset.m; $("#fPer").value = mesSel ? "m" : ""; page = 1; render(); });
$("#rankTipo").addEventListener("click", e => { const b = e.target.closest("button"); if (b) set("fTipo", $("#fTipo").value === b.dataset.v ? "" : b.dataset.v); });
$("#rankAssunto").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { set("fAss", $("#fAss").value === b.dataset.v ? "" : b.dataset.v); abrirMais(true); } });

/* ---------- estado ---------- */
let tab = "todos", sortK = "data", sortDir = -1, page = 1, perPage = 25;
const FILTROS = ["fParte","fSit","fTipo","fPer","fKl","fKlSt","fPolo","fEsf","fCom","fAss","fDe","fAte"];
const ROTULO = {fParte:"Parte",fSit:"Situação",fTipo:"Movimentação",fPer:"Período",fKl:"Cadastro KL",fKlSt:"Status KL",fPolo:"Posição",fEsf:"Esfera",fCom:"Comarca",fAss:"Assunto",fDe:"De",fAte:"Até"};
function set(id, v) { $("#" + id).value = v; page = 1; render(); }

function passa(r, ignorarTab) {
  const q = norm($("#q").value.trim());
  if (q && !q.split(/\s+/).every(t => r._busca.includes(t) || r._busca.includes(t.replace(/\D/g,"") || "\u0000"))) return false;
  const v = id => $("#" + id).value;
  if (v("fParte") && !r.grupos.includes(v("fParte"))) return false;
  if (v("fSit") && r.situacao !== v("fSit")) return false;
  if (v("fTipo") && r.tipo !== v("fTipo")) return false;
  if (v("fKl") && r.sync !== v("fKl")) return false;
  if (v("fKlSt")) { if (v("fKlSt") === "-" ? r.klId : r.klStatus !== v("fKlSt")) return false; }
  if (v("fPolo") && r.polo !== v("fPolo")) return false;
  if (v("fEsf") && r.esfera !== v("fEsf")) return false;
  if (v("fCom") && r.comarca !== v("fCom")) return false;
  if (v("fAss") && r.assunto !== v("fAss")) return false;
  const per = v("fPer");
  if (per === "m" && mesSel) { if (!r._meses.has(mesSel)) return false; }
  if (diaModo === "mov" && !r._dias.has(diaSel)) return false;
  if (diaModo === "novo" && r.dist !== diaSel) return false;
  else if (per && per !== "custom" && per !== "m") { const d = diasAtras(r.data); if (d === null || d > +per) return false; }
  if (v("fDe") && (!r.data || r.data < v("fDe"))) return false;
  if (v("fAte") && (!r.data || r.data > v("fAte"))) return false;
  if (!ignorarTab) {
    if (tab === "recentes" && !(diasAtras(r.data) !== null && diasAtras(r.data) <= 30)) return false;
    if (tab === "desat" && r.sync !== "Desatualizado" && r.sync !== "Não cadastrado") return false;
    if (tab === "arq" && r.situacao !== "Arquivado") return false;
    if (tab === "falhas" && r.sync !== "Falha") return false;
  }
  return true;
}
const TABS = [["todos","Todos"],["recentes","Movimentações recentes"],["desat","A atualizar na KL"],["arq","Arquivados"],["falhas","Falhas de consulta"]];
function setTab(t) { tab = t; page = 1; render(); }
$("#tabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) setTab(b.dataset.t); });

/* ---------- tabela ---------- */
const sitBadge = s => `<span class="badge ${({"Em andamento":"b-and","Arquivado":"b-arq","Em instância superior":"b-sup","Suspenso":"b-sus","Falha de consulta":"b-err"})[s] || "b-and"}">${esc(s)}</span>`;
const syncBadge = s => `<span class="badge ${({"Sincronizado":"b-ok","Desatualizado":"b-warn","Não cadastrado":"b-no","Só painel":"b-arq","Falha":"b-err"})[s] || "b-arq"}">${s === "Sincronizado" ? "KL em dia" : s === "Falha" ? "Sem leitura" : esc(s)}</span>`;
const partes = r => r.reu ? `<b>${esc(r.autor)}</b> × ${esc(r.reu)}` : esc(r.autor);
const curto = (t, n) => t.length > n ? t.slice(0, n - 1).trimEnd() + "…" : t;

function ordenar(lista) {
  const f = {n: r => r.n, data: r => r.data || "", tipo: r => r.tipo || "", situacao: r => r.situacao}[sortK];
  return lista.sort((a, b) => { const x = f(a), y = f(b); return (x < y ? -1 : x > y ? 1 : 0) * sortDir || (b.data || "").localeCompare(a.data || ""); });
}
let atual = [];
function movDoDia(r) { const ms = r.movs.filter(m => m[0].startsWith(diaSel));
  return `<b title="${esc(ms[0][1])}">${esc(curto(ms[0][1], 140))}</b><small>${ms[0][0].slice(11,16)} em ${fmtD(diaSel)}${ms.length > 1 ? ` · +${ms.length - 1} no mesmo dia` : ""}</small>`; }
/* ---------- resumo do dia ---------- */
function desenharDia() {
  const ev = evDia.get(diaSel) || 0, pr = procDia.get(diaSel) || 0, nv = novoDia.get(diaSel) || 0;
  const ant = addDia(diaSel, -1), evA = evDia.get(ant) || 0, nvA = novoDia.get(ant) || 0;
  const delta = (a, b) => a === b ? "" : `<span class="cmpd ${a > b ? "up" : "dn"}">${a > b ? "▲" : "▼"} ${Math.abs(a - b)}</span>`;
  $("#diaInp").value = diaSel;
  $("#diaHint").textContent = `${diaSemana(diaSel)}, ${fmtD(diaSel)}${diaSel === hojeISO ? " · dia da leitura" : ""}`;
  $("#nMov").innerHTML = ev.toLocaleString("pt-BR") + delta(ev, evA);
  $("#sMov").textContent = ev ? `em ${pr} processo${pr > 1 ? "s" : ""} · dia anterior: ${evA}` : `nenhuma movimentação · dia anterior: ${evA}`;
  $("#nNovo").innerHTML = nv.toLocaleString("pt-BR") + delta(nv, nvA);
  $("#sNovo").textContent = temDist ? `distribuídos neste dia · dia anterior: ${nvA}` : "aguardando a próxima leitura do Projudi";
  $("#stMov").classList.toggle("on", diaModo === "mov"); $("#stNovo").classList.toggle("on", diaModo === "novo");
  $("#diaProx").disabled = diaSel >= hojeISO;
  const dias = []; for (let i = 20; i >= 0; i--) dias.push(addDia(hojeISO, -i));
  const mx = Math.max(1, ...dias.map(d => Math.max(evDia.get(d) || 0, novoDia.get(d) || 0)));
  $("#days").innerHTML = dias.map(d => { const e = evDia.get(d) || 0, n = novoDia.get(d) || 0, w = new Date(d + "T12:00:00").getDay();
    return `<div class="d ${d === diaSel ? "sel" : ""} ${w === 0 || w === 6 ? "fds" : ""}" data-d="${d}" title="${diaSemana(d)} ${fmtD(d)}: ${e} movimentação(ões), ${n} processo(s) novo(s)">
      <div class="pair"><div class="b m" style="height:${e / mx * 100}%"></div><div class="b n" style="height:${n / mx * 100}%"></div></div>
      <span class="lab">${d.slice(8,10)}/${d.slice(5,7)}</span></div>`; }).join("");
}
function irDia(d, modo) { diaSel = d > hojeISO ? hojeISO : d; if (modo !== undefined) diaModo = modo; page = 1; render(); }
$("#diaAnt").onclick = () => irDia(addDia(diaSel, -1));
$("#diaProx").onclick = () => irDia(addDia(diaSel, 1));
$("#diaHoje").onclick = () => irDia(ultimoDia);
$("#diaInp").onchange = e => e.target.value && irDia(e.target.value);
$("#days").addEventListener("click", e => { const d = e.target.closest(".d"); if (d) irDia(d.dataset.d); });
const verDia = modo => { if (diaModo === modo) { diaModo = ""; render(); return; } tab = "todos"; irDia(diaSel, modo); irPara("processos"); };
$("#stMov").onclick = () => verDia("mov");
$("#stNovo").onclick = () => verDia("novo");
function render() {
  // tabs com contagem respeitando os outros filtros
  const base = regs.filter(r => passa(r, true));
  const cnt = {todos: base.length, recentes: base.filter(r => diasAtras(r.data) !== null && diasAtras(r.data) <= 30).length,
    desat: base.filter(r => r.sync === "Desatualizado" || r.sync === "Não cadastrado").length,
    arq: base.filter(r => r.situacao === "Arquivado").length, falhas: base.filter(r => r.sync === "Falha").length};
  $("#tabs").innerHTML = TABS.map(([k, t]) => `<button data-t="${k}" class="${tab === k ? "on" : ""}">${t}<span class="c">${cnt[k]}</span></button>`).join("");

  atual = ordenar(regs.filter(r => passa(r)));
  perPage = +$("#pp").value;
  const rel = document.body.classList.contains("rel");
  const pp = perPage && !rel ? perPage : atual.length || 1, paginas = Math.max(1, Math.ceil(atual.length / pp));
  page = Math.min(Math.max(1, page), paginas);
  const ini = (page - 1) * pp, vis = atual.slice(ini, ini + pp);

  $("#tb").innerHTML = vis.length ? vis.map(r => `<tr>
    <td><button class="pn" data-i="${r._i}">${esc(r.n)}</button><div>${ptTags(r)}</div><div class="parts">${partes(r)}</div>${r.dist ? `<div class="dist ${r.dist === diaSel && diaModo === "novo" ? "new" : ""}">Distribuído em ${fmtD(r.dist)}</div>` : ""}</td>
    <td><div class="kl">${r.klId ? `<span class="d">${esc(curto(r.klMov || "(sem movimentação)", 48))}</span>${esc(r.klStatus)} · #${r.klId}` : r.sync === "Falha" ? "—" : r.sync === "Só painel" ? "Só no painel (não vai para a KL)" : "Não cadastrado"}</div></td>
    <td><div class="mv">${diaModo === "mov" && r._dias.has(diaSel) ? movDoDia(r) : r.desc ? `<b title="${esc(r.desc)}">${esc(curto(r.desc, 140))}</b><small>${esc(r.tipo)}</small>` : `<b style="color:var(--red)">${esc(r.erro || "Sem movimentação lida")}</b>`}</div></td>
    <td class="dt">${fmtD(r.data)}${r.data ? `<small>${diasAtras(r.data) === 0 ? "hoje" : diasAtras(r.data) === 1 ? "ontem" : "há " + diasAtras(r.data) + " dias"}</small>` : ""}</td>
    <td><div class="stack">${sitBadge(r.situacao)}${syncBadge(r.sync)}</div></td>
    <td style="text-align:right"><button class="btn sm" data-i="${r._i}">Ver</button></td></tr>`).join("")
    : `<tr><td colspan="6"><div class="empty"><b>Nenhum processo encontrado</b>Ajuste a busca ou limpe os filtros.<br><br><button class="btn sm" id="limparVazio">Limpar filtros</button></div></td></tr>`;
  const lv = $("#limparVazio"); if (lv) lv.onclick = limpar;

  $("#info").textContent = atual.length ? `Exibindo ${ini + 1}–${ini + vis.length} de ${atual.length} registro${atual.length > 1 ? "s" : ""}` : "Nenhum registro";
  $("#pg").textContent = `${page} / ${paginas}`;
  $("#prev").disabled = page <= 1; $("#next").disabled = page >= paginas;
  document.querySelectorAll("thead th.s").forEach(th => { const on = th.dataset.sort === sortK; th.classList.toggle("sorted", on);
    th.querySelector(".ar").textContent = on ? (sortDir > 0 ? "↑" : "↓") : "↕"; th.setAttribute("aria-sort", on ? (sortDir > 0 ? "ascending" : "descending") : "none"); });

  // filtros aplicados
  const tags = [];
  if ($("#q").value.trim()) tags.push(["q", `Busca: “${$("#q").value.trim()}”`]);
  if (diaModo) tags.push(["dia", `${diaModo === "mov" ? "Movimentou em" : "Novo em"} ${fmtD(diaSel)}`]);
  FILTROS.forEach(id => { const el = $("#" + id); if (!el.value) return;
    let t = el.tagName === "SELECT" ? el.options[el.selectedIndex].text.replace(/ \(\d+\)$/, "") : fmtD(el.value);
    if (id === "fPer" && el.value === "m") t = mesSel ? `${MESES[+mesSel.slice(5) - 1]}/${mesSel.slice(0,4)}` : "Mês";
    if (id === "fPer" && el.value === "custom") return;
    tags.push([id, `${ROTULO[id]}: ${t}`]); el.classList.add("act"); });
  FILTROS.forEach(id => { if (!$("#" + id).value) $("#" + id).classList.remove("act"); });
  $("#applied").innerHTML = tags.length ? tags.map(([id, t]) => `<span class="tag">${esc(t)}<button data-x="${id}" aria-label="Remover filtro">✕</button></span>`).join("") + `<button class="clear" id="limpar">Limpar tudo</button>` : "";
  const lp = $("#limpar"); if (lp) lp.onclick = limpar;
  const nMais = ["fKl","fKlSt","fPolo","fEsf","fCom","fAss","fDe","fAte"].filter(id => $("#" + id).value).length;
  $("#maisN").textContent = nMais ? ` (${nMais})` : "";
  $("#qx").style.display = $("#q").value ? "block" : "none";
  $("#sub").textContent = `${regs.length} processos da busca “${meta.parte}” no Projudi · ${atual.length} na seleção atual`;
  desenharChips(); desenharDia(); desenharMeses(); desenharRank("#rankTipo", "tipo", "#fTipo", 6); desenharRank("#rankAssunto", "assunto", "#fAss", 6);
}
function limpar() { $("#q").value = ""; FILTROS.forEach(id => $("#" + id).value = ""); mesSel = ""; diaModo = ""; tab = "todos"; page = 1; render(); }
$("#applied").addEventListener("click", e => { const b = e.target.closest("[data-x]"); if (!b) return;
  if (b.dataset.x === "q") $("#q").value = ""; else if (b.dataset.x === "dia") diaModo = ""; else { $("#" + b.dataset.x).value = ""; if (b.dataset.x === "fPer") mesSel = ""; } page = 1; render(); });

let tmr; $("#q").addEventListener("input", () => { clearTimeout(tmr); tmr = setTimeout(() => { page = 1; render(); }, 120); });
$("#qx").onclick = () => { $("#q").value = ""; page = 1; render(); $("#q").focus(); };
FILTROS.forEach(id => $("#" + id).addEventListener("change", () => {
  if (id === "fPer") { if ($("#fPer").value !== "m") mesSel = ""; if ($("#fPer").value === "custom") { abrirMais(true); $("#fDe").focus(); } }
  if ((id === "fDe" || id === "fAte") && $("#" + id).value && !["custom",""].includes($("#fPer").value)) { $("#fPer").value = "custom"; mesSel = ""; }
  page = 1; render(); }));
$("#pp").onchange = () => { page = 1; render(); };
$("#prev").onclick = () => { page--; render(); };
$("#next").onclick = () => { page++; render(); };
document.querySelectorAll("thead th.s").forEach(th => th.onclick = () => { if (sortK === th.dataset.sort) sortDir *= -1; else { sortK = th.dataset.sort; sortDir = th.dataset.sort === "data" ? -1 : 1; } render(); });
function abrirMais(forcar) { const ab = forcar === true ? true : !$("#more1").classList.contains("open");
  $("#more1").classList.toggle("open", ab); $("#more2").classList.toggle("open", ab); $("#maisBtn").classList.toggle("on", ab); }
$("#maisBtn").onclick = () => abrirMais();

/* ---------- detalhes ---------- */
const fld = (t, v, full) => `<div class="fld${full ? " full" : ""}"><small>${t}</small><div>${v ? esc(v) : "—"}</div></div>`;
let ultimoFoco;
function abrir(i) {
  const r = regs[i]; ultimoFoco = document.activeElement;
  $("#dEy").textContent = r.esfera ? r.esfera.toUpperCase() : "PROCESSO";
  $("#dTitle").textContent = r.n;
  $("#dBadges").innerHTML = sitBadge(r.situacao) + syncBadge(r.sync) + (r.klDup ? '<span class="badge b-warn">Duplicado na KL</span>' : "");
  $("#dBody").innerHTML = `
    ${r.erro ? `<div class="sec"><div class="cmp"><div class="c" style="border-color:#F5C2C2;background:#FFF7F7"><small style="color:var(--red)">FALHA NA CONSULTA</small><p>${esc(r.erro)}</p></div></div></div>` : ""}
    <div class="sec"><h5>MOVIMENTAÇÃO</h5><div class="cmp">
      <div class="c now"><small>AGORA · TRIBUNAL ${r.data ? "· " + fmtD(r.data) : ""}</small><p>${r.desc ? esc(r.desc) : "—"}</p></div>
      <div class="c"><small>ANTES · KL ${r.klId ? "· #" + r.klId + " · " + esc(r.klStatus) : ""}</small><p>${r.klId ? esc(r.klMov || "(vazio)") : "Não cadastrado no Jurídico da KL"}</p></div>
    </div></div>
    <div class="sec"><h5>PARTES</h5><div class="grid2">${fld("Autor / Requerente", r.autor, true)}${fld("Réu / Requerido", r.reu, true)}${fld("Parte monitorada", r.grupos.join(", "))}${fld("Posição no processo", r.polo)}</div></div>
    <div class="sec"><h5>DADOS DO PROCESSO</h5><div class="grid2">
      ${fld("Classe", r.classe, true)}${fld("Assunto", r.assunto)}${fld("Valor da causa", r.valor)}
      ${fld("Juízo", r.juizo, true)}${fld("Juiz(a)", r.juiz)}${fld("Comarca", r.comarca)}
      ${fld("Status no Projudi", r.statusProj || (r.erro ? "" : "Em andamento"))}${fld("Distribuição", r.dist ? fmtD(r.dist) : "")}</div></div>
    ${r.movs.length ? `<div class="sec"><h5>HISTÓRICO DE MOVIMENTAÇÕES (${r.movs.length})</h5><ul class="tl" id="tl">${r.movs.map((m, k) =>
      `<li class="${m[0].startsWith(diaSel) && k ? "hl" : ""}" ${k >= 8 ? 'hidden' : ""}><small>${fmtD(m[0].slice(0,10))} ${m[0].slice(11,16)}</small><p>${esc(m[1])}</p></li>`).join("")}</ul>
      ${r.movs.length > 8 ? `<button class="more-mv" id="tlMais">Mostrar todas as ${r.movs.length}</button>` : ""}</div>` : ""}`;
  const tm = $("#tlMais"); if (tm) tm.onclick = () => { document.querySelectorAll("#tl li[hidden]").forEach(li => li.hidden = false); tm.remove(); };
  $("#dFoot").innerHTML = `<button class="btn" id="cpy">Copiar número</button>` +
    (r.klId ? `<a class="btn primary" href="${esc(meta.klUrl)}/juridico/editar/${r.klId}" target="_blank" rel="noopener">Abrir na KL</a>` : "");
  $("#cpy").onclick = () => copiar(r.n);
  $("#drawer").classList.add("open"); $("#scrim").classList.add("open"); $("#dClose").focus();
}
function fechar() { $("#drawer").classList.remove("open"); $("#scrim").classList.remove("open"); ultimoFoco && ultimoFoco.focus(); }
$("#tb").addEventListener("click", e => { const b = e.target.closest("[data-i]"); if (b) abrir(+b.dataset.i); });
$("#dClose").onclick = fechar; $("#scrim").onclick = fechar;
document.addEventListener("keydown", e => {
  if (e.key === "Escape" && $("#drawer").classList.contains("open")) fechar();
  if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); irPara("processos"); $("#q").focus(); }
});
function toast(t) { const el = $("#toast"); el.textContent = t; el.classList.add("on"); clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("on"), 1800); }
function copiar(t) { (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(() => toast("Número copiado"), () => {
  const a = document.createElement("textarea"); a.value = t; document.body.append(a); a.select(); document.execCommand("copy"); a.remove(); toast("Número copiado"); }); }

/* ---------- CSV, impressão, modo relatório ---------- */
$("#csvBtn").onclick = () => {
  const cab = ["Processo","Autor","Réu","Parte monitorada","Posição","Classe","Assunto","Juízo","Comarca","Esfera","Juiz","Valor da causa","Distribuição","Situação no tribunal","Data últ. movimentação","Tipo","Última movimentação (tribunal)","ID KL","Status KL","Última movimentação (KL)","Cadastro KL","Falha"];
  const cel = v => { v = String(v ?? ""); return /[;"\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
  const linhas = atual.map(r => [r.n, r.autor, r.reu, r.grupos.join(", "), r.polo, r.classe, r.assunto, r.juizo, r.comarca, r.esfera, r.juiz, r.valor, fmtD(r.dist).replace("—",""), r.situacao, fmtD(r.data).replace("—",""), r.tipo, r.desc, r.klId ?? "", r.klStatus, r.klMov, r.sync, r.erro].map(cel).join(";"));
  const blob = new Blob(["﻿" + [cab.join(";"), ...linhas].join("\r\n")], {type: "text/csv;charset=utf-8"});
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `processos_juridico_${hojeISO}.csv`; a.click(); URL.revokeObjectURL(a.href);
  toast(`${atual.length} processos exportados`);
};
$("#printBtn").onclick = () => window.print();
$("#relBtn").onclick = () => { const on = document.body.classList.toggle("rel");
  $("#relBtn span").textContent = on ? "Sair do modo relatório" : "Modo relatório"; render(); };

/* ---------- navegação lateral ---------- */
function irPara(alvo) {
  document.querySelectorAll(".nav [data-nav]").forEach(b => b.classList.toggle("on", b.dataset.nav === alvo));
  $("#crumb").textContent = {geral:"Visão geral", processos:"Processos", falhas:"Falhas de consulta"}[alvo];
  if (alvo === "falhas") setTab("falhas");
  (alvo === "geral" ? $("#topo") : $("#tabela")).scrollIntoView({behavior:"smooth", block:"start"});
}
document.querySelectorAll(".nav [data-nav]").forEach(b => b.onclick = () => { if (b.dataset.nav === "processos" && tab === "falhas") setTab("todos"); irPara(b.dataset.nav); });
$("#sobreBtn").onclick = () => {
  $("#dEy").textContent = "SOBRE"; $("#dTitle").textContent = "Sobre o relatório"; $("#dBadges").innerHTML = "";
  $("#dBody").innerHTML = `<div class="sec"><h5>DE ONDE VÊM OS DADOS</h5><p style="line-height:1.6;margin:0">O bot pesquisou a parte <b>${esc(meta.parte)}</b> no Projudi do TJAM (processos registrados de ${esc(meta.periodo)}), abriu cada processo e leu os dados da capa e a última movimentação. Em seguida comparou com o Jurídico do sistema da KL.</p></div>
    <div class="sec"><h5>COMO LER</h5><div class="grid2">
      ${fld("KL em dia","A última movimentação na KL é igual ou mais nova que a do tribunal.",true)}
      ${fld("Desatualizado","O tribunal tem movimentação mais nova que a registrada na KL.",true)}
      ${fld("Não cadastrado","O processo não existe no Jurídico da KL.",true)}
      ${fld("Falha de consulta","O bot não conseguiu ler o processo (ex.: segredo de justiça) ou a busca trouxe um nome parecido.",true)}</div></div>
    <div class="sec"><h5>DATAS</h5><div class="grid2">${fld("Leitura do Projudi", fmtQuando(dtLeitura))}${fld("Cadastro da KL conferido", meta.kl ? fmtQuando(new Date(meta.kl)) : "")}${fld("Painel gerado", fmtQuando(new Date(meta.gerado)))}</div></div>
    <div class="sec"><h5>ATALHOS</h5><p style="margin:0;line-height:1.6"><b>/</b> vai para a busca · <b>Esc</b> fecha este painel · clique nas barras e listas do resumo para filtrar.</p></div>`;
  $("#dFoot").innerHTML = ""; ultimoFoco = document.activeElement;
  $("#drawer").classList.add("open"); $("#scrim").classList.add("open"); $("#dClose").focus();
};

$("#note").textContent = `Dados da leitura do Projudi de ${fmtD(hojeISO)} e do cadastro da KL${meta.kl ? " de " + fmtD(meta.kl.slice(0,10)) : ""}. A ligação “Abrir na KL” exige estar logado no sistema.`;
render();
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
