"""Exercita a busca e a anonimizacao de dados pessoais.

RODAR SOMENTE NUMA COPIA. Este script INSERE opinioes de teste no banco que
encontrar, entao rodar dentro de /root/voz-do-socio sujaria a producao. Uso:

    T=/tmp/teste_voz
    mkdir -p $T/instance
    cp -r app run.py .env $T/ && cp instance/voz_do_socio.db $T/instance/
    cd $T && /root/voz-do-socio/venv/bin/python /root/voz-do-socio/testar_anonimizacao.py
"""
import os
import sys

if os.path.abspath(os.getcwd()) == '/root/voz-do-socio':
    sys.exit('RECUSADO: isto insere dados de teste. Rode numa copia, nao na producao.\n'
             'Veja as instrucoes no topo deste arquivo.')

from app import create_app
from app.models.models import db, Opiniao, Categoria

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


with app.app_context():
    cat = Categoria.query.first()
    alvo = Opiniao(categoria_id=cat.id, texto='Texto que deve sobreviver a anonimizacao',
                   nome_socio='Fulano De Teste', telefone_socio='12988887777')
    vizinha = Opiniao(categoria_id=cat.id, texto='Opiniao de outra pessoa',
                      nome_socio='Beltrano Intocado', telefone_socio='12977776666')
    db.session.add_all([alvo, vizinha])
    db.session.commit()
    alvo_id, vizinha_id, cat_id = alvo.id, vizinha.id, cat.id
    total_antes = Opiniao.query.count()

print(f'opiniao de teste #{alvo_id}, vizinha #{vizinha_id}, {total_antes} opinioes no banco\n')

cliente = app.test_client()

print('sem login:')
r = cliente.get('/admin/dados-pessoais')
checar('a busca redireciona para o login', r.status_code == 302)

r = cliente.post(f'/admin/opiniao/{alvo_id}/anonimizar')
checar('anonimizar sem token e barrado no CSRF (400)', r.status_code == 400)

# O caso que importa: um visitante comum recebe um _csrf valido so por abrir
# uma pagina com formulario. Ele passa pelo CSRF sem ser admin, entao a trava
# de verdade e a checagem de sessao dentro da rota.
with cliente.session_transaction() as sessao:
    sessao['_csrf'] = 'token-de-visitante'
r = cliente.post(f'/admin/opiniao/{alvo_id}/anonimizar', data={'_csrf': 'token-de-visitante'})
checar('visitante com CSRF valido e mandado ao login', r.status_code == 302)
checar('e o destino e a tela de admin', '/admin' in r.headers.get('Location', ''))

with app.app_context():
    o = db.session.get(Opiniao, alvo_id)
    checar('nada foi apagado sem login', o.nome_socio == 'Fulano De Teste')

print('\ncom login:')
with cliente.session_transaction() as sessao:
    sessao['admin_logado'] = True
    sessao['_csrf'] = 'token-de-teste'

r = cliente.post('/admin/dados-pessoais', data={'busca': 'Fulano', '_csrf': 'token-de-teste'})
corpo = r.get_data(as_text=True)
checar('busca por nome acha a opiniao', 'Fulano De Teste' in corpo)
checar('busca nao traz quem nao casa', 'Beltrano Intocado' not in corpo)

r = cliente.post('/admin/dados-pessoais', data={'busca': '12988887777', '_csrf': 'token-de-teste'})
checar('busca por telefone tambem acha', 'Fulano De Teste' in r.get_data(as_text=True))

print('\nCSRF:')
r = cliente.post(f'/admin/opiniao/{alvo_id}/anonimizar', data={'_csrf': 'errado'})
checar('POST com token errado e recusado (400)', r.status_code == 400)
with app.app_context():
    o = db.session.get(Opiniao, alvo_id)
    checar('nada foi apagado com token errado', o.nome_socio == 'Fulano De Teste')

print('\nanonimizando de verdade:')
r = cliente.post(f'/admin/opiniao/{alvo_id}/anonimizar',
                 data={'_csrf': 'token-de-teste', 'busca': 'Fulano'})
checar('redireciona apos anonimizar', r.status_code == 302)
checar('volta preservando a busca', 'busca=Fulano' in r.headers.get('Location', ''))

with app.app_context():
    o = db.session.get(Opiniao, alvo_id)
    checar('nome apagado', o.nome_socio is None)
    checar('telefone apagado', o.telefone_socio is None)
    checar('TEXTO PRESERVADO', o.texto == 'Texto que deve sobreviver a anonimizacao')
    checar('categoria preservada', o.categoria_id == cat_id)
    checar('a linha nao foi deletada', db.session.get(Opiniao, alvo_id) is not None)
    checar('total de opinioes inalterado', Opiniao.query.count() == total_antes)

    v = db.session.get(Opiniao, vizinha_id)
    checar('opiniao vizinha intocada', v.nome_socio == 'Beltrano Intocado')

print('\nanonimizar de novo (idempotencia):')
r = cliente.post(f'/admin/opiniao/{alvo_id}/anonimizar', data={'_csrf': 'token-de-teste'})
checar('nao quebra', r.status_code == 302)

r = cliente.post(f'/admin/opiniao/999999/anonimizar', data={'_csrf': 'token-de-teste'})
checar('id inexistente nao quebra', r.status_code == 302)

print(f'\n{ok} passaram, {falhas} falharam')
