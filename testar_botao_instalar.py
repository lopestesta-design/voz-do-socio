"""Confere o botao de instalar na home, servida de verdade pelo app."""
import re
import subprocess
from app import create_app

app = create_app()
ok = falhas = 0


def checar(descricao, condicao):
    global ok, falhas
    if condicao:
        ok += 1
        print(f'  OK    {descricao}')
    else:
        falhas += 1
        print(f'  FALHA {descricao}')


html = app.test_client().get('/').get_data(as_text=True)

print('marcacao:')
checar('o bloco existe', 'id="instalar"' in html)
checar('nasce escondido (atributo hidden)', re.search(r'id="instalar"[^>]*\shidden', html) is not None)
checar('o botao existe', 'id="btn-instalar"' in html)
checar('e do tipo button, nao submit', re.search(r'id="btn-instalar"[^>]*type="button"', html) is not None)
checar('o icone e decorativo para leitor de tela', 'aria-hidden="true"' in html)

print('\ncomportamento no script:')
checar('escuta beforeinstallprompt', 'beforeinstallprompt' in html)
checar('chama preventDefault', 'evento.preventDefault()' in html)
checar('so revela dentro do listener', 'blocoInstalar.hidden = false' in html)
checar('esconde apos o clique', 'blocoInstalar.hidden = true' in html)
checar('escuta appinstalled', 'appinstalled' in html)
checar('nao reusa o mesmo evento', 'promptInstalar = null' in html)

print('\nCSS:')
css = open('app/static/css/style.css', encoding='utf-8').read()
checar('.instalar[hidden] neutraliza o display', '.instalar[hidden]' in css)
checar('.btn-instalar existe', '.btn-instalar {' in css)
i_hidden = css.find('.instalar[hidden]')
i_botao = css.find('.btn-instalar {')
checar('a regra do hidden vem antes do flex do botao', -1 < i_hidden < i_botao)

print('\nsintaxe do JavaScript:')
script = re.search(r'<script>(.*?)</script>', html, re.S).group(1)
proc = subprocess.run(['node', '--check', '-'], input=script, capture_output=True, text=True)
checar('node --check aceita o script', proc.returncode == 0)
if proc.returncode != 0:
    print('   ', proc.stderr.strip().splitlines()[0] if proc.stderr else '')

print('\nnao quebrou o resto da home:')
checar('botao de compartilhar segue la', 'id="btn-compartilhar"' in html)
checar('whatsapp segue la', 'id="btn-whatsapp"' in html)
checar('registro do service worker segue la', "register('/static/sw.js')" in html)
checar('links do menu seguem la', '/opiniao' in html and '/enquete' in html)
checar('logo segue la', 'logo.png' in html)
checar('nao voltou o nome do clube', 'TCC' not in html and 'Taubat' not in html)

print(f'\n{ok} passaram, {falhas} falharam')
