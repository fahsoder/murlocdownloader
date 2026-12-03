# YT Baixador

Programa para Windows: busque no YouTube, assista e baixe vídeos e Shorts para o seu PC.

## Como usar
Dê dois cliques em **YTBaixador.exe**. O app abre numa aba do seu navegador padrão, sem precisar instalar nada.

> Na primeira vez o Windows pode mostrar "O Windows protegeu o computador". Isso acontece porque o programa não é assinado digitalmente.
> Clique em **Mais informações → Executar assim mesmo**.

## Funções
- **Buscar**: digite um termo e os resultados aparecem separados em **Shorts** e **Vídeos**.
- **Colar link**: aceita vídeo, Short, playlist ou canal.
- **Assistir**: clique na miniatura. Os botões de download também ficam embaixo do player.
- **⬇ Vídeo**: baixa na qualidade escolhida (Melhor, 1080p, 720p, 480p).
- **♪ MP3**: baixa só o áudio, em MP3.
- **⏻ Sair**: fecha o programa. Fechar a aba também fecha o programa em poucos segundos (espera terminar os downloads em andamento).

## Onde ficam os arquivos
Direto na pasta **Now Editing**. O programa procura essa pasta sozinho na primeira vez; se não achar, clique em **Trocar pasta** e escolha.

O nome do arquivo leva a qualidade no final, ex.: `Meme do gato [1080p].mp4`, `Meme do gato [720p].mp4`, `Meme do gato [MP3].mp3`.
Baixar de novo na mesma qualidade cria `Meme do gato [1080p] (2).mp4`. Nada é sobrescrito nem pulado.

## Atualização automática
O YouTube muda com frequência. Ao abrir, o programa baixa sozinho a versão mais nova do motor de download (yt-dlp).
Quando aparecer o aviso azul no topo, feche e abra o programa de novo.

## Gerar o .exe (para quem mexe no código)
O `.exe` é compilado automaticamente pelo GitHub Actions (`.github/workflows/build-exe.yml`) num Windows real.
A cada envio para a `main`, um novo `.exe` é publicado na página **Releases** do repositório.

> Baixe só conteúdo seu, livre ou que você tenha permissão de usar.
