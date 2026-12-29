#!/usr/bin/env bash
# Used by run.sh and argocd.sh
mkdir -p out

step() { printf '\n== %s (%d:%02d)\n' "$1" $((SECONDS / 60)) $((SECONDS % 60)); }

start_apps() {
  step "Test apps"
  kubectl create namespace mailbox
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=mailbox -keyout out/tls.key -out out/tls.crt 2> /dev/null
  kubectl -n mailbox create secret tls mailbox-tls --cert=out/tls.crt --key=out/tls.key
  kubectl apply -f test/apps.yaml
}

forward() { while sleep 1; do kubectl -n "$1" port-forward "svc/$2" "$3" &> /dev/null || true; done & }
close() { for loop in $(jobs -p); do kill "$loop" $(pgrep -P "$loop") 2> /dev/null || true; done; }

run_checks() {
  step "Checks"
  trap close EXIT
  forward monitoring spiderweb-grafana 3000:80
  forward monitoring spiderweb-prometheus 9090:9090
  forward mailbox mailbox 8025:8025
  python3 test/threads.py
}

pods() { kubectl -n monitoring get pods --field-selector=status.phase=Running -o jsonpath='{range .items[*]}{.metadata.name} {.metadata.uid}{"\n"}{end}'; }

left() {
  kubectl get clusterroles,clusterrolebindings,validatingwebhookconfigurations,mutatingwebhookconfigurations -o name
  kubectl -n monitoring get pods,services,configmaps,secrets,serviceaccounts,persistentvolumeclaims -o name
  kubectl -n kube-system get services -o name
}

check_left() {
  local found expected="persistentvolumeclaim/prometheus-spiderweb-prometheus-db-prometheus-spiderweb-prometheus-0
persistentvolumeclaim/storage-spiderweb-loki-0
secret/spiderweb
secret/spiderweb-admission
service/spiderweb-kubelet"
  for _ in $(seq 24); do
    found=$(left | grep spiderweb | sort || true)
    [ "$found" != "$expected" ] || break
    sleep 5
  done
  diff <(echo "$expected") <(echo "$found") || { echo "FAIL something else stayed behind, or too much went"; exit 1; }
  kubectl get crd servicemonitors.monitoring.coreos.com -o name
  echo "left: the volumes with the metrics and the logs, two Secrets, one Service, the definitions"
}
