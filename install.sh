#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  umask 077
  cp .env.example .env
  echo 'Configure .env before starting.'
  exit 1
fi
grep -Eq '^AGENT_TOKEN=.{32,}$' .env || { echo 'Set a strong AGENT_TOKEN'; exit 1; }
docker compose up -d --build
