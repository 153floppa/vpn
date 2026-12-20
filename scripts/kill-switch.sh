#!/bin/bash
# Optional macOS PF anchor. Does not reload global rules or flush states.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
anchor=com.apple/edgevpn
token=/var/run/edgevpn-pf.token
case ${1:-} in
on)
  [[ $EUID == 0 && ! -e $token ]] || exit 1
  [[ $(scutil --nc status Happ | head -1) == Connected ]] || exit 1
  iface=$(route -n get 1.1.1.1 | awk '/interface:/{print $2}')
  [[ $iface =~ ^utun[0-9]+$ ]] || exit 1
  [[ $(curl -4fsS --max-time 8 https://api.ipify.org) == ${EXIT_IP:?} ]] || { echo "Сначала подключите VPN"; exit 1; }
  pfctl -sr | grep -Fq 'anchor "com.apple/*"' || exit 1
  rules="pass out quick on lo0 all no state
pass out quick on $iface all no state
pass out quick inet6 proto tcp to ${ENTRY_V6:?} port 8443 flags any no state
pass out quick inet6 proto icmp6 icmp6-type { routersol, neighbrsol, neighbradv } no state
pass out quick inet proto tcp to ${ENTRY_IP:?} port 8443 flags any no state
pass out quick inet proto udp from any port 68 to any port 67 no state
block drop out quick all"
  echo "$rules" | pfctl -n -a "$anchor" -f -
  umask 077
  pfctl -E 2>&1 | awk '/Token/ {print $NF}' > "$token"
  grep -Eq '^[0-9]+$' "$token"
  echo "$rules" | pfctl -a "$anchor" -f -
  ;;
off)
  [[ $EUID == 0 && -s $token ]] || exit 1
  pfctl -a "$anchor" -F rules
  pfctl -X "$(cat "$token")"
  mv "$token" "$token.released"
  ;;
*) echo 'sudo bash kill-switch.sh on|off'; exit 1;;
esac
