#!/usr/bin/env bash
# Runs against the current kubectl context. Use an empty test cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
. test/common.sh

test/render.sh
start_apps

step "helm install"
kubectl create namespace monitoring
kubectl -n monitoring create secret generic spiderweb --from-literal=heartbeat-url=http://heartbeat.mailbox.svc:8080/cgi-bin/heartbeat
helm install spiderweb chart -n monitoring --wait --timeout 10m
kubectl apply -f test/crash-alert.yaml

step "helm upgrade with emails and heartbeat"
helm upgrade spiderweb chart -n monitoring -f test/values.yaml --wait --timeout 10m > /dev/null
# has to work without the password first
kubectl -n monitoring patch secret spiderweb -p '{"stringData": {"smtp-password": "password-of-the-test"}}'

step "README examples"
kubectl create namespace readme
for example in out/readme-*.yaml; do
  helm template spiderweb chart -n readme -f "$example" | kubectl apply --server-side --force-conflicts --dry-run=server -f - > /dev/null
  echo "ok   a cluster accepts the one that begins with \"$(head -1 "$example")\""
done

run_checks

step "Second install"
if helm install second chart -n second --create-namespace &> out/second.txt; then echo "FAIL it was accepted"; exit 1; fi
grep -o "This cluster already has a Prometheus: spiderweb-prometheus in namespace monitoring" out/second.txt || { cat out/second.txt; exit 1; }

step "helm upgrade without changes"
state() {
  kubectl -n monitoring get secret spiderweb-grafana -o jsonpath='{.data.admin-password}{"\n"}'
  pods
}
state > out/before.txt
helm upgrade spiderweb chart -n monitoring --reset-then-reuse-values --wait --timeout 10m > /dev/null
state > out/after.txt
diff out/before.txt out/after.txt || { echo "FAIL the password or a pod changed"; exit 1; }
echo "same password, no pod restarted"

step "helm uninstall"
helm uninstall spiderweb -n monitoring --wait --timeout 5m
check_left
kubectl delete namespace monitoring
kubectl -n kube-system delete service spiderweb-kubelet
found=$(left | grep spiderweb || true)
[ -z "$found" ] || { echo "FAIL the commands of the README do not remove $found"; exit 1; }

step "Done"
