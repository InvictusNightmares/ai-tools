#!/usr/bin/env bash
set -euo pipefail
umask 077
cd /ql/data/scripts/bing_rewards
export PLAYWRIGHT_BROWSERS_PATH=/ql/data/browsers
export TZ=Asia/Shanghai
export NODE_USE_ENV_PROXY=1
export HTTP_PROXY="${HTTP_PROXY:-http://172.18.0.1:7898}"
export HTTPS_PROXY="${HTTPS_PROXY:-http://172.18.0.1:7898}"
export http_proxy="${http_proxy:-$HTTP_PROXY}"
export https_proxy="${https_proxy:-$HTTPS_PROXY}"
export NO_PROXY="${NO_PROXY:-localhost,127.0.0.1,::1,172.18.0.0/16,172.19.0.0/16,.ts.net,perkradar,agentbox-headless-chrome,headless-chrome}"
export no_proxy="${no_proxy:-$NO_PROXY}"
exec node ../bing_rewards_notify.js "$@"
