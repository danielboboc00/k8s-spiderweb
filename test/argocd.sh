#!/usr/bin/env bash
# The same checks as run.sh, but Argo CD installs the chart. Use an empty test cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
. test/common.sh

test/render.sh

step "Argo CD"
kubectl create namespace argocd
kubectl apply -n argocd --server-side -f https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.7/manifests/install.yaml > /dev/null

start_apps

step "Chart repository"
helm package chart -d out/charts
helm repo index out/charts
kubectl create namespace charts
kubectl -n charts create deployment charts --image=busybox:1.38.0 --port=8080 -- sh -c 'mkdir -p /www && exec httpd -f -p 8080 -h /www'
kubectl -n charts expose deployment charts
kubectl -n charts rollout status deployment charts --timeout=3m
tar -C out/charts -c . | kubectl -n charts exec -i deployment/charts -- tar -x -C /www

app() { kubectl -n argocd get application spiderweb -o jsonpath="{$1}"; }
synced() {
  kubectl -n argocd wait application/spiderweb --timeout=3m --for=jsonpath="{.status.sync.comparedTo.source.${1%%=*}}"="${1#*=}"
  for want in sync.status=Synced health.status=Healthy operationState.phase=Succeeded; do
    kubectl -n argocd wait application/spiderweb --timeout=10m --for=jsonpath="{.status.${want%=*}}"="${want#*=}"
  done
}

step "The last release, with the Application of the README"
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=5m
kubectl -n argocd rollout status deployment/argocd-repo-server --timeout=5m
kubectl create namespace monitoring
kubectl -n monitoring create secret generic spiderweb --from-literal=admin-user=admin --from-literal=admin-password=chosen-for-the-test \
  --from-literal=smtp-password=password-of-the-test --from-literal=heartbeat-url=http://heartbeat.mailbox.svc:8080/cgi-bin/heartbeat
released=$(helm show chart oci://ghcr.io/danielboboc00/k8s-spiderweb | awk '/^version:/{print $2}')
sed "s/targetRevision: .*/targetRevision: $released/" out/application.yaml | kubectl apply -f -
synced repoURL=ghcr.io/danielboboc00
kubectl apply -f test/crash-alert.yaml

step "Update to this version, with emails and heartbeat"
cat > out/patch.yaml <<END
spec:
  source:
    repoURL: http://charts.charts.svc:8080
    targetRevision: $(awk '/^version:/{print $2}' chart/Chart.yaml)
    helm:
      valuesObject:
$(sed 's/^/        /' test/values.yaml)
END
kubectl -n argocd patch application spiderweb --type merge --patch-file out/patch.yaml
synced repoURL=http://charts.charts.svc:8080
finished=$(app .status.operationState.finishedAt)
pods > out/before.txt

LOGIN_SECRET=spiderweb run_checks

step "Hard refresh"
kubectl -n argocd annotate application spiderweb argocd.argoproj.io/refresh=hard
until [ -z "$(app '.metadata.annotations.argocd\.argoproj\.io/refresh')" ]; do sleep 1; done
now="$(app .status.sync.status) $(app .status.operationState.finishedAt)"
[ "$now" = "Synced $finished" ] || { echo "FAIL it was synced again: $now, before: $finished"; exit 1; }
pods > out/after.txt
diff out/before.txt out/after.txt || { echo "FAIL a pod was replaced"; exit 1; }
echo "still in sync, no pod replaced"

step "Delete"
kubectl -n argocd patch application spiderweb --type merge -p '{"metadata": {"finalizers": ["resources-finalizer.argocd.argoproj.io"]}}'
kubectl -n argocd delete application spiderweb --timeout=5m
check_left

step "Done"
