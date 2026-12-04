#!/usr/bin/env bash
# Tecton's public sample repo (pinned) and its public fraud demo data. Nothing is vendored into this repo.
set -euo pipefail
SHA=4b1f1f0fe8cf2361c17b82ae090bd4b442345ca5
mkdir -p .cache/data
if [ ! -d .cache/tecton-sample-repo/.git ]; then
  git clone --quiet https://github.com/tecton-ai/tecton-sample-repo.git .cache/tecton-sample-repo
fi
git -C .cache/tecton-sample-repo fetch --quiet origin "$SHA" || true
git -C .cache/tecton-sample-repo checkout --quiet "$SHA"
for t in transactions customers; do
  aws s3 cp --quiet --no-sign-request --recursive "s3://tecton.ai.public/tutorials/fraud_demo/$t/" ".cache/data/$t/"
done
du -sh .cache/data/*
