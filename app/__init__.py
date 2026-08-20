from dotenv import load_dotenv
load_dotenv()
from flask import Flask, render_template
from werkzeug.middleware.proxy_fix import ProxyFix
from app.models.models import db
from app.limiter import limiter, registrar_handler_429
import os

def create_app():
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///voz_do_socio.db'

    # Sem SECRET_KEY o cookie de sessão pode ser forjado, e com ele o acesso de
    # conselho. Antes havia uma chave padrão de reserva: se o .env não fosse
    # lido, o site subia normalmente e ninguém percebia o problema. Agora ele
    # se recusa a subir.
    secret_key = os.environ.get('SECRET_KEY', '')
    if len(secret_key) < 32:
        raise RuntimeError(
            'SECRET_KEY ausente ou curta demais no .env. '
            'Gere uma com: python -c "import secrets; print(secrets.token_hex(32))"'
        )
    app.config['SECRET_KEY'] = secret_key

    if not os.environ.get('ADMIN_SENHA_HASH'):
        raise RuntimeError('ADMIN_SENHA_HASH ausente no .env — a área do conselho ficaria inacessível.')

    app.config['SESSION_COOKIE_SECURE'] = True
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    # Teto do corpo da requisição. Vale para o envio da lista de sócios e
    # impede que um POST gigante ocupe o único worker do Gunicorn.
    app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024

    # O app só recebe conexões do Nginx (127.0.0.1). Sem isso, request.remote_addr
    # seria 127.0.0.1 para todo mundo e qualquer bloqueio por IP viraria um
    # bloqueio global. x_for=1 = exatamente um proxy reverso na frente.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    db.init_app(app)
    limiter.init_app(app)
    registrar_handler_429(app)

    # Arquivos estáticos não entram na contagem de limites.
    limiter.exempt(app.view_functions['static'])

    import app.config_cliente as cfg

    # Sobe de número a cada troca de logo, ícone ou CSS. Vai como ?v= no fim de
    # cada asset: sem isso o navegador (e o cache do Nginx) continuaria servindo
    # a logo antiga por dias depois do deploy.
    VERSAO_ASSETS = '6'

    @app.context_processor
    def injetar_config():
        return dict(
            nome_sistema=cfg.NOME_SISTEMA,
            responsavel_nome=cfg.RESPONSAVEL_NOME,
            responsavel_cargo=cfg.RESPONSAVEL_CARGO,
            responsavel_email=cfg.RESPONSAVEL_EMAIL,
            termo_membro=cfg.TERMO_MEMBRO,
            termo_membro_plural=cfg.TERMO_MEMBRO_PLURAL,
            versao_assets=VERSAO_ASSETS,
        )

    from app.routes import main, token_csrf
    app.register_blueprint(main)

    # Disponível nos templates como {{ token_csrf() }}.
    app.jinja_env.globals['token_csrf'] = token_csrf

    @app.errorhandler(413)
    def arquivo_grande_demais(erro):
        return render_template(
            'limite_excedido.html',
            titulo='Arquivo grande demais',
            mensagem='O envio passou do tamanho máximo aceito (8 MB).',
            minutos=0,
        ), 413

    with app.app_context():
        db.create_all()

    return app