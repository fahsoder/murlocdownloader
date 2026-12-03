# YT Baixador

Programa para Windows: busque no YouTube, assista e baixe vídeos e Shorts para o seu PC.

## Como usar
Dê dois cliques em **YTBaixador.exe**. O app abre numa aba do seu navegador padrão, sem precisar instalar nada.

> Na primeira vez o Windows pode mostrar "O Windows protegeu o computador". Isso acontece porque o programa não é assinado digitalmente.
> Clique em **Mais informações → Executar assim mesmo**.

## Funções
- **Buscar**: digite um termo e escolha a aba **Vídeos** ou **Shorts**.
- **Colar link**: aceita vídeo, Short, playlist ou canal (ex.: `youtube.com/@canal/shorts` lista os Shorts do canal).
- **Assistir**: clique na miniatura.
- **Baixar**: escolha a qualidade (Melhor, 1080p, 720p, 480p ou MP3) e clique em ⬇ Baixar.
- Ao fechar a aba, o programa encerra sozinho em até 3 minutos (espera terminar os downloads em andamento).

## Onde ficam os arquivos
`Downloads\YouTube\`, separados em `Videos`, `Shorts` e `Audio`.

## Atualização automática
O YouTube muda com frequência. Ao abrir, o programa baixa sozinho a versão mais nova do motor de download (yt-dlp).
Quando aparecer o aviso azul no topo, feche e abra o programa de novo.

## Gerar o .exe (para quem mexe no código)
O `.exe` é compilado automaticamente pelo GitHub Actions (`.github/workflows/build-exe.yml`) num Windows real.
A cada envio para a `main`, um novo `.exe` é publicado na página **Releases** do repositório.

> Baixe só conteúdo seu, livre ou que você tenha permissão de usar.
