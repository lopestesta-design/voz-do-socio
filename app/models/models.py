from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from sqlalchemy import event
from sqlalchemy.engine import Engine

db = SQLAlchemy()


@event.listens_for(Engine, 'connect')
def ativar_chaves_estrangeiras(conexao, _registro):
    """O SQLite ignora chave estrangeira a menos que seja pedido em cada conexão.

    Sem isto, uma opinião apontando para uma categoria inexistente era gravada
    sem reclamação e só estourava depois, na hora de montar o painel.
    """
    cursor = conexao.cursor()
    cursor.execute('PRAGMA foreign_keys=ON')
    cursor.close()

class Categoria(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(50), nullable=False)

class Opiniao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    categoria_id = db.Column(db.Integer, db.ForeignKey('categoria.id'), nullable=False)
    texto = db.Column(db.Text, nullable=False)
    nome_socio = db.Column(db.String(120), nullable=True)
    telefone_socio = db.Column(db.String(20), nullable=True)
    criado_em = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default='nova')

    categoria = db.relationship('Categoria', backref='opinioes')

class Enquete(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pergunta = db.Column(db.String(255), nullable=False)
    ativa = db.Column(db.Boolean, default=True)
    criado_em = db.Column(db.DateTime, default=datetime.utcnow)
    data_inicio = db.Column(db.Date, nullable=True)
    data_fim = db.Column(db.Date, nullable=True)

class OpcaoEnquete(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enquete_id = db.Column(db.Integer, db.ForeignKey('enquete.id'), nullable=False)
    texto_opcao = db.Column(db.String(120), nullable=False)
    ordem = db.Column(db.Integer, default=0)

    enquete = db.relationship('Enquete', backref='opcoes')

class VotoEnquete(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    enquete_id = db.Column(db.Integer, db.ForeignKey('enquete.id'), nullable=False)
    opcao_id = db.Column(db.Integer, db.ForeignKey('opcao_enquete.id'), nullable=False)
    criado_em = db.Column(db.DateTime, default=datetime.utcnow)
    visitante_id = db.Column(db.String(36), nullable=True)

    # Um aparelho, um voto por enquete — garantido pelo banco, e não só pela
    # consulta feita antes de gravar, que dois envios ao mesmo tempo furavam.
    __table_args__ = (
        db.UniqueConstraint('enquete_id', 'visitante_id', name='uq_voto_enquete_visitante'),
    )

class Visitante(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    visitante_id = db.Column(db.String(36), unique=True, nullable=False)
    primeiro_acesso = db.Column(db.DateTime, default=datetime.utcnow)
    verificado = db.Column(db.Boolean, default=False)
    # Qual sócio confirmou este aparelho. Serve para auditar e, quando a
    # verificação estiver ligada, para limitar quantos aparelhos um mesmo
    # título consegue liberar.
    socio_id = db.Column(db.Integer, db.ForeignKey('socio.id'), nullable=True)

class Socio(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    cpf = db.Column(db.String(11), unique=True, nullable=False)
    ativo = db.Column(db.Boolean, default=True)