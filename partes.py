"""
Partes monitoradas no Projudi (config.ini, [projudi] partes).

Cada linha:  Rótulo | nome para a busca | CPF/CNPJ | cadastrar novos na KL (sim/nao)
Rótulos repetidos = a mesma parte com mais de um nome (ex.: PRIME / MERRONIT).
"""
import re
import unicodedata

from bot_processos import CFG

STOP = {"LTDA", "ME", "EPP", "EIRELI", "SA", "S/A", "DE", "DA", "DO", "DAS", "DOS", "E"}

PADRAO = [
    ("KAELE", "KAELE", "04.819.323/0001-62", True),
]


def sem_acento(t):
    return "".join(c for c in unicodedata.normalize("NFD", t or "") if unicodedata.category(c) != "Mn").upper()


def palavras(nome):
    return [w for w in re.findall(r"[A-Z0-9]+", sem_acento(nome)) if w not in STOP]


def carregar():
    """[{rotulo, nome, doc, cadastrar, palavras}] na ordem do config."""
    bruto = CFG.get("projudi", "partes", fallback="").strip()
    lista = []
    if bruto:
        for linha in bruto.splitlines():
            linha = linha.strip()
            if not linha or linha.startswith((";", "#")):
                continue
            c = [x.strip() for x in linha.split("|")] + ["", "", ""]
            rotulo, nome = c[0], c[1] or c[0]
            lista.append({"rotulo": rotulo, "nome": nome, "doc": re.sub(r"\D", "", c[2]),
                          "cadastrar": c[3].lower() in ("sim", "s", "true", "1"), "palavras": palavras(nome)})
    else:
        nome = CFG.get("projudi", "nome_parte", fallback="KAELE").strip()
        lista.append({"rotulo": nome, "nome": nome,
                      "doc": re.sub(r"\D", "", CFG.get("projudi", "cnpj_parte", fallback="")),
                      "cadastrar": True, "palavras": palavras(nome)})
    return lista


def nome_no_texto(parte, texto):
    """Todas as palavras do nome (sem LTDA, DE...) aparecem no texto."""
    t = sem_acento(texto)
    return all(re.search(r"\b" + re.escape(w) + r"\b", t) for w in parte["palavras"])


def confere(parte, texto_partes):
    """Fica com o processo, a não ser que a busca tenha casado só com outro nome parecido
    (ex.: 'ANA KAELY'). Sem nenhum nome parecido (vítima oculta / segredo de justiça) também fica."""
    if nome_no_texto(parte, texto_partes):
        return True
    raiz = parte["palavras"][0] if parte["palavras"] else ""
    return not re.search(r"\b" + re.escape(raiz[:4]) + r"\w*", sem_acento(texto_partes))
