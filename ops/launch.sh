#!/bin/bash
# board #812 why-launcher-outside-slots
OPS="$(cd "$(dirname "$0")" && pwd)"
dir_for() { [ "$1" = "B" ] && echo "${ROSIE_SLOT_B:-$HOME/assistant-b}" || echo "${ROSIE_SLOT_A:-$HOME/assistant}"; }
ACTIVE=$(tr -d ' \n' < "$OPS/active" 2>/dev/null); ACTIVE=${ACTIVE:-A}
D=$(dir_for "$ACTIVE")
if [ ! -f "$D/app/server.py" ]; then
  OTHER=A; [ "$ACTIVE" = "A" ] && OTHER=B
  echo "$(date -Is) slot $ACTIVE is unusable, starting slot $OTHER" >> "$OPS/events.log"
  ACTIVE=$OTHER; D=$(dir_for "$ACTIVE")
fi
export ROSIE_SLOT="$ACTIVE"
V="${ROSIE_VENV:-$D/.venv}"; [ -x "$V/bin/uvicorn" ] || V="$(dir_for A)/.venv"
GW="$D/gateway/target/release/rosie-gateway"
if [ "${ROSIE_GATEWAY:-1}" != "0" ] && [ -f "$D/gateway/Cargo.toml" ] && [ -x "$GW" ]; then
  export ROSIE_UVICORN="$V/bin/uvicorn"
  cd "$D/app" && timeout 5 "$GW" --check && exec "$GW"
  export ROSIE_PLAIN=1
  echo "$(date -Is) the gateway in slot $ACTIVE did not start, using Python alone" >> "$OPS/events.log"
elif [ "${ROSIE_GATEWAY:-1}" != "0" ] && [ -f "$D/gateway/Cargo.toml" ]; then
  export ROSIE_PLAIN=1
  echo "$(date -Is) the gateway in slot $ACTIVE is not built, using Python alone" >> "$OPS/events.log"
fi
cd "$D/app" && exec "$V/bin/uvicorn" server:app --host 127.0.0.1 --port "${ROSIE_PORT:-8765}" --timeout-graceful-shutdown 3
