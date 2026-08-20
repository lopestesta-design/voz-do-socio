from flask import Blueprint, render_template, request, redirect, url_for, Response, session, g
from app.models.models import db, Categoria, Opiniao, Enquete, OpcaoEnquete, VotoEnquete
from app.limiter import limiter, somente_em_falha, chave_aparelho
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
import csv
import io
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from datetime import datetime
from flask import send_file
import uuid
from flask import make_response
from app.models.models import Visitante
from app.models.models import Socio
import csv as csv_module
import re
import os
import hmac
import secrets
from xml.sax.saxutils import escape as escape_xml
from werkzeug.security import check_password_hash
from datetime import timedelta

# Um cookie de dois anos que identifica o aparelho. Vale como credencial de
# "já verifiquei meu CPF", então precisa das mesmas travas do cookie de sessão.
COOKIE_VISITANTE_MAX_AGE = 60 * 60 * 24 * 365 * 2

def marcar_visitante(resp, visitante_id):
    resp.set_cookie(
        'visitante_id',
        visitante_id,
        max_age=COOKIE_VISITANTE_MAX_AGE,
        secure=True,
        httponly=True,
        samesite='Lax',
    )
    return resp


def obter_visitante_id():
    visitante_id = request.cookies.get('visitante_id')
    novo = False
    if not visitante_id:
        visitante_id = str(uuid.uuid4())
        novo = True
    return visitante_id, novo


def registrar_visitante(visitante_id):
    """Cria a linha do visitante se ainda não existir, e devolve o registro.

    Só é chamada quando o navegador devolveu um cookie que nós já tínhamos
    entregado. Criar a linha logo no primeiro acesso fazia com que cada
    requisição sem cookie — todo robô de varredura — virasse um registro novo
    no banco, inflando o total de visitantes do painel.
    """
    v = Visitante.query.filter_by(visitante_id=visitante_id).first()
    if not v:
        v = Visitante(visitante_id=visitante_id)
        db.session.add(v)
        db.session.commit()
    return v


def destino_seguro(destino):
    """Aceita apenas caminhos internos do site; qualquer outra coisa vira '/'.

    Sem isso, /verificar?destino=https://site-falso seria um redirecionamento
    aberto: o sócio confere o domínio do clube na barra de endereços, digita o
    CPF de verdade e é jogado numa página clonada.
    """
    if not destino:
        return '/'
    # Navegadores normalizam \ para /, então '/\evil.com' escapa do site do
    # mesmo jeito que '//evil.com'. Por isso a checagem é feita já normalizada.
    normalizado = destino.replace('\\', '/')
    if not normalizado.startswith('/') or normalizado.startswith('//'):
        return '/'
    return destino


def celula_csv(valor):
    """Impede que o texto do sócio vire fórmula ao abrir o CSV no Excel.

    Uma opinião começando com '=', '+', '-' ou '@' é interpretada como fórmula
    pelo Excel e pelo LibreOffice. Como quem abre o arquivo exportado é o
    conselho, isso era execução de comando na máquina de quem administra. O
    apóstrofo na frente faz a planilha tratar a célula como texto.
    """
    texto = '' if valor is None else str(valor)
    if texto[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + texto
    return texto


def texto_pdf(valor):
    """Escapa o texto do sócio antes de entrar no PDF.

    O Paragraph do reportlab interpreta marcação: uma opinião com '<b>' ou até
    um '<3' quebrava a geração inteira do relatório com erro de parse.
    """
    return escape_xml('' if valor is None else str(valor))


main = Blueprint('main', __name__)

ADMIN_SENHA_HASH = os.environ.get('ADMIN_SENHA_HASH', '')
tentativas_login = {}  # controla tentativas por IP em memória
MAX_IPS_MONITORADOS = 5000  # teto do dicionário acima, para ele não crescer sem fim

# Tetos de tamanho dos campos livres. Sem eles, um único POST podia gravar
# megabytes de texto no banco e no relatório.
LIMITE_TEXTO = 5000
LIMITE_ASSUNTO = 60


def limpar_tentativas(agora):
    """Evita que o controle de tentativas por IP cresça sem limite na memória."""
    if len(tentativas_login) < MAX_IPS_MONITORADOS:
        return
    for chave, dados in list(tentativas_login.items()):
        bloqueio = dados.get('bloqueado_ate')
        if not bloqueio or agora >= bloqueio:
            tentativas_login.pop(chave, None)
    if len(tentativas_login) >= MAX_IPS_MONITORADOS:
        # Só chega aqui sob ataque distribuído. O limite de requisições por IP
        # continua valendo, então zerar aqui é preferível a estourar a memória.
        tentativas_login.clear()


def token_csrf():
    """Token anti-CSRF da sessão, exposto aos templates como {{ token_csrf() }}."""
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_urlsafe(32)
    return session['_csrf']


@main.before_request
def validar_csrf():
    """Recusa qualquer POST que não traga o token da própria sessão.

    O SameSite=Lax do cookie já barra o CSRF clássico nos navegadores atuais,
    mas ele é uma configuração do navegador, não nossa: basta um navegador
    antigo, ou um dia mexer no SameSite, para o envio da lista de sócios e o
    desligamento da verificação ficarem abertos a um site de terceiros.
    """
    if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
        return None

    enviado = request.form.get('_csrf') or request.headers.get('X-CSRF-Token', '')
    esperado = session.get('_csrf', '')
    if not esperado or not hmac.compare_digest(str(enviado), str(esperado)):
        return render_template(
            'erro_csrf.html',
            destino=destino_seguro(request.path),
        ), 400
    return None

@main.route('/')
def index():
    visitante_id, novo = obter_visitante_id()

    if not novo:
        registrar_visitante(visitante_id)

    resp = make_response(render_template('index.html'))
    if novo:
        marcar_visitante(resp, visitante_id)
    return resp

@main.route('/privacidade')
def privacidade():
    return render_template('privacidade.html')

@main.route('/opiniao', methods=['GET', 'POST'])
@limiter.limit('3 per minute; 15 per hour; 40 per day', methods=['POST'], key_func=chave_aparelho)
@limiter.limit('60 per minute; 500 per hour', methods=['POST'])  # teto por IP, anti-inundação
def opiniao():
    if not esta_verificado():
        return redirect(url_for('main.verificar', destino='/opiniao'))

    erro = None

    if request.method == 'POST':
        # O SQLite não confere chave estrangeira, então uma categoria_id
        # inventada era gravada sem reclamar e só estourava depois, na hora de
        # ler o.categoria.nome — derrubando o painel, o CSV e o PDF de vez.
        categoria = Categoria.query.get(request.form.get('categoria_id') or 0)
        texto = (request.form.get('texto') or '').strip()

        if not categoria:
            erro = 'Escolha uma categoria válida.'
        elif not texto:
            erro = 'Escreva sua opinião antes de enviar.'
        elif len(texto) > LIMITE_TEXTO:
            erro = f'Sua opinião passou de {LIMITE_TEXTO} caracteres. Resuma um pouco, por favor.'
        else:
            outros_especificar = (request.form.get('outros_especificar') or '').strip()
            if outros_especificar:
                texto = f"[{outros_especificar[:LIMITE_ASSUNTO]}] {texto}"

            nova = Opiniao(
                categoria_id=categoria.id,
                texto=texto,
                nome_socio=(request.form.get('nome_socio') or '').strip()[:120] or None,
                telefone_socio=(request.form.get('telefone_socio') or '').strip()[:20] or None
            )
            db.session.add(nova)
            db.session.commit()
            return render_template('opiniao_sucesso.html')

    categorias = Categoria.query.all()
    categorias = sorted(categorias, key=lambda c: (c.nome == 'Outros', c.nome))
    return render_template('opiniao.html', categorias=categorias, erro=erro)

def enquete_aberta(enq):
    """Diz se a enquete aceita voto agora: ativa e dentro do período marcado."""
    if not enq or not enq.ativa:
        return False
    hoje = datetime.utcnow().date()
    if enq.data_inicio and hoje < enq.data_inicio:
        return False
    if enq.data_fim and hoje > enq.data_fim:
        return False
    return True


def responder_com_visitante(template, **contexto):
    """Renderiza a página garantindo que o aparelho saia dela já com cookie.

    A /enquete/votar exige um cookie que o navegador já tenha devolvido. É aqui
    que ele é entregue, no acesso à tela da enquete.
    """
    visitante_id, novo = obter_visitante_id()
    if not novo:
        registrar_visitante(visitante_id)
    resp = make_response(render_template(template, **contexto))
    if novo:
        marcar_visitante(resp, visitante_id)
    return resp


@main.route('/enquete')
def enquete():
    if not esta_verificado():
        return redirect(url_for('main.verificar', destino='/enquete'))

    todas = Enquete.query.filter_by(ativa=True).order_by(Enquete.criado_em.desc()).all()
    ativas = [e for e in todas if enquete_aberta(e)]

    if not ativas:
        return render_template('enquete_vazia.html')
    if len(ativas) == 1:
        return responder_com_visitante('enquete.html', enquete=ativas[0])
    return responder_com_visitante('enquete_lista.html', enquetes=ativas)

@main.route('/enquete/<int:enquete_id>')
def enquete_detalhe(enquete_id):
    if not esta_verificado():
        return redirect(url_for('main.verificar', destino=f'/enquete/{enquete_id}'))
    enq = Enquete.query.get_or_404(enquete_id)
    # Não adianta mostrar o formulário de uma enquete encerrada: o voto seria
    # recusado no POST de qualquer jeito.
    if not enquete_aberta(enq):
        return redirect(url_for('main.enquete'))
    return responder_com_visitante('enquete.html', enquete=enq)

@main.route('/enquete/votar', methods=['POST'])
@limiter.limit('10 per minute; 30 per hour', key_func=chave_aparelho)
@limiter.limit('100 per minute; 2000 per hour')  # teto por IP: numa assembleia o clube inteiro sai por um IP só
def votar():
    enquete_id = request.form.get('enquete_id')
    opcao_id = request.form.get('opcao_id')

    # As telas de enquete já exigem verificação, mas sem esta checagem daria
    # para votar mandando o POST direto, sem nunca ter confirmado o CPF.
    if not esta_verificado():
        destino = f'/enquete/{enquete_id}' if (enquete_id or '').isdigit() else '/enquete'
        return redirect(url_for('main.verificar', destino=destino))

    enq = Enquete.query.get(enquete_id or 0)
    if not enquete_aberta(enq):
        return redirect(url_for('main.enquete'))

    # A opção precisa ser desta enquete. Antes, um POST montado à mão podia
    # mandar a opção de outra enquete e sujar os dois resultados de uma vez.
    opcao = OpcaoEnquete.query.filter_by(id=opcao_id or 0, enquete_id=enq.id).first()
    if not opcao:
        return redirect(url_for('main.enquete_detalhe', enquete_id=enq.id))

    visitante_id, novo = obter_visitante_id()
    if novo:
        # Sem cookie devolvido pelo navegador não há como saber se este
        # aparelho já votou. Manda para a tela da enquete, que entrega o
        # cookie, em vez de aceitar um voto impossível de contabilizar.
        return marcar_visitante(
            make_response(redirect(url_for('main.enquete_detalhe', enquete_id=enq.id))),
            visitante_id,
        )

    registrar_visitante(visitante_id)

    ja_votou = VotoEnquete.query.filter_by(enquete_id=enq.id, visitante_id=visitante_id).first()
    if ja_votou:
        return render_template('enquete_ja_votou.html')

    voto = VotoEnquete(enquete_id=enq.id, opcao_id=opcao.id, visitante_id=visitante_id)
    db.session.add(voto)
    try:
        db.session.commit()
    except IntegrityError:
        # Dois envios simultâneos do mesmo aparelho: o índice único no banco
        # decide, e o segundo cai aqui.
        db.session.rollback()
        return render_template('enquete_ja_votou.html')

    return render_template('enquete_sucesso.html')

@main.route('/admin', methods=['GET', 'POST'])
@limiter.limit('10 per hour; 40 per day', methods=['POST'], deduct_when=somente_em_falha)
def admin():
    if request.method == 'POST':
        ip = request.remote_addr
        agora = datetime.utcnow()
        limpar_tentativas(agora)

        registro = tentativas_login.get(ip)
        if registro and registro['bloqueado_ate'] and agora < registro['bloqueado_ate']:
            g.tentativa_falhou = True
            minutos_restantes = int((registro['bloqueado_ate'] - agora).total_seconds() / 60) + 1
            return render_template('admin_login.html', erro=f'Muitas tentativas. Tente novamente em {minutos_restantes} min.')

        senha = request.form.get('senha', '')
        if not check_password_hash(ADMIN_SENHA_HASH, senha):
            g.tentativa_falhou = True
            registro = tentativas_login.get(ip, {'erros': 0, 'bloqueado_ate': None})
            registro['erros'] += 1
            if registro['erros'] >= 5:
                registro['bloqueado_ate'] = agora + timedelta(minutes=10)
                registro['erros'] = 0
            tentativas_login[ip] = registro
            return render_template('admin_login.html', erro='Senha incorreta')

        tentativas_login.pop(ip, None)
        # Sessão nova a cada login: se alguém tivesse plantado um identificador
        # de sessão no navegador antes, ele não vira uma sessão de conselho.
        session.clear()
        session['_csrf'] = secrets.token_urlsafe(32)
        session['admin_logado'] = True

    if not session.get('admin_logado'):
        return render_template('admin_login.html', erro=None)

    total_opinioes = Opiniao.query.count()
    total_votos = VotoEnquete.query.count()
    total_visitantes = Visitante.query.count()

    inicio_mes = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0)
    opinioes_mes = Opiniao.query.filter(Opiniao.criado_em >= inicio_mes).count()

    por_categoria = db.session.query(
        Categoria.nome, func.count(Opiniao.id)
    ).join(Opiniao, Opiniao.categoria_id == Categoria.id).group_by(Categoria.nome).all()

    ultimas_opinioes = Opiniao.query.order_by(Opiniao.criado_em.desc()).limit(10).all()

    enquetes_ativas = Enquete.query.filter_by(ativa=True).order_by(Enquete.criado_em.desc()).all()
    resultado_enquetes = []
    for enq in enquetes_ativas:
        opcoes = [(o.texto_opcao, VotoEnquete.query.filter_by(opcao_id=o.id).count()) for o in enq.opcoes]
        resultado_enquetes.append({'enquete': enq, 'opcoes': opcoes})

    return render_template(
        'admin.html',
        total_opinioes=total_opinioes,
        total_votos=total_votos,
        opinioes_mes=opinioes_mes,
        por_categoria=por_categoria,
        ultimas_opinioes=ultimas_opinioes,
        resultado_enquetes=resultado_enquetes,
        total_visitantes=total_visitantes,
        verificacao_ativa=verificacao_ativa()
    )

@main.route('/admin/verificacao/toggle', methods=['POST'])
def toggle_verificacao():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))
    if verificacao_ativa():
        os.remove(FLAG_VERIFICACAO)
    else:
        os.makedirs(os.path.dirname(FLAG_VERIFICACAO), exist_ok=True)
        open(FLAG_VERIFICACAO, 'w').close()
    return redirect(url_for('main.admin'))

@main.route('/admin/sair')
def admin_sair():
    session.pop('admin_logado', None)
    return redirect(url_for('main.admin'))

@main.route('/admin/dados-pessoais', methods=['GET', 'POST'])
def admin_dados_pessoais():
    """Busca por nome ou telefone, para atender pedido de exclusão da LGPD.

    O painel só lista as 10 opiniões mais recentes, então sem esta busca não
    havia como achar a manifestação de quem escreveu meses atrás.
    """
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    busca = (request.form.get('busca') or request.args.get('busca') or '').strip()

    resultados = []
    if busca:
        alvo = f'%{busca}%'
        resultados = Opiniao.query.filter(
            db.or_(Opiniao.nome_socio.ilike(alvo), Opiniao.telefone_socio.ilike(alvo))
        ).order_by(Opiniao.criado_em.desc()).all()

    # Quantas opiniões ainda carregam dado pessoal, para dar noção do acervo.
    com_dados = Opiniao.query.filter(
        db.or_(Opiniao.nome_socio.isnot(None), Opiniao.telefone_socio.isnot(None))
    ).count()

    return render_template(
        'admin_dados_pessoais.html',
        busca=busca,
        resultados=resultados,
        com_dados=com_dados,
        # Id da opinião recém-anonimizada, para confirmar na tela. Vem da URL,
        # então é lido como número e nunca ecoado como texto.
        anonimizada=request.args.get('ok', type=int),
    )

@main.route('/admin/opiniao/<int:opiniao_id>/anonimizar', methods=['POST'])
def admin_anonimizar_opiniao(opiniao_id):
    """Apaga nome e telefone, preservando o texto da opinião.

    A política de privacidade promete as duas coisas ao mesmo tempo: excluir o
    dado pessoal a pedido e não alterar o conteúdo das manifestações. Apagar a
    linha inteira quebraria a segunda; limpar só os dois campos atende ambas.
    """
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    opiniao_alvo = Opiniao.query.get(opiniao_id)
    if opiniao_alvo:
        opiniao_alvo.nome_socio = None
        opiniao_alvo.telefone_socio = None
        db.session.commit()

    return redirect(url_for(
        'main.admin_dados_pessoais',
        busca=request.form.get('busca', ''),
        ok=opiniao_id,
    ))

@main.route('/admin/exportar')
def exportar():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Data', 'Categoria', 'Opiniao', 'Nome', 'Telefone', 'Status'])

    opinioes = Opiniao.query.order_by(Opiniao.criado_em.desc()).all()
    for o in opinioes:
        writer.writerow([
            o.criado_em.strftime('%d/%m/%Y %H:%M'),
            celula_csv(o.categoria.nome if o.categoria else '(sem categoria)'),
            celula_csv(o.texto),
            celula_csv(o.nome_socio or ''),
            celula_csv(o.telefone_socio or ''),
            celula_csv(o.status)
        ])

    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=voz_do_socio_opinioes.csv'}
    )

@main.route('/admin/relatorio', methods=['GET'])
def relatorio_filtros():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    categorias = Categoria.query.order_by(Categoria.nome).all()
    enquetes = Enquete.query.order_by(Enquete.criado_em.desc()).all()
    return render_template('relatorio_filtros.html', categorias=categorias, enquetes=enquetes)

@main.route('/admin/relatorio/gerar', methods=['POST'])
def relatorio_gerar():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    tipo = request.form.get('tipo')  # 'opinioes' ou 'enquete'
    categoria_id = request.form.get('categoria_id')
    data_inicio = request.form.get('data_inicio')
    data_fim = request.form.get('data_fim')
    enquete_id = request.form.get('enquete_id')

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm)
    styles = getSampleStyleSheet()

    titulo_style = ParagraphStyle('Titulo', parent=styles['Title'], textColor=colors.HexColor('#1a4d8f'))
    subtitulo_style = ParagraphStyle('Subtitulo', parent=styles['Normal'], textColor=colors.HexColor('#666666'), fontSize=10)
    categoria_style = ParagraphStyle('Categoria', parent=styles['Heading2'], textColor=colors.HexColor('#1a4d8f'), spaceBefore=16)
    texto_style = ParagraphStyle('Texto', parent=styles['Normal'], spaceAfter=8, leading=14)
    meta_style = ParagraphStyle('Meta', parent=styles['Normal'], textColor=colors.HexColor('#888888'), fontSize=8)

    story = []
    story.append(Paragraph('A Voz do Sócio', titulo_style))
    story.append(Paragraph('A Voz do Sócio — Relatório', subtitulo_style))
    story.append(Spacer(1, 0.5*cm))

    if tipo == 'enquete':
        enquete = Enquete.query.get(enquete_id)
        if enquete:
            story.append(Paragraph(f'Enquete: {texto_pdf(enquete.pergunta)}', categoria_style))
            total_votos = VotoEnquete.query.filter_by(enquete_id=enquete.id).count()
            story.append(Paragraph(f'Total de votos: {total_votos}', meta_style))
            story.append(Spacer(1, 0.3*cm))

            dados_tabela = [['Opção', 'Votos', '%']]
            for opcao in enquete.opcoes:
                votos = VotoEnquete.query.filter_by(opcao_id=opcao.id).count()
                pct = f'{(votos/total_votos*100):.1f}%' if total_votos else '0%'
                dados_tabela.append([opcao.texto_opcao, str(votos), pct])

            tabela = Table(dados_tabela, colWidths=[9*cm, 3*cm, 3*cm])
            tabela.setStyle(TableStyle([
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#1a4d8f')),
                ('TEXTCOLOR', (0,0), (-1,0), colors.white),
                ('FONTSIZE', (0,0), (-1,-1), 10),
                ('BOTTOMPADDING', (0,0), (-1,-1), 8),
                ('TOPPADDING', (0,0), (-1,-1), 8),
                ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor('#dddddd')),
                ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor('#f4f3ee')]),
            ]))
            story.append(tabela)
        else:
            story.append(Paragraph('Enquete não encontrada.', texto_style))

    else:
        query = Opiniao.query
        if categoria_id:
            query = query.filter(Opiniao.categoria_id == categoria_id)
        if data_inicio:
            query = query.filter(Opiniao.criado_em >= datetime.strptime(data_inicio, '%Y-%m-%d'))
        if data_fim:
            data_fim_dt = datetime.strptime(data_fim, '%Y-%m-%d').replace(hour=23, minute=59, second=59)
            query = query.filter(Opiniao.criado_em <= data_fim_dt)

        opinioes = query.order_by(Opiniao.categoria_id, Opiniao.criado_em.desc()).all()

        filtro_desc = []
        if categoria_id:
            cat = Categoria.query.get(categoria_id)
            filtro_desc.append(f'Categoria: {texto_pdf(cat.nome)}' if cat else '')
        if data_inicio:
            filtro_desc.append(f'De: {data_inicio}')
        if data_fim:
            filtro_desc.append(f'Até: {data_fim}')
        if filtro_desc:
            story.append(Paragraph(' | '.join(filtro_desc), meta_style))
        story.append(Paragraph(f'Total de registros: {len(opinioes)}', meta_style))
        story.append(Spacer(1, 0.4*cm))

        categoria_atual = None
        for o in opinioes:
            nome_categoria = o.categoria.nome if o.categoria else '(sem categoria)'
            if nome_categoria != categoria_atual:
                categoria_atual = nome_categoria
                story.append(Paragraph(texto_pdf(categoria_atual), categoria_style))

            data_fmt = o.criado_em.strftime('%d/%m/%Y %H:%M')
            identificacao = o.nome_socio if o.nome_socio else 'Anônimo'
            story.append(Paragraph(f'<b>{data_fmt}</b> — {texto_pdf(identificacao)}', meta_style))
            story.append(Paragraph(texto_pdf(o.texto), texto_style))

        if not opinioes:
            story.append(Paragraph('Nenhum registro encontrado para os filtros selecionados.', texto_style))

    doc.build(story)
    buffer.seek(0)

    nome_arquivo = f'relatorio_voz_do_socio_{datetime.now().strftime("%Y%m%d_%H%M")}.pdf'
    return send_file(buffer, mimetype='application/pdf', as_attachment=True, download_name=nome_arquivo)

@main.route('/admin/enquetes')
def admin_enquetes():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    enquetes = Enquete.query.order_by(Enquete.criado_em.desc()).all()
    return render_template('admin_enquetes.html', enquetes=enquetes)

@main.route('/admin/enquetes/nova', methods=['GET', 'POST'])
def admin_enquete_nova():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    if request.method == 'POST':
        pergunta = request.form.get('pergunta')
        opcoes_texto = [
            request.form.get('opcao1'),
            request.form.get('opcao2'),
            request.form.get('opcao3'),
            request.form.get('opcao4'),
        ]
        opcoes_texto = [o.strip() for o in opcoes_texto if o and o.strip()]

        if pergunta and len(opcoes_texto) >= 2:
            ativar_agora = request.form.get('ativar_agora') == 'on'
            data_inicio_str = request.form.get('data_inicio')
            data_fim_str = request.form.get('data_fim')

            data_inicio = datetime.strptime(data_inicio_str, '%Y-%m-%d').date() if data_inicio_str else None
            data_fim = datetime.strptime(data_fim_str, '%Y-%m-%d').date() if data_fim_str else None

            nova = Enquete(pergunta=pergunta, ativa=ativar_agora, data_inicio=data_inicio, data_fim=data_fim)
            db.session.add(nova)
            db.session.commit()

            for i, texto in enumerate(opcoes_texto):
                db.session.add(OpcaoEnquete(enquete_id=nova.id, texto_opcao=texto, ordem=i))
            db.session.commit()

            return redirect(url_for('main.admin_enquetes'))

    return render_template('admin_enquete_nova.html')

@main.route('/admin/enquetes/<int:enquete_id>/ativar', methods=['POST'])
def admin_enquete_ativar(enquete_id):
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    enquete = Enquete.query.get(enquete_id)
    if enquete:
        enquete.ativa = True
        db.session.commit()

    return redirect(url_for('main.admin_enquetes'))

@main.route('/admin/enquetes/<int:enquete_id>/encerrar', methods=['POST'])
def admin_enquete_encerrar(enquete_id):
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    enquete = Enquete.query.get(enquete_id)
    if enquete:
        enquete.ativa = False
        db.session.commit()

    return redirect(url_for('main.admin_enquete_resultados', enquete_id=enquete_id))

@main.route('/admin/enquetes/<int:enquete_id>/resultados')
def admin_enquete_resultados(enquete_id):
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    enquete = Enquete.query.get(enquete_id)
    if not enquete:
        return redirect(url_for('main.admin_enquetes'))

    return render_template('admin_enquete_resultados.html', enquete=enquete)

@main.route('/admin/enquetes/<int:enquete_id>/resultados/dados')
@limiter.exempt  # a tela de resultados ao vivo consulta esta rota a cada 5s
def admin_enquete_resultados_dados(enquete_id):
    if not session.get('admin_logado'):
        return {'erro': 'não autorizado'}, 403

    enquete = Enquete.query.get(enquete_id)
    if not enquete:
        return {'erro': 'não encontrada'}, 404

    total_votos = VotoEnquete.query.filter_by(enquete_id=enquete.id).count()
    resultado = []
    for opcao in enquete.opcoes:
        votos = VotoEnquete.query.filter_by(opcao_id=opcao.id).count()
        pct = round((votos / total_votos * 100), 1) if total_votos else 0
        resultado.append({'texto': opcao.texto_opcao, 'votos': votos, 'pct': pct})

    return {
        'pergunta': enquete.pergunta,
        'ativa': enquete.ativa,
        'total_votos': total_votos,
        'opcoes': resultado
    }

def importar_socios_csv(conteudo):
    """Importa os CPFs da primeira coluna do CSV.

    Devolve (importados, ja_cadastrados, rejeitadas), onde rejeitadas é uma
    lista de (numero_da_linha, texto_original, motivo). Sem isso o importador
    só contava os acertos, e uma planilha estragada pelo Excel sumia em
    silêncio — o sócio só descobria ao ser barrado na verificação.
    """
    importados = 0
    ja_cadastrados = 0
    rejeitadas = []
    vistos = set()

    for numero, linha in enumerate(csv_module.reader(conteudo.splitlines()), start=1):
        if not linha or not any(campo.strip() for campo in linha):
            continue  # linha em branco não é erro

        cpf_raw = linha[0].strip()
        cpf_limpo = re.sub(r'\D', '', cpf_raw)

        if not cpf_limpo:
            if numero == 1:
                continue  # cabeçalho do tipo "cpf"
            rejeitadas.append((numero, cpf_raw, 'não tem nenhum dígito'))
            continue

        if len(cpf_limpo) != 11:
            motivo = f'{len(cpf_limpo)} dígitos em vez de 11'
            if 'e' in cpf_raw.lower():
                motivo += ' — parece notação científica do Excel'
            elif len(cpf_limpo) == 10:
                motivo += ' — parece zero à esquerda removido pelo Excel'
            rejeitadas.append((numero, cpf_raw, motivo))
            continue

        if cpf_limpo in vistos or Socio.query.filter_by(cpf=cpf_limpo).first():
            ja_cadastrados += 1
            continue

        vistos.add(cpf_limpo)
        db.session.add(Socio(cpf=cpf_limpo, ativo=True))
        importados += 1

    db.session.commit()
    return importados, ja_cadastrados, rejeitadas


@main.route('/admin/socios', methods=['GET', 'POST'])
def admin_socios():
    if not session.get('admin_logado'):
        return redirect(url_for('main.admin'))

    mensagem = None
    erro = None
    rejeitadas = []

    if request.method == 'POST':
        arquivo = request.files.get('arquivo_csv')
        if arquivo and arquivo.filename.lower().endswith('.csv'):
            bruto = arquivo.stream.read()
            try:
                conteudo = bruto.decode('utf-8-sig')
            except UnicodeDecodeError:
                # Excel-BR salva "CSV separado por vírgulas" em Latin-1. Antes
                # disso aqui, um acento na planilha derrubava a página com 500.
                conteudo = bruto.decode('latin-1')

            importados, ja_cadastrados, rejeitadas = importar_socios_csv(conteudo)

            partes = [f'{importados} sócio(s) novo(s) importado(s)']
            if ja_cadastrados:
                partes.append(f'{ja_cadastrados} já estava(m) na lista')
            if rejeitadas:
                partes.append(f'{len(rejeitadas)} linha(s) ignorada(s)')
            mensagem = ' · '.join(partes) + '.'
        else:
            erro = 'Envie um arquivo .csv válido.'

    total_socios = Socio.query.filter_by(ativo=True).count()
    return render_template(
        'admin_socios.html',
        mensagem=mensagem,
        erro=erro,
        rejeitadas=rejeitadas,
        total_socios=total_socios
    )

@main.route('/verificar', methods=['GET', 'POST'])
@limiter.limit('8 per hour; 25 per day', methods=['POST'], deduct_when=somente_em_falha, key_func=chave_aparelho)
@limiter.limit('30 per hour; 120 per day', methods=['POST'], deduct_when=somente_em_falha)
def verificar():
    destino = destino_seguro(request.args.get('destino') or request.form.get('destino'))
    erro = None

    if request.method == 'POST':
        cpf_digitado = re.sub(r'\D', '', request.form.get('cpf', ''))
        socio = Socio.query.filter_by(cpf=cpf_digitado, ativo=True).first()

        if socio:
            visitante_id, novo = obter_visitante_id()
            v = registrar_visitante(visitante_id)
            v.verificado = True
            v.socio_id = socio.id
            db.session.commit()

            resp = make_response(redirect(destino))
            marcar_visitante(resp, visitante_id)
            return resp
        else:
            g.tentativa_falhou = True
            erro = 'CPF não encontrado na lista de sócios ativos.'

    return render_template('verificar.html', erro=erro, destino=destino)


FLAG_VERIFICACAO = os.path.join(os.path.dirname(__file__), '..', 'instance', 'verificacao_ativa.flag')

def verificacao_ativa():
    return os.path.exists(FLAG_VERIFICACAO)

def esta_verificado():
    if not verificacao_ativa():
        return True
    visitante_id = request.cookies.get('visitante_id')
    if not visitante_id:
        return False
    v = Visitante.query.filter_by(visitante_id=visitante_id, verificado=True).first()
    return v is not None