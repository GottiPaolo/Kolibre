#!/bin/sh
# Scrive config.js all'avvio del container del frontend, da KOLIBRE_BACKEND_URL
# (piano della sicurezza, Q70). L'immagine nginx:alpine lancia da sola gli
# script in /docker-entrypoint.d prima di partire.
#
# Vuota: un config.js vuoto, e il frontend chiama il nome della pagina con la
# porta del backend, come prima. Piena: il frontend chiama quell'indirizzo.
# Si accetta solo un indirizzo http(s) senza spazi ne' virgolette: il valore
# finisce dentro un file JavaScript, e un valore strano si scarta (con una
# riga nel registro del container) invece di scriverlo.
set -eu
DESTINAZIONE="${KOLIBRE_CONFIG_PATH:-/usr/share/nginx/html/config.js}"
URL="${KOLIBRE_BACKEND_URL:-}"
URL="${URL%/}"
if [ -n "$URL" ] && printf '%s' "$URL" | grep -Eq '^https?://[A-Za-z0-9.:_/-]+$'; then
  printf 'window.__KOLIBRE_CONFIG__ = { backendUrl: "%s" }\n' "$URL" > "$DESTINAZIONE"
  echo "kolibre: the web UI calls the backend at $URL"
else
  if [ -n "$URL" ]; then
    echo "kolibre: KOLIBRE_BACKEND_URL is not a plain http(s) address, ignored" >&2
  fi
  printf 'window.__KOLIBRE_CONFIG__ = {}\n' > "$DESTINAZIONE"
fi
