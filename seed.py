from app import create_app
from app.models.models import db, Categoria, Enquete, OpcaoEnquete

app = create_app()

categorias_iniciais = [
    'Restaurante',
    'Estrutura',
    'Esportes',
    'Social',
    'Eventos',
    'Financeiro',
    'Atendimento',
    'Outros'
]

with app.app_context():
    for nome in categorias_iniciais:
        existe = Categoria.query.filter_by(nome=nome).first()
        if not existe:
            db.session.add(Categoria(nome=nome))
            print(f'Categoria criada: {nome}')
        else:
            print(f'Categoria já existe: {nome}')

    db.session.commit()

    enquete_existente = Enquete.query.filter_by(ativa=True).first()
    if not enquete_existente:
        nova_enquete = Enquete(
            pergunta='Você usaria um app de reservas de quadra pelo celular?',
            ativa=True
        )
        db.session.add(nova_enquete)
        db.session.commit()

        opcoes = ['Sim, com certeza', 'Talvez', 'Não vejo necessidade']
        for i, texto in enumerate(opcoes):
            db.session.add(OpcaoEnquete(
                enquete_id=nova_enquete.id,
                texto_opcao=texto,
                ordem=i
            ))
        db.session.commit()
        print('Enquete de teste criada.')
    else:
        print('Já existe uma enquete ativa.')

    print('Seed concluído.')