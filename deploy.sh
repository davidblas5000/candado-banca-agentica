#!/usr/bin/env bash
# Despliega la demo en Google Cloud Run. Pensado para Cloud Shell.
#
#   bash deploy.sh ID_DEL_PROYECTO
#
# Opcionales:  REGION (us-central1)  MIN (instancias fijas, 0)
#              CON_CLAUDE=1 activa el chat con una clave de Claude, que se paga aparte
#              a Anthropic (no con el crédito de Google). LIMITE: mensajes con IA (100).
set -euo pipefail

PROJECT="${1:-}"
REGION="${REGION:-us-central1}"
SERVICE="candado"
RUNNER="candado-run"
VAULT_ENTRY="candado-claude"

if [[ -z "$PROJECT" ]]; then
  echo "Uso: bash deploy.sh ID_DEL_PROYECTO"
  echo "Tus proyectos:"
  gcloud projects list
  exit 1
fi

echo "Se desplegará '$SERVICE' en el proyecto '$PROJECT' ($REGION)."
echo "La demo quedará abierta a cualquiera que tenga el enlace."
read -rp "¿Continuar? [s/N] " answer
[[ "$answer" == "s" ]] || { echo "No se cambió nada."; exit 0; }

gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com compute.googleapis.com

NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"

# La cuenta que construye la imagen necesita este permiso en proyectos nuevos.
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${NUMBER}-compute@developer.gserviceaccount.com" \
  --role=roles/run.builder --condition=None >/dev/null

# El servicio corre con una cuenta propia que no tiene ningún otro permiso.
RUNNER_EMAIL="${RUNNER}@${PROJECT}.iam.gserviceaccount.com"
if ! gcloud iam service-accounts describe "$RUNNER_EMAIL" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$RUNNER" --display-name="Demo Candado"
  sleep 20 # Google tarda unos segundos en reconocer una cuenta nueva
fi

chat_options=()
pasted=""
echo
if [[ "${CON_CLAUDE:-0}" == "1" ]]; then
  read -rsp "Pega tu clave de la API de Claude (se paga aparte; Enter para omitir): " pasted
  echo
else
  echo "Chat de IA sin cambios: no se usa ninguna clave de pago."
fi
if [[ -n "$pasted" ]]; then
  gcloud services enable secretmanager.googleapis.com
  if ! gcloud secrets describe "$VAULT_ENTRY" >/dev/null 2>&1; then
    gcloud secrets create "$VAULT_ENTRY" --replication-policy=automatic
  fi
  # Se envía por la entrada estándar: no queda en el historial ni en un archivo.
  printf '%s' "$pasted" | gcloud secrets versions add "$VAULT_ENTRY" --data-file=-
  gcloud secrets add-iam-policy-binding "$VAULT_ENTRY" \
    --member="serviceAccount:${RUNNER_EMAIL}" \
    --role=roles/secretmanager.secretAccessor >/dev/null
  chat_options=(--set-secrets "ANTHROPIC_API_KEY=${VAULT_ENTRY}:latest")
fi
unset pasted

# El secreto firma las llaves de cada visita. Se crea una vez y se conserva, para que
# la dirección que pegaste en tu agente siga sirviendo tras otro despliegue.
variables="CANDADO_IA_LIMITE=${LIMITE:-100}"
current="$(gcloud run services describe "$SERVICE" --region "$REGION" --format=yaml 2>/dev/null || true)"
if [[ "$current" != *CANDADO_SECRETO* ]]; then
  variables+=",CANDADO_SECRETO=$(openssl rand -hex 32)"
fi

# Una sola instancia: las visitas viven en memoria.
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --service-account "$RUNNER_EMAIL" \
  --allow-unauthenticated \
  --max-instances 1 \
  --min-instances "${MIN:-0}" \
  --timeout 120 \
  --quiet \
  --update-env-vars "$variables" \
  ${chat_options[@]+"${chat_options[@]}"}

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
echo
echo "Demo publicada: $URL"
echo "Ábrela en una ventana privada antes de pegarla en HackRadar."
echo "Para apagar el chat:"
echo "  gcloud run services update $SERVICE --region $REGION --remove-secrets ANTHROPIC_API_KEY"
echo "Para borrar la demo cuando termine el evento:"
echo "  gcloud run services delete $SERVICE --region $REGION"
