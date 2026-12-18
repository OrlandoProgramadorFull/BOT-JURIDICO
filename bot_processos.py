# -*- coding: utf-8 -*-
"""
Bot de Processos KL
-------------------
1. Abre o Jurídico do sistema da KL (sistema.klrentacar.com.br/juridico/listar)
   e lê todos os processos cadastrados (número + botão de editar).
2. Consulta cada número na API Pública do DataJud (CNJ) - sem login, sem captcha.
3. Compara a última movimentação do tribunal com a que está no sistema da KL.
4. Gera um relatório (Excel + HTML) com o que mudou.
5. Se rodar com --gravar, atualiza o campo "Última movimentação" no sistema da KL.

Uso:
    python bot_processos.py                 -> só relatório (não altera nada)
    python bot_processos.py --gravar        -> relatório + grava no sistema da KL
    python bot_processos.py --login         -> abre o navegador para você entrar no sistema da KL
    python bot_processos.py --limite 5      -> processa só os 5 primeiros (teste)
"""
import argparse
import configparser
import html
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

PASTA = Path(__file__).resolve().parent
CFG = configparser.ConfigParser()
CFG.read(PASTA / "config.ini", encoding="utf-8")

KL_URL = CFG.get("kl", "url", fallback="https://sistema.klrentacar.com.br").rstrip("/")
KL_LOGIN = CFG.get("kl", "login", fallback="").strip()
KL_SENHA = CFG.get("kl", "senha", fallback="").strip()
PERFIL = PASTA /CFG.get("kl", "pasta_perfil_navegador", fallback="perfil_navegador")
SO_EM_ANDAMENTO = CFG.getboolean("kl", "somente_em_andamento", fallback=True)
DATAJUD_KEY = CFG.get("datajud", "api_key", fallback="").strip()
DATAJUD_URL = "https://api-publica.datajud.cnj.jus.br/api_publica_{trib}/_search"
PAUSA_API = CFG.getfloat("datajud", "pausa_entre_consultas_seg", fallback=1.2)
PASTA_REL = PASTA / CFG.get("saida", "pasta_relatorios", fallback="relatorios")
ESTADO = PASTA / "estado.json"

# --------------------------------------------------------------------------
# Número CNJ -> tribunal (índice da API DataJud)
# NNNNNNN-DD.AAAA.J.TR.OOOO
# --------------------------------------------------------------------------
UF_TJ = {
    "01": "tjac", "02": "tjal", "03": "tjap", "04": "tjam", "05": "tjba", "06": "tjce",
    "07": "tjdft", "08": "tjes", "09": "tjgo", "10": "tjma", "11": "tjmt", "12": "tjms",
    "13": "tjmg", "14": "tjpa", "15": "tjpb", "16": "tjpr", "17": "tjpe", "18": "tjpi",
    "19": "tjrj", "20": "tjrn", "21": "tjrs", "22": "tjro", "23": "tjrr", "24": "tjsc",
    "25": "tjse", "26": "tjsp", "27": "tjto",
}


def normalizar_numero(txt):
    """Devolve os 20 dígitos do número CNJ, ou None se não for um número válido."""
    if not txt:
        return None
    # aceita "0001574-72.2024.5.11.0006", "0033214.64.2024.8.04.1000",
    # e o caso "0687249-46.2023.8.4.0001" (TR com 1 dígito)
    m = re.search(r"(\d{7})\D?(\d{2})\D?(\d{4})\D?(\d)\D?(\d{1,2})\D?(\d{4})", txt)
    if not m:
        return None
    n, dv, ano, j, tr, orig = m.groups()
    return f"{n}{dv}{ano}{j}{tr.zfill(2)}{orig}"


def formatar_numero(d20):
    return f"{d20[0:7]}-{d20[7:9]}.{d20[9:13]}.{d20[13]}.{d20[14:16]}.{d20[16:20]}"


def tribunal_do_numero(d20):
    j, tr = d20[13], d20[14:16]
    if j == "8":
        return UF_TJ.get(tr)
    if j == "5":
        return f"trt{int(tr)}"
    if j == "4":
        return f"trf{int(tr)}"
    if j == "3":
        return "stj"
    return None


# --------------------------------------------------------------------------
# DataJud
# --------------------------------------------------------------------------
def consultar_datajud(d20, sessao):
    trib = tribunal_do_numero(d20)
    if not trib:
        return {"erro": "tribunal não identificado pelo número"}
    try:
        r = sessao.post(
            DATAJUD_URL.format(trib=trib),
            headers={"Authorization": f"APIKey {DATAJUD_KEY}", "Content-Type": "application/json"},
            data=json.dumps({"query": {"match": {"numeroProcesso": d20}}, "size": 10}),
            timeout=40,
        )
    except requests.RequestException as e:
        return {"erro": f"falha de conexão com a API: {e}"}
    if r.status_code == 401 or r.status_code == 403:
        return {"erro": "chave da API recusada - veja a chave atual em datajud-wiki.cnj.jus.br/api-publica/acesso"}
    if r.status_code != 200:
        return {"erro": f"API respondeu {r.status_code}"}
    hits = r.json().get("hits", {}).get("hits", [])
    if not hits:
        return {"erro": "não encontrado na API (segredo de justiça, ainda não enviado ao CNJ, ou número errado)", "tribunal": trib}
    return {"tribunal": trib, "ultima": ultima_movimentacao(hits)}


def ultima_movimentacao(hits):
    """Pega a movimentação mais recente entre todos os graus devolvidos."""
    melhor = None
    for h in hits:
        s = h.get("_source", {})
        grau = s.get("grau", "")
        for mv in s.get("movimentos", []) or []:
            dh = mv.get("dataHora") or ""
            if not dh:
                continue
            if melhor is None or dh > melhor["dataHora"]:
                comps = [c.get("nome") or c.get("descricao") or "" for c in (mv.get("complementosTabelados") or [])]
                comps = [c for c in comps if c]
                melhor = {"dataHora": dh, "nome": mv.get("nome", ""), "complementos": comps, "grau": grau}
    return melhor


def data_da_mov(mov):
    try:
        return datetime.fromisoformat(mov["dataHora"].replace("Z", "+00:00")[:19])
    except Exception:
        return None


def texto_mov(mov):
    d = data_da_mov(mov)
    data = d.strftime("%d/%m/%Y") if d else mov["dataHora"][:10]
    txt = f"{data} - {mov['nome']}"
    if mov.get("complementos"):
        txt += " (" + "; ".join(mov["complementos"][:2]) + ")"
    return txt


def data_no_texto_kl(txt):
    """Tenta achar uma data dd/mm/aaaa no texto que está hoje no sistema da KL."""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", txt or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def precisa_atualizar(texto_kl, mov):
    """True se a movimentação do tribunal é mais nova do que a do sistema da KL."""
    if not mov:
        return False
    novo = texto_mov(mov)
    if (texto_kl or "").strip().lower() == novo.strip().lower():
        return False
    d_trib = data_da_mov(mov)
    d_kl = data_no_texto_kl(texto_kl)
    if d_trib and d_kl:
        return d_trib.date() > d_kl.date()
    return True  # sem data no sistema da KL -> atualiza


# --------------------------------------------------------------------------
# Sistema da KL (Playwright, perfil de navegador próprio do bot)
# --------------------------------------------------------------------------
def abrir_navegador(p, visivel):
    PERFIL.mkdir(exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(PERFIL), headless=not visivel, channel="chrome", viewport={"width": 1500, "height": 900}
    )


def _na_lista_juridico(page, timeout):
    try:
        page.wait_for_selector("text=Lista Jurídico", timeout=timeout)
        return True
    except Exception:
        return False


def login_kl(page):
    """Preenche a tela de login da KL com o login/senha do config.ini."""
    if not KL_LOGIN or not KL_SENHA:
        return False
    try:
        senha = page.locator("input[type='password']").first
        senha.wait_for(state="visible", timeout=10000)
        usuario = page.locator(
            "input[type='email'], input[type='text'], input[name*='login' i], input[name*='user' i], input:not([type])"
        ).first
        usuario.fill(KL_LOGIN)
        senha.fill(KL_SENHA)
        botao = page.locator("button[type='submit'], input[type='submit'], button:has-text('Entrar'), button:has-text('Login'), button:has-text('Acessar')").first
        if botao.count():
            botao.click()
        else:
            senha.press("Enter")
        page.wait_for_load_state("domcontentloaded")
        time.sleep(3)
        return True
    except Exception:
        return False


def esta_logado(page):
    page.goto(f"{KL_URL}/juridico/listar", wait_until="domcontentloaded")
    if _na_lista_juridico(page, 20000):
        return True
    # sessão expirada: tenta entrar com o login do config.ini
    if login_kl(page):
        page.goto(f"{KL_URL}/juridico/listar", wait_until="domcontentloaded")
        return _na_lista_juridico(page, 20000)
    return False


LER_LINHAS_JS = r"""
() => {
  const rows = [...document.querySelectorAll('tbody tr')];
  const head = [...document.querySelectorAll('thead th')].map(th => th.innerText.trim().toLowerCase());
  const iMov = head.findIndex(h => h.startsWith('última movimentação') || h.startsWith('ultima movimentacao'));
  const iStatus = head.findIndex(h => h.startsWith('status'));
  const iAutor = head.findIndex(h => h.startsWith('autor'));
  const iReu = head.findIndex(h => h.startsWith('réu') || h.startsWith('reu'));
  return rows.map((tr, idx) => {
    const tds = [...tr.querySelectorAll('td')];
    const a = tr.querySelector('a');
    return {
      linha: idx,
      processo: a ? a.innerText.trim() : (tds[3] ? tds[3].innerText.trim() : ''),
      mov: iMov >= 0 && tds[iMov] ? tds[iMov].innerText.trim() : '',
      status: iStatus >= 0 && tds[iStatus] ? tds[iStatus].innerText.trim() : '',
      autor: iAutor >= 0 && tds[iAutor] ? tds[iAutor].innerText.trim() : '',
      reu: iReu >= 0 && tds[iReu] ? tds[iReu].innerText.trim() : '',
      temEditar: !!tr.querySelector('button[title="Editar processo"]'),
    };
  });
}
"""


KL_API = CFG.get("kl", "api", fallback="https://api.klrentacar.com.br").rstrip("/")


def _token_kl(page):
    """Abre a lista do Jurídico e captura o cabeçalho de autorização que a tela usa na API."""
    capt = {}

    def pegar(req):
        if "/juridico/listar" in req.url and KL_API.split("//")[1] in req.url:
            capt.update(req.headers)
    page.on("request", pegar)
    try:
        for tentativa in range(1, 4):  # a KL às vezes demora: tenta 3 vezes antes de desistir
            try:
                page.goto(f"{KL_URL}/juridico/listar", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_selector("tbody tr", timeout=60000)
            except Exception as e:
                if tentativa == 3:
                    raise
                print(f"  KL lenta ao abrir o Jurídico (tentativa {tentativa}/3): {str(e).splitlines()[0][:80]}", flush=True)
                time.sleep(30 * tentativa)
                continue
            fim = time.time() + 10
            while "authorization" not in capt and time.time() < fim:
                time.sleep(0.3)
            if "authorization" in capt:
                break
    finally:
        page.remove_listener("request", pegar)
    if "authorization" not in capt:
        raise RuntimeError("não consegui a autorização da API da KL (a tela do Jurídico abriu?)")
    return {"authorization": capt["authorization"]}


def ler_processos_kl(page):
    """Lê TODOS os processos do Jurídico da KL pela API (todas as páginas, todos os status).
    A tela só mostra 200 e, por padrão, só os 'Em Andamento' - não serve para saber o que já existe."""
    auth = _token_kl(page)
    todos, pagina = [], 1
    while True:
        r = page.context.request.get(f"{KL_API}/juridico/listar?page={pagina}&perPage=200", headers=auth, timeout=60000)
        if not r.ok:
            raise RuntimeError(f"API da KL respondeu {r.status} ao listar processos")
        d = r.json()
        lista = next((v for v in d.values() if isinstance(v, list)), []) if isinstance(d, dict) else d
        todos += lista
        total = d.get("total", len(todos)) if isinstance(d, dict) else len(todos)
        if not lista or len(todos) >= total or pagina > 100:
            break
        pagina += 1
    return [{
        "linha": None,
        "id": x.get("pro_ju_id"),
        "processo": (x.get("pro_ju_processo") or "").strip(),
        "mov": (x.get("ult_movimentacao") or "").strip(),
        "status": (x.get("pro_status") or "").strip(),
        "autor": (x.get("pro_ju_autor") or "").strip(),
        "reu": (x.get("pro_ju_reu") or "").strip(),
        "temEditar": x.get("pro_ju_id") is not None,
    } for x in todos]


def gravar_movimentacao(page, linha, texto, processo=None, id_kl=None):
    """Abre o 'Editar processo', preenche Última movimentação e salva.
    Com id_kl abre direto /juridico/editar/<id> (não depende da lista, que só mostra 200)."""
    if id_kl is not None:
        edit = page.context.new_page()
        edit.goto(f"{KL_URL}/juridico/editar/{id_kl}", wait_until="domcontentloaded")
        return _salvar_edicao(edit, texto)
    page.goto(f"{KL_URL}/juridico/listar", wait_until="domcontentloaded")
    page.wait_for_selector("tbody tr", timeout=30000)
    time.sleep(1.5)
    if processo:
        linhas = page.locator("tbody tr").filter(has_text=processo)
        if linhas.count() != 1:
            raise RuntimeError(f"achei {linhas.count()} linhas com o processo {processo} na lista da KL")
        botao = linhas.first.locator('button[title="Editar processo"]')
    else:
        botao = page.locator("tbody tr").nth(linha).locator('button[title="Editar processo"]')
    with page.context.expect_page(timeout=15000) as nova:
        botao.click()
    edit = nova.value
    edit.wait_for_load_state("domcontentloaded")
    return _salvar_edicao(edit, texto)


def _salvar_edicao(edit, texto):
    edit.wait_for_selector("text=Editar Processo", timeout=30000)
    # espera o formulário carregar os dados do processo antes de mexer
    edit.wait_for_function("() => [...document.querySelectorAll('input')].some(i => i.value && i.value.length > 5)", timeout=30000)

    avisos = []
    edit.on("dialog", lambda d: (avisos.append(d.message), d.accept() if d.type == "alert" else d.dismiss()))

    campo = edit.locator(
        "xpath=//label[contains(normalize-space(.),'Última movimentação')]/following::input[1]"
    ).first
    campo.fill(texto[:250])
    reafirmar_status(edit)
    try:
        confirmar_salvar(edit)
    finally:
        try:
            edit.close()
        except Exception:
            pass
    return avisos


def reafirmar_status(edit, status=None):
    """A KL guarda 'Em_Andamento', mas a API só aceita 'Em Andamento' ao salvar: se o Status não for
    escolhido de novo na tela, o salvamento é recusado (erro 400). Escolhe o status atual (ou o pedido)."""
    sel = edit.locator("xpath=//label[contains(normalize-space(.),'Status')]/following::select[1]").first
    atual = status or sel.evaluate("s => s.options[s.selectedIndex] ? s.options[s.selectedIndex].text.trim() : ''")
    if not atual or atual.lower().startswith("selecione"):
        atual = "Em Andamento"
    outro = "Finalizado" if atual != "Finalizado" else "Em Andamento"
    sel.select_option(label=outro)   # troca e volta, para a tela registrar a escolha
    sel.select_option(label=atual)


def confirmar_salvar(edit):
    """Clica em Salvar e só aceita se a API da KL responder OK."""
    with edit.expect_response(lambda r: r.request.method in ("PUT", "PATCH", "POST") and "/juridico" in r.url,
                              timeout=30000) as resp:
        edit.get_by_role("button", name=re.compile("Salvar", re.I)).click()
    r = resp.value
    if not r.ok:
        try:
            msg = r.json().get("message")
        except Exception:
            msg = r.text()[:200]
        raise RuntimeError(f"a KL recusou o salvamento ({r.status}): {msg}")
    time.sleep(1.5)


# --------------------------------------------------------------------------
# Relatórios
# --------------------------------------------------------------------------
def salvar_relatorios(linhas, gravou):
    PASTA_REL.mkdir(exist_ok=True)
    agora = datetime.now()
    base = PASTA_REL / f"processos_{agora:%Y-%m-%d_%H%M}"

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = "Processos"
        cab = ["Processo", "Tribunal", "Autor", "Réu", "No sistema da KL", "Última movimentação (tribunal)", "Situação"]
        ws.append(cab)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="0F1929")
        cores = {"ATUALIZADO": "C6EFCE", "NOVIDADE": "FFEB9C", "ERRO": "FFC7CE"}
        for l in linhas:
            ws.append([l["processo"], l.get("tribunal", ""), l["autor"], l["reu"], l["mov_kl"], l.get("mov_trib", ""), l["situacao"]])
            chave = next((k for k in cores if l["situacao"].upper().startswith(k)), None)
            if chave:
                for c in ws[ws.max_row]:
                    c.fill = PatternFill("solid", fgColor=cores[chave])
        for col, w in zip("ABCDEFG", [28, 10, 30, 22, 45, 55, 45]):
            ws.column_dimensions[col].width = w
        ws.freeze_panes = "A2"
        wb.save(f"{base}.xlsx")
    except ImportError:
        pass

    novidades = [l for l in linhas if l["situacao"].startswith(("NOVIDADE", "ATUALIZADO"))]
    erros = [l for l in linhas if l["situacao"].startswith("ERRO")]
    def tabela(itens):
        if not itens:
            return "<p><i>Nenhum.</i></p>"
        r = ["<table><tr><th>Processo</th><th>Partes</th><th>Antes (KL)</th><th>Agora (tribunal)</th><th>Situação</th></tr>"]
        for l in itens:
            r.append("<tr>" + "".join(f"<td>{html.escape(str(x))}</td>" for x in [
                l["processo"], f'{l["autor"]} x {l["reu"]}', l["mov_kl"], l.get("mov_trib", ""), l["situacao"]]) + "</tr>")
        r.append("</table>")
        return "".join(r)
    pagina = f"""<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<title>Processos KL - {agora:%d/%m/%Y}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#0f1929}}h1{{font-size:22px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin-bottom:24px}}th,td{{border:1px solid #d0d5dd;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#0f1929;color:#fff}}.k{{display:inline-block;margin-right:18px;font-size:15px}}</style>
<h1>Processos da KL - {agora:%d/%m/%Y %H:%M}</h1>
<p><span class="k">Processos lidos: <b>{len(linhas)}</b></span>
<span class="k">Com movimentação nova: <b>{len(novidades)}</b></span>
<span class="k">{'Gravados no sistema' if gravou else 'Modo relatório (nada foi gravado)'}</span>
<span class="k">Não encontrados / erro: <b>{len(erros)}</b></span></p>
<h2>Movimentações novas</h2>{tabela(novidades)}
<h2>Não encontrados / erros</h2>{tabela(erros)}
</html>"""
    Path(f"{base}.html").write_text(pagina, encoding="utf-8")
    return Path(f"{base}.html"), Path(f"{base}.xlsx")


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gravar", action="store_true", help="grava a última movimentação no sistema da KL")
    ap.add_argument("--login", action="store_true", help="abre o navegador para entrar no sistema da KL")
    ap.add_argument("--limite", type=int, default=0, help="processa só N processos (teste)")
    ap.add_argument("--visivel", action="store_true", help="mostra o navegador enquanto trabalha")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        if a.login:
            ctx = abrir_navegador(p, True)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f"{KL_URL}/juridico/listar")
            print("\nEntre no sistema da KL na janela que abriu.")
            input("Quando a 'Lista Jurídico' aparecer, volte aqui e aperte ENTER... ")
            ctx.close()
            print("Login salvo no perfil do bot.")
            return

        ctx = abrir_navegador(p, a.visivel)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if not esta_logado(page):
            ctx.close()
            print("ERRO: o bot não está logado no sistema da KL. Rode ENTRAR_NO_SISTEMA_KL.bat e tente de novo.")
            sys.exit(2)

        registros = ler_processos_kl(page)
        print(f"{len(registros)} processos lidos no Jurídico da KL.")

        sessao = requests.Session()
        cache = {}
        saida = []
        fila_gravar = []
        vistos = 0
        for r in registros:
            if SO_EM_ANDAMENTO and r["status"].lower().startswith("finaliz"):
                continue
            vistos += 1
            if a.limite and vistos > a.limite:
                break
            item = {"processo": r["processo"], "autor": r["autor"], "reu": r["reu"], "mov_kl": r["mov"], "id_kl": r.get("id")}
            d20 = normalizar_numero(r["processo"])
            if not d20:
                item["situacao"] = "ERRO: número do processo fora do padrão CNJ"
                saida.append(item)
                continue
            if d20 not in cache:
                cache[d20] = consultar_datajud(d20, sessao)
                time.sleep(PAUSA_API)
            res = cache[d20]
            item["tribunal"] = res.get("tribunal", "")
            if "erro" in res:
                item["situacao"] = "ERRO: " + res["erro"]
            elif not res.get("ultima"):
                item["situacao"] = "ERRO: processo sem movimentações na API"
            else:
                item["mov_trib"] = texto_mov(res["ultima"])
                if precisa_atualizar(r["mov"], res["ultima"]):
                    item["situacao"] = "NOVIDADE"
                    if a.gravar and r["temEditar"]:
                        fila_gravar.append((r["linha"], item))
                else:
                    item["situacao"] = "sem novidade"
            print(f"  {item['processo']:<28} {item['situacao']}")
            saida.append(item)

        for linha, item in fila_gravar:
            try:
                avisos = gravar_movimentacao(page, linha, item["mov_trib"], item["processo"], item.get("id_kl"))
                item["situacao"] = "ATUALIZADO no sistema da KL" + (f" (aviso: {'; '.join(avisos)})" if avisos else "")
            except Exception as e:
                item["situacao"] = f"ERRO ao gravar: {str(e).splitlines()[0][:120]}"
            print(f"  gravar {item['processo']}: {item['situacao']}")

        ctx.close()

    rel_html, rel_xlsx = salvar_relatorios(saida, a.gravar)
    ESTADO.write_text(json.dumps({"ultima_execucao": datetime.now().isoformat(), "itens": saida}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nRelatório: {rel_html}")
    if CFG.getboolean("saida", "abrir_relatorio", fallback=True):
        import webbrowser
        webbrowser.open(rel_html.as_uri())


if __name__ == "__main__":
    main()
