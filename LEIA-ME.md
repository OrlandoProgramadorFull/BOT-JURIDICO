# Bot de Processos KL (Projudi → Jurídico KL)

## O que ele faz, todo dia
1. Entra no **Projudi** com o login do `config.ini`.
2. **Buscas > Processos**, pesquisa pelo **CNPJ da Kaele** (04.819.323/0001-62). Se não vier nada, tenta pelo nome **KAELE**.
3. Junta os números de todos os processos, em todas as páginas do resultado.
4. Abre cada processo e lê **só a lista de movimentações**. Não abre intimação, não abre documento e não clica em "ciente". Qualquer botão com "ciente", "ciência" ou "intimação" é bloqueado no código.
5. Entra no **Jurídico do sistema da KL**:
   - se o processo já existe e a movimentação do Projudi é mais nova, atualiza **Última movimentação** no formato `dd/mm/aaaa - descrição`;
   - se o processo não existe, ele aparece no relatório como **NOVO**. Com `--cadastrar-novos`, o bot também cadastra.
6. Gera o relatório em **HTML + Excel** na pasta `relatorios` e abre na tela.

## Instalação (uma vez)
1. Instale o **Python 3.11+** (python.org) marcando *Add Python to PATH*.
2. Rode `INSTALAR.bat`.
3. Copie `config.exemplo.ini` para `config.ini` e preencha `login` e `senha` do Projudi e da KL. O `config.ini` não vai para o GitHub.
4. Rode `ENTRAR_NO_SISTEMA_KL.bat` e entre no sistema da KL na janela que abrir. O login fica salvo no perfil do bot.

## Primeira execução (calibrar)
Rode `1_MAPEAR_PRIMEIRA_VEZ.bat`. Ele mostra o navegador, processa só 3 processos, **não grava nada** e salva o print e o HTML de cada tela na pasta `mapa`.
Se alguma etapa falhar (por exemplo, "não achei o campo de CPF/CNPJ"), mande a pasta `mapa` para o Claude ajustar os seletores.

## Uso
| Atalho | O que faz |
|---|---|
| `2_RELATORIO.bat` | Só gera o relatório, sem gravar nada na KL |
| `3_ATUALIZAR_KL.bat` | Gera o relatório e atualiza a Última movimentação na KL (log em `execucao.log`) |
| `AGENDAR_TODO_DIA.bat` | Cria a tarefa do Windows que roda o item 3 todo dia no horário escolhido |
| `5_PAINEL_JURIDICO.bat` | Gera o Painel Jurídico (`relatorios/painel_juridico.html`) com filtros, inclusive por parte |
| `API_CNJ_RELATORIO.bat` | Alternativa sem Projudi: lê os processos do Jurídico KL e consulta a API pública do CNJ (TJAM, TRT11, TJRR...) |

## Observações
- Na tela de cadastro da KL, os campos Esfera, Rito, Estratégico etc. são preenchidos por padrão (JC ou JEC pelo nome do juízo, Civil, 1ª instância, NÃO). Confira os processos novos depois de cadastrados.
- O Projudi derruba a sessão depois de 120 min sem uso. O bot faz login de novo a cada execução.
- A senha fica em texto no `config.ini`. Deixe a pasta só no computador de quem é dono do login.

## Partes monitoradas
No `config.ini`, a lista `partes` diz quem o bot procura no Projudi, uma parte por linha: `Rótulo | nome para a busca | CPF/CNPJ | vai para o sistema KL (sim/nao)`.
- `sim`: o processo é cadastrado e atualizado no Jurídico da KL. Hoje isso vale só para a KAELE.
- `nao`: o processo aparece só no Painel Jurídico, e o bot não altera nada na KL.
