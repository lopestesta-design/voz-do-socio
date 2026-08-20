"""Limitação de requisições por IP (rate limiting) do A Voz do Sócio.

O armazenamento dos contadores é em memória. Isso funciona porque o Gunicorn
roda com --workers 1: existe um único processo e, portanto, um único contador.
Se um dia o serviço subir para 2 ou mais workers, cada worker teria sua própria
contagem e os limites ficariam multiplicados pelo número de workers — nesse
caso é preciso trocar storage_uri para um Redis compartilhado.
"""
from flask import g, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# IMPORTANTE: get_remote_address usa request.remote_addr. Atrás do Nginx isso
# só devolve o IP real do visitante porque o create_app() aplica o ProxyFix.
#
# Os limites padrão são altos de propósito. No Wi-Fi do clube — e no CGNAT das
# operadoras — centenas de sócios saem por um único IP: um teto baixo por IP
# derrubaria o clube inteiro numa assembleia. O freio fino fica nas rotas que
# gravam alguma coisa (opinião, voto, verificação), com chave por aparelho.
limiter = Limiter(
    key_func=get_remote_address,
    storage_uri='memory://',
    strategy='fixed-window',
    default_limits=['300 per minute', '4000 per hour'],
    headers_enabled=True,
)


def chave_aparelho():
    """Chave de limite por aparelho, com o IP como reserva.

    Serve para que um sócio que envia opiniões demais gaste a própria cota, e
    não a do clube. O cookie é escolhido pelo visitante, então dá para trocar e
    ganhar cota nova — por isso as rotas que usam esta chave mantêm também um
    limite por IP, mais folgado, como teto contra inundação.
    """
    visitante_id = request.cookies.get('visitante_id')
    if visitante_id:
        return f'aparelho:{visitante_id}'
    return f'ip:{get_remote_address()}'


def somente_em_falha(response):
    """Desconta do limite apenas quando a rota marcou a tentativa como falha.

    Usado em /verificar e no login do /admin: quem acerta o CPF ou a senha não
    gasta cota. Assim vários sócios legítimos atrás do mesmo IP (Wi-Fi do clube,
    CGNAT das operadoras) não atrapalham uns aos outros, enquanto quem fica
    errando — o comportamento de quem tenta adivinhar — é barrado rápido.
    """
    return getattr(g, 'tentativa_falhou', False)


# Mensagem exibida em cada rota quando o limite estoura.
MENSAGENS = {
    'main.verificar': (
        'Muitas tentativas de verificação',
        'Registramos várias tentativas de confirmação de CPF vindas desta '
        'conexão em pouco tempo. Por segurança, a verificação foi pausada.',
    ),
    'main.opiniao': (
        'Aguarde para enviar outra opinião',
        'Você enviou várias opiniões em um intervalo curto. Para evitar envios '
        'automáticos, é preciso esperar um pouco antes de enviar a próxima.',
    ),
    'main.votar': (
        'Muitos votos em pouco tempo',
        'Foram registrados muitos votos vindos desta conexão em pouco tempo. '
        'Para manter o resultado das enquetes confiável, os votos desta '
        'conexão foram pausados.',
    ),
    'main.admin': (
        'Muitas tentativas de acesso',
        'O acesso à área do conselho foi bloqueado temporariamente por excesso '
        'de tentativas de login.',
    ),
}

MENSAGEM_PADRAO = (
    'Muitas requisições',
    'Você fez requisições demais em pouco tempo. Aguarde um instante e '
    'tente novamente.',
)


def _minutos_de_espera(erro):
    """Converte a janela do limite estourado em minutos, para exibir ao usuário."""
    try:
        segundos = erro.limit.limit.get_expiry()
    except AttributeError:
        return 1, 60
    return max(1, round(segundos / 60)), segundos


def registrar_handler_429(app):
    """Troca o 429 cru do Flask por uma página amigável em português."""

    @app.errorhandler(429)
    def limite_excedido(erro):
        titulo, mensagem = MENSAGENS.get(request.endpoint, MENSAGEM_PADRAO)
        minutos, segundos = _minutos_de_espera(erro)

        resposta = render_template(
            'limite_excedido.html',
            titulo=titulo,
            mensagem=mensagem,
            minutos=minutos,
        )
        resposta = app.make_response((resposta, 429))
        resposta.headers['Retry-After'] = str(segundos)
        return resposta
