#!/bin/bash
# Claude Box - City-Level Timezone, Pure-English Locale & Browser Policy Helper
# Computes and applies consistent timezone/locale/Chromium managed policy based on exit IP.

region_is_unsupported() {
  local cc
  cc="$(printf '%s' "${1:-}" | tr '[:lower:]' '[:upper:]')"
  case "$cc" in
    CN|HK|MO|RU|BY|IR|KP|CU|SY|VE|MM|AF|SD|SS|SO|LY|YE|ER|CF|CD|ML|NI) return 0 ;;
    *) return 1 ;;
  esac
}

region_is_valid_city_tz() {
  local tz="${1:-}"
  [ -n "$tz" ] || return 1
  case "$tz" in
    UTC|GMT*|Universal|Zulu|Factory|localtime|Etc/*|SystemV/*) return 1 ;;
    */*) ;;
    *) return 1 ;;
  esac
  [ -f "/usr/share/zoneinfo/${tz}" ] || return 1
  return 0
}

region_clean_label() {
  printf '%s' "${1:-}" | tr -d '"'\''`\\$|;#\r\n' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//'
}

# Fallback US/CA/AU subdivision -> city IANA TZ mapping if a GeoIP API returns missing/generic TZ
region_tz_from_subdivision() {
  local cc reg city key
  cc="$(printf '%s' "${1:-}" | tr '[:lower:]' '[:upper:]')"
  reg="$(printf '%s' "${2:-}" | tr '[:upper:]' '[:lower:]')"
  city="$(printf '%s' "${3:-}" | tr '[:upper:]' '[:lower:]')"
  key="${city},${reg}"
  case "$cc" in
    US)
      case "$key" in
        *honolulu*|*hawaii*) printf 'Pacific/Honolulu'; return 0 ;;
        *anchorage*|*alaska*) printf 'America/Anchorage'; return 0 ;;
        *phoenix*|*tucson*|*arizona*) printf 'America/Phoenix'; return 0 ;;
        *denver*|*colorado*|*salt\ lake*|*utah*|*albuquerque*|*new\ mexico*|*boise*|*idaho*) printf 'America/Denver'; return 0 ;;
        *chicago*|*illinois*|*dallas*|*houston*|*austin*|*san\ antonio*|*texas*|*minneapolis*|*minnesota*|*nashville*|*tennessee*|*atlanta*|*oklahoma*|*kansas*|*missouri*|*wisconsin*) printf 'America/Chicago'; return 0 ;;
        *new\ york*|*new\ jersey*|*newark*|*ashburn*|*virginia*|*miami*|*orlando*|*tampa*|*florida*|*boston*|*massachusetts*|*philadelphia*|*pennsylvania*|*washington*|*maryland*|*north\ carolina*|*ohio*|*michigan*|*georgia*|*connecticut*) printf 'America/New_York'; return 0 ;;
        *los\ angeles*|*san\ jose*|*san\ francisco*|*fremont*|*santa\ clara*|*san\ diego*|*sacramento*|*california*|*seattle*|*portland*|*oregon*|*las\ vegas*|*nevada*) printf 'America/Los_Angeles'; return 0 ;;
      esac ;;
  esac
  return 1
}

# Pure strict majority vote over candidate lines: "IP|COUNTRY|TZ|CITY_LABEL|HAS_CITY"
# Rules:
#   1. Count votes across ALL valid candidates by (COUNTRY, TZ).
#   2. Require strict quorum >= 2 (at least 2 of 3 independent sources must agree).
#      If no (COUNTRY, TZ) reaches >= 2 votes (single response or 1/1/1 split), return 1 (fail-closed).
#   3. Within the winning consensus ONLY, prefer a candidate with a non-empty city label (HAS_CITY=1).
region_vote_candidates() {
  local -a c_ip c_cc c_tz c_loc c_city
  local n=0 line ip cc tz loc has_city
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    IFS='|' read -r ip cc tz loc has_city <<<"$line"
    [ -n "$ip" ] && [ -n "$cc" ] && [ -n "$tz" ] || continue
    n=$((n + 1))
    c_ip[$n]="$ip"
    c_cc[$n]="$cc"
    c_tz[$n]="$tz"
    c_loc[$n]="$loc"
    c_city[$n]="${has_city:-0}"
  done

  [ "$n" -ge 2 ] || return 1

  local i j votes best_votes=0 win_cc="" win_tz=""
  for ((i = 1; i <= n; i++)); do
    votes=0
    for ((j = 1; j <= n; j++)); do
      if [ "${c_cc[$j]}" = "${c_cc[$i]}" ] && [ "${c_tz[$j]}" = "${c_tz[$i]}" ]; then
        votes=$((votes + 1))
      fi
    done
    if [ "$votes" -gt "$best_votes" ]; then
      best_votes="$votes"
      win_cc="${c_cc[$i]}"
      win_tz="${c_tz[$i]}"
    fi
  done

  # Strict majority quorum required (>= 2 matching sources)
  [ "$best_votes" -ge 2 ] || return 1

  # Within the winning (win_cc, win_tz) consensus, prefer a candidate that includes a city label
  local best_idx=0
  for ((i = 1; i <= n; i++)); do
    if [ "${c_cc[$i]}" = "$win_cc" ] && [ "${c_tz[$i]}" = "$win_tz" ]; then
      if [ "${c_city[$i]}" = "1" ]; then
        best_idx="$i"
        break
      elif [ "$best_idx" -eq 0 ]; then
        best_idx="$i"
      fi
    fi
  done

  [ "$best_idx" -gt 0 ] || return 1
  printf '%s|%s|%s|%s\n' "${c_ip[$best_idx]}" "${c_cc[$best_idx]}" "${c_tz[$best_idx]}" "${c_loc[$best_idx]}"
  return 0
}

# Query 3 independent GeoIP sources concurrently over the locked tunnel and require strict majority (>=2/3).
# Prints: IP|COUNTRY|TZ|CITY_LABEL
region_detect_geoip() {
  local tmpdir f1 f2 f3 i raw ip cc tz city reg loc has_city
  tmpdir="$(mktemp -d)"
  f1="$tmpdir/1"; f2="$tmpdir/2"; f3="$tmpdir/3"

  ( curl -fsSL --max-time 6 https://ipinfo.io/json >"$f1" 2>/dev/null || true ) &
  ( curl -fsSL --max-time 6 https://ipwho.is/ >"$f2" 2>/dev/null || true ) &
  ( curl -fsSL --max-time 6 https://get.geojs.io/v1/ip/geo.json >"$f3" 2>/dev/null || true ) &
  wait

  local candidates=""
  for i in 1 2 3; do
    ip=""; cc=""; tz=""; city=""; reg=""
    raw="$(cat "$tmpdir/$i" 2>/dev/null || true)"
    [ -n "$raw" ] || continue
    case "$i" in
      1)
        ip="$(printf '%s' "$raw" | jq -r '.ip // empty' 2>/dev/null || true)"
        cc="$(printf '%s' "$raw" | jq -r '.country // empty' 2>/dev/null || true)"
        tz="$(printf '%s' "$raw" | jq -r '.timezone // empty' 2>/dev/null || true)"
        city="$(printf '%s' "$raw" | jq -r '.city // empty' 2>/dev/null || true)"
        reg="$(printf '%s' "$raw" | jq -r '.region // empty' 2>/dev/null || true)" ;;
      2)
        ip="$(printf '%s' "$raw" | jq -r 'select(.success == true) | .ip // empty' 2>/dev/null || true)"
        cc="$(printf '%s' "$raw" | jq -r 'select(.success == true) | .country_code // empty' 2>/dev/null || true)"
        tz="$(printf '%s' "$raw" | jq -r 'select(.success == true) | .timezone.id // empty' 2>/dev/null || true)"
        city="$(printf '%s' "$raw" | jq -r 'select(.success == true) | .city // empty' 2>/dev/null || true)"
        reg="$(printf '%s' "$raw" | jq -r 'select(.success == true) | .region // empty' 2>/dev/null || true)" ;;
      3)
        ip="$(printf '%s' "$raw" | jq -r '.ip // empty' 2>/dev/null || true)"
        cc="$(printf '%s' "$raw" | jq -r '.country_code // empty' 2>/dev/null || true)"
        tz="$(printf '%s' "$raw" | jq -r '.timezone // empty' 2>/dev/null || true)"
        city="$(printf '%s' "$raw" | jq -r '.city // empty' 2>/dev/null || true)"
        reg="$(printf '%s' "$raw" | jq -r '.region // empty' 2>/dev/null || true)" ;;
    esac
    cc="$(printf '%s' "$cc" | tr '[:lower:]' '[:upper:]')"
    [ "$cc" = "UK" ] && cc="GB"
    [[ "$cc" =~ ^[A-Z]{2}$ ]] || continue
    [ -n "$ip" ] || continue
    if ! region_is_valid_city_tz "$tz"; then
      tz="$(region_tz_from_subdivision "$cc" "$reg" "$city" || true)"
    fi
    region_is_valid_city_tz "$tz" || continue

    city="$(region_clean_label "$city")"
    reg="$(region_clean_label "$reg")"
    if [ -n "$city" ] && [ -n "$reg" ] && [ "$city" != "$reg" ]; then
      loc="${city}, ${reg}"
    elif [ -n "$city" ]; then
      loc="$city"
    else
      loc="$reg"
    fi
    has_city=0
    [ -n "$city" ] && has_city=1
    candidates="${candidates}${ip}|${cc}|${tz}|${loc}|${has_city}"$'\n'
  done
  rm -rf "$tmpdir"

  printf '%s' "$candidates" | region_vote_candidates
}

region_compute_profile() {
  local cc="${1:-}" tz="${2:-}" want_lang="${3:-}" base
  [ "$cc" = "auto" ] && cc=""
  [ "$tz" = "auto" ] && tz=""
  [ "$want_lang" = "auto" ] && want_lang=""
  cc="$(printf '%s' "$cc" | tr '[:lower:]' '[:upper:]')"
  [ "$cc" = "UK" ] && cc="GB"

  if [ -n "$tz" ] && [ ! -f "/usr/share/zoneinfo/${tz}" ]; then
    tz=""
  fi
  if [ -z "$tz" ]; then
    case "$cc" in
      US) tz="America/Los_Angeles" ;;
      GB) tz="Europe/London" ;;
      SG) tz="Asia/Singapore" ;;
      JP) tz="Asia/Tokyo" ;;
      AU) tz="Australia/Sydney" ;;
      CA) tz="America/Toronto" ;;
      DE) tz="Europe/Berlin" ;;
      NL) tz="Europe/Amsterdam" ;;
      IE) tz="Europe/Dublin" ;;
      *)  tz="America/Los_Angeles" ;;
    esac
  fi

  [[ "$cc" =~ ^[A-Z]{2}$ ]] || cc="US"

  # Keep interface strictly pure English (en_*.UTF-8) aligned with country conventions
  if [[ "$want_lang" =~ ^en_[A-Z]{2}\.UTF-8$ ]] && grep -q "^${want_lang} UTF-8$" /usr/share/i18n/SUPPORTED 2>/dev/null; then
    REG_LANG="$want_lang"
  elif grep -q "^en_${cc}\.UTF-8 UTF-8$" /usr/share/i18n/SUPPORTED 2>/dev/null; then
    REG_LANG="en_${cc}.UTF-8"
  else
    case "$tz" in
      Europe/*|Australia/*|Africa/*|Indian/*) REG_LANG="en_GB.UTF-8" ;;
      *) REG_LANG="en_US.UTF-8" ;;
    esac
  fi

  base="${REG_LANG%.UTF-8}"
  case "$base" in
    en_US) REG_LANGUAGE="en_US:en"; REG_APP_LOCALE="en-US" ;;
    en_GB) REG_LANGUAGE="en_GB:en"; REG_APP_LOCALE="en-GB" ;;
    en_CA) REG_LANGUAGE="en_CA:en_US:en"; REG_APP_LOCALE="en-US" ;;
    *)     REG_LANGUAGE="${base}:en_GB:en"; REG_APP_LOCALE="en-GB" ;;
  esac

  case "$cc" in
    US)
      REG_ACCEPT_LANGS="en-US,en"
      REG_FORCED_LANGS_JSON='["en-US","en"]' ;;
    GB)
      REG_ACCEPT_LANGS="en-GB,en"
      REG_FORCED_LANGS_JSON='["en-GB","en"]' ;;
    SG|AU|IE|NZ)
      REG_ACCEPT_LANGS="en-${cc},en-GB,en"
      REG_FORCED_LANGS_JSON="[\"en-${cc}\",\"en-GB\",\"en\"]" ;;
    CA)
      REG_ACCEPT_LANGS="en-CA,en-US,en"
      REG_FORCED_LANGS_JSON='["en-CA","en-US","en"]' ;;
    *)
      if [ "$REG_APP_LOCALE" = "en-GB" ]; then
        REG_ACCEPT_LANGS="en-GB,en-US,en"
        REG_FORCED_LANGS_JSON='["en-GB","en-US","en"]'
      else
        REG_ACCEPT_LANGS="en-US,en"
        REG_FORCED_LANGS_JSON='["en-US","en"]'
      fi ;;
  esac

  REG_COUNTRY="$cc"
  REG_TZ="$tz"
  REG_SPELLCHECK="$REG_APP_LOCALE"
}

region_apply_system() {
  ln -snf "/usr/share/zoneinfo/${REG_TZ}" /etc/localtime
  printf '%s\n' "$REG_TZ" > /etc/timezone
  cat > /etc/default/locale <<EOF
LANG=${REG_LANG}
LC_ALL=${REG_LANG}
LANGUAGE=${REG_LANGUAGE}
EOF
  chmod 444 /etc/timezone /etc/default/locale

  cat > /etc/profile.d/99-locale.sh <<EOF
export TZ="${REG_TZ}"
export LANG="${REG_LANG}"
export LC_ALL="${REG_LANG}"
export LANGUAGE="${REG_LANGUAGE}"
EOF
  chmod 644 /etc/profile.d/99-locale.sh

  cat > /etc/environment <<EOF
TZ="${REG_TZ}"
LANG="${REG_LANG}"
LC_ALL="${REG_LANG}"
LANGUAGE="${REG_LANGUAGE}"
EOF
  chmod 644 /etc/environment

  cat > /etc/default/locale-region <<EOF
REG_COUNTRY="${REG_COUNTRY}"
REG_CITY="$(region_clean_label "${REG_CITY:-}")"
REG_TZ="${REG_TZ}"
REG_LANG="${REG_LANG}"
REG_LANGUAGE="${REG_LANGUAGE}"
REG_APP_LOCALE="${REG_APP_LOCALE}"
REG_ACCEPT_LANGS="${REG_ACCEPT_LANGS}"
REG_FORCED_LANGS_JSON='${REG_FORCED_LANGS_JSON}'
REG_SPELLCHECK="${REG_SPELLCHECK}"
EOF
  chmod 644 /etc/default/locale-region

  if [ -d /run/s6/container_environment ]; then
    printf '%s' "$REG_TZ"       > /run/s6/container_environment/TZ
    printf '%s' "$REG_LANG"     > /run/s6/container_environment/LANG
    printf '%s' "$REG_LANG"     > /run/s6/container_environment/LC_ALL
    printf '%s' "$REG_LANGUAGE" > /run/s6/container_environment/LANGUAGE
  fi

  local dir policy
  policy="$(cat <<EOF
{
  "ApplicationLocaleValue": "${REG_APP_LOCALE}",
  "ForcedLanguages": ${REG_FORCED_LANGS_JSON},
  "SpellcheckLanguage": ["${REG_SPELLCHECK}"],
  "SyncTypesListDisabled": ["preferences"],
  "DnsOverHttpsMode": "off",
  "QuicAllowed": false,
  "WebRtcIPHandling": "disable_non_proxied_udp",
  "NetworkPredictionOptions": 2
}
EOF
)"
  for dir in /etc/chromium/policies/managed /etc/opt/chrome/policies/managed; do
    mkdir -p "$dir"
    printf '%s\n' "$policy" > "$dir/managed_policies.json"
    chmod 644 "$dir/managed_policies.json"
  done

  local ff_policy
  ff_policy="$(cat <<EOF
{
  "policies": {
    "RequestedLocales": ["${REG_APP_LOCALE}"],
    "DNSOverHTTPS": {
      "Enabled": false,
      "Locked": true
    },
    "DisableFirefoxAccounts": true,
    "DisableTelemetry": true,
    "NetworkPrediction": false,
    "OverrideFirstRunPage": "",
    "OverridePostUpdatePage": "",
    "DontCheckDefaultBrowser": true,
    "Preferences": {
      "intl.accept_languages": {
        "Value": "${REG_ACCEPT_LANGS}",
        "Status": "locked"
      },
      "network.http.http3.enable": {
        "Value": false,
        "Status": "locked"
      },
      "network.dns.disableIPv6": {
        "Value": true,
        "Status": "locked"
      },
      "media.peerconnection.ice.default_address_only": {
        "Value": true,
        "Status": "locked"
      },
      "media.peerconnection.ice.no_host": {
        "Value": true,
        "Status": "locked"
      }
    }
  }
}
EOF
)"
  for dir in /etc/firefox/policies /etc/firefox-esr/policies; do
    mkdir -p "$dir"
    printf '%s\n' "$ff_policy" > "$dir/policies.json"
    chmod 644 "$dir/policies.json"
  done
  if [ -d /usr/lib/firefox-esr ]; then
    mkdir -p /usr/lib/firefox-esr/distribution
    printf '%s\n' "$ff_policy" > /usr/lib/firefox-esr/distribution/policies.json
    chmod 644 /usr/lib/firefox-esr/distribution/policies.json
  fi
}
