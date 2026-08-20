#!/usr/bin/env python3
"""Gera logo.png e o conjunto de icones do PWA a partir de um arquivo de origem.

Uso: venv/bin/python gerar_icones.py app/static/icons/logo_avozdosocio.png

A origem e um cartao branco de cantos arredondados sobre PRETO, em RGB (sem
canal alpha). Os cantos pretos sao repintados de branco: o CSS ja arredonda
com raio maior que o da arte (20px contra 16px em .topo-marca-logo, 34 contra
29 na splash, 14 contra 11 no cabecalho), entao o corte do navegador cobre a
curva do desenho e nao sobra degrau. Transparencia seria pior aqui: o Android
preenche alpha com preto no icone maskable.

Escreve em app/static/. Guarda copia do que sobrescrever em
app/static/_backup_icones/.
"""
import sys, os, shutil
from PIL import Image, ImageDraw

DESTINO = '/root/voz-do-socio/app/static'
BACKUP = os.path.join(DESTINO, '_backup_icones')

BRANCO = (255, 255, 255)
# Amostragem 4x para a curva do canto sair sem serrilha.
SUPER = 4
# Alarga o raio da mascara para que a borda dela caia em area branca, e nao em
# cima da transicao preto/branco do cartao — a arte tem borda dura (preto no
# pixel 78 da diagonal, branco no 84), entao ali a propria mascara misturaria
# as duas cores e deixaria um anel cinza. Com folga 4 sobrava anel de lum 199,
# com 16 de 225. O canto so tem branco vazio, entao cortar mais nao perde arte.
FOLGA = 80


def medir_raio(im):
    """Raio do canto arredondado, lendo onde a linha 0 deixa de ser escura."""
    largura, altura = im.size
    px = im.load()
    claro = lambda p: sum(p[:3]) / 3 > 128
    horizontal = next((x for x in range(largura) if claro(px[x, 0])), 0)
    vertical = next((y for y in range(altura) if claro(px[0, y])), 0)
    return max(horizontal, vertical)


def achatar_cantos(im):
    """Devolve a arte com os cantos escuros repintados de branco."""
    im = im.convert('RGB')
    lado = max(im.size)
    if im.width != im.height:
        quadrado = Image.new('RGB', (lado, lado), BRANCO)
        quadrado.paste(im, ((lado - im.width) // 2, (lado - im.height) // 2))
        im = quadrado

    raio = medir_raio(im)
    if raio == 0:
        return im  # ja e um quadrado cheio, nada a fazer

    mascara = Image.new('L', (lado * SUPER, lado * SUPER), 0)
    ImageDraw.Draw(mascara).rounded_rectangle(
        [0, 0, lado * SUPER - 1, lado * SUPER - 1],
        radius=(raio + FOLGA) * SUPER, fill=255)
    mascara = mascara.resize((lado, lado), Image.LANCZOS)

    base = Image.new('RGB', (lado, lado), BRANCO)
    base.paste(im, (0, 0), mascara)
    return base


def redimensionar(im, lado, margem=0.0):
    """margem=0.14 deixa 14% de folga de cada lado (zona segura do maskable)."""
    util = int(lado * (1 - 2 * margem))
    arte = im.resize((util, util), Image.LANCZOS)
    if util == lado:
        return arte
    base = Image.new('RGB', (lado, lado), BRANCO)
    base.paste(arte, ((lado - util) // 2, (lado - util) // 2))
    return base


def salvar(im, nome):
    destino = os.path.join(DESTINO, nome)
    copia = os.path.join(BACKUP, os.path.basename(nome))
    # So faz backup na primeira vez: rodar o script de novo nao pode substituir
    # o arquivo original por uma versao ja gerada por ele.
    if os.path.exists(destino) and not os.path.exists(copia):
        os.makedirs(BACKUP, exist_ok=True)
        shutil.copy2(destino, copia)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    im.save(destino, 'PNG', optimize=True)
    print(f'  {nome:30s} {im.size[0]:>4}x{im.size[1]:<4} {os.path.getsize(destino)/1024:7.1f} KB')


def main():
    if len(sys.argv) < 2:
        sys.exit('Falta o caminho da logo de origem.')
    origem = sys.argv[1]
    if not os.path.exists(origem):
        sys.exit(f'Nao encontrei {origem}')

    bruta = Image.open(origem)
    print(f'Origem: {origem}  {bruta.size[0]}x{bruta.size[1]} {bruta.mode}')
    print(f'Raio do canto medido: {medir_raio(bruta.convert("RGB"))} px\n')

    im = achatar_cantos(bruta)
    if im.size[0] < 512:
        print(f'AVISO: origem tem so {im.size[0]}px; os icones de 512 sairao borrados.\n')

    salvar(redimensionar(im, 512), 'logo.png')
    salvar(redimensionar(im, 32), 'icons/favicon-32.png')
    salvar(redimensionar(im, 180), 'icons/icon-180.png')
    salvar(redimensionar(im, 192), 'icons/icon-192.png')
    salvar(redimensionar(im, 512), 'icons/icon-512.png')
    # O Android pode recortar ate 20% das bordas do maskable.
    salvar(redimensionar(im, 512, margem=0.14), 'icons/icon-maskable-512.png')

    print(f'\nCopias dos arquivos antigos em {BACKUP}')


if __name__ == '__main__':
    main()
