# CUPCAM — Plano de construção do app (site do professor)

**Data:** 21 de julho de 2026
**Escrito para quem não entende de programação.**

---

## Antes de tudo: onde estamos

O CUPCAM tem duas metades.

A **primeira metade está pronta**: o programa que roda no notebook, olha a
câmera da sala, reconhece os alunos, mede a atenção da turma e guarda tudo num
banco de dados. Isso funciona, foi testado ao vivo e tem 152 testes automáticos
passando.

A **segunda metade não existe ainda**: o site onde o professor vê esses dados.
Hoje os números estão guardados no banco, mas ninguém consegue olhar para eles
sem abrir o banco na mão.

Este documento é o plano para construir essa segunda metade.

---

## O que já foi construído para ligar as duas metades

Em 17/07 foi criada a **API** (arquivo `cupcam/web/api.py`). Vale explicar o
que é isso, porque é a peça central do plano.

Imagine o banco de dados como um arquivo trancado dentro do notebook. O site
precisa ler esse arquivo, mas ele não pode simplesmente abrir a gaveta — o
site roda em outro lugar (na internet), e o banco está no notebook da escola.

A API é um **balcão de atendimento**. O site chega no balcão e pede: "me dá a
lista de aulas da turma 2". O balcão busca no banco, monta a resposta e
entrega. O site nunca toca no banco diretamente.

Foram criados seis pedidos possíveis nesse balcão — um para cada tela do site,
mais um para o professor confirmar presença. Cada pedido devolve **tudo** que
a tela precisa de uma vez só, para o site não ter que fazer várias viagens.

Um detalhe de segurança: esse balcão vai ficar acessível pela internet, e ele
entrega **nome e número de matrícula de alunos**. Por isso o balcão exige uma
senha em todo pedido. Sem a senha, ele responde "não autorizado" e não entrega
nada.

---

## O que vai ser construído agora

Um site com **quatro telas**, feito num projeto separado, na pasta
`app-cupcam`. Ele não vive dentro deste repositório — são dois projetos
independentes que conversam pela API.

### As quatro telas

**1. Minhas Aulas** — a porta de entrada. Mostra as aulas já dadas da turma em
cartões, cada um com a porcentagem de engajamento e uma bolinha colorida
(verde = bom, amarelo = médio, vermelho = precisa de atenção).

**2. Relatório** — o detalhe de uma aula específica. Tem os números principais
(engajamento médio, momento de pico, momento de queda, tempo de foco,
presença), um gráfico mostrando como a atenção variou minuto a minuto, e as
recomendações que o sistema gerou sozinho.

**3. Fazer Chamada** — a lista de alunos da aula, cada um marcado como presente
ou ausente. O sistema já preenche sozinho pelo reconhecimento facial; o
professor só confirma ou corrige. É a única tela onde o site **escreve** no
banco, todas as outras só leem.

**4. Administração** — cadastro de turmas e alunos. Hoje isso é feito rodando
programas no terminal ou colocando arquivos numa pasta; a ideia é que a escola
faça pelo site, sem precisar de ninguém técnico.

### A tecnologia escolhida

O site será feito em **Next.js** (uma ferramenta para construir sites
modernos), publicado na **Vercel** (o serviço que hospeda o site na internet).

A escolha do Next.js não foi por gosto — foi por **segurança**. Lembra da
senha que a API exige? Se o site fosse feito de um jeito mais simples, essa
senha teria que ser enviada para o navegador do professor, e qualquer pessoa
poderia abri-la nas ferramentas do navegador e roubá-la. Com a senha em mãos,
essa pessoa leria o nome e a matrícula de todos os alunos pela internet.

O Next.js resolve isso porque parte do site roda no servidor, e não no
navegador. A senha fica guardada nesse servidor e nunca é enviada para o
professor — ele recebe só o resultado já pronto.

O caminho fica assim:

    navegador do professor  →  servidor do site  →  túnel  →  API no notebook
                                    (a senha mora aqui)

### O túnel

Falta ainda uma peça: o notebook da escola não tem endereço na internet. O
site, hospedado na Vercel, não consegue alcançá-lo.

A solução é o **túnel** (programa `cloudflared`, gratuito). Ele roda no
notebook e abre uma conexão de dentro para fora, e a Cloudflare devolve um
endereço público. Quem acessa esse endereço é encaminhado até o notebook.

A comparação: o notebook está atrás de uma porta trancada (o roteador da
escola). Em vez de alguém arrombar a porta de fora, é o próprio notebook que
estende um cano para fora. Por isso funciona sem precisar mexer na rede.

---

## Uma decisão importante sobre privacidade

Ao revisar os desenhos das telas, apareceu um problema sério.

A tela de Chamada, do jeito que foi desenhada, mostra o **engajamento de cada
aluno individualmente** — em quatro lugares diferentes, incluindo uma
recomendação que diz "Fulano apresenta engajamento abaixo da média, considere
uma conversa individual".

Isso vai contra o princípio central do CUPCAM. As regras do projeto dizem, com
todas as letras, que medidas de atenção são sempre **coletivas e anônimas**,
nunca ligadas a um aluno específico, e que dado individual jamais pode ser
usado para pressionar ou vigiar alguém. Uma tela que aponta alunos desatentos
por nome é exatamente a vigilância que este projeto foi feito para não fazer.

**A decisão foi trocar a medida, mantendo o desenho.** No lugar do engajamento
individual entra a **frequência** — a porcentagem de aulas em que o aluno
esteve presente. Frequência é um dado individual legítimo: a escola já registra
falta desde sempre, e saber quem está faltando ajuda o aluno em vez de puni-lo.

Na prática:

| O desenho mostrava | Passa a mostrar |
|---|---|
| "Engajamento Médio: 82%" | "Frequência no Período: 82%" |
| Barra de engajamento por aula | Presente ou Ausente por aula |
| "Fulano está desatento" | "Fulano tem faltas recorrentes às terças" |

O visual continua igual. Só a origem do número muda. E esse número já existe
no banco — a API entrega ele pronto, no campo `frequencia_pct`.

---

## Outras diferenças entre o desenho e a realidade

A revisão encontrou vários botões e informações nos desenhos que o sistema não
tem como preencher hoje. Cada um recebeu uma decisão:

**Busca e filtro por data** — vão funcionar, mas filtrando no próprio site os
dados que a API já mandou. Não precisa de nada novo no sistema.

**Botão "Carregar mais"** — sai. A API já devolve todas as aulas de uma vez;
a tela usa rolagem normal.

**Anotações no gráfico** ("Teoria", "Experimento Prático") — saem. O sistema
não sabe o que o professor estava fazendo em cada momento da aula. Inventar
isso seria mentir na tela.

**"+5% vs ontem"** — vira "vs média histórica". O sistema compara com a média
de todas as aulas anteriores, não com a aula de ontem especificamente. O texto
tem que dizer a verdade sobre o que está sendo comparado.

**Foto e nome do professor** — ficam fixos por enquanto. O banco não tem
cadastro de professores.

Vale um aviso: os desenhos mostram números bonitos como "28 de 30 alunos" e
"82% de engajamento". O banco real tem **1 turma, 2 alunos e 17% de
engajamento**, porque só foram feitos testes. As telas vão parecer vazias
comparadas ao desenho — isso é o correto, não é defeito.

---

## O que ainda falta no sistema (não no site)

A tela de Administração pede coisas que a API não sabe fazer. Ela precisa
criar, renomear e apagar turmas; cadastrar, editar e apagar alunos; e receber
a foto do aluno.

Hoje a API só sabe **ler** dados e confirmar presença. Nenhuma dessas
operações de cadastro existe como pedido no balcão.

Metade do trabalho já está feita por baixo: criar turma, cadastrar aluno com
foto, mudar aluno de turma e apagar aluno já funcionam e são usados pela pasta
`entrada/`. Falta só criar o pedido no balcão que chama essas funções. A outra
metade (renomear turma, mudar turno, apagar turma, editar nome e matrícula) não
existe e precisa ser escrita.

Há também uma questão delicada em aberto: **o envio da foto pela internet**.
Hoje a foto entra pela pasta do notebook, vira um código matemático (o
"embedding") e é apagada no mesmo instante — nenhuma imagem toca o disco.
Fazer isso por internet é possível mantendo o mesmo cuidado, mas mexe na parte
mais sensível do projeto e será decidido com calma na hora.

---

## A ordem do trabalho

**1. Fundação** — criar o projeto, trazer as cores e fontes do sistema de
design já existente, montar o menu lateral, o cabeçalho e o botão de tema
claro/escuro.

**2. Combinar os formatos** — a API já foi consultada e o formato exato de cada
resposta foi registrado. Isso vira código de conferência: o site passa a saber
quais campos existem e quais podem vir vazios.

**3. Fazer Chamada** — a primeira tela completa. É a mais rica (lista, busca,
filtros, detalhe do aluno) e a única que escreve no banco, então serve para
testar o caminho de ida e volta inteiro.

**4. Minhas Aulas** — os cartões de aula.

**5. Relatório** — a mais pesada, por causa do gráfico.

**6. Administração** — construída com dados de exemplo, pronta para ligar
quando os pedidos de cadastro existirem na API.

**7. Túnel e publicação** — instalar o `cloudflared`, publicar na Vercel e
testar de ponta a ponta.

Depois disso, volta-se a este repositório para escrever a parte que falta na
API.

---

## Como as telas foram definidas

Três fontes, todas conferidas antes de escrever qualquer linha:

**Figma** — as telas de Minhas Aulas e Relatório, nas versões de computador e
de celular. O celular não é a tela do computador encolhida: o menu vira um
botão de três riscos e os cartões mudam de formato.

**Claude Design** — as telas de Chamada e Administração, entregues já com o
código do desenho.

**Sistema de design "Strix / Cupcam"** — o conjunto de cores, fontes,
espaçamentos e componentes já definidos, com versão clara e escura. Por causa
dele, nenhuma cor precisa ser inventada.

Onde as fontes discordavam, houve decisão: o menu lateral segue o **Figma**
(fundo lilás claro com texto escuro), e não a versão do Claude Design (roxo
degradê com texto branco). Os itens "Chamada" e "Administração", que só
existiam no segundo, entram no estilo do primeiro.

Todas as telas funcionam no computador e no celular, e todas têm tema claro e
escuro.

---

## Resumo em uma frase

O motor está pronto e testado; o balcão de atendimento está construído; falta
o painel que o professor olha — quatro telas, num projeto separado, ligadas ao
notebook por um túnel, com a senha guardada no servidor e o engajamento
individual trocado por frequência para respeitar a privacidade dos alunos.
