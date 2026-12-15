import firebase_admin
from firebase_admin import credentials, firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from appwrite.client import Client
from appwrite.services.storage import Storage
import numpy as np
import cv2
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
import json

load_dotenv()

os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

from faceId import compare, compare2

# Configurando Appwrite
appwriteClient = Client()
appwriteClient.set_endpoint(os.environ['APPWRITE_END_POINT'])
appwriteClient.set_project(os.environ.get('APPWRITE_PROJECT_ID'))
appwriteClient.set_key(os.environ.get('APPWRITE_API_KEY'))
storage = Storage(appwriteClient)
bucketId = os.environ.get('APPWRITE_BUCKET_ID')
print("✅ Conectado ao Appwrite.")

# Configuração inicial do Firebase
firebase_credentials = os.environ.get('FIREBASE_CREDENTIALS')
cred = credentials.Certificate(json.loads(firebase_credentials))
firebase_admin.initialize_app(cred)
db = firestore.client()
print("✅ Conectado ao Firebase.")


def getImageFromAppWrite(bucketId, picId):
    img1 = storage.get_file_download(bucketId, picId)
    img1 = np.frombuffer(img1, np.uint8)
    img1 = cv2.imdecode(img1, cv2.IMREAD_COLOR)
    return img1


hoje = datetime.now(ZoneInfo("America/Fortaleza")).replace(hour=0, minute=0, second=0, microsecond=0)
inicio = hoje.astimezone(ZoneInfo("UTC"))
fim = inicio + timedelta(days=1)

# Lê o modo do ambiente (padrão: 'diario')
MODO = os.environ.get("MODO_VARREDURA", "diario").lower()
LIMITE = int(os.environ.get("LIMITE_LOTE", "50"))


def buscar_registros():
    base_query = db.collection_group('clockRecords')

    if MODO == "historico":
        print(f"\n🔎 Modo HISTÓRICO ativo (limite de {LIMITE} registros não verificados anteriores a hoje)...")
        # Busca registros anteriores a hoje
        docs = base_query.where(filter=FieldFilter("in", "<", inicio)).get()
        
        # Filtra em memória quem ainda não tem verified == True (pega verified == False e documentos sem o campo)
        pendentes = [doc for doc in docs if not doc.to_dict().get("verified", False)]
        print(f"📊 Total de registros antigos pendentes encontrados: {len(pendentes)}")
        return pendentes[:LIMITE]
    else:
        print("\n🔎 Modo DIÁRIO ativo (registros de hoje)...")
        return (
            base_query
            .where(filter=FieldFilter("in", ">=", inicio))
            .where(filter=FieldFilter("out", "<", fim))
            .get()
        )


def main(bucketId):
    records = buscar_registros()
    print(f"🚀 Processando {len(records)} registros nesta execução...\n")

    for doc in records:
        ref = doc.reference
        userRef = ref.parent.parent

        try:
            record = doc.to_dict()

            # Evita reprocessar caso já tenha sido verificado
            if record.get('verified') is True:
                continue

            if not record.get('out') or not record.get('outPic'):
                ref.update({
                    "out": record['in'],
                    'verified': True,
                    'isValid': False,
                    'reason': 'Ponto incompleto'
                })
                # No modo histórico, não altera o status atual 'atLab' do usuário no dia de hoje
                if MODO != "historico":
                    userRef.update({'atLab': False})
                print(userRef.id, 'Ponto incompleto')
                continue

            print(f"--> [1/4] Baixando fotos do Appwrite para o usuário {userRef.id}...")
            inPic = getImageFromAppWrite(bucketId, record['inPic'])
            outPic = getImageFromAppWrite(bucketId, record['outPic'])
            print("--> [2/4] Fotos baixadas com sucesso. Iniciando o primeiro compare()...")

            isSamePerson = compare(inPic, outPic)

            print('--> [3/4] Primeiro compare finalizado. Rodando checagem secundária se necessário...')
            # Evita chamar compare2(inPic, outPic) duas vezes seguidas como estava antes
            if not isSamePerson:
                print('Comparando com compare2...')
                isSamePerson = compare2(inPic, outPic)

            if not isSamePerson:
                ref.update({
                    'verified': True,
                    'isValid': False,
                    'reason': 'Pontos divergentes'
                })
                print(userRef.id, 'Pontos divergentes')
                continue

            userId = 'id_' + userRef.id.replace("@", "")

            print(f"--> [4/4] Baixando foto oficial do usuário ({userId})...")
            userPic = getImageFromAppWrite(bucketId, userId)

            print("--> Iniciando comparação final com a foto oficial...")
            isSameUser = compare(inPic, userPic)
            if not isSameUser and not compare2(inPic, userPic) and not compare2(outPic, userPic):
                ref.update({
                    'verified': True,
                    'isValid': False,
                    'reason': 'Invalidado por faceID'
                })
                print(userRef.id, 'Invalidado por faceID')
                continue

            ref.update({
                'verified': True,
                'isValid': True
            })
            print(userId, 'Validado com sucesso')

        except Exception as e:
            print(f'Erro ao tentar varrer fotos de {userRef.id}: {e}')
            print(userRef.path)
        finally:
            print(f'Fotos de {userRef.id} vasculhadas...\n')


if __name__ == "__main__":
    main(bucketId)