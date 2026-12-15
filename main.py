import firebase_admin
from firebase_admin import credentials, firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from appwrite.client import Client
from appwrite.services.storage import Storage
from appwrite.exception import AppwriteException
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

# Configurando appwrite
appwriteClient = Client()
appwrite_end_point = os.environ['APPWRITE_END_POINT']
appwrite_project_id = os.environ.get('APPWRITE_PROJECT_ID')
appwrite_api_key = os.environ.get('APPWRITE_API_KEY')
appwriteClient.set_endpoint(appwrite_end_point)
appwriteClient.set_project(appwrite_project_id)
appwriteClient.set_key(appwrite_api_key)

storage = Storage(appwriteClient)
bucketId = os.environ.get('APPWRITE_BUCKET_ID')
print("✅ Conectado ao Appwrite.")

# Configuração inicial do Firebase
firebase_credentials = os.environ.get('FIREBASE_CREDENTIALS')
cred_dict = json.loads(firebase_credentials)
cred = credentials.Certificate(cred_dict)
firebase_admin.initialize_app(cred)
db = firestore.client()
print("✅ Conectado ao Firebase.")


def getImageFromAppWrite(bucketId, picId, tipo="desconhecido"):
    if not picId or not isinstance(picId, str):
        raise ValueError(f"[{tipo}] ID vazio ou inválido: {repr(picId)}")

    try:
        img1 = storage.get_file_download(bucketId, picId)
        img1 = np.frombuffer(img1, np.uint8)
        img1 = cv2.imdecode(img1, cv2.IMREAD_COLOR)
        return img1
    except AppwriteException as e:
        print(f"   ❌ APPWRITE 404 [{tipo}] -> ID buscado: '{picId}' | Erro: {e.message}")
        raise


hoje = datetime.now(ZoneInfo("America/Fortaleza")).replace(hour=0, minute=0, second=0, microsecond=0)
inicio = hoje.astimezone(ZoneInfo("UTC"))
fim = inicio + timedelta(days=1)

MODO = os.environ.get("MODO_VARREDURA", "diario").lower()
LIMITE = int(os.environ.get("LIMITE_LOTE", "100"))

print('\nPontos:')


def main(bucketId):
    if MODO == "historico":
        print(f"🔎 Modo HISTÓRICO (lote de {LIMITE} registros não verificados)...")
        todos = db.collection_group('clockRecords').where(filter=FieldFilter("in", "<", inicio)).get()
        records = [doc for doc in todos if not doc.to_dict().get("verified", False)][:LIMITE]
    else:
        print("🔎 Modo DIÁRIO...")
        records = (
            db.collection_group('clockRecords')
            .where(filter=FieldFilter("in", ">=", inicio))
            .where(filter=FieldFilter("out", "<", fim))
            .get()
        )

    for doc in records:
        ref = doc.reference
        userRef = ref.parent.parent

        try:
            record = doc.to_dict()
            if not record.get('out') or not record.get('outPic'):
                ref.update({
                    "out": record['in'],
                    'verified': True,
                    'isValid': False,
                    'reason': 'Ponto incompleto'
                })
                if MODO != "historico":
                    userRef.update({'atLab': False})
                print(userRef.id, 'Ponto incompleto')
                continue

            print(f"--> [1/4] Baixando fotos do Appwrite para o usuário {userRef.id} (doc: {doc.id})...")
            inPic = getImageFromAppWrite(bucketId, record.get('inPic'), tipo="inPic")
            outPic = getImageFromAppWrite(bucketId, record.get('outPic'), tipo="outPic")
            print("--> [2/4] Fotos baixadas com sucesso. Iniciando o primeiro compare()...")

            isSamePerson = compare(inPic, outPic)

            print('--> [3/4] Primeiro compare finalizado. Rodando checagem secundária se necessário...')
            if not isSamePerson and not compare2(inPic, outPic):
                ref.update({
                    'verified': True,
                    'isValid': False,
                    'reason': 'Pontos divergentes'
                })
                print(userRef.id, 'Pontos divergentes')
                continue

            userId = userRef.id
            userId = 'id_' + userId.replace("@", "")

            print(f"--> [4/4] Baixando foto oficial do usuário ({userId})...")
            userPic = getImageFromAppWrite(bucketId, userId, tipo="userId")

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

        except AppwriteException:
            # O detalhe exato (inPic, outPic ou userId) já foi impresso em getImageFromAppWrite.
            # Descomente o bloco abaixo se quiser marcar como processado para não travar a fila histórica:
            # ref.update({
            #     'verified': True,
            #     'isValid': False,
            #     'reason': 'Foto ausente no servidor'
            # })
            pass
        except Exception as e:
            print(f'Erro ao tentar varrer fotos de {userRef.id}: {e}')
            print(userRef.path)
        finally:
            print(f'Fotos de {userRef.id} vasculhadas...\n')


if __name__ == "__main__":
    main(bucketId)