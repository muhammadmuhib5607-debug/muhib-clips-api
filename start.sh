#!/bin/sh
# Token provider on localhost only, then the resolver API.
node /opt/pot/build/main.js --host 127.0.0.1 &
exec python3 app.py
