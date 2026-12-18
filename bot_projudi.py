# -*- coding: utf-8 -*-
"""
Bot Projudi -> Jurídico KL
==========================
Fluxo:
 1. Entra no Projudi (projudi.tjam.jus.br) com o login configurado em config.ini.
 2. Vai em Buscas > Processos e pesquisa pelo CPF/CNPJ da parte (Kaele: 04.819.323/0001-62).
    Se o CNPJ não trouxer nada, pesquisa pelo nome ("KAELE").
 3. Junta os números de todos os processos (todas as páginas do resultado).
 4. Abre cada processo e lê SÓ a lista de movimentações (não abre intimações nem documentos,
    não clica em "ciente" - assim não registra leitura/ciência).
 5. Entra no Jurídico do sistema da KL:
      - processo que já existe  -> atualiza "Última movimentação" (se a do Projudi for mais nova)
      - processo que não existe -> lista no relatório como NOVO (ou cadastra, com --cadastrar-novos)
 6. Gera relatório (HTML + Excel) e abre na tela.

Uso:
    python bot_projudi.py --mapear       -> 1ª vez: roda com o navegador visível e salva prints/HTML de cada tela em /mapa
    python bot_projudi.py                -> só relatório (não grava nada no sistema da KL)
    python bot_projudi.py --gravar       -> relatório + atualiza a Última movimentação no sistema da KL
    python bot_projudi.py --gravar --cadastrar-novos   -> também cadastra os processos que não estão na KL
    python bot_projudi.py --limite 3     -> teste com 3 processos
"""
import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from bot_processos import (
    CFG, KL_URL, PASTA, abrir_navegador, esta_logado, ler_processos_kl, gravar_movimentacao,
    normalizar_numero, formatar_numero, data_no_texto_kl, salvar_relatorios, reafirmar_status, confirmar_salvar,
)
import partes as PARTES_MOD

PARTES = PARTES_MOD.carregar()  # partes monitoradas (config.ini [projudi] partes)

PROJUDI = CFG.get("projudi", "url", fallback="https://projudi.tjam.jus.br/projudi/")
LOGIN = CFG.get("projudi", "login", fallback="").strip()
SENHA = CFG.get("projudi", "senha", fallback="").strip()
CNPJ = re.sub(r"\D", "", CFG.get("projudi", "cnpj_parte", fallback="04819323000162"))
NOME = CFG.get("projudi", "nome_parte", fallback="KAELE").strip()
ANOS_NOVOS = CFG.getint("projudi", "anos_processos_novos", fallback=2)
def _data_cfg(chave):
    v = CFG.get("projudi", chave, fallback="").strip().lower()
    if v in ("", "nao", "não"):
        return ""
    if v == "hoje":
        return datetime.now().strftime("%d/%m/%Y")
    return v
DATA_INI = _data_cfg("data_inicio_registro")
DATA_FIM = _data_cfg("data_fim_registro")
USAR_CNPJ = CFG.getboolean("projudi", "pesquisar_com_cnpj", fallback=False)
SOMENTE_MEUS = CFG.getboolean("projudi", "somente_meus_processos", fallback=False)
MAPA = PASTA / "mapa"

# Palavras que o bot NUNCA clica (evita dar ciência / abrir intimação)
PROIBIDO = re.compile(r"ciente|ci[eê]ncia|tomar conhecimento|intima[cç][aã]o|ler intima|leitura", re.I)

PADRAO_CNJ = re.compile(r"\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}")
PADRAO_DATA = re.compile(r"(\d{2}/\d{2}/\d{4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?")

# movimentações que não são andamento real (registro interno da migração de sistema do Projudi)
IGNORAR_MOV = re.compile(r"Realces|Real[cç]ar Movimentos|Ocultar Movimentos|via migra[cç][aã]o|Usu[aá]rio para Migra[cç][aã]o|Expira em|Atribui[cç][aã]o:", re.I)

ERRO_DE_REDE = re.compile(r"net::ERR_|Timeout|Target .*closed|NS_ERROR", re.I)

IGNORADOS = []  # processos que a busca trouxe mas sem KAELE nas partes (nome parecido)

_passo = [0]


def mapear(page, nome, ativo):
    """Salva print + HTML de todos os frames da tela atual (modo --mapear)."""
    if not ativo:
        return
    MAPA.mkdir(exist_ok=True)
    _passo[0] += 1
    base = MAPA / f"{_passo[0]:02d}_{nome}"
    try:
        page.screenshot(path=f"{base}.png", full_page=True)
    except Exception:
        pass
    partes = []
    for i, f in enumerate(page.frames):
        try:
            partes.append(f"<!-- FRAME {i}: {f.url} -->\n{f.content()}")
        except Exception:
            pass
    Path(f"{base}.html").write_text("\n\n".join(partes), encoding="utf-8")


def todos_frames(page):
    return [page.main_frame] + [f for f in page.frames if f != page.main_frame]


def achar_no_frames(page, seletor, timeout=15):
    """Procura um seletor em todos os frames (o Projudi usa frames)."""
    fim = time.time() + timeout
    while time.time() < fim:
        for f in todos_frames(page):
            try:
                loc = f.locator(seletor)
                if loc.count() > 0 and loc.first.is_visible():
                    return f, loc.first
            except Exception:
                pass
        time.sleep(0.5)
    return None, None


def clicar_texto(page, texto, timeout=15):
    if PROIBIDO.search(texto):
        raise RuntimeError(f"bloqueado: o bot não clica em '{texto}'")
    f, el = achar_no_frames(page, f"a:text-is('{texto}'), a:has-text('{texto}'), input[value='{texto}'], button:has-text('{texto}')", timeout)
    if not el:
        raise RuntimeError(f"não achei '{texto}' na tela")
    el.click()
    page.wait_for_load_state("domcontentloaded")
    time.sleep(1.5)
    return f


# --------------------------------------------------------------------------
# Projudi
# --------------------------------------------------------------------------
def login_projudi(page, mapa):
    page.goto(PROJUDI, wait_until="domcontentloaded")
    time.sleep(2)
    mapear(page, "tela_login", mapa)
    f, campo_login = achar_no_frames(page, "input#login, input[name='login'], input[type='text']")
    _, campo_senha = achar_no_frames(page, "input#senha, input[type='password']")
    if not campo_login or not campo_senha:
        raise RuntimeError("não achei os campos de login do Projudi")
    campo_login.fill(LOGIN)
    campo_senha.fill(SENHA)
    _, entrar = achar_no_frames(page, "input[type='submit'], input[value='Entrar'], button:has-text('Entrar')")
    entrar.click()
    page.wait_for_load_state("domcontentloaded")
    time.sleep(3)
    mapear(page, "apos_login", mapa)
    texto = " ".join(fr.inner_text("body") for fr in todos_frames(page) if _tem_body(fr))
    if re.search(r"(senha|usu[aá]rio|login)[^\n]{0,20}inv[aá]lid", texto, re.I):
        raise RuntimeError("Projudi recusou o login/senha do config.ini")
    if not re.search(r"Mesa do|Buscas|Sair", texto):
        raise RuntimeError("não consegui confirmar o login no Projudi (veja a pasta mapa)")


def _tem_body(fr):
    try:
        return fr.locator("body").count() > 0
    except Exception:
        return False


def abrir_busca_processos(page, mapa, grau="1"):
    """Abre Buscas > Processos 1º (ou 2º) Grau.
    O menu do Projudi é montado em JavaScript (add_menu(...)), então o bot lê o endereço
    do item no HTML do cabeçalho e abre direto no quadro principal (userMainFrame)."""
    url = None
    padrao = re.compile(r'add_menu\("Processos\s*' + grau + r'º Grau",\s*"([^"]+)"')
    for fr in todos_frames(page):
        try:
            m = padrao.search(fr.content())
        except Exception:
            continue
        if m:
            url = m.group(1)
            break
    if not url:
        raise RuntimeError(f"não achei 'Buscas > Processos {grau}º Grau' no menu do Projudi")
    base = PROJUDI.rstrip("/")
    destino = base + url if url.startswith("/") else f"{base}/{url}"
    alvo = page.frame(name="userMainFrame") or page.main_frame
    alvo.goto(destino, wait_until="domcontentloaded")
    time.sleep(2)
    mapear(page, f"tela_busca_{grau}grau", mapa)


def pesquisar_parte(page, mapa, por_cnpj=True, parte=None):
    """Preenche nome (+ CPF/CNPJ) da parte e pesquisa.
    Em "Qualquer processo" o Projudi exige o nome da parte, então o nome vai sempre;
    por_cnpj=True acrescenta o CPF/CNPJ para filtrar só aquela parte."""
    parte = parte or PARTES[0]
    _, campo_nome = achar_no_frames(page, "input[name='nomeParte']", timeout=5)
    if not campo_nome:
        raise RuntimeError("não achei o campo 'Nome da Parte' na busca (veja a pasta mapa)")
    campo_nome.fill(parte["nome"])
    _, campo_cnpj = achar_no_frames(page, "input[name='cpfCnpj']", timeout=3)
    if por_cnpj and not campo_cnpj:
        raise RuntimeError("não achei o campo de CPF/CNPJ na busca (veja a pasta mapa)")
    if campo_cnpj:
        campo_cnpj.fill(parte["doc"] if por_cnpj else "")
    # período de registro (Data Início / Data Fim de Registro)
    for nome_campo, valor in (("dataInicio", DATA_INI), ("dataFim", DATA_FIM)):
        _, c = achar_no_frames(page, f"input[name='{nome_campo}']", timeout=3)
        if c and valor:
            c.click()
            c.fill("")
            c.press_sequentially(re.sub(r"\D", "", valor), delay=60)
            if re.sub(r"\D", "", c.input_value()) != re.sub(r"\D", "", valor):
                c.fill(valor)
    if not SOMENTE_MEUS:
        # "Qualquer processo" + "Pesquisar em todos os juízos" (senão o Projudi só traz os processos do advogado logado)
        _, qualquer = achar_no_frames(page, "input[name='filtroAdvogado'][value='qualquerAdvogado']", timeout=3)
        if qualquer:
            qualquer.check()
        _, todos = achar_no_frames(page, "input[name='pesquisarTodos']", timeout=3)
        if todos:
            todos.check()
    _, botao = achar_no_frames(page, "input#pesquisar, input[value*='Pesquisar' i], input[value*='Buscar' i], button:has-text('Pesquisar'), button:has-text('Buscar')")
    botao.click()
    page.wait_for_load_state("domcontentloaded")
    time.sleep(3)
    mapear(page, "resultado_" + ("cnpj" if por_cnpj else "nome"), mapa)


LER_RESULTADO_JS = r"""
() => {
  const out = [];
  document.querySelectorAll("table.resultTable > tbody > tr").forEach(tr => {
    const a = [...tr.querySelectorAll("a")].find(x => /\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}/.test(x.innerText));
    const tds = [...tr.children].filter(c => c.tagName === "TD");
    const numero = a ? a.innerText.trim() : (tds[1] ? tds[1].innerText.trim() : "");
    out.push({numero, href: a ? a.getAttribute("href") || "" : "", partes: tds[2] ? tds[2].innerText : tr.innerText,
              classe: tds[3] ? tds[3].innerText : "", juizo: tds[4] ? tds[4].innerText : ""});
  });
  return out;
}
"""


def parte_confere(partes):
    """Fica com o processo, a não ser que a busca tenha casado só com outro nome parecido
    (ex.: 'ANA KAELY', 'KAELYS'). Processos com vítima oculta ('VÍTIMA') ou em segredo de justiça
    ficam - o Projudi achou KAELE neles, só não mostra o nome."""
    raiz = NOME.split()[0].upper()
    if re.search(r"\b" + re.escape(raiz) + r"\b", partes, re.I):
        return True
    parecidos = re.findall(r"\b" + re.escape(raiz[:4]) + r"\w*", partes, re.I)
    return not parecidos


def separar_polos(texto):
    """'Autor:\nKAELE LTDA\n\n\nRéu:\nFULANO' -> ['KAELE LTDA', 'FULANO'] (1º bloco = polo ativo, 2º = passivo)."""
    blocos = []
    for linha in (texto or "").split("\n"):
        linha = linha.strip()
        if not linha:
            continue
        if linha.endswith(":"):
            blocos.append([])
        elif blocos:
            blocos[-1].append(linha)
        else:
            blocos.append([linha])
    return [", ".join(b) for b in blocos if b]


def coletar_resultados(page, mapa, parte=None):
    """Pega número + link de cada processo em todas as páginas do resultado.
    Só fica com as linhas em que o nome da parte (ex.: KAELE) aparece nas Partes -
    a busca por nome do Projudi é aproximada e traz nomes parecidos (Kaile, Kamile...)."""
    parte = parte or PARTES[0]
    achados = {}
    ignorados = 0
    origem = re.match(r"https?://[^/]+", PROJUDI).group(0)
    pagina = 1
    while True:
        for f in todos_frames(page):
            try:
                linhas = f.evaluate(LER_RESULTADO_JS)
            except Exception:
                continue
            for r in linhas:
                m = PADRAO_CNJ.search(r["numero"])
                if not m or m.group(0) in achados:
                    continue
                if not PARTES_MOD.confere(parte, r["partes"]):
                    ignorados += 1
                    IGNORADOS.append({"numero": m.group(0), "parte": parte["rotulo"],
                                      "partes": re.sub(r"\s+", " ", r["partes"]).strip()[:150]})
                    continue
                href = r["href"]
                if href.startswith("/"):
                    href = origem + href
                polos = separar_polos(r["partes"])
                classe = [x.strip() for x in r.get("classe", "").split("\n") if x.strip()]
                achados[m.group(0)] = {
                    "numero": m.group(0), "href": href, "frame_url": f.url,
                    "autor": polos[0] if polos else "", "reu": polos[1] if len(polos) > 1 else "",
                    "classe": classe[0] if classe else "",
                    "assunto": classe[1].strip("()") if len(classe) > 1 else "",
                    "juizo": re.sub(r"\s+", " ", r.get("juizo", "")).strip(),
                    "grupos": [parte["rotulo"]],
                }
        # próxima página (o Projudi deixa o botão na tela com a classe "arrowNextOff" quando é a última)
        _, prox = achar_no_frames(page, "#navigator a[class^='arrowNext']:not(.arrowNextOff)", timeout=2)
        if not prox or pagina >= 300:
            if ignorados:
                print(f"  ({ignorados} processos ignorados: '{parte['nome']}' não aparece nas partes)")
            break
        prox.click()
        page.wait_for_load_state("domcontentloaded")
        time.sleep(2)
        pagina += 1
        mapear(page, f"resultado_pag{pagina}", mapa and pagina <= 3)
    return list(achados.values())


def buscar_todas(page, mapa):
    """Faz a busca de cada parte monitorada e junta tudo (um processo pode ser de mais de uma parte)."""
    juntos = {}
    IGNORADOS.clear()
    for parte in PARTES:
        abrir_busca_processos(page, mapa)
        pesquisar_parte(page, mapa, por_cnpj=USAR_CNPJ, parte=parte)
        achados = coletar_resultados(page, mapa, parte)
        if not achados and USAR_CNPJ:
            abrir_busca_processos(page, mapa)
            pesquisar_parte(page, mapa, por_cnpj=False, parte=parte)
            achados = coletar_resultados(page, mapa, parte)
        print(f"  {parte['nome']}: {len(achados)} processos")
        for x in achados:
            if x["numero"] in juntos:
                g = juntos[x["numero"]]["grupos"]
                if parte["rotulo"] not in g:
                    g.append(parte["rotulo"])
            else:
                juntos[x["numero"]] = x
    # ignorado numa busca mas encontrado em outra: não é falha
    IGNORADOS[:] = [x for x in {i["numero"]: i for i in IGNORADOS}.values() if x["numero"] not in juntos]
    return list(juntos.values())


def ler_processo(page, proc, mapa, primeiro):
    """Abre o processo direto pelo link (no quadro principal) e lê a última movimentação + dados da capa."""
    if not proc.get("href"):
        raise RuntimeError("link do processo não encontrado no resultado")
    alvo = page.frame(name="userMainFrame") or page.main_frame
    alvo.goto(proc["href"], wait_until="domcontentloaded")
    time.sleep(2.5)

    # capa + aba Informações Gerais (valor da causa, juiz) - só leitura
    texto_capa = "\n".join(fr.inner_text("body") for fr in todos_frames(page) if _tem_body(fr))
    _, aba_info = achar_no_frames(page, "a:text-is('Informações Gerais'), li:has-text('Informações Gerais') >> a", timeout=2)
    if aba_info:
        aba_info.click()
        time.sleep(1.5)
        texto_capa += "\n" + "\n".join(fr.inner_text("body") for fr in todos_frames(page) if _tem_body(fr))
        if primeiro:
            mapear(page, "processo_info_gerais", mapa)

    # aba de movimentações, se existir como aba separada
    for t in ["Movimentações", "Movimentacoes", "Andamentos"]:
        _, aba = achar_no_frames(page, f"a:text-is('{t}'), li:has-text('{t}') >> a", timeout=2)
        if aba:
            aba.click()
            time.sleep(2)
            break
    if primeiro:
        mapear(page, "processo_exemplo", mapa)

    dados = extrair_capa(texto_capa)
    # partes/classe/juízo da tabela de resultados são mais confiáveis que a leitura da capa
    for k in ("autor", "reu", "classe", "assunto", "juizo"):
        if proc.get(k):
            dados[k] = proc[k]
    dados["grupos"] = proc.get("grupos") or [PARTES[0]["rotulo"]]
    dados["movs"] = extrair_movs(page)
    if not dados["movs"]:  # tabela ainda carregando: espera e tenta de novo
        time.sleep(4)
        dados["movs"] = extrair_movs(page)
    dados["ultima"] = dados["movs"][0] if dados["movs"] else extrair_ultima_mov(page)
    if not dados.get("distribuicao") and dados["movs"]:  # capa sem o campo: usa a 1ª movimentação
        dados["distribuicao"] = dados["movs"][-1]["data"].strftime("%Y-%m-%d")
    return dados


LER_MOVS_JS = r"""
() => [...document.querySelectorAll("tr[id^='mov']")].map(tr => {
  const tds = [...tr.children].filter(c => c.tagName === 'TD');
  return tds.map(td => td.innerText.trim());
})
"""


def extrair_movs(page):
    """Lê TODAS as movimentações da tabela do Projudi (tr id='mov...'), da mais nova para a mais antiga."""
    vistos, movs = set(), []
    for f in todos_frames(page):
        try:
            linhas = f.evaluate(LER_MOVS_JS)
        except Exception:
            continue
        for tds in linhas:
            if len(tds) < 4:
                continue
            m = PADRAO_DATA.search(re.sub(r"\s+", " ", tds[2]))
            if not m:
                continue
            try:
                dt = datetime.strptime(m.group(1) + " " + (m.group(2) or "00:00")[:5], "%d/%m/%Y %H:%M")
            except ValueError:
                continue
            desc = re.sub(r"\s+", " ", tds[3]).strip()[:200]
            if not desc or IGNORAR_MOV.search(desc) or (dt, desc) in vistos:
                continue
            vistos.add((dt, desc))
            movs.append({"data": dt, "descricao": desc})
    return sorted(movs, key=lambda x: x["data"], reverse=True)


def extrair_ultima_mov(page):
    """Lê a tabela de movimentações do Projudi (linhas tr id='mov...': [+] | Seq | Data | Evento | Movimentado por)
    e devolve a mais recente. Se não achar esse formato, usa a leitura genérica."""
    melhor = None
    for f in todos_frames(page):
        try:
            linhas = f.evaluate(LER_MOVS_JS)
        except Exception:
            continue
        for tds in linhas:
            if len(tds) < 4:
                continue
            m = PADRAO_DATA.search(re.sub(r"\s+", " ", tds[2]))
            if not m:
                continue
            try:
                dt = datetime.strptime(m.group(1) + " " + (m.group(2) or "00:00")[:5], "%d/%m/%Y %H:%M")
            except ValueError:
                continue
            desc = re.sub(r"\s+", " ", tds[3]).strip()[:200]
            if IGNORAR_MOV.search(desc):
                continue
            if desc and (melhor is None or dt > melhor["data"]):
                melhor = {"data": dt, "descricao": desc}
    if melhor:
        return melhor
    return extrair_ultima_mov_generico(page)


def extrair_ultima_mov_generico(page):
    """Procura qualquer tabela com linhas com data e devolve a mais recente."""
    melhor = None
    for f in todos_frames(page):
        try:
            linhas = f.locator("table tr").all()
        except Exception:
            continue
        for tr in linhas:
            try:
                tds = [c.inner_text().strip() for c in tr.locator("td").all()]
            except Exception:
                continue
            if len(tds) < 2:
                continue
            junto = " | ".join(tds)
            m = PADRAO_DATA.search(junto)
            if not m:
                continue
            try:
                dt = datetime.strptime(m.group(1) + " " + (m.group(2) or "00:00")[:5], "%d/%m/%Y %H:%M")
            except ValueError:
                continue
            # descrição = maior célula que não é só data/número
            desc = max((t for t in tds if not PADRAO_DATA.fullmatch(t) and not t.isdigit()), key=len, default="")
            desc = re.sub(r"\s+", " ", desc)[:200]
            if not desc or IGNORAR_MOV.search(desc):
                continue
            if melhor is None or dt > melhor["data"]:
                melhor = {"data": dt, "descricao": desc}
    return melhor


def _data_iso(txt):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", txt or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else ""


def extrair_capa(texto):
    def campo(*rotulos):
        for r in rotulos:
            # rótulo inteiro seguido de ":" (evita "Juiz" casar com "Juizado")
            m = re.search(rf"(?<![\wÀ-ÿ]){r}\s*:[ \t\xa0]*\n?\s*([^\n]+)", texto, re.I)
            if m and m.group(1).strip():
                return m.group(1).strip()
        return ""
    return {
        "classe": campo("Classe Processual", "Classe"),
        "assunto": campo("Assunto Principal", "Assunto"),
        "juizo": campo("Juízo", "Juizo", "Vara", "Serventia"),
        "juiz": campo("Juiz Respons[aá]vel", "Juiz", "Magistrado"),
        "valor": campo("Valor da Causa"),
        "status": campo("Status"),
        "distribuicao": _data_iso(campo("Distribui[cç][aã]o", "Autua[cç][aã]o", "Data de Distribui[cç][aã]o")),
        "autor": campo("Promovente", "Requerente", "Autor", "Exequente", "Reclamante"),
        "reu": campo("Promovido", "Requerido", "Réu", "Reu", "Executado", "Reclamado"),
    }


def texto_mov_projudi(mov):
    return f"{mov['data']:%d/%m/%Y} - {mov['descricao']}"


# --------------------------------------------------------------------------
# Cadastro de processo novo no Jurídico da KL
# --------------------------------------------------------------------------
def cadastrar_novo_kl(ctx, numero, dados, salvar=True, print_em=None):
    page = ctx.new_page()
    page.goto(f"{KL_URL}/juridico/novo", wait_until="domcontentloaded")
    page.wait_for_selector("text=Novo Processo", timeout=20000)

    def inp(rotulo):
        return page.locator(f"xpath=//label[contains(normalize-space(.),'{rotulo}')]/following::*[self::input or self::select][1]").first

    juizo = (dados.get("juizo") or "").lower()
    esfera = "JEC" if "juizado" in juizo else "JC"
    rito = "Criminal" if re.search(r"criminal|inqu[eé]rito|penal", juizo + " " + (dados.get("classe") or "").lower()) else "Civil"
    vara = re.search(r"(\d{1,2})\s*[ªaº°]?\s*(vara|juizado)", juizo)
    m_valor = re.search(r"\d[\d.]*,\d{2}", dados.get("valor") or "")
    valor = m_valor.group(0).replace(".", "") if m_valor else "0,01"
    ult_txt = texto_mov_projudi(dados["ultima"]) if dados.get("ultima") else ""
    finalizado = re.search(r"arquivad|baixad", (dados.get("status") or "") + " " + ult_txt, re.I)
    juiz = re.sub(r"\s+", " ", dados.get("juiz") or "").strip()
    if len(juiz) > 80 or ":" in juiz:
        juiz = ""

    inp("UF").select_option("AM")
    inp("Processo").fill(numero)
    inp("Assunto").fill(dados.get("assunto") or dados.get("classe") or "A classificar")
    inp("Autor").fill(dados.get("autor") or "A preencher")
    inp("Réu").fill(dados.get("reu") or "KAELE LTDA")
    inp("Esfera").select_option(esfera)
    inp("Rito").select_option(rito)
    inp("Instância").select_option("1ª")
    if vara:
        try:
            inp("Vara").select_option(f"{int(vara.group(1))}ª")
        except Exception:
            pass
    inp("Estratégico").select_option("NÃO")
    inp("Valor da causa").fill(valor)
    if juiz:
        inp("Juiz").fill(juiz)
    if ult_txt:
        inp("Última movimentação").fill(ult_txt[:250])
    inp("Status").select_option("Finalizado" if finalizado else "Em Andamento")
    if not salvar:  # teste: só preenche, fotografa e fecha sem salvar
        if print_em:
            page.screenshot(path=str(print_em), full_page=True)
        page.close()
        return []
    avisos = []
    page.on("dialog", lambda d: (avisos.append(d.message), d.accept()))
    page.get_by_role("button", name=re.compile("^Salvar", re.I)).click()
    time.sleep(4)
    # se a tela "Novo Processo" continua aberta com o número preenchido, o cadastro não foi aceito
    ainda_no_form = page.url.rstrip("/").endswith("/juridico/novo") and inp("Processo").count() and inp("Processo").input_value() == numero
    page.close()
    if ainda_no_form:
        raise RuntimeError("a KL não aceitou o cadastro" + (f" ({'; '.join(avisos)})" if avisos else ""))
    return avisos



LEITURA = PASTA / "leitura_projudi.json"
PAUSA_GRAVAR = CFG.getfloat("kl", "pausa_entre_gravacoes_seg", fallback=8)


def salvar_leitura(lidos):
    import json
    def iso(m):
        return {"data": m["data"] if isinstance(m["data"], str) else m["data"].isoformat(), "descricao": m["descricao"]}
    conv = {n: {**d, "ultima": iso(d["ultima"]) if d.get("ultima") else None,
                "movs": [iso(m) for m in d.get("movs") or []]} for n, d in lidos.items()}
    LEITURA.write_text(json.dumps({"quando": datetime.now().isoformat(), "processos": conv, "ignorados": IGNORADOS},
                                  ensure_ascii=False, indent=1),
                       encoding="utf-8")


def carregar_leitura():
    import json
    bruto = json.loads(LEITURA.read_text(encoding="utf-8"))
    lidos = {}
    for n, d in bruto["processos"].items():
        if d.get("ultima"):
            d["ultima"] = {"data": datetime.fromisoformat(d["ultima"]["data"]), "descricao": d["ultima"]["descricao"]}
        lidos[n] = d
    return bruto["quando"], lidos


def comparar(lidos, por_numero):
    """Monta o relatório e a fila do que precisa ser gravado na KL (sem gravar nada)."""
    saida, fila = [], []
    for numero, dados in lidos.items():
        d20 = normalizar_numero(numero)
        linhas_kl = por_numero.get(d20, [])
        base = {"processo": numero, "tribunal": "Projudi",
                "autor": dados.get("autor", ""), "reu": dados.get("reu", ""),
                "mov_kl": linhas_kl[0]["mov"] if linhas_kl else "(não cadastrado na KL)"}
        if "erro" in dados:
            saida.append({**base, "situacao": "ERRO: " + dados["erro"]})
            continue
        ult = dados.get("ultima")
        base["mov_trib"] = texto_mov_projudi(ult) if ult else ""
        grupos = dados.get("grupos") or [PARTES[0]["rotulo"]]
        if not any(p["cadastrar"] for p in PARTES if p["rotulo"] in grupos):
            # parte só do painel (FLEX, PRIME...): não cadastra nem altera nada na KL
            continue
        if not linhas_kl:
            item = {**base, "situacao": "NOVIDADE: processo não está no Jurídico da KL"}
            saida.append(item)
            fila.append(("novo", ult["data"] if ult else datetime.min, item, d20, dados, None))
            continue
        if not ult:
            saida.append({**base, "situacao": "ERRO: não consegui ler a movimentação"})
            continue
        for r in linhas_kl:
            item = {**base, "mov_kl": r["mov"]}
            d_kl = data_no_texto_kl(r["mov"])
            if d_kl and ult["data"].date() <= d_kl.date():
                saida.append({**item, "situacao": "sem novidade"})
                continue
            item["situacao"] = "NOVIDADE"
            saida.append(item)
            if r["temEditar"]:
                fila.append(("atualizar", ult["data"], item, d20, dados, r))
    return saida, fila


def gravar_fila(ctx, page, fila, saida, cadastrar_novos):
    """Grava devagar, da movimentação mais antiga para a mais recente:
    o que foi mexido por último fica no topo da lista do Jurídico da KL."""
    if not cadastrar_novos:
        fila = [x for x in fila if x[0] == "atualizar"]
    fila.sort(key=lambda x: x[1])
    total = len(fila)
    print(f"Gravando {total} processos na KL (pausa de {PAUSA_GRAVAR:.0f}s entre cada um, mais antigos primeiro)...")
    # lista atualizada da KL, para não cadastrar duas vezes
    ja_na_kl = {normalizar_numero(r["processo"]) for r in ler_processos_kl(page)}
    esperas = [60, 180, 300, 600]  # se a KL cair: espera 1, 3, 5 e 10 min antes de desistir
    for i, (tipo, _, item, d20, dados, r) in enumerate(fila, 1):
        for tentativa in range(len(esperas) + 1):
            try:
                if tipo == "novo":
                    if d20 in ja_na_kl:
                        item["situacao"] = "sem novidade: já estava cadastrado na KL"
                    else:
                        avisos = cadastrar_novo_kl(ctx, formatar_numero(d20), dados)
                        ja_na_kl.add(d20)
                        if deve_finalizar(dados):
                            # a KL ignora o Status no cadastro: acerta logo em seguida
                            id_kl = id_na_kl(page, d20)
                            if id_kl is not None:
                                definir_status_kl(ctx, id_kl, "Finalizado")
                        item["situacao"] = "ATUALIZADO: cadastrado como novo no Jurídico KL" + (f" (aviso: {'; '.join(avisos)})" if avisos else "")
                else:
                    avisos = gravar_movimentacao(page, r["linha"], item["mov_trib"], r["processo"], r.get("id"))
                    item["situacao"] = "ATUALIZADO no sistema da KL" + (f" (aviso: {'; '.join(avisos)})" if avisos else "")
                break
            except Exception as e:
                erro = str(e).splitlines()[0][:120]
                item["situacao"] = f"ERRO ao {'cadastrar' if tipo == 'novo' else 'gravar'}: {erro}"
                if not ERRO_DE_REDE.search(erro):
                    break
                if tentativa < len(esperas):
                    print(f"  [{i}/{total}] KL sem resposta ({erro[:60]}); esperando {esperas[tentativa] // 60} min...", flush=True)
                    time.sleep(esperas[tentativa])
                    # confere se, apesar do erro, o cadastro chegou a entrar
                    try:
                        ja_na_kl = {normalizar_numero(x["processo"]) for x in ler_processos_kl(page)}
                    except Exception:
                        pass
                else:
                    # KL fora do ar: para aqui para não sair da ordem (rodar de novo continua deste ponto)
                    print(f"  [{i}/{total}] {item['processo']}  {item['situacao']}", flush=True)
                    print("PARADO: o sistema da KL não respondeu. Rode de novo depois - ele continua deste processo, na mesma ordem.")
                    for _, _, resto, _, _, _ in fila[i:]:
                        resto["situacao"] = "NOVIDADE: não gravado (KL fora do ar) - rodar de novo"
                    return
        print(f"  [{i}/{total}] {item['processo']}  {item['situacao']}", flush=True)
        time.sleep(PAUSA_GRAVAR)


def deve_finalizar(dados):
    """Processo arquivado/baixado no Projudi -> Status 'Finalizado' na KL."""
    ult_txt = texto_mov_projudi(dados["ultima"]) if dados.get("ultima") else ""
    return bool(re.search(r"arquivad|baixad", (dados.get("status") or "") + " " + ult_txt, re.I))


def id_na_kl(page, d20):
    """Id interno na KL do processo (procura nos mais recentes primeiro)."""
    for r in ler_processos_kl(page):
        if normalizar_numero(r["processo"]) == d20:
            return r["id"]
    return None


def definir_status_kl(ctx, id_kl, status):
    """Abre /juridico/editar/<id>, troca só o Status e salva. A KL ignora o Status no cadastro novo."""
    page = ctx.new_page()
    try:
        page.goto(f"{KL_URL}/juridico/editar/{id_kl}", wait_until="domcontentloaded")
        page.wait_for_selector("text=Editar Processo", timeout=30000)
        page.wait_for_function("() => [...document.querySelectorAll('input')].some(i => i.value && i.value.length > 5)", timeout=30000)
        reafirmar_status(page, status)
        confirmar_salvar(page)
    finally:
        page.close()


def manter_acordado():
    """Impede o Windows de suspender/hibernar enquanto o bot roda (libera sozinho quando o processo termina)."""
    if sys.platform == "win32":
        try:
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        except Exception:
            pass


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mapear", action="store_true", help="salva prints/HTML de cada tela e mostra o navegador")
    ap.add_argument("--gravar", action="store_true", help="atualiza a Última movimentação no sistema da KL")
    ap.add_argument("--cadastrar-novos", action="store_true", help="cadastra no Jurídico KL os processos que não existem lá")
    ap.add_argument("--limite", type=int, default=0)
    ap.add_argument("--visivel", action="store_true")
    ap.add_argument("--da-ultima-leitura", action="store_true",
                    help="não abre o Projudi: usa o leitura_projudi.json da última execução")
    a = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)  # log aparece na hora, não só no fim
    except Exception:
        pass

    if not LOGIN or not SENHA:
        print("ERRO: preencha [projudi] login e senha no config.ini")
        sys.exit(2)

    from playwright.sync_api import sync_playwright

    manter_acordado()
    with sync_playwright() as p:
        ctx = abrir_navegador(p, a.visivel or a.mapear)
        page = ctx.new_page()

        # ---------- 1. Jurídico da KL (primeiro: diz quais processos interessam) ----------
        print("Abrindo o Jurídico da KL...")
        if not esta_logado(page):
            ctx.close()
            print("ERRO: não consegui entrar no sistema da KL. Confira [kl] login/senha no config.ini "
                  "ou rode ENTRAR_NO_SISTEMA_KL.bat.")
            sys.exit(2)
        kl = ler_processos_kl(page)
        por_numero = {}
        for r in kl:
            d = normalizar_numero(r["processo"])
            if d:
                por_numero.setdefault(d, []).append(r)
        print(f"{len(kl)} processos no Jurídico da KL.")

        if a.da_ultima_leitura:
            quando, lidos = carregar_leitura()
            print(f"Usando a leitura do Projudi de {quando[:16].replace('T', ' ')} ({len(lidos)} processos).")
            processos = [{"numero": n} for n in lidos]
        else:
            # ---------- 2. Projudi: lista de processos da parte ----------
            print("Entrando no Projudi...")
            login_projudi(page, a.mapear)
            processos = buscar_todas(page, a.mapear)
            print(f"{len(processos)} processos das partes no Projudi.")

            # só abre: os que estão na KL + os recentes que ainda não estão (possíveis processos novos)
            na_kl = [x for x in processos if normalizar_numero(x["numero"]) in por_numero]
            if DATA_INI:
                # período definido no config: trabalha com TODOS os processos que a busca trouxe
                novos = [x for x in processos if normalizar_numero(x["numero"]) not in por_numero]
                print(f"  Registrados de {DATA_INI} a {DATA_FIM or 'hoje'}: {len(na_kl)} já estão no Jurídico da KL; "
                      f"{len(novos)} não estão.")
            else:
                ano_min = datetime.now().year - ANOS_NOVOS + 1
                novos = [x for x in processos if normalizar_numero(x["numero"]) not in por_numero
                         and int(normalizar_numero(x["numero"])[9:13]) >= ano_min]
                print(f"  {len(na_kl)} estão no Jurídico da KL; {len(novos)} ajuizados desde {ano_min} não estão na KL.")
            processos = na_kl + novos
            if a.limite:
                processos = processos[: a.limite]

            def reconectar():
                """Depois de queda de internet/suspensão: entra de novo e refaz a busca (os links mudam por sessão)."""
                print("  ...reconectando no Projudi")
                login_projudi(page, False)
                novos_links = {x["numero"]: x["href"] for x in buscar_todas(page, False)}
                for x in processos:
                    x["href"] = novos_links.get(x["numero"], x["href"])

            lidos = {}
            seguidas = 0
            reconexoes = 0
            for i, proc in enumerate(processos):
                erro = None
                for tentativa in range(3):
                    try:
                        lidos[proc["numero"]] = ler_processo(page, proc, a.mapear, i == 0)
                        erro = None
                        break
                    except Exception as e:
                        erro = str(e).splitlines()[0][:150]
                        if not ERRO_DE_REDE.search(erro):
                            break
                        time.sleep(20 * (tentativa + 1))  # rede caiu: espera e tenta de novo
                if erro is None:
                    seguidas = 0
                    ult = lidos[proc["numero"]]["ultima"]
                    print(f"  {proc['numero']}  {texto_mov_projudi(ult) if ult else 'sem movimentação lida'}")
                    continue
                lidos[proc["numero"]] = {**{k: proc.get(k, "") for k in ("autor", "reu", "grupos")}, "erro": erro}
                print(f"  {proc['numero']}  ERRO: {erro}")
                seguidas += 1
                if seguidas >= 5:
                    if reconexoes >= 3:
                        print("ERRO: muitas falhas seguidas no Projudi; parando a leitura (o relatório sai com o que foi lido).")
                        for x in processos[i + 1:]:
                            lidos[x["numero"]] = {**{k: x.get(k, "") for k in ("autor", "reu", "grupos")},
                                                  "erro": "não lido (Projudi/internet fora do ar)"}
                        break
                    reconexoes += 1
                    seguidas = 0
                    try:
                        reconectar()
                    except Exception as e:
                        print(f"  falha ao reconectar: {str(e).splitlines()[0][:120]}")

            salvar_leitura(lidos)

        # ---------- 3. Compara e (com --gravar) atualiza a KL ----------
        saida, fila = comparar(lidos, por_numero)
        if a.gravar:
            gravar_fila(ctx, page, fila, saida, a.cadastrar_novos)

        # processos do TJAM que estão na KL mas não apareceram na busca do Projudi
        vistos = {normalizar_numero(x["numero"]) for x in processos}
        if not a.limite and not DATA_INI and not a.da_ultima_leitura:
            for d20, linhas in por_numero.items():
                if d20[13:16] == "804" and d20 not in vistos:
                    r = linhas[0]
                    saida.append({"processo": r["processo"], "tribunal": "Projudi", "autor": r["autor"], "reu": r["reu"],
                                  "mov_kl": r["mov"], "situacao": "ERRO: não apareceu na busca do Projudi pela KAELE"})
        for x in IGNORADOS:
            saida.append({"processo": x["numero"], "tribunal": "Projudi", "autor": x["partes"], "reu": "",
                          "mov_kl": "", "situacao": f"ERRO: ignorado - {x.get('parte', 'KAELE')} não aparece nas partes (nome parecido na busca)"})

        # ---------- 4. Painel Jurídico (HTML com filtros) ----------
        painel = None
        try:
            from gerar_painel import gerar_painel, salvar_snapshot_kl
            if a.gravar:
                kl = ler_processos_kl(page)  # estado da KL depois das gravações
            salvar_snapshot_kl(kl)
            painel = gerar_painel()
            print(f"Painel: {painel}")
        except Exception as e:
            print(f"(não consegui gerar o painel: {str(e).splitlines()[0][:150]})")
        ctx.close()

    rel_html, _ = salvar_relatorios(saida, a.gravar)
    print(f"\nRelatório: {rel_html}")
    if a.mapear:
        print(f"Prints e HTML de cada tela em: {MAPA}")
    if CFG.getboolean("saida", "abrir_relatorio", fallback=True):
        import webbrowser
        webbrowser.open((painel or rel_html).as_uri())


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as e:
        print(f"\nERRO na execução: {str(e).splitlines()[0][:200] if str(e) else type(e).__name__}")
        try:  # mesmo com erro, deixa o painel refeito com a última leitura salva
            from gerar_painel import gerar_painel
            print(f"Painel (com a última leitura salva): {gerar_painel()}")
        except Exception as e2:
            print(f"(painel não gerado: {e2})")
        raise
